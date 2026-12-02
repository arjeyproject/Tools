"""V6.7 — Pre-registered WARP account pool (SQLite WAL). V8.0 gate-first.

V8.0 order of precedence in acquire():
  1. the HEADLESS account-pool service (/opt/warpbot, docker bridge API) —
     real registered accounts handed out in ms, refilled by its own worker;
  2. the local SQLite pool (previous behaviour, survives gate outages);
  3. live Cloudflare registration — last-resort only, never on the hot path.
The background refill loop STOPS registering while the headless pool is
healthy so Cloudflare registration quota is not wasted twice.

Ported from the standalone warpbot project into panelcf. Why: every config
delivery used to run a LIVE registration against the Cloudflare API (~1-3 s
per user, and the API rate-limits under load spikes). The pool keeps a stock
of fully-registered devices (real keys, real reserved client_id bytes) and
hands one out instantly; a background loop refills it.

* DB: SQLite in WAL mode under the persistent data volume (/app/data), so the
  pool survives container rebuilds.
* acquire(): atomically claims the oldest ready account (BEGIN IMMEDIATE);
  on an empty pool it falls back to a live registration — delivery never
  breaks.
* refill(): registers new devices one at a time (gentle on the API) until the
  target stock is reached; runs every POOL_REFILL_INTERVAL seconds.
* CLI:  python -m app.bot.warp_pool stats | refill [n] | check
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone

from app.bot import warp_gate
from app.bot.warp_builder import WarpRegistration, register_real_warp_device

logger = logging.getLogger(__name__)

DB_PATH = os.getenv("WARP_POOL_DB", "/app/data/warp_pool.db")
POOL_TARGET = int(os.getenv("WARP_POOL_TARGET", "8"))          # desired ready stock
POOL_REFILL_INTERVAL = int(os.getenv("WARP_POOL_INTERVAL", "300"))  # seconds


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class WarpPool:
    """Async-safe pool of pre-registered Cloudflare WARP devices."""

    def __init__(self, db_path: str = DB_PATH, target: int = POOL_TARGET):
        self.db_path = db_path
        self.target = max(1, target)
        self._lock = asyncio.Lock()
        self._refill_task: asyncio.Task | None = None
        self._started = False

    # ------------------------------------------------------------------ db
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def init_db(self) -> None:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS warp_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    private_key TEXT NOT NULL,
                    public_key TEXT NOT NULL,
                    peer_public_key TEXT NOT NULL,
                    ipv4 TEXT NOT NULL,
                    ipv6 TEXT NOT NULL DEFAULT '',
                    reserved TEXT NOT NULL DEFAULT '[0,0,0]',
                    device_id TEXT NOT NULL DEFAULT '',
                    token TEXT NOT NULL DEFAULT '',
                    warp_activated INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ready',
                    created_at TEXT NOT NULL,
                    used_at TEXT
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_status ON warp_accounts(status, id)"
            )

    # ---------------------------------------------------------------- stats
    def stats(self) -> dict:
        try:
            self.init_db()
            with self._connect() as conn:
                ready = conn.execute(
                    "SELECT COUNT(*) FROM warp_accounts WHERE status='ready'"
                ).fetchone()[0]
                used = conn.execute(
                    "SELECT COUNT(*) FROM warp_accounts WHERE status='used'"
                ).fetchone()[0]
            return {"ready": ready, "used": used, "target": self.target,
                    "db": self.db_path, "started": self._started}
        except Exception as exc:
            logger.error("warp_pool stats failed: %s", exc)
            return {"ready": 0, "used": 0, "target": self.target,
                    "db": self.db_path, "error": str(exc)}

    # ------------------------------------------------------------- refill
    def _insert_registration(self, reg: WarpRegistration) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO warp_accounts
                   (private_key, public_key, peer_public_key, ipv4, ipv6, reserved,
                    device_id, token, warp_activated, status, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?, 'ready', ?)""",
                (reg.private_key, reg.public_key, reg.peer_public_key, reg.ipv4,
                 reg.ipv6, json.dumps(reg.reserved or [0, 0, 0]), reg.device_id,
                 reg.token, 1 if reg.warp_activated else 0, _now()),
            )

    async def refill(self, min_ready: int | None = None) -> int:
        """Register devices until the pool holds `min_ready` (default: target).
        Sequential on purpose — gentle on the registration API. Returns the
        number of accounts ADDED."""
        want = self.target if min_ready is None else max(1, min_ready)
        added = 0
        async with self._lock:
            try:
                self.init_db()
                while self.stats()["ready"] < want:
                    reg = await register_real_warp_device()
                    if not reg.ok:
                        logger.warning("warp_pool refill: registration failed (%s) — retry later",
                                       reg.error)
                        break
                    self._insert_registration(reg)
                    added += 1
                    logger.info("warp_pool: +1 device (reserved=%s, total ready=%s)",
                                reg.reserved, self.stats()["ready"])
                    await asyncio.sleep(0.5)
            except Exception as exc:
                logger.error("warp_pool refill error: %s", exc)
        if added:
            logger.info("warp_pool refill done: +%d accounts", added)
        return added

    # ------------------------------------------------------------ acquire
    def _row_to_registration(self, row: sqlite3.Row) -> WarpRegistration:
        try:
            reserved = json.loads(row["reserved"])
        except Exception:
            reserved = [0, 0, 0]
        return WarpRegistration(
            ok=True,
            private_key=row["private_key"],
            public_key=row["public_key"],
            peer_public_key=row["peer_public_key"] or "",
            ipv4=row["ipv4"],
            ipv6=row["ipv6"] or "",
            reserved=reserved,
            device_id=row["device_id"] or "",
            token=row["token"] or "",
            warp_activated=bool(row["warp_activated"]),
        )

    async def acquire(self, fallback_live: bool = True) -> WarpRegistration:
        """V8.0 — lease from the headless warpbot pool FIRST, then the local
        pool, then (last resort) a live registration."""
        acc = await warp_gate.take_accounts(1)
        if acc:
            reg = warp_gate.to_registration(acc[0])
            if reg.ok and reg.reserved != [0, 0, 0]:
                logger.info("warp_pool: account leased from warpbot gate "
                            "(reserved=%s)", reg.reserved)
                return reg
            logger.warning("warp_pool: gate returned a zeroed/invalid account "
                           "— falling through to the local pool")
        try:
            self.init_db()
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM warp_accounts WHERE status='ready' ORDER BY id LIMIT 1"
                ).fetchone()
                if row is not None:
                    conn.execute(
                        "UPDATE warp_accounts SET status='used', used_at=? WHERE id=?",
                        (_now(), row["id"]),
                    )
                    conn.execute("COMMIT")
                    logger.info("warp_pool: handed out account #%s (ready left=%s)",
                                row["id"], self.stats()["ready"])
                    return self._row_to_registration(row)
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()
        except Exception as exc:
            logger.error("warp_pool acquire from db failed: %s", exc)
        if fallback_live:
            reg = await register_real_warp_device()
            if reg.ok:
                logger.info("warp_pool empty — live registration used as fallback")
            return reg
        return WarpRegistration(ok=False, error="warp_pool empty and fallback disabled")

    # ------------------------------------------------------- background loop
    async def _refill_loop(self) -> None:
        while True:
            try:
                if await warp_gate.healthy(min_ready=10):
                    # V8.0 — the headless pool keeps itself stocked; local
                    # registration would only burn Cloudflare quota twice.
                    await asyncio.sleep(POOL_REFILL_INTERVAL)
                    continue
                s = self.stats()
                if s.get("ready", 0) < self.target:
                    await self.refill()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(POOL_REFILL_INTERVAL)

    async def start(self) -> None:
        """Init the DB and kick off the refill loop (idempotent). The loop
        refills immediately on its first pass — no separate priming task, so
        refills never run in parallel."""
        if self._started:
            return
        self.init_db()
        self._refill_task = asyncio.create_task(self._refill_loop())
        self._started = True
        logger.info("warp_pool started (db=%s, target=%d, interval=%ds)",
                    self.db_path, self.target, POOL_REFILL_INTERVAL)

    async def stop(self) -> None:
        if self._refill_task:
            self._refill_task.cancel()
            self._refill_task = None
        self._started = False


# ------------------------------------------------------------- singleton
_INSTANCE: WarpPool | None = None


def get() -> WarpPool:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = WarpPool()
    return _INSTANCE


# ------------------------------------------------------------------- CLI
def _cli() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="WARP account pool ops (V6.7)")
    ap.add_argument("cmd", choices=["stats", "refill", "check"])
    ap.add_argument("n", nargs="?", type=int, default=None,
                    help="refill: target ready count")
    args = ap.parse_args()
    pool = get()
    pool.init_db()
    if args.cmd == "stats":
        print(json.dumps(pool.stats(), indent=2))
    elif args.cmd == "refill":
        added = asyncio.run(pool.refill(args.n))
        print(f"added {added} accounts; pool now: {json.dumps(pool.stats())}")
    elif args.cmd == "check":
        # read-only probe of one ready account through a REAL handshake
        import asyncio as _aio
        from app.bot.wg_handshake import probe_real_warp_handshake
        from app.bot.warp_builder import OPERATOR_BUILTIN_ENDPOINTS
        with pool._connect() as conn:
            row = conn.execute(
                "SELECT * FROM warp_accounts WHERE status='ready' ORDER BY id LIMIT 1"
            ).fetchone()
        if row is None:
            print("pool empty — run: python -m app.bot.warp_pool refill")
            return
        reg = pool._row_to_registration(row)
        ep = OPERATOR_BUILTIN_ENDPOINTS["mci"][0]
        host, port_s = ep.rsplit(":", 1)
        ok, rtt = _aio.run(probe_real_warp_handshake(
            host, int(port_s), reg.private_key, reg.peer_public_key,
            reserved=reg.reserved, timeout_sec=2.5))
        print(f"account #{row['id']} reserved={reg.reserved} -> "
              f"{'PASS' if ok else 'FAIL'} @{ep}" + (f" rtt={rtt}ms" if rtt else ""))


if __name__ == "__main__":
    _cli()
