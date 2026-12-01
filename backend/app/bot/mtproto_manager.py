from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

MTPROTO_SOURCE_URL = "https://raw.githubusercontent.com/SoliSpirit/mtproto/master/all_proxies.txt"

# Exact 16-item fallback MTProto list from panel-silence-worker.js (`Ee`)
FALLBACK_MTPROTO_PROXIES: list[dict[str, Any]] = [
    {"s": "valenki.kemerovo.online", "p": 443, "k": "eed80703ad02e82988a4b6b4d437fe2c9c76616c656e6b692e6b656d65726f766f2e6f6e6c696e65"},
    {"s": "parts.kemerovo.online", "p": 443, "k": "ee1111222233334444555566667777888874342e6d79726b612e6469676974616c"},
    {"s": "lilythistle.heronglade.space", "p": 8443, "k": "eef34d88320a4d0b6e8aaf11541681dd7c786170692e6f7a6f6e2e7275"},
    {"s": "kite.heronglade.space", "p": 443, "k": "eef34d88320a4d0b6e8aaf11541681dd7c706574726f766963682e7275"},
    {"s": "shared2.ddproxy.xyz", "p": 443, "k": "7t3d3d3d3d3d3d3d3d3d3d1tLmJlYm9vLnJ1"},
    {"s": "a2.anotelinopalk.co.uk", "p": 8880, "k": "eeNEgYdJvXrFGRMCIMJdCQ"},
    {"s": "refiq.poolaki.co.uk", "p": 8443, "k": "EERighJJvXrFGRMCIMJdCQ"},
    {"s": "viny19.kelpmoor.xyz", "p": 443, "k": "ee71184e2ac505ed5840dd5a00da3318f36f7a6f6e2e7275"},
    {"s": "karbon.torobchesho.co.uk", "p": 443, "k": "ee79e344828749bd7ac519130220c25d096b6172626f6e2e746f726f6263686573686f2e636f2e756b"},
    {"s": "worldmaster.varomax.co.uk", "p": 5500, "k": "eeRigzNJvXrFGRMCIMJdEA"},
    {"s": "rizolo89.sorrelbay.xyz", "p": 8443, "k": "ee71184e2ac505ed5840dd5a00da3318f3617669746f2e7275"},
    {"s": "NET.hoookoopdn.site", "p": 443, "k": "3RBEYoISSb16xRkTAiDCXQk"},
    {"s": "popora96.ashwren.xyz", "p": 443, "k": "ee71184e2ac505ed5840dd5a00da3318f3706574726f766963682e7275"},
    {"s": "kavilo33.sorrelbay.xyz", "p": 8443, "k": "ee71184e2ac505ed5840dd5a00da3318f3786170692e6f7a6f6e2e7275"},
    {"s": "vahshianeh.ghodratitarin.info", "p": 7799, "k": "dd10400103324995b07c030386e886e7f1"},
    {"s": "avangard.pareporeh.info", "p": 5500, "k": "7HQighJPBNMYVRNB6tdkVw"},
]

_MTPROTO_LINE_RE = re.compile(r"server=([^&\s]+)&port=(\d+)&secret=([A-Za-z0-9_\-]+)")
_MTPROTO_CACHE: dict[str, Any] = {"items": [], "ts": 0.0}
_MTPROTO_TTL_SEC = 600.0


def parse_mtproto_line(line: str) -> dict[str, Any] | None:
    m = _MTPROTO_LINE_RE.search(line or "")
    if not m:
        return None
    server = m.group(1).strip().rstrip(".")
    port = int(m.group(2))
    secret = m.group(3).strip()
    if not server or port <= 0 or port > 65535 or len(secret) < 16:
        return None
    return {"s": server, "p": port, "k": secret}


def build_mtproto_links(server: str, port: int, secret: str) -> dict[str, str]:
    qs = f"server={quote(server, safe='.:[]')}&port={quote(str(port), safe='')}&secret={quote(secret, safe='')}"
    return {
        "tg": f"tg://proxy?{qs}",
        "web": f"https://t.me/proxy?{qs}",
    }


async def probe_mtproto_tcp(item: dict[str, Any], timeout_sec: float = 2.6) -> dict[str, Any] | None:
    writer = None
    try:
        t0 = time.perf_counter()
        _, writer = await asyncio.wait_for(asyncio.open_connection(item["s"], int(item["p"])), timeout=timeout_sec)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        links = build_mtproto_links(item["s"], int(item["p"]), item["k"])
        return {
            "server": item["s"],
            "port": int(item["p"]),
            "secret": item["k"],
            "ms": ms,
            "tg": links["tg"],
            "web": links["web"],
        }
    except Exception:
        return None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def fetch_and_test_mtproto_proxies(force: bool = False, limit: int = 12) -> list[dict[str, Any]]:
    """
    Fetches live Telegram MTProto proxies from SoliSpirit/mtproto + fallback pool,
    runs a wide concurrent real TCP connectivity & latency probe, keeps the fastest
    healthy ones and returns them ranked. On every call with force=True the probe
    pool is re-fetched so fresh clean servers replace stale ones automatically.
    """
    now = time.time()
    if not force and _MTPROTO_CACHE["items"] and (now - _MTPROTO_CACHE["ts"]) < _MTPROTO_TTL_SEC:
        return list(_MTPROTO_CACHE["items"])[:limit]

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            r = await client.get(MTPROTO_SOURCE_URL, headers={"User-Agent": "AutoVless-MTProto/4.5"})
            if r.status_code == 200:
                for line in r.text.splitlines():
                    parsed = parse_mtproto_line(line)
                    if parsed:
                        key = f"{parsed['s']}:{parsed['p']}"
                        if key not in seen:
                            seen.add(key)
                            candidates.append(parsed)
    except Exception as exc:
        logger.warning("MTProto live fetch failed, using fallback pool: %s", exc)

    # Always merge fallback list (exact same behavior as `sa()` in panel-silence-worker.js)
    for fb in FALLBACK_MTPROTO_PROXIES:
        key = f"{fb['s']}:{fb['p']}"
        if key not in seen:
            seen.add(key)
            candidates.append(dict(fb))

    # Probe a WIDE pool concurrently (V4.5: 96 candidates, 24x semaphore) so the
    # fastest clean servers always surface — refreshed on every forced re-fetch.
    sem = asyncio.Semaphore(24)
    async def _run(it: dict[str, Any]):
        async with sem:
            return await probe_mtproto_tcp(it, timeout_sec=2.2)

    probed = await asyncio.gather(*(_run(it) for it in candidates[:96]))
    healthy = sorted([x for x in probed if x is not None], key=lambda x: x["ms"])

    if not healthy:
        # If server firewall blocked outbound non-443 ports, still return fallback links marked Auto
        healthy = []
        for fb in FALLBACK_MTPROTO_PROXIES[:limit]:
            links = build_mtproto_links(fb["s"], fb["p"], fb["k"])
            healthy.append({"server": fb["s"], "port": fb["p"], "secret": fb["k"], "ms": None, "tg": links["tg"], "web": links["web"]})

    _MTPROTO_CACHE["items"] = healthy[:20]
    _MTPROTO_CACHE["ts"] = now
    return healthy[:limit]
