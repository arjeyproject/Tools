"""WarpEP Pool DB — persistent IPv4/IPv6 endpoint pools + job queue + config.

Single SQLite file shared between:
  - the host-side background worker (warp_engine/worker.py)  -> writer/scanner
  - the panelcf bot container (bind mount ./data:/app/data)  -> reader + job submitter

Schema is created idempotently on first use. WAL journaling + busy_timeout keep
concurrent access from the two processes safe on the same bind mount.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DEFAULT_DB = "/root/panelcf/data/warp_pools.db"

# Pool caps and safety limits (overridable via the `config` table).
POOL_CAP = 25            # top-N endpoints kept per family
MIN_HEALTHY_SWAP = 8     # zero-downtime: below this, a scan does NOT replace the live pool
DEFAULT_SCAN_INTERVAL_H = 6.0     # auto full scan cadence (hours)
DEFAULT_HEALTH_INTERVAL_H = 3.0   # auto health-check cadence (hours)
DEFAULT_MAX_PING_MS = 700.0       # health check drops endpoints slower than this
DEFAULT_MAX_LOSS_PCT = 20.0       # health check drops endpoints lossier than this
JOB_TIMEOUT_S = 900               # hard ceiling for one queued job (safety)

_utcnow = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA synchronous=NORMAL")
    return con

def _chmod_shared(path: str) -> None:
    """The DB is shared between the host worker (root) and the bot/Mini App
    containers (bind mount, non-root) — keep db + wal + shm writable."""
    for suffix in ("", "-wal", "-shm"):
        try:
            p = path + suffix
            if os.path.exists(p):
                os.chmod(p, 0o666)
        except Exception:
            pass


class PoolDB:
    """Thread-safe (per-instance lock) accessor for the shared pool database."""

    def __init__(self, path: str = DEFAULT_DB):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lock = threading.RLock()
        self._con = _connect(path)
        self._init_schema()
        _chmod_shared(path)

    # ---------- schema ----------
    def _init_schema(self) -> None:
        with self._lock, self._con:
            self._con.executescript(
                """
                CREATE TABLE IF NOT EXISTS endpoints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    family INTEGER NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL,
                    avg_ms REAL,
                    best_ms REAL,
                    jitter_ms REAL,
                    loss REAL,
                    health INTEGER,
                    grade TEXT,
                    badge TEXT,
                    verified INTEGER DEFAULT 0,
                    source TEXT DEFAULT 'scan',
                    tested_at TEXT,
                    added_at TEXT,
                    UNIQUE(family, host, port)
                );
                CREATE INDEX IF NOT EXISTS idx_ep_family ON endpoints(family, health DESC, avg_ms ASC);
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    payload TEXT,
                    status TEXT DEFAULT 'queued',
                    progress INTEGER DEFAULT 0,
                    stage TEXT DEFAULT '',
                    result TEXT,
                    created_at TEXT,
                    started_at TEXT,
                    finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS state (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )

    # ---------- endpoints ----------
    def top_endpoints(self, family: int, n: int = POOL_CAP) -> List[Dict[str, Any]]:
        """Ranked pool rows: lowest ping + highest health first."""
        with self._lock:
            rows = self._con.execute(
                "SELECT * FROM endpoints WHERE family=? "
                "ORDER BY COALESCE(health,0) DESC, COALESCE(avg_ms, best_ms, 9999) ASC, id ASC LIMIT ?",
                (family, n),
            ).fetchall()
        return [dict(r) for r in rows]

    def count(self, family: Optional[int] = None) -> int:
        with self._lock:
            if family is None:
                return self._con.execute("SELECT COUNT(*) c FROM endpoints").fetchone()["c"]
            return self._con.execute(
                "SELECT COUNT(*) c FROM endpoints WHERE family=?", (family,)
            ).fetchone()["c"]

    def swap_pool(self, family: int, rows: List[Dict[str, Any]], source: str) -> bool:
        """Atomically replace the family pool. Zero-downtime: if the fresh set is
        too small, the live pool is kept untouched and False is returned."""
        keep = [r for r in rows][:POOL_CAP]
        with self._lock, self._con:
            cur = self._con.execute("SELECT COUNT(*) c FROM endpoints WHERE family=?", (family,))
            if len(keep) < MIN_HEALTHY_SWAP and cur.fetchone()["c"] >= MIN_HEALTHY_SWAP:
                return False
            self._con.execute("DELETE FROM endpoints WHERE family=?", (family,))
            now = _utcnow()
            for r in keep:
                self._con.execute(
                    "INSERT OR REPLACE INTO endpoints "
                    "(family,host,port,avg_ms,best_ms,jitter_ms,loss,health,grade,badge,verified,source,tested_at,added_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        family, r["host"], r["port"], r.get("avg_ms"), r.get("best_ms"),
                        r.get("jitter_ms"), r.get("loss"), r.get("health"), r.get("grade"),
                        r.get("badge"), 1 if r.get("verified") else 0, source,
                        r.get("tested_at") or now, now,
                    ),
                )
        return True

    def upsert_endpoints(self, family: int, rows: List[Dict[str, Any]], source: str) -> int:
        """Insert/refresh rows without deleting anything (manual add, backfill)."""
        now = _utcnow()
        n = 0
        with self._lock, self._con:
            for r in rows:
                cur = self._con.execute(
                    "SELECT id FROM endpoints WHERE family=? AND host=? AND port=?",
                    (family, r["host"], r["port"]),
                )
                if cur.fetchone():
                    self._con.execute(
                        "UPDATE endpoints SET avg_ms=?, best_ms=?, jitter_ms=?, loss=?, health=?, "
                        "grade=?, badge=?, verified=?, source=COALESCE(NULLIF(?,'manual'), source), tested_at=? "
                        "WHERE family=? AND host=? AND port=?",
                        (
                            r.get("avg_ms"), r.get("best_ms"), r.get("jitter_ms"), r.get("loss"),
                            r.get("health"), r.get("grade"), r.get("badge"),
                            1 if r.get("verified") else 0, source, now, family, r["host"], r["port"],
                        ),
                    )
                else:
                    self._con.execute(
                        "INSERT INTO endpoints "
                        "(family,host,port,avg_ms,best_ms,jitter_ms,loss,health,grade,badge,verified,source,tested_at,added_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            family, r["host"], r["port"], r.get("avg_ms"), r.get("best_ms"),
                            r.get("jitter_ms"), r.get("loss"), r.get("health"), r.get("grade"),
                            r.get("badge"), 1 if r.get("verified") else 0, source, now, now,
                        ),
                    )
                n += 1
            # keep the family pool capped: newest/best survive, worst extras dropped
            self._con.execute(
                "DELETE FROM endpoints WHERE family=? AND id NOT IN ("
                " SELECT id FROM endpoints WHERE family=? "
                " ORDER BY COALESCE(health,0) DESC, COALESCE(avg_ms,best_ms,9999) ASC LIMIT ?)",
                (family, family, POOL_CAP),
            )
        return n

    def remove_endpoints(self, family: int, keys: Optional[List[tuple]] = None,
                         clear_all: bool = False) -> int:
        with self._lock, self._con:
            if clear_all:
                cur = self._con.execute("DELETE FROM endpoints WHERE family=?", (family,))
                return cur.rowcount
            n = 0
            for host, port in keys or []:
                cur = self._con.execute(
                    "DELETE FROM endpoints WHERE family=? AND host=? AND port=?",
                    (family, host, port),
                )
                n += cur.rowcount
        return n

    def update_endpoint_metrics(self, family: int, host: str, port: int,
                                metrics: Dict[str, Any]) -> None:
        with self._lock, self._con:
            self._con.execute(
                "UPDATE endpoints SET avg_ms=?, best_ms=?, jitter_ms=?, loss=?, health=?, "
                "grade=?, badge=?, verified=?, tested_at=? WHERE family=? AND host=? AND port=?",
                (
                    metrics.get("avg_ms"), metrics.get("best_ms"), metrics.get("jitter_ms"),
                    metrics.get("loss"), metrics.get("health"), metrics.get("grade"),
                    metrics.get("badge"), 1 if metrics.get("verified") else 0, _utcnow(),
                    family, host, port,
                ),
            )

    # ---------- jobs ----------
    def enqueue(self, kind: str, payload: Optional[Dict[str, Any]] = None) -> int:
        with self._lock, self._con:
            cur = self._con.execute(
                "INSERT INTO jobs (kind,payload,status,progress,stage,created_at) "
                "VALUES (?,?,'queued',0,'',?)",
                (kind, json.dumps(payload or {}, ensure_ascii=False), _utcnow()),
            )
            return int(cur.lastrowid)

    def next_job(self) -> Optional[Dict[str, Any]]:
        """Claim the oldest queued job (also reaps timed-out running jobs)."""
        with self._lock, self._con:
            cutoff = datetime.now(timezone.utc).timestamp() - JOB_TIMEOUT_S
            self._con.execute(
                "UPDATE jobs SET status='failed', finished_at=?, "
                "result=? WHERE status='running' AND started_at IS NOT NULL",
                (_utcnow(), json.dumps({"error": "timeout"}, ensure_ascii=False)),
            )
            row = self._con.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            self._con.execute(
                "UPDATE jobs SET status='running', started_at=? WHERE id=?",
                (_utcnow(), row["id"]),
            )
            job = dict(row)
        job["payload"] = json.loads(job.get("payload") or "{}")
        return job

    def running_job(self, kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            q = "SELECT * FROM jobs WHERE status IN ('queued','running')"
            args: tuple = ()
            if kind:
                q += " AND kind=?"
                args = (kind,)
            q += " ORDER BY id DESC LIMIT 1"
            row = self._con.execute(q, args).fetchone()
        return dict(row) if row else None

    def job(self, job_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        j = dict(row)
        j["payload"] = json.loads(j.get("payload") or "{}")
        if j.get("result"):
            try:
                j["result"] = json.loads(j["result"])
            except Exception:
                pass
        return j

    def set_progress(self, job_id: int, pct: int, stage: str) -> None:
        with self._lock, self._con:
            self._con.execute(
                "UPDATE jobs SET progress=?, stage=? WHERE id=?", (int(pct), stage[:120], job_id)
            )

    def finish_job(self, job_id: int, ok: bool, result: Dict[str, Any]) -> None:
        with self._lock, self._con:
            self._con.execute(
                "UPDATE jobs SET status=?, progress=100, result=?, finished_at=? WHERE id=?",
                ("done" if ok else "failed", json.dumps(result, ensure_ascii=False), _utcnow(), job_id),
            )

    # ---------- config ----------
    def set_config(self, key: str, value: Any) -> None:
        with self._lock, self._con:
            self._con.execute(
                "INSERT INTO config (key,value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def get_config(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._con.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        raw = row["value"]
        if isinstance(default, bool):
            return raw not in ("0", "false", "False", "")
        if isinstance(default, (int, float)):
            try:
                return type(default)(float(raw)) if isinstance(default, float) else int(float(raw))
            except Exception:
                return default
        return raw

    def all_config(self) -> Dict[str, str]:
        with self._lock:
            rows = self._con.execute("SELECT key,value FROM config").fetchall()
        return {r["key"]: r["value"] for r in rows}

    # ---------- state ----------
    def set_state(self, key: str, value: Any) -> None:
        with self._lock, self._con:
            self._con.execute(
                "INSERT INTO state (key,value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._con.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default
