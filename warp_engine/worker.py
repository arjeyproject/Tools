"""WarpEP background worker — periodic scanner + health-checker for the WARP pools.

Runs as a systemd service on the HOST (warpep-worker.service), completely
isolated from the Telegram bot process: the bot never blocks on scans and a
scanner crash cannot touch the bot. Communication with the bot happens through
the shared SQLite pool DB (jobs/config/state tables on the ./data bind mount).

Main loop (2 s tick):
  1. heartbeat (state table) so the bot dashboard can show worker liveness
  2. claim + run one queued job (manual scan / manual add / clear / intervals)
  3. otherwise, when due: auto full scan (IPv4 then IPv6) or health re-probe

Safety:
  - flock single-instance lock (never two scanners at once)
  - zero-downtime swap: the live pool is only replaced when the fresh scan
    produced >= MIN_HEALTHY_SWAP healthy endpoints
  - hard budgets: per-scan candidate cap + budget ceiling + gc after every job
"""

from __future__ import annotations

import fcntl
import gc
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # vendored warpep + pool_db

from pool_db import (  # noqa: E402
    DEFAULT_HEALTH_INTERVAL_H,
    DEFAULT_MAX_LOSS_PCT,
    DEFAULT_MAX_PING_MS,
    DEFAULT_SCAN_INTERVAL_H,
    MIN_HEALTHY_SWAP,
    POOL_CAP,
    PoolDB,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("/root/panelcf/warp_engine/worker.log")],
)
log = logging.getLogger("warpep-worker")

DB_PATH = "/root/panelcf/data/warp_pools.db"
LOCK_PATH = "/root/panelcf/warp_engine/worker.lock"
TICK_S = 2.0

# Candidate sampling per full scan (spread over all official prefixes).
SCAN_ADDR_V4 = 72       # addresses sampled from the 7 official IPv4 /24s
SCAN_ADDR_V6 = 48       # addresses sampled from the 2 official IPv6 /64s
SCAN_PORTS = (2408, 500, 4500, 1701)   # primary WARP ports (fast, documented)
VERIFY_TOP = 3          # real-tunnel verification of the best N after each scan
SWEEP_RATE = 500        # probes/second ceiling (Cloudflare-friendly, auto backs off)
MAX_INFLIGHT = 256


def result_row(r) -> dict:
    """warpep EndpointResult -> compact pool row."""
    d = r.as_dict()
    return {
        "host": d["address"],
        "port": d["port"],
        "avg_ms": round(d["avg_ms"], 1) if d.get("avg_ms") is not None else None,
        "best_ms": round(d["best_ms"], 1) if d.get("best_ms") is not None else None,
        "jitter_ms": round(d["jitter_ms"], 1) if d.get("jitter_ms") is not None else None,
        "loss": d.get("loss_percent"),
        "health": d.get("health"),
        "grade": d.get("grade"),
        "badge": d.get("badge"),
        "verified": bool(d.get("verified")),
        "tested_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def build_targets(family: int, n_addrs: int):
    from warpep import build_endpoints, expand_prefixes, spread
    from warpep.endpoints import IPV4_PREFIXES, IPV6_PREFIXES

    prefixes = IPV4_PREFIXES if family == 4 else IPV6_PREFIXES
    addrs = spread(expand_prefixes(prefixes), n_addrs)
    return build_endpoints(addrs, SCAN_PORTS)


def make_scanner(family: int, budget: float, progress=None):
    from warpep import ScanConfig, Scanner, resolve_identity

    cfg = ScanConfig(
        probes=2,
        timeout=1.2,
        rate=SWEEP_RATE,
        max_inflight=MAX_INFLIGHT,
        pool_size=24,
        ipv6=(family == 6),
        sweep_probes=1,
        confirm_probes=3,
        verify_top=VERIFY_TOP,
        verify_echoes=2,
        adaptive=True,
        budget=budget,
    )
    ident = resolve_identity()
    return Scanner(identity=ident, config=cfg, progress=progress)


def phase_pct(phase: str, done: int, total: int) -> int:
    if phase == "sweep":
        return int(55 * done / max(1, total))
    if phase == "confirm":
        return 55 + int(35 * done / max(1, total))
    return 90 + int(10 * done / max(1, total))


def stage_fa(phase: str) -> str:
    return {"sweep": "موج‌زنی گسترده روی رنج‌های رسمی کلودفلر...",
            "confirm": "تأیید چندمرحله‌ای اندپوینت‌های پاسخگو...",
            "verify": "تست تانل واقعی WireGuard روی برترین‌ها..."}.get(phase, "در حال پردازش...")


# ----------------------------------------------------------------------------
# operations
# ----------------------------------------------------------------------------

def op_scan(db: PoolDB, family: int, job_id: int | None = None, trigger: str = "auto") -> dict:
    """Full funnel scan of one family; atomic swap of the pool (zero-downtime)."""
    t0 = time.time()
    try:
        import warpep  # noqa: F401  (import check only — vendored package must exist)
    except Exception as exc:
        log.error("warpep import failed: %s", exc)
        return {"ok": False, "error": f"scanner import failed: {exc}"}

    def hook(phase, done, total):
        if job_id:
            db.set_progress(job_id, phase_pct(phase, done, total), stage_fa(phase))

    try:
        targets = build_targets(family, SCAN_ADDR_V4 if family == 4 else SCAN_ADDR_V6)
        scanner = make_scanner(family, budget=240.0, progress=hook)
        report = scanner.hunt(targets, verify=VERIFY_TOP)
    except Exception as exc:
        log.exception("scan family=%s crashed", family)
        return {"ok": False, "error": f"scan crashed: {exc}"}

    healthy = [result_row(r) for r in report.healthy]
    # hard quality gate: drop timeouts/high-ping from the candidate set
    max_ping = float(db.get_config("max_ping_ms", DEFAULT_MAX_PING_MS))
    max_loss = float(db.get_config("max_loss_pct", DEFAULT_MAX_LOSS_PCT))
    rows = [
        r for r in healthy
        if (r.get("loss") or 0) <= max_loss
        and (r.get("avg_ms") is None or r["avg_ms"] <= max_ping)
    ]
    rows.sort(key=lambda r: (-(r.get("health") or 0), r.get("avg_ms") or r.get("best_ms") or 9999,
                             r.get("jitter_ms") or 9999))
    applied = db.swap_pool(family, rows, source="scan")
    elapsed = round(time.time() - t0, 1)
    summary = {
        "ok": True,
        "family": family,
        "trigger": trigger,
        "targets": report.targets,
        "responsive": len(report.responsive),
        "verified": len(report.verified),
        "healthy_found": len(rows),
        "applied": applied,
        "kept_old_pool": (not applied) and len(rows) < MIN_HEALTHY_SWAP,
        "pool_size": db.count(family),
        "best": (rows[0] if rows else None),
        "elapsed_sec": elapsed,
        "notes": report.notes[:3],
    }
    db.set_state(f"last_scan_v{family}", {**summary, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    log.info("scan v%d done: %s", family, json.dumps(summary, ensure_ascii=False)[:400])
    gc.collect()
    return summary


def op_health(db: PoolDB, family: int | None = None, job_id: int | None = None,
              trigger: str = "auto") -> dict:
    """Re-probe every pooled endpoint; drop dead/timeout/high-ping, re-rank."""
    families = [family] if family else [4, 6]
    out = {"ok": True, "trigger": trigger, "families": {}}
    max_ping = float(db.get_config("max_ping_ms", DEFAULT_MAX_PING_MS))
    max_loss = float(db.get_config("max_loss_pct", DEFAULT_MAX_LOSS_PCT))
    for fam in families:
        rows = db.top_endpoints(fam, POOL_CAP)
        if not rows:
            out["families"][fam] = {"checked": 0, "kept": 0, "removed": 0}
            continue
        from warpep import Endpoint

        targets = [Endpoint(r["host"], r["port"]) for r in rows]
        removed = 0
        kept = 0
        best = None
        try:
            scanner = make_scanner(fam, budget=180.0)
            results = {str(r.endpoint): r for r in scanner.scan(targets, probes=2, phase="scan")}
        except Exception as exc:
            log.exception("health probe family=%d crashed", fam)
            out["families"][fam] = {"checked": len(rows), "error": str(exc)}
            continue
        for r in rows:
            key = f"[{r['host']}]:{r['port']}" if fam == 6 else f"{r['host']}:{r['port']}"
            res = results.get(key)
            if res is None:
                # not probed (should not happen) — keep untouched
                kept += 1
                continue
            d = res.as_dict()
            if not res.responsive:
                db.remove_endpoints(fam, keys=[(r["host"], r["port"])])
                removed += 1
                continue
            m = result_row(res)
            db.update_endpoint_metrics(fam, r["host"], r["port"], m)
            if (m.get("loss") or 0) > max_loss or (m.get("avg_ms") is not None and m["avg_ms"] > max_ping):
                db.remove_endpoints(fam, keys=[(r["host"], r["port"])])
                removed += 1
                continue
            kept += 1
            if best is None or (m.get("avg_ms") or 9e9) < (best.get("avg_ms") or 9e9):
                best = m
        pool = db.count(fam)
        summary = {"checked": len(rows), "kept": kept, "removed": removed,
                   "pool_size": pool, "best": best}
        out["families"][fam] = summary
        db.set_state(f"last_health_v{fam}",
                     {**summary, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        log.info("health v%d: %s", fam, json.dumps(summary, ensure_ascii=False)[:300])
        gc.collect()
    return out


def op_add_manual(db: PoolDB, family: int, lines: list[str], job_id: int | None = None) -> dict:
    """Validate + probe manually submitted endpoints, store the survivors."""
    from warpep import Endpoint, ScanConfig, Scanner, resolve_identity
    import ipaddress

    valid, invalid = [], []
    for ln in lines:
        ln = ln.strip().strip(",")
        if not ln or ln.startswith("#"):
            continue
        try:
            ep = Endpoint.parse(ln)
            ipaddress.ip_address(ep.address)
            if not (1 <= ep.port <= 65535):
                raise ValueError("port out of range")
            if (":" in ep.address) != (family == 6):
                raise ValueError("wrong address family")
            valid.append(ep)
        except Exception as exc:
            invalid.append({"input": ln, "error": str(exc)})
    if not valid:
        return {"ok": False, "error": "no valid endpoints", "invalid": invalid[:10]}

    total = len(valid)
    rows: list[dict] = []
    from warpep import build_endpoints

    probe_targets = build_endpoints([e.address for e in valid], sorted({e.port for e in valid}))
    scanner = Scanner(identity=resolve_identity(), config=ScanConfig(
        probes=2, timeout=1.5, rate=250, max_inflight=128, ipv6=(family == 6),
        sweep_probes=2, confirm_probes=2, verify_top=0, adaptive=False))
    for i, res in enumerate(scanner.scan(probe_targets, probes=2, phase="scan"), 1):
        d = res.as_dict()
        if res.responsive and (d.get("loss_percent") or 0) <= max_loss_ok(db):
            rows.append(result_row(res))
        if job_id:
            db.set_progress(job_id, int(90 * i / max(1, len(probe_targets))), "تست Handshake واقعی...")
    added = db.upsert_endpoints(family, rows, source="manual")
    return {
        "ok": True,
        "family": family,
        "submitted": len(lines),
        "valid": len(valid),
        "alive": len(rows),
        "added": added,
        "pool_size": db.count(family),
        "invalid": invalid[:10],
        "alive_list": [f"{r['host']}:{r['port']}" for r in rows[:10]],
    }


def max_loss_ok(db: PoolDB) -> float:
    return float(db.get_config("max_loss_pct", DEFAULT_MAX_LOSS_PCT))


def op_clear(db: PoolDB, families: list[int]) -> dict:
    res = {}
    for fam in families:
        res[f"fam{fam}"] = db.remove_endpoints(fam, clear_all=True)
        db.set_state(f"last_scan_v{fam}", None)
    return {"ok": True, "cleared": res}


def op_intervals(db: PoolDB, scan_h: float | None, health_h: float | None) -> dict:
    if scan_h is not None:
        scan_h = max(0.5, min(168.0, float(scan_h)))
        db.set_config("scan_interval_hours", scan_h)
    if health_h is not None:
        health_h = max(0.5, min(168.0, float(health_h)))
        db.set_config("health_interval_hours", health_h)
    return {"ok": True,
            "scan_interval_hours": db.get_config("scan_interval_hours", DEFAULT_SCAN_INTERVAL_H),
            "health_interval_hours": db.get_config("health_interval_hours", DEFAULT_HEALTH_INTERVAL_H)}


# ----------------------------------------------------------------------------
# job runner + scheduler
# ----------------------------------------------------------------------------

def run_job(db: PoolDB, job: dict) -> None:
    kind, payload, jid = job["kind"], job.get("payload") or {}, job["id"]
    try:
        if kind == "scan_v4":
            res = op_scan(db, 4, job_id=jid, trigger="manual")
        elif kind == "scan_v6":
            res = op_scan(db, 6, job_id=jid, trigger="manual")
        elif kind == "health":
            res = op_health(db, payload.get("family"), job_id=jid, trigger="manual")
        elif kind == "add_manual":
            fam = int(payload.get("family", 4))
            res = op_add_manual(db, fam, payload.get("lines", []), job_id=jid)
        elif kind == "clear":
            fams = payload.get("families", [4, 6])
            res = op_clear(db, fams)
        elif kind == "intervals":
            res = op_intervals(db, payload.get("scan_hours"), payload.get("health_hours"))
        else:
            res = {"ok": False, "error": f"unknown job kind {kind}"}
        db.finish_job(jid, bool(res.get("ok")), res)
    except Exception as exc:
        log.exception("job %s (%s) crashed", jid, kind)
        db.finish_job(jid, False, {"ok": False, "error": str(exc)})


def due(last_iso: str | None, interval_h: float) -> bool:
    if not last_iso:
        return True
    try:
        from datetime import datetime

        last = datetime.fromisoformat(str(last_iso).replace("Z", "+00:00"))
        return (datetime.now(last.tzinfo or None).timestamp() - last.timestamp()) >= interval_h * 3600
    except Exception:
        return True


def main() -> int:
    # single-instance lock
    lock_fh = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.error("another worker instance holds the lock — exiting")
        return 1

    db = PoolDB(DB_PATH)
    log.info("worker started — db=%s pool v4=%d v6=%d", DB_PATH, db.count(4), db.count(6))
    db.set_state("worker_started", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    while True:
        try:
            db.set_state("worker_heartbeat", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            job = db.next_job()
            if job:
                log.info("job #%d %s payload=%s", job["id"], job["kind"],
                         json.dumps(job.get("payload") or {}, ensure_ascii=False)[:200])
                run_job(db, job)
                continue  # keep draining the queue immediately
            # --- scheduler ---
            if db.get_config("auto_scan_enabled", True):
                iv_scan = float(db.get_config("scan_interval_hours", DEFAULT_SCAN_INTERVAL_H))
                for fam in (4, 6):
                    last = (db.get_state(f"last_scan_v{fam}") or {})
                    low = db.count(fam) < 20  # backfill after health-check removals
                    attempt = (db.get_state(f"last_attempt_v{fam}") or {}).get("at")
                    # rate-limit auto attempts: never more than one per 10 min
                    if not due(attempt, 10 / 60):
                        continue
                    if low or due(last.get("at"), iv_scan):
                        db.set_state(f"last_attempt_v{fam}",
                                     {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                        op_scan(db, fam, trigger="backfill" if low else "auto")
                        break  # one family per tick-cycle, fair + bounded
            if db.get_config("auto_health_enabled", True):
                iv_health = float(db.get_config("health_interval_hours", DEFAULT_HEALTH_INTERVAL_H))
                last4 = (db.get_state("last_health_v4") or {}).get("at")
                last6 = (db.get_state("last_health_v6") or {}).get("at")
                if due(last4, iv_health) or due(last6, iv_health):
                    op_health(db, trigger="auto")
        except Exception:
            log.exception("main loop iteration failed")
        time.sleep(TICK_S)


if __name__ == "__main__":
    sys.exit(main())
