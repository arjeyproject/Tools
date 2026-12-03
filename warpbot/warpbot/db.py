"""SQLite (WAL) storage layer.

Design:
  * `warp_accounts`  — registered WARP device pool (`status='ready'|'consumed'`).
  * `ep_staging`     — scanner writes new results here (double buffer back sheet).
  * `ep_active`      — the pool the delivery path reads (never empty; swapped atomically).
  * `deliveries`     — per-user rate limiting.
  * `meta`           — last scan timestamps / counters.

All writes go through one asyncio.Lock; every transaction is short (<5 ms),
WAL mode keeps readers unblocked, so the one-click path stays sub-200 ms.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from typing import Any

from .log import setup_logging

log = setup_logging()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS warp_accounts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    private_key  TEXT NOT NULL,
    public_key   TEXT NOT NULL,
    peer_pubkey  TEXT NOT NULL,
    reserved     TEXT NOT NULL,            -- "142,35,219"
    reserved_raw BLOB NOT NULL,            -- 3 raw bytes
    addr_v4      TEXT NOT NULL,            -- 172.16.0.2 (no prefix)
    addr_v6      TEXT NOT NULL,            -- 2606:4700:110:... (no prefix)
    device_id    TEXT NOT NULL DEFAULT '',
    token        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'ready',   -- ready | consumed
    created_at   REAL NOT NULL,
    consumed_at  REAL
);
CREATE INDEX IF NOT EXISTS ix_accounts_status ON warp_accounts(status);

CREATE TABLE IF NOT EXISTS ep_staging (
    family   TEXT NOT NULL,                -- 'v4' | 'v6'
    host     TEXT NOT NULL,
    port     INTEGER NOT NULL,
    avg_rtt  REAL NOT NULL,
    jitter   REAL NOT NULL,
    loss     REAL NOT NULL,
    score    REAL NOT NULL,
    probes   INTEGER NOT NULL,
    source   TEXT NOT NULL DEFAULT 'local',
    seen_at  REAL NOT NULL,
    PRIMARY KEY (family, host, port)
);

CREATE TABLE IF NOT EXISTS ep_active (
    family   TEXT NOT NULL,
    host     TEXT NOT NULL,
    port     INTEGER NOT NULL,
    avg_rtt  REAL NOT NULL,
    jitter   REAL NOT NULL,
    loss     REAL NOT NULL,
    score    REAL NOT NULL,
    probes   INTEGER NOT NULL,
    source   TEXT NOT NULL DEFAULT 'local',
    seen_at  REAL NOT NULL,
    PRIMARY KEY (family, host, port)
);

CREATE TABLE IF NOT EXISTS deliveries (
    user_id  INTEGER NOT NULL,
    ts       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_deliveries_user ON deliveries(user_id, ts);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def score_of(avg_rtt: float, jitter: float, loss: float) -> float:
    """Official scoring: lower = better."""
    return avg_rtt * 0.6 + loss * 10.0 + jitter * 0.4


class Database:
    def __init__(self, path: str) -> None:
        self._lock = asyncio.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=10000")
        with self._conn:
            self._conn.executescript(_SCHEMA)

    async def close(self) -> None:
        async with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ meta
    async def meta_set(self, key: str, value: str) -> None:
        async with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
                )

    async def meta_get(self, key: str, default: str = "") -> str:
        async with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    async def meta_get_json(self, key: str, default: Any = None) -> Any:
        raw = await self.meta_get(key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return default

    # ----------------------------------------------------------- account pool
    async def add_account(self, acc: dict) -> int:
        async with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO warp_accounts(private_key, public_key, peer_pubkey, reserved,"
                    " reserved_raw, addr_v4, addr_v6, device_id, token, status, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,'ready',?)",
                    (acc["private_key"], acc["public_key"], acc["peer_pubkey"], acc["reserved"],
                     bytes(acc["reserved_raw"]), acc["addr_v4"], acc["addr_v6"],
                     acc.get("device_id", ""), acc.get("token", ""), time.time()),
                )
                return int(cur.lastrowid or 0)

    async def pool_ready_count(self) -> int:
        async with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM warp_accounts WHERE status='ready'"
            ).fetchone()
            return int(row["c"])

    async def take_accounts(self, n: int) -> list[dict]:
        """Atomically consume up to `n` ready accounts (FIFO)."""
        async with self._lock:
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(
                    "SELECT * FROM warp_accounts WHERE status='ready' ORDER BY id LIMIT ?",
                    (n,),
                ).fetchall()
                ids = [r["id"] for r in rows]
                if ids:
                    self._conn.executemany(
                        "UPDATE warp_accounts SET status='consumed', consumed_at=? WHERE id=?",
                        [(time.time(), i) for i in ids],
                    )
            out = []
            for r in rows:
                out.append({
                    "id": r["id"],
                    "private_key": r["private_key"],
                    "public_key": r["public_key"],
                    "peer_pubkey": r["peer_pubkey"],
                    "reserved": r["reserved"],
                    "reserved_raw": list(r["reserved_raw"]),
                    "addr_v4": r["addr_v4"],
                    "addr_v6": r["addr_v6"],
                })
            return out

    # ------------------------------------------------------- endpoint staging
    async def upsert_staging(self, family: str, rows: list[dict], source: str = "local") -> int:
        if not rows:
            return 0
        now = time.time()
        payload = [
            (family, r["host"], r["port"], r["avg_rtt"], r["jitter"], r["loss"],
             score_of(r["avg_rtt"], r["jitter"], r["loss"]), r["probes"], source, now)
            for r in rows if r.get("ok")
        ]
        async with self._lock:
            with self._conn:
                self._conn.executemany(
                    "INSERT INTO ep_staging(family, host, port, avg_rtt, jitter, loss, score,"
                    " probes, source, seen_at) VALUES(?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(family, host, port) DO UPDATE SET"
                    " avg_rtt=excluded.avg_rtt, jitter=excluded.jitter, loss=excluded.loss,"
                    " score=excluded.score, probes=excluded.probes, source=excluded.source,"
                    " seen_at=excluded.seen_at",
                    payload,
                )
        return len(payload)

    async def staging_healthy_count(self, family: str) -> int:
        async with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM ep_staging WHERE family=? AND score < 10000",
                (family,),
            ).fetchone()
            return int(row["c"])

    async def swap_staging_to_active(self, family: str, keep_top: int) -> int:
        """ATOMIC double-buffer swap: active pool is replaced in one transaction."""
        async with self._lock:
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute("DELETE FROM ep_active WHERE family=?", (family,))
                cur = self._conn.execute(
                    "INSERT INTO ep_active(family, host, port, avg_rtt, jitter, loss, score,"
                    " probes, source, seen_at)"
                    " SELECT family, host, port, avg_rtt, jitter, loss, score, probes, source,"
                    " seen_at FROM ep_staging WHERE family=? AND loss <= 100"
                    " ORDER BY score ASC LIMIT ?",
                    (family, keep_top),
                )
                n = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            await self._set_meta_locked(f"last_swap_{family}", str(time.time()))
        return n

    # ---------------------------------------------------------- active pool
    async def get_top_active(self, family: str, n: int) -> list[dict]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ep_active WHERE family=? ORDER BY score ASC LIMIT ?",
                (family, n),
            ).fetchall()
            return [dict(r) for r in rows]

    async def active_count(self, family: str) -> int:
        async with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM ep_active WHERE family=?", (family,)
            ).fetchone()
            return int(row["c"])

    async def all_active(self, family: str) -> list[dict]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ep_active WHERE family=? ORDER BY score ASC", (family,)
            ).fetchall()
            return [dict(r) for r in rows]

    async def active_avg_rtt(self, family: str, n: int = 20) -> float | None:
        rows = await self.get_top_active(family, n)
        if not rows:
            return None
        return sum(r["avg_rtt"] for r in rows) / len(rows)

    async def health_apply(self, family: str, results: list[dict]) -> tuple[int, int]:
        """Apply health-check results: update scores of healthy endpoints and
        drop failed ones. The caller applies the loss threshold.
        Returns (kept, kicked)."""
        async with self._lock:
            kept = kicked = 0
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                for r in results:
                    host, port = r["host"], r["port"]
                    if not r.get("ok"):
                        self._conn.execute(
                            "DELETE FROM ep_active WHERE family=? AND host=? AND port=?",
                            (family, host, port),
                        )
                        self._conn.execute(
                            "DELETE FROM ep_staging WHERE family=? AND host=? AND port=?",
                            (family, host, port),
                        )
                        kicked += 1
                    else:
                        self._conn.execute(
                            "UPDATE ep_active SET avg_rtt=?, jitter=?, loss=?, score=?, seen_at=?"
                            " WHERE family=? AND host=? AND port=?",
                            (r["avg_rtt"], r["jitter"], r["loss"],
                             score_of(r["avg_rtt"], r["jitter"], r["loss"]),
                             time.time(), family, host, port),
                        )
                        kept += 1
        return kept, kicked

    async def health_delete(self, family: str, host: str, port: int) -> None:
        async with self._lock:
            with self._conn:
                self._conn.execute(
                    "DELETE FROM ep_active WHERE family=? AND host=? AND port=?",
                    (family, host, port),
                )
                self._conn.execute(
                    "DELETE FROM ep_staging WHERE family=? AND host=? AND port=?",
                    (family, host, port),
                )

    async def kick_stale(self, family: str, cutoff: float, keep_top: int) -> tuple[int, int]:
        """Hourly server-side maintenance (the Iran gate does the actual
        pinging — the server only enforces freshness + size):
          1. drop every endpoint the gate has not re-confirmed since `cutoff`,
          2. trim the family to the keep_top best-ping entries.
        Returns (kicked_stale, trimmed_worst)."""
        async with self._lock:
            kicked = trimmed = 0
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                cur = self._conn.execute(
                    "DELETE FROM ep_active WHERE family=? AND seen_at < ?",
                    (family, cutoff),
                )
                kicked = cur.rowcount or 0
                cur = self._conn.execute(
                    "DELETE FROM ep_active WHERE family=? AND rowid NOT IN ("
                    " SELECT rowid FROM ep_active WHERE family=?"
                    " ORDER BY score ASC LIMIT ?)",
                    (family, family, keep_top),
                )
                trimmed = cur.rowcount or 0
        return kicked, trimmed

    async def health_update_score(self, family: str, host: str, port: int,
                                  avg_rtt: float, jitter: float, loss: float) -> None:
        async with self._lock:
            with self._conn:
                self._conn.execute(
                    "UPDATE ep_active SET avg_rtt=?, jitter=?, loss=?, score=?, seen_at=?"
                    " WHERE family=? AND host=? AND port=?",
                    (avg_rtt, jitter, loss, score_of(avg_rtt, jitter, loss),
                     time.time(), family, host, port),
                )

    # ------------------------------------------------------------ deliveries
    async def deliveries_in_last_hour(self, user_id: int) -> int:
        cutoff = time.time() - 3600
        async with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM deliveries WHERE user_id=? AND ts>?",
                (user_id, cutoff),
            ).fetchone()
            return int(row["c"])

    async def record_delivery(self, user_id: int) -> None:
        async with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO deliveries(user_id, ts) VALUES(?,?)", (user_id, time.time())
                )

    # --------------------------------------------------------------- helpers
    async def _set_meta_locked(self, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
            )
