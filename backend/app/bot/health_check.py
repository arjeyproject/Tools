"""V6.7 — CLI Health Checker: verify WARP configs with a REAL handshake.

Ported from the standalone warpbot project. Fires an actual WireGuard
handshake initiation (with the config's own key and reserved bytes) at the
config's endpoint and waits for a valid response — exactly what the user's
app will do. PASS/FAIL + RTT per config, exit code 0 only if all pass.

Usage (inside the bot container):
  python -m app.bot.health_check --conf /app/data/x.conf
  python -m app.bot.health_check --uri 'wireguard://...'
  python -m app.bot.health_check --pool 3          # probe 3 pool accounts
  python -m app.bot.health_check --conf a.conf --endpoint 188.114.96.1:2408
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from urllib.parse import urlsplit, parse_qs, unquote

from app.bot.warp_builder import is_valid_endpoint
from app.bot.wg_handshake import probe_real_warp_handshake


def _split_endpoint(ep: str) -> tuple[str, int]:
    ep = ep.strip()
    if "]:" in ep:
        host, port = ep.rsplit("]:", 1)
        return host[1:], int(port)
    host, port = ep.rsplit(":", 1)
    return host, int(port)


def parse_conf(text: str) -> dict:
    """Parse a stock/Amnezia [Interface]/[Peer] config. reserved=0,0,0 —
    exactly what a stock WireGuard app sends."""
    priv = peer = endpoint = ""
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line.lower()
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip().lower(), val.strip()
        if section == "[interface]" and key == "privatekey":
            priv = val
        elif section == "[peer]":
            if key == "publickey":
                peer = val
            elif key == "endpoint":
                endpoint = val
    return {"private_key": priv, "peer_public_key": peer,
            "endpoint": endpoint, "reserved": [0, 0, 0], "src": "conf"}


def parse_uri(uri: str) -> dict:
    """Parse a wireguard:// deep link (v2rayNG format) — carries the REAL
    reserved bytes in the query string."""
    u = urlsplit(uri.strip())
    q = parse_qs(u.query)
    host = u.hostname or ""
    port = u.port or 0
    if not host:
        # fallback: parse netloc manually (userinfo stripped)
        netloc = (u.netloc or "").rsplit("@", 1)[-1]
        if netloc.startswith("["):
            host, _, rest = netloc[1:].partition("]")
            if rest.startswith(":") and rest[1:].isdigit():
                port = int(rest[1:])
        elif ":" in netloc:
            host, port_s = netloc.rsplit(":", 1)
            port = int(port_s) if port_s.isdigit() else 0
        else:
            host = netloc
    reserved = [0, 0, 0]
    if "reserved" in q:
        try:
            reserved = [int(x) for x in str(q["reserved"][0]).split(",")][:3]
        except Exception:
            pass
    return {"private_key": unquote(u.username or "") if u.username else "",
            "peer_public_key": (q.get("publickey") or [""])[0],
            "endpoint": f"{host}:{port}", "reserved": reserved, "src": "uri"}


def parse_pooled(db_path: str, n: int) -> list[dict]:
    """Read-only peek at n ready pool accounts (status untouched)."""
    out = []
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        for row in conn.execute(
            "SELECT * FROM warp_accounts WHERE status='ready' ORDER BY id LIMIT ?",
            (max(1, n),),
        ):
            try:
                reserved = json.loads(row["reserved"])
            except Exception:
                reserved = [0, 0, 0]
            out.append({"private_key": row["private_key"],
                        "peer_public_key": row["peer_public_key"],
                        "endpoint": "", "reserved": reserved,
                        "src": f"pool#{row['id']}"})
    finally:
        conn.close()
    return out


async def check_one(cfg: dict, endpoint: str | None, retries: int = 2,
                    timeout: float = 2.5) -> dict:
    """One config vs one endpoint: real handshake, PASS/FAIL + best rtt."""
    host, port = _split_endpoint(endpoint or cfg["endpoint"])
    best = None
    for _ in range(max(1, retries)):
        ok, rtt = await probe_real_warp_handshake(
            host, port, cfg["private_key"], cfg["peer_public_key"],
            reserved=cfg.get("reserved") or [0, 0, 0], timeout_sec=timeout)
        if ok:
            best = rtt if best is None else min(best, rtt)
            break
    return {"src": cfg.get("src", "?"), "endpoint": f"{host}:{port}",
            "ok": best is not None, "rtt_ms": best,
            "reserved": cfg.get("reserved")}


async def main_async(args) -> int:
    cfgs: list[dict] = []
    for path in args.conf or []:
        with open(path, "r", encoding="utf-8") as f:
            cfgs.append(parse_conf(f.read()))
    for uri in args.uri or []:
        cfgs.append(parse_uri(uri))
    if args.pool:
        cfgs += parse_pooled(args.db, args.pool)
    if not cfgs:
        print("nothing to check — pass --conf / --uri / --pool N")
        return 2

    endpoints = list(args.endpoint) if args.endpoint else None
    DEFAULT_ENDPOINT = "162.159.192.1:500"  # official engage anycast, non-standard port (V8.0)
    results = []
    for cfg in cfgs:
        eps = endpoints or ([cfg["endpoint"]] if cfg.get("endpoint") else [DEFAULT_ENDPOINT])
        if not eps or not all(is_valid_endpoint(e) for e in eps):
            print(f"❌ {cfg.get('src')}: no valid endpoint to test "
                  f"(pass --endpoint host:port)")
            results.append(False)
            continue
        for ep in eps:
            r = await check_one(cfg, ep)
            mark = "✅ PASS" if r["ok"] else "❌ FAIL"
            rtt = f" rtt={r['rtt_ms']}ms" if r["rtt_ms"] else ""
            print(f"{mark}  [{r['src']}] {r['endpoint']}{rtt}  reserved={r['reserved']}")
            results.append(bool(r["ok"]))
    passed = sum(1 for x in results if x)
    print(f"\n== {passed}/{len(results)} passed ==")
    return 0 if passed == len(results) else 1


def _cli() -> None:
    ap = argparse.ArgumentParser(description="WARP config health checker (V6.7)")
    ap.add_argument("--conf", action="append", help="path to a .conf file (repeatable)")
    ap.add_argument("--uri", action="append", help="wireguard:// deep link (repeatable)")
    ap.add_argument("--pool", type=int, default=0, metavar="N",
                    help="also probe N ready accounts from the pool DB")
    ap.add_argument("--db", default="/app/data/warp_pool.db", help="pool DB path")
    ap.add_argument("--endpoint", action="append",
                    help="override endpoint host:port (repeatable)")
    args = ap.parse_args()
    try:
        sys.exit(asyncio.run(main_async(args)))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    _cli()
