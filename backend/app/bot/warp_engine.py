"""WarpEP pool client (bot-side).

Thin, self-contained client over the shared SQLite pool DB written by the
host-side background worker (warp_engine/worker.py via warpep-worker.service).
The bot only does quick reads (pool stats / top endpoints) and job submissions
(scan / health / manual add / clear / intervals) — all heavy scanning lives in
the worker process, so the bot event loop never blocks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("app.bot.warp_engine")

DB_CANDIDATES = (
    os.getenv("WARP_POOLS_DB", ""),
    "/app/data/warp_pools.db",
    "/root/panelcf/data/warp_pools.db",
)

_pool_cap = 25

# Identical + idempotent to warp_engine/pool_db.PoolDB._init_schema (the
# host-side worker creates the same schema; WAL + busy_timeout keep the two
# processes safe on the shared ./data bind mount).
_POOL_DDL = """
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

_created_path: Optional[str] = None


def _bootstrap_db() -> Optional[str]:
    """First-run bootstrap. Normally the host-side worker creates the shared
    pool DB; if it is missing (fresh install / worker not started yet), the
    bot + Mini App create it here so the scan management keeps working.
    Queued jobs are executed as soon as warpep-worker starts."""
    global _created_path
    with _lock:
        if _created_path and os.path.exists(_created_path):
            return _created_path
        for p in DB_CANDIDATES:
            if not p:
                continue
            try:
                d = os.path.dirname(p)
                if d and not os.path.isdir(d):
                    os.makedirs(d, exist_ok=True)
                con = sqlite3.connect(p, timeout=15)
                try:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.execute("PRAGMA busy_timeout=10000")
                    con.executescript(_POOL_DDL)
                    con.commit()
                finally:
                    con.close()
                for suffix in ("", "-wal", "-shm"):
                    try:
                        sfx = p + suffix
                        if os.path.exists(sfx):
                            os.chmod(sfx, 0o666)
                    except Exception:
                        pass
                _created_path = p
                logger.warning(
                    "pool DB was missing — bootstrap created %s "
                    "(start the warpep-worker service to scan endpoints)", p)
                return p
            except Exception:
                continue
    return None


def db_path() -> Optional[str]:
    for p in DB_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return _bootstrap_db()


_lock = threading.Lock()


def _connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    return con


def _run(fn, default=None):
    """Run a DB operation guarded; any failure returns `default` so the bot
    keeps working even if the pool DB is momentarily locked/missing."""
    path = db_path()
    if not path:
        return default
    try:
        with _lock:
            con = _connect(path)
            try:
                return fn(con)
            finally:
                con.close()
    except Exception:
        return default


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

def top_endpoints(family: int, n: int = _pool_cap) -> List[Dict[str, Any]]:
    def q(con):
        rows = con.execute(
            "SELECT * FROM endpoints WHERE family=? "
            "ORDER BY COALESCE(health,0) DESC, COALESCE(avg_ms,best_ms,9999) ASC, id ASC LIMIT ?",
            (family, n),
        ).fetchall()
        return [dict(r) for r in rows]

    return _run(q, default=[])


def pool_sizes() -> tuple[int, int]:
    def q(con):
        v4 = con.execute("SELECT COUNT(*) c FROM endpoints WHERE family=4").fetchone()["c"]
        v6 = con.execute("SELECT COUNT(*) c FROM endpoints WHERE family=6").fetchone()["c"]
        return int(v4), int(v6)

    return _run(q, default=(0, 0))


def best_ping(family: int) -> Optional[float]:
    eps = top_endpoints(family, 1)
    if eps:
        for k in ("avg_ms", "best_ms"):
            v = eps[0].get(k)
            if v is not None:
                return float(v)
    return None


def get_state(key: str, default: Any = None) -> Any:
    def q(con):
        row = con.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    return _run(q, default=default)


def get_cfg(key: str, default: Any = None) -> Any:
    def q(con):
        row = con.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    return _run(q, default=default)


def worker_alive(max_age_s: int = 120) -> bool:
    hb = get_state("worker_heartbeat")
    if not hb:
        return False
    try:
        from datetime import datetime

        t = datetime.fromisoformat(str(hb).replace("Z", "+00:00")).timestamp()
        return (time.time() - t) <= max_age_s
    except Exception:
        return False


# ---------------------------------------------------------------------------
# smart picking (load distribution)
# ---------------------------------------------------------------------------

_rr = {"v4": 0, "v6": 0}


def pick_endpoints(family: int, n: int) -> List[Dict[str, Any]]:
    """Top-N pool endpoints with round-robin rotation so successive config
    generations spread the load across the whole pool instead of hammering
    the single lowest-ping endpoint."""
    pool = top_endpoints(family, _pool_cap)
    if not pool:
        return []
    key = "v6" if family == 6 else "v4"
    off = _rr.get(key, 0) % len(pool)
    _rr[key] = off + 1
    rotated = pool[off:] + pool[:off]
    return rotated[:max(1, n)]


# ---------------------------------------------------------------------------
# jobs (write side)
# ---------------------------------------------------------------------------

def enqueue(kind: str, payload: Optional[Dict[str, Any]] = None) -> Optional[int]:
    def w(con):
        cur = con.execute(
            "INSERT INTO jobs (kind,payload,status,progress,stage,created_at) "
            "VALUES (?,?,'queued',0,'',?)",
            (kind, json.dumps(payload or {}, ensure_ascii=False),
             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        )
        con.commit()
        return int(cur.lastrowid)

    return _run(w)


def job(job_id: int) -> Optional[Dict[str, Any]]:
    def q(con):
        row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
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

    return _run(q)


def running_job() -> Optional[Dict[str, Any]]:
    def q(con):
        row = con.execute(
            "SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    return _run(q)


def delete_endpoint(family: int, host: str, port: int) -> bool:
    def w(con):
        con.execute("DELETE FROM endpoints WHERE family=? AND host=? AND port=?",
                    (family, host, port))
        con.commit()
        return True

    return _run(w, default=False) is not False


def clear_pool(family: int) -> bool:
    def w(con):
        con.execute("DELETE FROM endpoints WHERE family=?", (family,))
        con.execute("DELETE FROM state WHERE key=?", (f"last_scan_v{family}",))
        con.commit()
        return True

    return _run(w, default=False) is not False


async def job_wait(job_id: int, timeout_s: float = 300.0, interval_s: float = 1.5) -> Optional[Dict[str, Any]]:
    """Poll a job until done/failed (non-blocking sleeps — never stalls the loop)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        j = job(job_id)
        if j and j.get("status") in ("done", "failed"):
            return j
        await asyncio.sleep(interval_s)
    return job(job_id)


def set_cfg(key: str, value: Any) -> None:
    def w(con):
        con.execute(
            "INSERT INTO config (key,value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        con.commit()

    _run(w)


# convenience wrappers -------------------------------------------------------

def request_scan(family: int) -> Optional[int]:
    return enqueue("scan_v4" if family == 4 else "scan_v6")


def request_health(family: Optional[int] = None) -> Optional[int]:
    return enqueue("health", {"family": family})


def request_add_manual(family: int, lines: List[str]) -> Optional[int]:
    return enqueue("add_manual", {"family": family, "lines": lines})


def request_clear(families: List[int]) -> Optional[int]:
    return enqueue("clear", {"families": families})


def set_intervals(scan_h: Optional[float] = None, health_h: Optional[float] = None) -> Optional[int]:
    return enqueue("intervals", {"scan_hours": scan_h, "health_hours": health_h})


def dashboard_stats() -> Dict[str, Any]:
    """One snapshot for the admin dashboard / mini-app admin view."""
    v4, v6 = pool_sizes()
    return {
        "worker_alive": worker_alive(),
        "v4_count": v4,
        "v6_count": v6,
        "v4_cap": _pool_cap,
        "v6_cap": _pool_cap,
        "best_ping_v4": best_ping(4),
        "best_ping_v6": best_ping(6),
        "last_scan_v4": get_state("last_scan_v4"),
        "last_scan_v6": get_state("last_scan_v6"),
        "last_health_v4": get_state("last_health_v4"),
        "last_health_v6": get_state("last_health_v6"),
        "scan_interval_hours": float(get_cfg("scan_interval_hours", 6) or 6),
        "health_interval_hours": float(get_cfg("health_interval_hours", 3) or 3),
    }
