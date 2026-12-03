#!/usr/bin/env python3
"""🇮🇷 Iran Clean-IP Gate Agent v3 — the eyes of the pool (STANDALONE, Termux-ready).

Runs INSIDE Iran (Termux on a phone / a home box / any Iranian connection).
The foreign server cannot judge what Iranian ISPs can reach — this agent is
the only component that measures reality from an Iranian vantage point.

Jobs (the full strategy):
  1. DAILY refill (--daily)  — STRONG SCAN: handshake-verify fresh candidates
     from the official Cloudflare WARP ranges on non-standard ports, in
     parallel rounds with per-round push, until the pool quota is met:
     EXACTLY 25 clean IPv4 + 25 clean IPv6 (server keeps the best-ping 25
     per family — keep_top). Every row is verified with a REAL WireGuard
     handshake (crypto-verified response, 3 attempts).
  2. HOURLY health (--health) — re-probe the WHOLE current pool from Iran,
     push ok/dead flags: the server deletes dead ones, re-scores the healthy
     ones (seen_at refreshed) → the pool stays a ping-ranked list of
     recently-Iran-confirmed clean IPs. Server maintenance kicks anything
     not confirmed within 26h and trims each family to keep_top=25.
  3. --daily also runs a health pass right after the refill (use
     --no-health to skip), so one tap keeps the whole pool fresh.

Termux (one tap a day, national internet, no VPN):
    pkg install python python-cryptography      # once
    bash termux-run.sh                          # or the widget shortcut

Transport (no plaintext secret on the wire): every request is HMAC-signed —
    sign = HMAC-SHA256(token, METHOD + "\\n" + path + "\\n" + timestamp
                              + "\\n" + nonce + "\\n" + sha256(body))
The raw token NEVER leaves the box; replay is blocked by timestamp+nonce.

Usage:
    pip install cryptography
    python iran_gate_agent.py --token SECRET --daily            # refill + health
    python iran_gate_agent.py --token SECRET --daily --dry-run  # scan only, no push
    python iran_gate_agent.py --token SECRET --health           # one health pass
    python iran_gate_agent.py --token SECRET --loop             # daemon mode
Env: GATE_URL, GATE_TOKEN, GATE_QUOTA (default 25), GATE_HEALTH_INTERVAL (3600).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import random
import socket
import struct
import sys
import time
import urllib.error
import urllib.request

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import (
        X25519PrivateKey,
        X25519PublicKey,
    )
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except ImportError:
    print("❌ pip install cryptography")
    sys.exit(1)

# ------------------------------------------------------------- WARP targets
# Official stable relay families ONLY — the 8.34/8.39 scanner families and
# the 2408 lock are retired (server rejects them anyway).
WARP_V4_SUBNETS = [
    "162.159.192.0/24", "162.159.193.0/24", "162.159.195.0/24",
    "188.114.96.0/24", "188.114.97.0/24", "188.114.98.0/24", "188.114.99.0/24",
]
WARP_V6_PREFIXES = ["2606:4700:d0::/48", "2606:4700:d1::/48"]
WARP_PORTS = [
    500, 854, 859, 864, 878, 880, 890, 891, 894, 903, 908, 928, 934, 939,
    942, 943, 945, 946, 955, 968, 987, 988, 1002, 1010, 1014, 1018, 1070,
    1074, 1180, 1387, 1701, 1843, 2371, 2506, 3138, 3476, 3581, 3854, 4177,
    4198, 4233, 4500, 5279, 5956, 7103, 7152, 7156, 7281, 7559, 8319, 8742,
    8854, 8886,
]
KNOWN_PEER_PUBKEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="

DEFAULT_URLS = [
    "https://app.prostoreshop.site",        # Cloudflare TLS (preferred)
    "http://217.60.207.79:8088",            # direct fallback (HMAC protects it)
]
GATE_PUSH_PATH = "/gate/push"
GATE_POOL_PATH = "/gate/pool"

# ------------------------------------------------------------ WG handshake
CONSTRUCTION = b"Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
IDENTIFIER = b"WireGuard v1 zx2c4 Jason@zx2c4.com"
LABEL_MAC1 = b"mac1----"
RESPONSE_LEN = 92

_last_ts_ns = 0


def _b2s(data: bytes, ds: int = 32) -> bytes:
    return hashlib.blake2s(data, digest_size=ds).digest()


def _hmac(key: bytes, *msgs: bytes) -> bytes:
    h = hmac.new(key, digestmod=hashlib.blake2s)
    for m in msgs:
        h.update(m)
    return h.digest()


def _kdf1(ck: bytes, data: bytes) -> bytes:
    return _hmac(_hmac(ck, data), b"\x01")


def _kdf2(ck: bytes, data: bytes) -> tuple[bytes, bytes]:
    prk = _hmac(ck, data)
    ck_out = _hmac(prk, b"\x01")
    temp = _hmac(prk, ck_out, b"\x02")
    return ck_out, temp


def _kdf3(ck: bytes, data: bytes) -> tuple[bytes, bytes, bytes]:
    prk = _hmac(ck, data)
    ck_out = _hmac(prk, b"\x01")
    t1 = _hmac(prk, ck_out, b"\x02")
    t2 = _hmac(prk, t1, b"\x03")
    return ck_out, t1, t2


def _tai64n() -> bytes:
    global _last_ts_ns
    now = time.time_ns()
    _last_ts_ns = max(now, _last_ts_ns + 1)
    secs = _last_ts_ns // 1_000_000_000 + 37
    return struct.pack(">Q", (1 << 62) + secs) + struct.pack(">I", _last_ts_ns % 1_000_000_000)


def _gen_keypair() -> tuple[str, str]:
    priv = X25519PrivateKey.generate()
    priv_raw = priv.private_bytes(serialization.Encoding.Raw,
                                  serialization.PrivateFormat.Raw,
                                  serialization.NoEncryption())
    pub_raw = priv.public_key().public_bytes(serialization.Encoding.Raw,
                                             serialization.PublicFormat.Raw)
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def build_initiation(priv_b64: str, peer_pub_b64: str,
                     reserved: tuple[int, int, int] = (0, 0, 0),
                     sender_index: int | None = None):
    peer_pub = base64.b64decode(peer_pub_b64)
    assert len(peer_pub) == 32
    priv = X25519PrivateKey.from_private_bytes(base64.b64decode(priv_b64))
    my_pub = priv.public_key().public_bytes(serialization.Encoding.Raw,
                                            serialization.PublicFormat.Raw)
    ck = _b2s(CONSTRUCTION)
    h = _b2s(ck + IDENTIFIER)
    h = _b2s(h + peer_pub)
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.Raw,
                                            serialization.PublicFormat.Raw)
    sidx = sender_index if sender_index is not None else struct.unpack("<I", os.urandom(4))[0]
    body = bytes([0x01, reserved[0] & 0xFF, reserved[1] & 0xFF, reserved[2] & 0xFF])
    body += struct.pack("<I", sidx) + eph_pub
    ck = _kdf1(ck, eph_pub)
    h = _b2s(h + eph_pub)
    _, k1 = _kdf2(ck, eph.exchange(X25519PublicKey.from_public_bytes(peer_pub)))
    enc_static = ChaCha20Poly1305(k1).encrypt(b"\x00" * 4 + struct.pack("<Q", 0), my_pub, h)
    h = _b2s(h + enc_static)
    _, k2 = _kdf2(ck, priv.exchange(X25519PublicKey.from_public_bytes(peer_pub)))
    enc_ts = ChaCha20Poly1305(k2).encrypt(b"\x00" * 4 + struct.pack("<Q", 0), _tai64n(), h)
    h = _b2s(h + enc_ts)
    mac1 = hashlib.blake2s(body + enc_static + enc_ts,
                           key=_b2s(LABEL_MAC1 + peer_pub), digest_size=16).digest()
    packet = body + enc_static + enc_ts + mac1 + b"\x00" * 16
    return packet, sidx, priv, eph, ck, h


def verify_response(resp: bytes, sidx: int, priv, eph, ck: bytes, h: bytes) -> bool:
    if len(resp) < RESPONSE_LEN or resp[0] != 0x02:
        return False
    if struct.unpack("<I", resp[8:12])[0] != sidx:
        return False
    eph_r, enc_nothing = resp[12:44], resp[44:60]
    try:
        ck1 = _kdf1(ck, eph_r)
        h2 = _b2s(h + eph_r)
        ck2, _k1 = _kdf2(ck1, eph.exchange(X25519PublicKey.from_public_bytes(eph_r)))
        ck3, _k2 = _kdf2(ck2, priv.exchange(X25519PublicKey.from_public_bytes(eph_r)))
        _ck4, tau, k3 = _kdf3(ck3, b"\x00" * 32)
        h3 = _b2s(h2 + tau)
        ChaCha20Poly1305(k3).decrypt(b"\x00" * 4 + struct.pack("<Q", 0), enc_nothing, h3)
        return True
    except Exception:
        return False


class _UdpProto(asyncio.DatagramProtocol):
    def __init__(self, fut: asyncio.Future) -> None:
        self.fut = fut

    def datagram_received(self, data, addr):  # type: ignore[no-untyped-def]
        if not self.fut.done():
            self.fut.set_result(data)

    def error_received(self, exc):  # type: ignore[no-untyped-def]
        if not self.fut.done():
            self.fut.set_exception(exc)


async def probe(host: str, port: int, family: int, priv_b64: str, peer_pub_b64: str,
                attempts: int = 3, timeout: float = 2.0) -> dict:
    loop = asyncio.get_running_loop()
    rtts: list[float] = []
    err = ""
    for _ in range(attempts):
        t0 = loop.time()
        sock = None
        try:
            packet, sidx, priv, eph, ck, h = build_initiation(priv_b64, peer_pub_b64)
            # host/port are always literal IPs: build the socket ourselves so
            # no getaddrinfo is involved (some hosts/Android resolvers answer
            # EAI_FAMILY to asyncio's family hints and every probe would fail).
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.setblocking(False)
            sock.connect((host, port))
            fut = loop.create_future()
            transport, proto = await loop.create_datagram_endpoint(
                lambda: _UdpProto(fut), sock=sock)
            sock = None  # endpoint owns it now
            try:
                transport.sendto(packet)
                resp = await asyncio.wait_for(proto.fut, timeout=timeout)  # type: ignore[attr-defined]
            finally:
                transport.close()
            if verify_response(resp, sidx, priv, eph, ck, h):
                rtts.append((loop.time() - t0) * 1000.0)
            else:
                err = err or "bad-response"
        except (TimeoutError, asyncio.TimeoutError):
            err = err or "timeout"
        except OSError as exc:
            err = err or f"oserror:{exc}"
        except Exception as exc:  # noqa: BLE001
            err = err or f"error:{exc}"
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    loss = (attempts - len(rtts)) / attempts * 100.0
    ok = bool(rtts)
    row = {"host": host, "port": port, "ok": ok,
           "avg_rtt": round(sum(rtts) / len(rtts), 1) if rtts else 0.0,
           "jitter": round(sum(abs(r - sum(rtts) / len(rtts)) for r in rtts) / len(rtts), 1) if len(rtts) > 1 else 0.0,
           "loss": round(loss, 1), "probes": attempts}
    if not ok:
        row["error"] = err or "no-answer"
    return row


# ------------------------------------------------------------- candidates
def ipv6_egress() -> bool:
    """Global IPv6 available? /proc first (Android/Termux exposes it), then a
    socket fallback for stripped-down systems."""
    try:
        with open("/proc/net/if_inet6", "r", encoding="ascii") as fh:
            for line in fh:
                ip = ipaddress.IPv6Address(bytes.fromhex(line.split()[0]))
                if not (ip.is_link_local or ip.is_private or ip.is_loopback or ip.is_multicast):
                    return True
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s.close()
        return True
    except OSError:
        return False


def random_candidates(family: str, n: int, rng: random.Random,
                      exclude: set | None = None) -> list[tuple[str, int]]:
    """Official subnets × non-standard ports; ports unique per family batch,
    subnets round-robin — the same diversity contract the delivery engine uses.
    Endpoints already in the pool (exclude) are skipped: refill hunts NEW IPs."""
    out: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set(exclude or ())
    subs = list(WARP_V4_SUBNETS if family == "v4" else WARP_V6_PREFIXES)
    rng.shuffle(subs)
    ports = list(WARP_PORTS)
    rng.shuffle(ports)
    guard = 0
    while len(out) < n and guard < n * 60:
        guard += 1
        j = len(out)
        port = ports[j % len(ports)]
        subnet = subs[j % len(subs)]
        if family == "v4":
            net = ipaddress.ip_network(subnet)
            o = f"{net.network_address}".split(".")
            host = f"{o[0]}.{o[1]}.{o[2]}.{rng.randint(1, 254)}"
        else:
            prefix = subnet.split("::")[0]
            tail = "c0" if prefix.endswith("d0") else "c1"
            host = f"{prefix}::a29f:{tail}{rng.randint(0, 255):02x}"
        if (host, port) in seen:
            continue
        seen.add((host, port))
        out.append((host, port))
    return out


# ------------------------------------------------------------- HMAC gate
def signed_headers(method: str, path: str, body: bytes, token: str) -> dict:
    ts = str(int(time.time()))
    nonce = os.urandom(16).hex()
    body_hash = hashlib.sha256(body or b"").hexdigest()
    msg = f"{method}\n{path}\n{ts}\n{nonce}\n{body_hash}"
    sig = hmac.new(token.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return {"Content-Type": "application/json",
            "X-Gate-Timestamp": ts, "X-Gate-Nonce": nonce, "X-Gate-Sign": sig}


class Gate:
    """Talks to the pool through the panelcf /gate HMAC proxy."""

    def __init__(self, urls: list[str], token: str) -> None:
        self.urls = [u.rstrip("/") for u in urls if u]
        self.token = token
        self.base = self.urls[0]

    def _request(self, method: str, path: str, payload: dict | None = None,
                 timeout: int = 40) -> tuple[bool, dict | str]:
        body = json.dumps(payload).encode() if payload is not None else b""
        last_err = ""
        for base in [self.base] + [u for u in self.urls if u != self.base]:
            url = f"{base}{path}"
            req = urllib.request.Request(url, data=body if body else None, method=method,
                                         headers=signed_headers(method, path, body, self.token))
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return True, json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                detail = exc.read()[:150].decode(errors="replace")
                last_err = f"HTTP {exc.code}: {detail}"
                if exc.code in (400, 401, 403):
                    return False, last_err  # auth/config problem — do not retry elsewhere
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
            # network failure — try the next transport
        self.base = self.urls[0]
        return False, last_err or "all transports failed"

    def push(self, mode: str, families: dict) -> tuple[bool, dict | str]:
        return self._request("POST", GATE_PUSH_PATH, {"mode": mode, "families": families})

    def pool(self) -> tuple[bool, dict | str]:
        return self._request("GET", GATE_POOL_PATH)


# ----------------------------------------------------------------- jobs
async def daily_refill(gate: Gate, quota: int, concurrency: int,
                       timeout: float, attempts: int, max_rounds: int = 5,
                       dry_run: bool = False, exclude: set | None = None) -> None:
    """STRONG SCAN — fresh candidates each round (3× quota per family, every
    handshake crypto-verified), push per round so the pool keeps improving
    even on partial runs, until the exact 25+25 quota is met. Already-pooled
    endpoints are skipped (exclude) so every probe hunts NEW clean IPs."""
    priv, _pub = _gen_keypair()
    rng = random.SystemRandom()
    sem = asyncio.Semaphore(concurrency)
    exclude = exclude or set()
    t_start = time.time()
    best: dict[str, dict] = {}

    async def one(fam: str, host: str, port: int) -> dict | None:
        async with sem:
            af = socket.AF_INET6 if fam == "v6" else socket.AF_INET
            r = await probe(host, port, af, priv, KNOWN_PEER_PUBKEY,
                            attempts=attempts, timeout=timeout)
        return r if r["ok"] else None

    have = {"v4": 0, "v6": 0}
    v6_ok = ipv6_egress()
    for rnd in range(1, max_rounds + 1):
        need_v4 = max(0, quota - have["v4"])
        need_v6 = max(0, quota - have["v6"])
        if v6_ok:
            batch = {"v4": random_candidates("v4", max(need_v4 * 3, 40), rng, exclude),
                     "v6": random_candidates("v6", max(need_v6 * 3, 40), rng, exclude)}
        else:
            batch = {"v4": random_candidates("v4", max(need_v4 * 4, 60), rng, exclude), "v6": []}
            if rnd == 1:
                print("⚠️  این نود IPv6 ندارد — فقط IPv4 پر می‌شود")
        t0 = time.time()
        results = {"v4": [], "v6": []}
        tasks = []
        for fam, cands in batch.items():
            tasks += [one(fam, h, p) for h, p in cands]
        for r in await asyncio.gather(*tasks):
            if r:
                fam = "v6" if ":" in r["host"] else "v4"
                results[fam].append(r)
                if fam not in best or r["avg_rtt"] < best[fam]["avg_rtt"]:
                    best[fam] = r
        families = {fam: sorted(rows, key=lambda r: r["avg_rtt"])[:quota * 2]
                    for fam, rows in results.items() if rows}
        ok, info = (True, "dry-run — بدون push") if dry_run else (
            (False, "nothing clean this round") if not families else gate.push("daily", families))
        for fam in ("v4", "v6"):
            have[fam] += len(families.get(fam, []))
        best_line = ""
        for fam in ("v4", "v6"):
            if best.get(fam):
                b = best[fam]
                best_line += f" | best[{fam}] {b['host']}:{b['port']} {b['avg_rtt']}ms"
        print(f"  🔄 round {rnd}/{max_rounds}: +{len(families.get('v4', []))}v4 "
              f"+{len(families.get('v6', []))}v6 in {time.time() - t0:.0f}s "
              f"→ total {have['v4']}v4/{have['v6']}v6 | push {'✅' if ok else '❌'} "
              f"{info if isinstance(info, str) else json.dumps(info, ensure_ascii=False)}{best_line}")
        if have["v4"] >= quota and (have["v6"] >= quota or not v6_ok):
            print(f"  ✅ سهمیه روزانه پر شد: {have['v4']}v4 + {have['v6']}v6 "
                  f"(سرور فقط ۲۵ تای برترِ هر خانواده را نگه می‌دارد)")
            break
        await asyncio.sleep(5)
    else:
        print(f"  ⚠️ بودجه راند تمام شد — جمع: {have['v4']}v4/{have['v6']}v6 (ادامه در اجرای بعدی)")
    if dry_run:
        print("  🧪 dry-run — هیچ چیزی به استخر push نشد")
    print(f"  ⏱ کل: {time.time() - t_start:.0f}s")


async def health_pass(gate: Gate, concurrency: int, timeout: float, attempts: int) -> None:
    """Re-probe the WHOLE pool from Iran; push ok/dead flags — the server
    deletes the dead, re-scores the healthy, pool stays ping-ranked."""
    ok, pool = gate.pool()
    if not ok:
        print(f"  ❌ pool fetch failed: {pool if isinstance(pool, str) else 'unknown'}")
        return
    priv, _pub = _gen_keypair()
    sem = asyncio.Semaphore(concurrency)

    async def one(fam: str, host: str, port: int) -> dict:
        async with sem:
            af = socket.AF_INET6 if fam == "v6" else socket.AF_INET
            return await probe(host, port, af, priv, KNOWN_PEER_PUBKEY,
                               attempts=attempts, timeout=timeout)

    families: dict = {"v4": [], "v6": []}
    tasks = []
    for fam in ("v4", "v6"):
        for ep in pool.get(fam, []):
            tasks.append(one(fam, ep["host"], int(ep["port"])))
    if not tasks:
        print("  (pool empty — nothing to check; run --daily)")
        return
    for r in await asyncio.gather(*tasks):
        families["v4" if ":" not in r["host"] else "v6"].append(r)
    dead = sum(1 for rows in families.values() for r in rows if not r["ok"])
    alive = sum(1 for rows in families.values() for r in rows if r["ok"])
    ok, info = gate.push("health", families)
    print(f"  💓 health: {alive} alive / {dead} dead | push {'✅' if ok else '❌'} "
          f"{info if isinstance(info, str) else json.dumps(info, ensure_ascii=False)}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Iran Clean-IP Gate Agent v3")
    ap.add_argument("--url", default=os.environ.get("GATE_URL", ""),
                    help="gate base URL (default: %s)" % DEFAULT_URLS[0])
    ap.add_argument("--token", default=os.environ.get("GATE_TOKEN", ""),
                    help="the shared gate token (IRAN_GATE_TOKEN / API_AGENT_TOKEN)")
    ap.add_argument("--quota", type=int, default=int(os.environ.get("GATE_QUOTA", "25")),
                    help="daily clean-IP quota PER FAMILY (default 25 → 25 v4 + 25 v6)")
    ap.add_argument("--concurrency", type=int,
                    default=int(os.environ.get("AGENT_CONCURRENCY", "100")))
    ap.add_argument("--timeout", type=float, default=2.0)
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--rounds", type=int, default=5,
                    help="max scan rounds in one --daily run (default 5)")
    ap.add_argument("--dry-run", action="store_true",
                    help="scan + verify only, push nothing (test mode)")
    ap.add_argument("--no-health", action="store_true",
                    help="skip the pool-wide health pass after --daily")
    ap.add_argument("--health-interval", type=int,
                    default=int(os.environ.get("GATE_HEALTH_INTERVAL", "3600")))
    ap.add_argument("--daily-hour", type=int, default=4,
                    help="hour (local) the daily refill runs in --loop mode")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--daily", action="store_true", help="one daily refill run, exit")
    mode.add_argument("--health", action="store_true", help="one hourly health pass, exit")
    mode.add_argument("--loop", action="store_true",
                      help="daemon: hourly health + daily refill (recommended)")
    ap.add_argument("--once", action="store_true", help="legacy: same as --daily")
    args = ap.parse_args()

    if not args.token:
        print("❌ --token الزامی است (یا GATE_TOKEN در env)")
        sys.exit(2)
    urls = [args.url] if args.url else list(DEFAULT_URLS)
    gate = Gate(urls, args.token)
    label = ("🇮🇷 Iran Clean-IP Gate v3 | loop" if args.loop else
             "🇮🇷 Iran Clean-IP Gate v3 | daily" if (args.daily or args.once) else
             "🇮🇷 Iran Clean-IP Gate v3 | health")
    print(f"{label} | url={gate.base} | quota={args.quota}+{args.quota}"
          f"{' | dry-run' if args.dry_run else ''}")

    async def pool_exclude() -> set:
        """Current pool endpoints — daily refill skips them and hunts new IPs."""
        try:
            ok, pool = gate.pool()
            if not ok or not isinstance(pool, dict):
                return set()
            out = set()
            for fam in ("v4", "v6"):
                for ep in pool.get(fam) or []:
                    try:
                        out.add((str(ep["host"]).strip("[]"), int(ep["port"])))
                    except (KeyError, ValueError, TypeError):
                        continue
            return out
        except Exception:  # noqa: BLE001
            return set()

    async def run_daily() -> None:
        excl = set() if args.dry_run else await pool_exclude()
        await daily_refill(gate, args.quota, args.concurrency, args.timeout,
                           args.attempts, max_rounds=args.rounds,
                           dry_run=args.dry_run, exclude=excl)
        if not args.dry_run and not args.no_health:
            print("  💓 health pass روی کل استخر…")
            await health_pass(gate, args.concurrency, args.timeout, args.attempts)

    async def run_health() -> None:
        await health_pass(gate, args.concurrency, args.timeout, args.attempts)

    if args.daily or args.once:
        asyncio.run(run_daily())
        return
    if args.health:
        asyncio.run(run_health())
        return
    if not args.loop:
        print("nothing to do — pass --daily / --health / --loop")
        return

    # daemon: hourly health, daily refill at --daily-hour local time
    last_daily_day = None
    while True:
        try:
            now = time.localtime()
            if now.tm_hour == args.daily_hour and last_daily_day != now.tm_mday:
                last_daily_day = now.tm_mday
                print(f"🌅 [{time.strftime('%F %T')}] daily refill…")
                asyncio.run(run_daily())
            else:
                print(f"💓 [{time.strftime('%F %T')}] hourly health pass…")
                asyncio.run(run_health())
        except KeyboardInterrupt:
            print("\nbye")
            return
        except Exception as exc:  # noqa: BLE001
            print(f"  cycle error: {type(exc).__name__}: {exc}")
        time.sleep(args.health_interval)


if __name__ == "__main__":
    main()
