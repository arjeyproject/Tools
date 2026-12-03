#!/usr/bin/env python3
"""🇮🇷 Iran Push Agent — Dual-Stack WARP Endpoint Scanner (STANDALONE)

Runs on a node INSIDE Iran (a small VPS, a home box behind an Iranian ISP, …).
Every AGENT_INTERVAL seconds it:

  1. checks local IPv4/IPv6 egress,
  2. probes random endpoints inside the OFFICIAL Cloudflare WARP ranges with a
     REAL WireGuard handshake (Noise_IKpsk2, correct protocol constants),
  3. measures avg RTT / jitter / loss over 3 attempts per endpoint,
  4. POSTs the clean list to the bot server (token-authed) where it lands in
     the staging pool and — once big enough — is atomically swapped into the
     live pool. Users never wait for a scan.

Usage:
    pip install cryptography                     # the only dependency
    python iran_agent.py --url https://bot.example.com --token SECRET
    python iran_agent.py --url https://bot.example.com --token SECRET --interval 600 --count 300
    python iran_agent.py --once ...              # single round, then exit

Server side: set API_AGENT_TOKEN to the same SECRET in the bot's .env.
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

# ------------------------------------------------------------------ protocol
# Constants and formulas match the REFERENCE WireGuard implementation
# (wireguard-go / wireguard-linux): the "HMAC" in the KDF is a REAL HMAC over
# BLAKE2s — a plain keyed BLAKE2s here makes servers silently drop the packet.
CONSTRUCTION = b"Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
IDENTIFIER = b"WireGuard v1 zx2c4 Jason@zx2c4.com"
LABEL_MAC1 = b"mac1----"
RESPONSE_LEN = 92

WARP_V4_SUBNETS = [
    "162.159.192.0/24", "162.159.193.0/24", "162.159.195.0/24",
    "188.114.96.0/24", "188.114.97.0/24", "188.114.98.0/24", "188.114.99.0/24",
]
WARP_V6_PREFIXES = ["2606:4700:d0::/48", "2606:4700:d1::/48"]
WARP_PORTS = [
    500, 854, 859, 864, 878, 880, 890, 891, 894, 903, 908, 928, 934, 939,
    942, 943, 945, 946, 955, 968, 987, 988, 1002, 1010, 1014, 1018, 1070,
    1074, 1180, 1387, 1701, 1843, 2371, 2408, 2506, 3138, 3476, 3581, 3854,
    4177, 4198, 4233, 4500, 5279, 5956, 7103, 7152, 7156, 7281, 7559, 8319,
    8742, 8854, 8886,
]
KNOWN_PEER_PUBKEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="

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
    h = _b2s(h + enc_ts)   # mix timestamp ciphertext — response verify needs this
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
        # response processing, mirrored from the responder (wireguard-go):
        # ck = KDF_1(ck, eph_r); h = HASH(h || eph_r)
        # (ck, _) = KDF_2(ck, DH(eph_priv, eph_r))
        # (ck, _) = KDF_2(ck, DH(static, eph_r))
        # (ck, tau, k) = KDF_3(ck, psk=zeros); h = HASH(h || tau)
        # empty = AEAD(k, 0, "", h)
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
        try:
            packet, sidx, priv, eph, ck, h = build_initiation(priv_b64, peer_pub_b64)
            transport, proto = await loop.create_datagram_endpoint(
                lambda: _UdpProto(loop.create_future()),
                remote_addr=(host, port), family=family)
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
    loss = (attempts - len(rtts)) / attempts * 100.0
    if rtts:
        avg = sum(rtts) / len(rtts)
        jit = sum(abs(r - avg) for r in rtts) / len(rtts) if len(rtts) > 1 else 0.0
        return {"host": host, "port": port, "avg_rtt": round(avg, 1),
                "jitter": round(jit, 1), "loss": round(loss, 1), "probes": attempts}
    return {"host": host, "port": port, "avg_rtt": 0.0, "jitter": 0.0,
            "loss": 100.0, "probes": attempts, "error": err or "no-answer"}


# ------------------------------------------------------------------ scanning
def ipv6_egress() -> bool:
    try:
        with open("/proc/net/if_inet6", "r", encoding="ascii") as fh:
            for line in fh:
                ip = ipaddress.IPv6Address(bytes.fromhex(line.split()[0]))
                if not (ip.is_link_local or ip.is_private or ip.is_loopback or ip.is_multicast):
                    return True
    except OSError:
        pass
    return False


def random_candidates(family: str, n: int, rng: random.Random) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    while len(out) < n:
        port = rng.choice(WARP_PORTS)
        if family == "v4":
            net = ipaddress.ip_network(rng.choice(WARP_V4_SUBNETS))
            host = str(net.network_address + rng.randrange(net.num_addresses))
        else:
            net = ipaddress.ip_network(rng.choice(WARP_V6_PREFIXES))
            host = str(ipaddress.IPv6Address(int(net.network_address)
                                             | (rng.getrandbits(16) << 64)
                                             | rng.getrandbits(64)))
        if (host, port) not in seen:
            seen.add((host, port))
            out.append((host, port))
    return out


async def scan_round(count: int, concurrency: int, priv: str, peer: str,
                     timeout: float, attempts: int) -> dict:
    rng = random.SystemRandom()
    sem = asyncio.Semaphore(concurrency)
    results = {"v4": [], "v6": []}

    async def one(fam: str, host: str, port: int) -> None:
        async with sem:
            af = socket.AF_INET6 if fam == "v6" else socket.AF_INET
            r = await probe(host, port, af, priv, peer, attempts=attempts, timeout=timeout)
        if "error" not in r:
            results[fam].append(r)

    v6_ok = ipv6_egress()
    tasks = [one("v4", h, p) for h, p in random_candidates("v4", count, rng)]
    if v6_ok:
        tasks += [one("v6", h, p) for h, p in random_candidates("v6", count // 2, rng)]
    else:
        print("⚠️  این نود IPv6 ندارد — فقط IPv4 اسکن می‌شود")
    await asyncio.gather(*tasks)
    return results


def push(url: str, token: str, family: str, rows: list[dict]) -> tuple[bool, str]:
    body = json.dumps({"family": family, "results": rows}).encode()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/agent/push", data=body, method="POST",
        headers={"Content-Type": "application/json", "X-Agent-Token": token},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
            return bool(data.get("ok")), f"accepted={data.get('accepted')} pool={data.get('pool')}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read()[:120].decode(errors='replace')}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def main() -> None:
    ap = argparse.ArgumentParser(description="Iran Push Agent for WARP Bot")
    ap.add_argument("--url", default=os.environ.get("AGENT_API_URL", ""),
                    help="bot server base URL, e.g. https://bot.example.com")
    ap.add_argument("--token", default=os.environ.get("AGENT_TOKEN", ""),
                    help="must match API_AGENT_TOKEN on the server")
    ap.add_argument("--count", type=int, default=int(os.environ.get("AGENT_COUNT", "300")))
    ap.add_argument("--concurrency", type=int,
                    default=int(os.environ.get("AGENT_CONCURRENCY", "120")))
    ap.add_argument("--interval", type=int, default=int(os.environ.get("AGENT_INTERVAL", "600")))
    ap.add_argument("--timeout", type=float, default=2.0)
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--once", action="store_true", help="one round then exit")
    args = ap.parse_args()

    if not args.url or not args.token:
        print("❌ --url و --token الزامی است (یا AGENT_API_URL / AGENT_TOKEN در env)")
        sys.exit(2)

    priv, _pub = _gen_keypair()
    print(f"🇮🇷 Iran Push Agent | target={args.url} | interval={args.interval}s | "
          f"count={args.count} | concurrency={args.concurrency}")

    while True:
        t0 = time.time()
        try:
            res = asyncio.run(scan_round(args.count, args.concurrency, priv,
                                         KNOWN_PEER_PUBKEY, args.timeout, args.attempts))
            for fam in ("v4", "v6"):
                rows = res[fam]
                if not rows:
                    print(f"  [{fam}] no clean endpoints this round")
                    continue
                ok, info = push(args.url, args.token, fam, rows)
                best = min(rows, key=lambda r: r["avg_rtt"] + r["loss"] * 10 + r["jitter"] * 0.4)
                print(f"  [{fam}] {len(rows)} clean | best {best['host']}:{best['port']} "
                      f"{best['avg_rtt']}ms | push {'✅' if ok else '❌'} {info}")
        except KeyboardInterrupt:
            print("\nbye"); return
        except Exception as exc:  # noqa: BLE001
            print(f"  round error: {type(exc).__name__}: {exc}")
        if args.once:
            return
        slept = time.time() - t0
        time.sleep(max(10, args.interval - slept))


if __name__ == "__main__":
    main()
