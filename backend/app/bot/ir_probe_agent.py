from __future__ import annotations

# V4.6 — Iran Probe Agent: a tiny standalone script the admin runs on ANY Iranian
# internet connection (his own PC, a friend's laptop, a cheap Iran VPS).
# It pulls the endpoint queue from the panel, fires REAL WireGuard handshakes at
# every endpoint from the Iranian ISP, and posts the results back. Endpoints that
# answer from Iran get ir_ok=True and float to the top of every user config.

AGENT_TEMPLATE = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🇮🇷 ابزار تست ایرانی اندپوینت‌های وایرگارد (V4.6)

کاري که مي‌کند:
  ۱) ليست اندپوينت‌ها را از پنل مي‌گيرد
  ۲) از اينترنت ايران، روي هر اندپوينت يک Handshake واقعي وايرگارد مي‌زند
  ۳) نتايج را به پنل برمي‌گرداند — اندپوينت‌هاي سالم خودکار اولويت همه کانفيگ‌ها مي‌شوند

اجرا:
  python iran_probe.py                <- تست يک‌باره (حدود ۴۰ اندپوينت)
  python iran_probe.py --watch 30     <- هر ۳۰ دقيقه خودکار تست کن
  python iran_probe.py --limit 100    <- تست بيشتر

پيش‌نياز (فقط يک بار):
  pip install cryptography
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import struct
import sys
import time
import urllib.request
import urllib.error

PANEL_URL = "{PANEL_URL}"          # <- آدرس پنل شما
TOKEN = "{TOKEN}"                  # <- توکن اختصاصي پروب

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import x25519
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except ImportError:
    print("❌ ابتدا پيش‌نياز را نصب کنيد:")
    print("   pip install cryptography")
    sys.exit(1)

_CONSTRUCTION = b"Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
_IDENTIFIER = b"WireGuard v1 zx2c4 Jason@zx2c4.com"
_LABEL_MAC1 = b"mac1----"


def _blake2s(data, key=b"", digest_size=32):
    return hashlib.blake2s(data, key=key, digest_size=digest_size).digest()


def _hmac_blake2s(key, data):
    if len(key) > 64:
        key = _blake2s(key)
    key = key.ljust(64, b"\x00")
    return _blake2s(bytes(b ^ 0x5C for b in key) + _blake2s(bytes(b ^ 0x36 for b in key) + data))


def _kdf2(key, inp):
    t0 = _hmac_blake2s(key, inp)
    t1 = _hmac_blake2s(t0, b"\x01")
    return t1, _hmac_blake2s(t0, t1 + b"\x02")


def _aead_encrypt(key, counter, plaintext, aad):
    return ChaCha20Poly1305(key).encrypt(b"\x00\x00\x00\x00" + struct.pack("<Q", counter), plaintext, aad)


def _tai64n_now():
    ns = time.time_ns()
    return struct.pack(">QI", (ns // 1_000_000_000) + 4611686018427387914, ns % 1_000_000_000)


def build_handshake(client_priv_b64, peer_pub_b64):
    s_priv = x25519.X25519PrivateKey.from_private_bytes(base64.b64decode(client_priv_b64))
    s_pub = s_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    r_pub = base64.b64decode(peer_pub_b64)
    r = x25519.X25519PublicKey.from_public_bytes(r_pub)
    e_priv = x25519.X25519PrivateKey.generate()
    e_pub = e_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ck = _blake2s(_CONSTRUCTION)
    h = _blake2s(_blake2s(ck + _IDENTIFIER) + r_pub)
    ck = _hmac_blake2s(_hmac_blake2s(ck, e_pub), b"\x01")
    h = _blake2s(h + e_pub)
    ck, k = _kdf2(ck, e_priv.exchange(r))
    enc_s = _aead_encrypt(k, 0, s_pub, h)
    h = _blake2s(h + enc_s)
    ck, k = _kdf2(ck, s_priv.exchange(r))
    enc_t = _aead_encrypt(k, 0, _tai64n_now(), h)
    sidx = struct.unpack("<I", os.urandom(4))[0]
    head = bytes([1, 0, 0, 0])
    body = head + struct.pack("<I", sidx) + e_pub + enc_s + enc_t
    mac1 = _blake2s(body, key=_blake2s(_LABEL_MAC1 + r_pub), digest_size=16)
    return body + mac1 + (b"\x00" * 16), sidx


async def probe_endpoint(host, port, priv, peer, timeout=2.6, attempts=2):
    """Real WireGuard handshake from THIS Iranian connection."""
    loop = asyncio.get_running_loop()
    fam = None
    import ipaddress as _ip
    if ":" in host:
        fam = __import__("socket").AF_INET6
        host = host.strip("[]")
    else:
        fam = __import__("socket").AF_INET
    pkt, sidx = build_handshake(priv, peer)
    for attempt in range(attempts):
        fut = loop.create_future()

        class P(asyncio.Protocol):
            def connection_made(self, transport):
                self.t = transport
            def datagram_received(self, data, addr):
                if not fut.done():
                    fut.set_result(data)
            def error_received(self, exc):
                if not fut.done():
                    fut.set_exception(exc)

        try:
            transport, _ = await asyncio.wait_for(loop.create_datagram_endpoint(P, remote_addr=(host, int(port)), family=fam), timeout=timeout)
        except Exception:
            continue
        try:
            t0 = time.perf_counter()
            transport.sendto(pkt)
            resp = await asyncio.wait_for(fut, timeout=timeout)
            rtt = (time.perf_counter() - t0) * 1000.0
            if len(resp) >= 92 and resp[0] == 2 and struct.unpack("<I", resp[8:12])[0] == sidx:
                return True, round(rtt, 1)
        except Exception:
            pass
        finally:
            transport.close()
        if attempt < attempts - 1:
            await asyncio.sleep(0.4)
    return False, None


def http_json(url, payload=None, timeout=25):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"Content-Type": "application/json", "User-Agent": "ir-probe/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def split_ep(ep):
    if "]:" in ep:
        h, p = ep.rsplit("]:", 1)
        return h[1:], int(p)
    h, p = ep.rsplit(":", 1)
    return h, int(p)


async def run_once(limit, family, isp_note):
    q = http_json(PANEL_URL + f"/api/probe/queue?token={TOKEN}&limit={limit}" + (f"&family={family}" if family else ""))
    if not q.get("ok"):
        print("❌ توکن نامعتبر است — از پنل مدیریت توکن جديد بگيريد.")
        return 0, 0
    dev = q.get("device") or {}
    cands = q.get("candidates") or []
    if not dev or not dev.get("private_key"):
        print("❌ پنل کليد پروب نداد — يک بار در پنل، بخش «تست ايرانی» را باز کنيد.")
        return 0, 0
    if not cands:
        print("✅ صف خالي است — همه اندپوينت‌ها به‌تازگي تست شده‌اند. بعداً --watch را اجرا کنيد.")
        return 0, 0
    print(f"🎯 {len(cands)} اندپوينت براي تست از اينترنت ايران دريافت شد\n")

    sem = asyncio.Semaphore(8)
    results, done = [], 0

    async def one(c):
        nonlocal done
        async with sem:
            host, port = split_ep(c["endpoint"])
            ok, rtt = await probe_endpoint(host, port, dev["private_key"], dev["peer_public_key"])
            results.append({"endpoint": c["endpoint"], "family": c.get("family"), "ok": ok, "rtt_ms": rtt})
            done += 1
            mark = f"✅ {int(rtt)}ms" if ok else "❌ قطع"
            print(f"  [{done}/{len(cands)}] {c['endpoint']:<34} {mark}")

    await asyncio.gather(*(one(c) for c in cands))

    ok_n = sum(1 for r in results if r["ok"])
    post = {"token": TOKEN, "agent": "ir-probe/1", "results": results}
    if isp_note:
        post["note"] = isp_note
    try:
        resp = http_json(PANEL_URL + "/api/probe/results", payload=post)
        print(f"\n📤 نتايج ارسال شد → سالم: {ok_n} | قطع: {len(results) - ok_n}")
    except Exception as exc:
        print(f"\n⚠️ ارسال نتايج ناموفق بود: {exc}")
        print("   دوباره تلاش کنيد يا اتصال را چک کنيد.")
    return ok_n, len(results) - ok_n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", type=int, default=0, help="هر N دقيقه تکرار کن")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--family", type=int, default=0, help="فقط 4 يا 6")
    ap.add_argument("--isp", type=str, default="", help="برچسب اپراتور مثل mci")
    a = ap.parse_args()
    print("=" * 52)
    print(" 🇮🇷 ابزار تست ايرانی اندپوينت — V4.6")
    print("=" * 52)
    while True:
        try:
            ok, bad = asyncio.run(run_once(a.limit, a.family or None, a.isp))
        except KeyboardInterrupt:
            print("\nخداحافظ!")
            return
        except urllib.error.HTTPError as exc:
            print(f"❌ پنل پاسخ نداد: HTTP {exc.code}")
        except Exception as exc:
            print(f"❌ خطا: {exc}")
        if not a.watch:
            break
        print(f"\n⏳ خواب {a.watch} دقيقه‌اي — Ctrl+C براي خروج")
        time.sleep(a.watch * 60)


if __name__ == "__main__":
    main()
'''


def render_agent_script(panel_url: str, token: str) -> str:
    return AGENT_TEMPLATE.replace("{PANEL_URL}", panel_url.strip()).replace("{TOKEN}", token.strip())
