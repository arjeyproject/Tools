"""WarpScout engine wrapper — V4.4.

Wraps the external `warpscout` binary (https://github.com/vernette/warpscout)
as the platform's primary WARP endpoint scanning engine:

  * Real tunnel-based verification: every reported endpoint actually brings up
    a WARP tunnel (WireGuard OR AmneziaWG-obfuscated) and passes traffic —
    not just a UDP ping.
  * Multi-protocol: `-p wg` (stock WireGuard), `-p awg` (AmneziaWG junk /
    QUIC-masked init packet — the mode that survives Iranian DPI),
    `-p awg31`, and MASQUE variants.
  * IPv4 AND IPv6 pools (`-6`).
  * In-tunnel latency + packet-loss measurement (`-P`) which also weeds out
    endpoints that DPI tears down mid-stream ("torn down").
  * Exit-node telemetry (colo + country) per endpoint.

The binary is baked into the Docker image at /app/bin/warpscout and the WARP
account lives on the persistent volume (/app/data/warpscout/account.json) so
registration happens exactly once.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

WARPSCOUT_BIN = os.environ.get("WARPSCOUT_BIN", "/app/bin/warpscout")
ACCOUNT_FILE = Path(os.environ.get("WARPSCOUT_ACCOUNT", "/app/data/warpscout/account.json"))

ProgressCallback = Callable[[int, str], Awaitable[None]]

# Rough wall-clock caps per scan kind (seconds). Real scans take 3-15 min.
TIMEOUTS = {"quick": 600, "tun": 2100, "v6": 1500}


def available() -> bool:
    try:
        return os.path.isfile(WARPSCOUT_BIN) and os.access(WARPSCOUT_BIN, os.X_OK)
    except Exception:
        return False


def version() -> str:
    if not available():
        return ""
    try:
        import subprocess as _sp
        out = _sp.run([WARPSCOUT_BIN, "version"], capture_output=True, timeout=10, text=True)
        return (out.stdout or "").strip().splitlines()[-1][:24]
    except Exception:
        return "?"


def has_account() -> bool:
    try:
        return ACCOUNT_FILE.is_file() and ACCOUNT_FILE.stat().st_size > 200
    except Exception:
        return False


async def _run_capture(args: list[str], timeout: float = 15.0) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return out.decode("utf-8", "replace")
    except Exception:
        return ""


async def ensure_account(timeout_sec: float = 120.0) -> tuple[bool, str]:
    """Register a WARP account once (idempotent; reuses/rotates existing)."""
    if has_account():
        return True, "cached"
    if not available():
        return False, "warpscout binary not found"
    ACCOUNT_FILE.parent.mkdir(parents=True, exist_ok=True)
    out = await _run_capture(
        [WARPSCOUT_BIN, "register", "-a", str(ACCOUNT_FILE)], timeout=timeout_sec,
    )
    if has_account():
        return True, "registered"
    return False, (out[-300:] or "register failed")


def _pool_entry(e: dict[str, Any], proto: str, ver: int, now: str) -> dict[str, Any]:
    ping = e.get("ping_ms")
    tun = e.get("tun_ping_ms")
    latency = tun if isinstance(tun, (int, float)) and tun else ping
    try:
        latency = round(float(latency), 1) if latency is not None else None
    except Exception:
        latency = None
    return {
        "endpoint": e.get("endpoint") or f"{e.get('ip')}:{e.get('port')}",
        "ip": e.get("ip"), "port": e.get("port"),
        "ip_version": ver,
        "latency_ms": latency,
        "ping_ms": round(float(ping), 1) if isinstance(ping, (int, float)) else None,
        "tun_ping_ms": round(float(tun), 1) if isinstance(tun, (int, float)) else None,
        "loss_pct": e.get("loss_pct"),
        "speed_mbps": e.get("speed_mbps"),
        "node": e.get("node") or "",
        "node_country": e.get("node_country") or "",
        "node_city": e.get("node_city") or "",
        "seen_as": e.get("seen_as") or "",
        "torn": bool(e.get("torn")),
        "measured": bool(e.get("measured")),
        "protocol": proto,
        "source": "warpscout",
        "tested_at": now,
    }


def _parse_stream_line(raw: str) -> dict[str, Any] | None:
    raw = raw.strip()
    if not raw.startswith("{"):
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


async def scan(
    protocol: str = "awg",
    ipv6: bool = False,
    tun_ping: bool = True,
    sample: int | None = None,
    timeout_sec: float = 1.6,
    tunnel_jobs: int = 12,
    max_seconds: float | None = None,
    on_progress: ProgressCallback | None = None,
    label: str = "",
) -> dict[str, Any]:
    """Run one warpscout scan and return a structured result.

    Returns {"ok": bool, "proto": str, "ver": 4|6, "best": str, "entries": [...],
             "working_count": int, "total": int, "elapsed_sec": float, "error": str?}
    """
    if not available():
        return {"ok": False, "error": "warpscout binary not found", "entries": []}
    ok_acc, acc_msg = await ensure_account()
    if not ok_acc:
        return {"ok": False, "error": f"WARP account: {acc_msg}", "entries": []}

    ver = 6 if ipv6 else 4
    if max_seconds is None:
        max_seconds = TIMEOUTS["v6" if ipv6 else ("tun" if tun_ping else "quick")]

    args: list[str] = [
        WARPSCOUT_BIN, "scan",
        "-p", protocol,
        "-stream-json",
        "-no-report", "-plain",
        "-t", str(max(1, int(round(timeout_sec)))),   # -t is integer-only
        "-jt", str(int(tunnel_jobs)),
        "-a", str(ACCOUNT_FILE),
    ]
    if ipv6:
        args.append("-6")
    if tun_ping:
        args.append("-P")
    if sample and sample > 0:
        args += ["-n", str(sample)]

    started = datetime.now(timezone.utc)
    t0 = asyncio.get_event_loop().time()
    entries: list[dict[str, Any]] = []
    final_doc: dict[str, Any] | None = None
    last_pct = 5
    best: str | None = None
    total_seen = 0

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            stdin=asyncio.subprocess.DEVNULL,
        )
    except Exception as exc:
        return {"ok": False, "error": f"spawn failed: {exc}", "entries": []}

    async def _report(pct: int, msg: str) -> None:
        nonlocal last_pct
        last_pct = max(last_pct, min(99, pct))
        if on_progress:
            try:
                await on_progress(last_pct, msg)
            except Exception:
                pass

    async def _reader() -> None:
        nonlocal final_doc, best, total_seen
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            ev = _parse_stream_line(line.decode("utf-8", "replace"))
            if not ev:
                continue
            kind = ev.get("event")
            elapsed = asyncio.get_event_loop().time() - t0
            if kind == "progress":
                phase = str(ev.get("phase", ""))
                done = int(ev.get("done") or 0)
                total = int(ev.get("total") or 0) or 1
                if phase == "ports":
                    pct = 8 + int(30 * done / max(1, total))
                    await _report(pct, f"فاز ۱: یافتن پورت‌های زنده ({done}/{total})")
                elif phase in ("tunnels", "tunnel"):
                    pct = 40 + int(45 * done / max(1, total))
                    await _report(pct, f"فاز ۲: تونل واقعی ({done}/{total})")
                elif phase in ("tun", "tunping", "tun-ping"):
                    pct = 78 + int(14 * done / max(1, total))
                    await _report(pct, f"سنجش تاخیر/ LOSS داخل تونل ({done}/{total})")
                else:
                    await _report(min(96, last_pct + 1), phase or "در حال اسکن...")
            elif kind == "endpoint":
                ep = ev.get("endpoint") or {}
                entry = _pool_entry(ep, protocol, ver, started.isoformat())
                if entry["endpoint"] and not entry.get("torn"):
                    entries.append(entry)
                await _report(min(95, last_pct + 1), f"اندپوینت سالم: {entry['endpoint']}")
            elif kind == "done":
                final_doc = ev.get("result") or {}
                best = final_doc.get("best")
                total_seen = int(final_doc.get("total") or 0)
                await _report(98, "تجمیع نتایج...")

    try:
        read_task = asyncio.create_task(_reader())
        done, pending = await asyncio.wait({read_task}, timeout=max_seconds)
        if pending:
            read_task.cancel()
            try:
                await read_task
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass
            return {
                "ok": bool(entries), "partial": True,
                "proto": protocol, "ver": ver, "best": best,
                "entries": entries, "working_count": len(entries),
                "total": total_seen, "elapsed_sec": round(asyncio.get_event_loop().time() - t0, 1),
                "error": f"scan hit the {int(max_seconds)}s cap (partial results kept)",
            }
        await proc.wait()
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        return {"ok": False, "error": f"scan failed: {exc}", "entries": []}

    elapsed = round(asyncio.get_event_loop().time() - t0, 1)
    if final_doc is not None:
        # Prefer the tool's own ranked table; map ALL working entries.
        try:
            working = final_doc.get("working") or []
            mapped = [_pool_entry(w, protocol, ver, started.isoformat()) for w in working]
            mapped = [m for m in mapped if not m.get("torn")]
            if mapped:
                entries = mapped
        except Exception:
            logger.exception("warpscout final-doc mapping failed")
    entries.sort(key=lambda x: (x.get("tun_ping_ms") is None, x.get("tun_ping_ms") or 9e9,
                                x.get("latency_ms") is None, x.get("latency_ms") or 9e9))
    return {
        "ok": bool(entries) or bool(final_doc),
        "proto": protocol, "ver": ver, "best": best,
        "entries": entries,
        "working_count": int(final_doc.get("working_count") or len(entries)) if final_doc else len(entries),
        "total": total_seen,
        "elapsed_sec": elapsed,
        "started_at": started.isoformat(),
    }


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    """Compact summary for storage/admin UI."""
    entries = result.get("entries") or []
    v4 = [e for e in entries if e.get("ip_version") == 4]
    v6 = [e for e in entries if e.get("ip_version") == 6]
    best = result.get("best")
    best_e = next((e for e in entries if e.get("endpoint") == best), None)
    return {
        "proto": result.get("proto"), "ver": result.get("ver"),
        "ok": result.get("ok"), "best": best,
        "best_node": (best_e or {}).get("node", ""),
        "best_country": (best_e or {}).get("node_country", ""),
        "best_ping": (best_e or {}).get("tun_ping_ms") or (best_e or {}).get("latency_ms"),
        "working_count": result.get("working_count", len(entries)),
        "total": result.get("total", 0),
        "elapsed_sec": result.get("elapsed_sec"),
        "partial": bool(result.get("partial")),
        "error": result.get("error"),
    }
