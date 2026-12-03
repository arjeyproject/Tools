import asyncio, socket, sys
sys.path.insert(0, "/opt/warpbot")
from warpbot.handshake import probe_endpoint, generate_keypair
from warpbot.endpoints import SEED_ENDPOINTS_V4, SEED_ENDPOINTS_V6
from warpbot.scanner import detect_ipv6_support

PEER = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="

async def main():
    priv, pub = generate_keypair()
    v6 = detect_ipv6_support()
    print("IPv6 support:", v6)
    targets = [(4, h, p) for h, p in SEED_ENDPOINTS_V4[:4]]
    if v6:
        targets += [(6, h, p) for h, p in SEED_ENDPOINTS_V6[:2]]
    ok_count = 0
    for af, h, p in targets:
        family = socket.AF_INET6 if af == 6 else socket.AF_INET
        r = await probe_endpoint(h, p, family, priv, PEER, attempts=3, timeout=2.5)
        status = "PASS" if (r.ok and r.verified) else "FAIL"
        ok_count += 1 if (r.ok and r.verified) else 0
        print(f"[{status}] {'IPv'+str(af)} {h}:{p} rtt={r.avg_rtt}ms jitter={r.jitter}ms loss={r.loss}% err={r.error or '-'}")
    print("VERIFIED:", ok_count, "/", len(targets))

asyncio.run(main())
