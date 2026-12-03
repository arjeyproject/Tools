#!/usr/bin/env python3
"""CLI Health Checker — verify delivered wireguard:// configs end-to-end.

Parses a v2rayNG WireGuard URI (or a file with one URI per line), then for
every config performs a REAL WireGuard handshake (3 attempts, crypto-verified
response) using the config's own private key / peer key / reserved bytes, and
prints:

    PASS | IPv4 | 162.159.192.1:2408 | rtt=87.3ms jitter=4.1ms loss=0% | 3/3
    FAIL | IPv6 | [2606:...]:2408    | timeout                       | 0/3

Exit code: 0 if ALL configs pass, 1 otherwise.

Usage:
    python check_config.py "wireguard://…"
    python check_config.py uris.txt
    python check_config.py "wireguard://…" --attempts 3 --timeout 2
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import socket
import sys
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, __file__.rsplit("/", 2)[0])  # repo root for `warpbot` package

from warpbot.handshake import probe_endpoint  # noqa: E402


def parse_wireguard_uri(uri: str) -> dict:
    parts = urlsplit(uri.strip())
    if parts.scheme != "wireguard":
        raise ValueError(f"scheme is {parts.scheme!r}, expected 'wireguard://'")
    priv = unquote(parts.username or "")
    if not priv:
        raise ValueError("private key missing from URI userinfo")
    try:
        base64.b64decode(priv)
    except Exception as exc:
        raise ValueError(f"private key is not valid base64: {exc}")
    host = parts.hostname or ""
    port = parts.port or 0
    if not host or not port:
        raise ValueError("endpoint host:port missing")
    q = parse_qs(parts.query)
    pubkey = unquote(q.get("publickey", [""])[0])
    if not pubkey:
        raise ValueError("publickey param missing")
    reserved_raw = q.get("reserved", ["0,0,0"])[0]
    reserved = tuple(int(x) for x in reserved_raw.split(","))
    if len(reserved) != 3 or any(x < 0 or x > 255 for x in reserved):
        raise ValueError(f"invalid reserved: {reserved_raw}")
    family = "v6" if ":" in host else "v4"
    mtu = int(q.get("mtu", ["0"])[0] or 0)
    wnoise = q.get("wnoise", ["-"])[0]
    return {"priv": priv, "host": host, "port": port, "pubkey": pubkey,
            "reserved": reserved, "family": family, "mtu": mtu, "wnoise": wnoise,
            "fragment": unquote(parts.fragment)}


async def check_uri(uri: str, *, attempts: int = 3, timeout: float = 2.0,
                    priv_override: str | None = None,
                    peer_override: str | None = None) -> tuple[bool, float, str]:
    """Returns (passed, avg_rtt_ms, human_info)."""
    cfg = parse_wireguard_uri(uri)
    af = socket.AF_INET6 if cfg["family"] == "v6" else socket.AF_INET
    priv = priv_override or cfg["priv"]
    peer = peer_override or cfg["pubkey"]
    r = await probe_endpoint(
        cfg["host"], cfg["port"], af, priv, peer,
        reserved=cfg["reserved"], attempts=attempts, timeout=timeout,
        full_verify=True,
    )
    passed = bool(r.ok and r.verified)
    info = (f"rtt={r.avg_rtt}ms jitter={r.jitter}ms loss={r.loss}% "
            f"verified={r.verified} err={r.error or '-'}")
    return passed, r.avg_rtt, info


async def _main_async(args: argparse.Namespace) -> int:
    sources: list[str] = []
    for src in args.sources:
        if src.startswith("wireguard://"):
            sources.append(src)
        else:
            with open(src, "r", encoding="utf-8") as fh:
                sources += [l.strip() for l in fh if l.strip().startswith("wireguard://")]
    if not sources:
        print("no wireguard:// URIs found"); return 2

    all_ok = True
    for i, uri in enumerate(sources, 1):
        try:
            cfg = parse_wireguard_uri(uri)
        except ValueError as exc:
            print(f"#{i} PARSE-FAIL: {exc}")
            all_ok = False
            continue
        try:
            ok, rtt, info = await check_uri(
                uri, attempts=args.attempts, timeout=args.timeout,
                priv_override=args.priv or None, peer_override=args.pub or None)
        except Exception as exc:  # noqa: BLE001
            ok, rtt, info = False, 0.0, f"error: {exc}"
        all_ok &= ok
        fam = cfg["family"].upper()
        label = cfg["fragment"] or f"{cfg['host']}:{cfg['port']}"
        print(f"#{i} [{'PASS' if ok else 'FAIL'}] | {fam} | {label} | {info} | rtt={rtt}ms")
    print("=" * 60)
    print("RESULT:", "✅ ALL PASS" if all_ok else "❌ SOME FAILED")
    return 0 if all_ok else 1


def main() -> None:
    ap = argparse.ArgumentParser(description="WARP config CLI health checker")
    ap.add_argument("sources", nargs="+", help="URI(s) or a text file of URIs")
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=2.0)
    ap.add_argument("--priv", help="override private key (test from another identity)")
    ap.add_argument("--pub", help="override peer public key")
    args = ap.parse_args()
    sys.exit(asyncio.run(_main_async(args)))


if __name__ == "__main__":
    main()
