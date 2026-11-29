from __future__ import annotations

import asyncio
import ipaddress
import logging
import random
import re
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)

RESTRICTED_EDGE_1034_NETS_V4 = [
    ipaddress.ip_network("162.159.192.0/22"),
    ipaddress.ip_network("1.0.0.0/8"),
    ipaddress.ip_network("198.41.128.0/17"),
    ipaddress.ip_network("188.114.96.0/22"),
]

RESTRICTED_EDGE_1034_NETS_V6 = [
    ipaddress.ip_network("2606:4700:d0::/48"),
    ipaddress.ip_network("2606:4700:d1::/48"),
    ipaddress.ip_network("2606:4700:110::/48"),
]

_IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_CIDR4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)/(?:[12]?\d|3[0-2])\b")
_CIDR6_RE = re.compile(r"\b[0-9a-fA-F:]+::(?:/\d{1,3})\b")


def is_restricted_1034_ip(ip_str: str) -> bool:
    s = ip_str.strip().strip("[]")
    try:
        addr = ipaddress.ip_address(s)
        if not addr.is_global:
            return True
        if addr.version == 4:
            return any(addr in net for net in RESTRICTED_EDGE_1034_NETS_V4)
        return any(addr in net for net in RESTRICTED_EDGE_1034_NETS_V6)
    except ValueError:
        return True


def is_valid_global_ip(ip_str: str) -> tuple[bool, int]:
    s = ip_str.strip().strip("[]")
    try:
        addr = ipaddress.ip_address(s)
        if not addr.is_global or is_restricted_1034_ip(s):
            return False, 0
        return True, addr.version
    except ValueError:
        return False, 0


# Tier-1: Real Iran-crowdsourced operator DNS feeds (Hiddify/IRCF official operator subdomains!)
IRAN_TIER1_DNS: dict[str, list[str]] = {
    "mci": ["mci.ircf.space", "mcic.ircf.space", "mcix.ircf.space", "mci.cf.vfarid.com"],
    "mtn": ["mtn.ircf.space", "mtnc.ircf.space", "mtnx.ircf.space", "mtn.cf.vfarid.com"],
    "mkh": ["mkh.ircf.space", "tci.ircf.space", "mkh.cf.vfarid.com"],
}

# Tier-2: High-speed clean Cloudflare community & Enterprise SaaS hosts
IRAN_TIER2_DNS: dict[str, list[str]] = {
    "mci": ["cf.090227.xyz", "cf.877774.xyz", "bestcf.onecf.eu.org", "ip.164746.xyz", "icook.tw", "www.visa.com", "www.visa.com.sg", "time.is"],
    "mtn": ["cf.877774.xyz", "cf.090227.xyz", "bestcf.onecf.eu.org", "ip.164746.xyz", "www.visa.com.sg", "www.visa.com.hk", "icook.hk", "time.is"],
    "mkh": ["cf.090227.xyz", "mci.ircf.space", "cf.877774.xyz", "bestcf.onecf.eu.org", "icook.hk", "icook.tw", "www.visa.com", "time.is"],
}

# GitHub authoritative CIDR range repos (ircfspace/cf-ip-ranges, XIU2/CloudflareSpeedTest, MortezaBashsiz/CFScanner)
GITHUB_RANGE_URLS_V4: list[tuple[str, str]] = [
    ("ircf_ranges", "https://raw.githubusercontent.com/ircfspace/cf-ip-ranges/main/export.ipv4"),
    ("xiu2_ip", "https://raw.githubusercontent.com/XIU2/CloudflareSpeedTest/master/ip.txt"),
]

GITHUB_RANGE_URLS_V6: list[tuple[str, str]] = [
    ("xiu2_ipv6", "https://raw.githubusercontent.com/XIU2/CloudflareSpeedTest/master/ipv6.txt"),
]

# Live clean IP HTTPS APIs (fast, fresh)
LIVE_HTTPS_IP_FEEDS: list[tuple[str, str]] = [
    ("cfyes_api", "https://addressesapi.090227.xyz/CloudFlareYes"),
    ("ipdb_bestcf", "https://ipdb.api.030101.xyz/?type=bestcf&country=true"),

]

# Curated Iran operator IPv4 ranges (from IRCF / MortezaBashsiz CFScanner / Cloudflare official CDN subnets)
OPERATOR_IP4_RANGES: dict[str, list[str]] = {
    "mci": [
        "104.16.0.0/16", "104.17.0.0/16", "104.18.0.0/16", "104.21.0.0/16",
        "104.24.0.0/16", "104.26.0.0/16", "172.64.155.0/24", "172.67.70.0/24",
        "172.67.140.0/22",
    ],
    "mtn": [
        "104.16.132.0/22", "104.17.147.0/24", "104.19.44.0/24", "104.20.0.0/16",
        "104.22.0.0/16", "104.27.0.0/16", "172.64.147.0/24", "172.67.182.0/24",
        "172.67.200.0/22",
    ],
    "mkh": [
        "104.16.51.0/24", "104.18.21.0/24", "104.20.0.0/16", "104.24.0.0/16",
        "104.25.0.0/16", "172.64.150.0/24", "172.67.131.0/24", "172.67.160.0/22",
    ],
}

# Active Cloudflare IPv6 ranges (from XIU2/CloudflareSpeedTest ipv6.txt — proven live subnets!)
OPERATOR_IP6_RANGES: dict[str, list[str]] = {
    "mci": ["2606:4700:3000::/40", "2606:4700:3030::/44", "2400:cb00:2049::/48", "2606:4700:130::/48"],
    "mtn": ["2606:4700:3001::/40", "2606:4700:3031::/44", "2400:cb00:f00e::/48", "2606:4700:10::/48"],
    "mkh": ["2606:4700:3002::/40", "2606:4700:3032::/44", "2400:cb00:2049::/48", "2606:4700:130::/48"],
}

OPERATOR_DNS_SOURCES: dict[str, list[str]] = {
    op: IRAN_TIER1_DNS[op] + IRAN_TIER2_DNS[op] for op in ("mci", "mtn", "mkh")
}

SILENCE_PROVEN_IPS: list[str] = ["104.21.66.69", "172.64.147.22", "162.159.135.42", "104.19.192.41"]

FALLBACK_EDGE_IPS: dict[str, list[str]] = {
    "mci": ["104.21.66.69", "172.64.147.22", "162.159.135.42", "104.19.192.41", "104.16.132.229", "104.18.32.47"],
    "mtn": ["104.21.66.69", "172.64.147.22", "162.159.135.42", "104.19.192.41", "104.16.133.229", "104.22.10.22"],
    "mkh": ["104.21.66.69", "172.64.147.22", "162.159.135.42", "104.19.192.41", "104.16.51.111", "104.18.21.226"],
}

FALLBACK_EDGE_IPV6: dict[str, list[str]] = {
    "mci": ["2606:4700:3030::6815:3054", "2606:4700:3033::ac43:460a", "2606:4700::6810:84e5"],
    "mtn": ["2606:4700:3031::6815:3054", "2606:4700:3034::ac43:b65b", "2606:4700::6810:85e5"],
    "mkh": ["2606:4700:3032::6815:0f48", "2606:4700:3035::ac43:8332", "2606:4700::6810:336f"],
}

OPERATOR_LABELS: dict[str, str] = {
    "mci": "🔵 همراه اول",
    "mtn": "🟡 ایرانسل",
    "mkh": "🟢 مخابرات",
}

IRAN_PREFERRED_COLOS = {"DXB", "MCT", "DOH", "BAH", "KWI", "IST", "FRA", "AMS", "MRS", "VIE", "WAW", "BUD", "SOF", "ZRH", "MXP"}

_GH_RANGE_CACHE: dict[str, Any] = {"v4": [], "v6": [], "ts": 0.0}
_VPS_IPV6_CAP: dict[str, Any] = {"ok": None, "ts": 0.0}


IRAN_CLEAN_SAAS_DOMAINS = ("icook.tw", "icook.hk", "www.visa.com", "www.visa.com.sg", "www.visa.com.hk", "time.is", "www.wto.org", "www.csgo.com", "www.shopify.com", "discord.com")

def source_tier_rank(source: str) -> int:
    """
    V3.6 STRICT IRAN-TRUTH HIERARCHY (Fixes V31 `ircf_range` bug!):
      4 = Admin Manual (tested directly inside Iran)
      3 = Live Iran-Crowdsourced Operator Feeds (mci/mtn/mkh.ircf.space, vfarid Iran list)
      2 = Clean Cloudflare Enterprise SaaS Domains (icook, visa, time.is, wto)
      1 = Global Community Clean CF APIs (cfyes, ipdb, 090227, 877774)
      0 = Random CIDR Range Samples & Fallbacks (NEVER outrank real Iran-tested IPs!)
    """
    s = (source or "").lower().strip()
    if s == "admin_manual":
        return 4
    if s in ("range_v4", "range_v6", "github_range", "cidr_scan", "fallback", "cf_edge_clean", "ircf_range"):
        return 0
    if "ircf.space" in s or "cf.vfarid.com" in s or s == "autovless_proven":
        return 3
    if any(d in s for d in IRAN_CLEAN_SAAS_DOMAINS):
        return 2
    if s in ("cfyes_api", "ipdb_bestcf") or any(x in s for x in ("090227", "877774", "bestcf", "164746")):
        return 1
    return 0


async def check_vps_ipv6_capable(timeout_sec: float = 1.2) -> bool:
    """Quick 1-second check of whether this VPS has outbound IPv6 routing (cached 1 hour)."""
    now = time.time()
    if _VPS_IPV6_CAP["ok"] is not None and (now - _VPS_IPV6_CAP["ts"]) < 3600:
        return bool(_VPS_IPV6_CAP["ok"])
    writer = None
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection("2606:4700:4700::1111", 443), timeout=timeout_sec)
        _VPS_IPV6_CAP["ok"] = True
    except Exception:
        _VPS_IPV6_CAP["ok"] = False
    finally:
        _VPS_IPV6_CAP["ts"] = now
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
    return bool(_VPS_IPV6_CAP["ok"])


async def fetch_github_cidr_ranges(timeout_sec: float = 4.5) -> tuple[list[str], list[str]]:
    """Fetches live IPv4 & IPv6 CIDR ranges from ircfspace/cf-ip-ranges & XIU2/CloudflareSpeedTest (cached 12h)."""
    now = time.time()
    if (_GH_RANGE_CACHE["v4"] or _GH_RANGE_CACHE["v6"]) and (now - _GH_RANGE_CACHE["ts"]) < 43200:
        return list(_GH_RANGE_CACHE["v4"]), list(_GH_RANGE_CACHE["v6"])

    v4_nets: list[str] = []
    v6_nets: list[str] = []
    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True) as client:
        async def _pull(url: str):
            try:
                r = await client.get(url, headers={"User-Agent": "Mozilla/5.0 Chrome/131.0.0.0"})
                return r.text if r.status_code == 200 else ""
            except Exception:
                return ""

        texts_v4 = await asyncio.gather(*(_pull(u) for _, u in GITHUB_RANGE_URLS_V4))
        texts_v6 = await asyncio.gather(*(_pull(u) for _, u in GITHUB_RANGE_URLS_V6))

    seen4: set[str] = set()
    for t in texts_v4:
        for cidr in _CIDR4_RE.findall(t):
            try:
                net = ipaddress.ip_network(cidr, strict=False)
                if not is_restricted_1034_ip(str(net.network_address + 1)) and cidr not in seen4:
                    seen4.add(cidr)
                    v4_nets.append(cidr)
            except ValueError:
                continue

    seen6: set[str] = set()
    for t in texts_v6:
        for cidr in _CIDR6_RE.findall(t):
            try:
                net6 = ipaddress.ip_network(cidr, strict=False)
                if not is_restricted_1034_ip(str(net6.network_address + 1)) and cidr not in seen6:
                    seen6.add(cidr)
                    v6_nets.append(cidr)
            except ValueError:
                continue

    if v4_nets:
        _GH_RANGE_CACHE["v4"] = v4_nets[:120]
    if v6_nets:
        _GH_RANGE_CACHE["v6"] = v6_nets[:60]
    _GH_RANGE_CACHE["ts"] = now
    return list(_GH_RANGE_CACHE["v4"]), list(_GH_RANGE_CACHE["v6"])


def sample_operator_range_ips(
    op: str,
    count_v4: int = 72,
    count_v6: int = 24,
    extra_v4_cidrs: list[str] | None = None,
    extra_v6_cidrs: list[str] | None = None,
) -> list[tuple[str, str, int]]:
    """
    Subnet-aware Dual-Stack (IPv4 + IPv6) range sampler:
      - Guarantees /24 diversity across Iran operator ranges + live GitHub ranges (ircfspace / XIU2).
      - Produces clean random Edge IPs ready for the 120-concurrency Stage-1 TCP sweep!
    """
    out: list[tuple[str, str, int]] = []
    seen_ip: set[str] = set()
    seen_24: set[str] = set()

    op_cidrs_v4 = list(OPERATOR_IP4_RANGES.get(op, ["104.16.0.0/16"]))
    gh_cidrs_v4 = list(extra_v4_cidrs or [])
    random.shuffle(gh_cidrs_v4)
    merged_v4 = op_cidrs_v4 + gh_cidrs_v4[:24]

    v4_added = 0
    for attempt in range(count_v4 * 4):
        if v4_added >= count_v4 or not merged_v4:
            break
        cidr = merged_v4[attempt % len(merged_v4)]
        try:
            net = ipaddress.ip_network(cidr, strict=False)
            if net.num_addresses < 4:
                continue
            cand = str(net.network_address + random.randint(1, net.num_addresses - 2))
            p24 = ".".join(cand.split(".")[:3])
            ok, ver = is_valid_global_ip(cand)
            if ok and ver == 4 and cand not in seen_ip and p24 not in seen_24:
                seen_ip.add(cand)
                seen_24.add(p24)
                src = "range_v4" if cidr in op_cidrs_v4 else "github_range"
                out.append((cand, src, 4))
                v4_added += 1
        except ValueError:
            continue

    op_cidrs_v6 = list(OPERATOR_IP6_RANGES.get(op, ["2606:4700:3000::/40"]))
    gh_cidrs_v6 = list(extra_v6_cidrs or [])
    random.shuffle(gh_cidrs_v6)
    merged_v6 = op_cidrs_v6 + gh_cidrs_v6[:12]

    v6_added = 0
    for attempt in range(count_v6 * 3):
        if v6_added >= count_v6 or not merged_v6:
            break
        cidr6 = merged_v6[attempt % len(merged_v6)]
        try:
            net6 = ipaddress.ip_network(cidr6, strict=False)
            span = max(1, min(net6.num_addresses - 2, (1 << 32)))
            cand6 = str(ipaddress.IPv6Address(int(net6.network_address) + random.randint(1, span)))
            ok, ver = is_valid_global_ip(cand6)
            if ok and ver == 6 and cand6 not in seen_ip:
                seen_ip.add(cand6)
                out.append((cand6, "range_v6", 6))
                v6_added += 1
        except ValueError:
            continue

    return out


async def fetch_live_https_ip_feeds(op: str, timeout_sec: float = 4.0) -> list[tuple[str, str]]:
    op_map = {"mci": "MCI", "mtn": "MTN", "mkh": "MKH"}
    target_op = op_map.get(op, "MCI")
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True) as client:
        async def _get_one(name: str, url: str):
            try:
                r = await client.get(url, headers={"User-Agent": "Mozilla/5.0 Chrome/131.0.0.0"})
                if r.status_code != 200:
                    return []
                found: list[tuple[str, str]] = []
                if name == "vfarid_list":
                    try:
                        data = r.json()
                        rows = data.get("ipv4") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                        for item in rows:
                            if isinstance(item, dict):
                                ip_s = str(item.get("ip", "")).strip()
                                item_op = str(item.get("operator", "")).upper()
                                if ip_s and (not item_op or item_op == target_op) and is_valid_global_ip(ip_s)[0]:
                                    found.append((ip_s, "vfarid_api"))
                        if found:
                            return found[:18]
                    except Exception:
                        pass
                for ip_s in _IPV4_RE.findall(r.text):
                    if is_valid_global_ip(ip_s)[0]:
                        found.append((ip_s, name))
                        if len(found) >= 18:
                            break
                return found
            except Exception:
                return []

        results = await asyncio.gather(*(_get_one(n, u) for n, u in LIVE_HTTPS_IP_FEEDS))
        for batch in results:
            for ip_s, src in batch:
                if ip_s not in seen:
                    seen.add(ip_s)
                    out.append((ip_s, src))
    return out[:36]


async def resolve_doh_records(domain: str, qtype: str = "A", timeout_sec: float = 3.5) -> list[str]:
    for endpoint in ("https://cloudflare-dns.com/dns-query", "https://dns.google/resolve"):
        try:
            async with httpx.AsyncClient(timeout=timeout_sec) as client:
                r = await client.get(
                    endpoint,
                    params={"name": domain, "type": qtype},
                    headers={"Accept": "application/dns-json"},
                )
                if r.status_code != 200:
                    continue
                ips = [
                    str(ans.get("data", "")).strip()
                    for ans in (r.json().get("Answer") or [])
                    if is_valid_global_ip(str(ans.get("data", "")).strip())[0]
                ]
                if ips:
                    return ips
        except Exception:
            continue
    return []


# ==================== STAGE 1: ULTRA-FAST TCP PRE-FILTER (120x CONCURRENCY, ~1.5s) ====================
async def fast_tcp_probe(ip: str, port: int = 443, timeout_sec: float = 1.1) -> float | None:
    writer = None
    try:
        t0 = time.perf_counter()
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip.strip("[]"), port), timeout=timeout_sec)
        return round((time.perf_counter() - t0) * 1000.0, 1)
    except Exception:
        return None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


# ==================== STAGE 2: TLS + /cdn-cgi/trace + 2-SAMPLE JITTER (36x CONCURRENCY, ~2s) ====================
async def verify_cf_trace_tls(ip: str, port: int = 443, timeout_sec: float = 1.8) -> dict[str, Any] | None:
    ok_ip, ver = is_valid_global_ip(ip)
    if not ok_ip:
        return None
    clean_ip = ip.strip().strip("[]")
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    rtts: list[float] = []
    colo = ""
    writer = None
    try:
        for _ in range(2):
            t0 = time.perf_counter()
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(clean_ip, port, ssl=ssl_ctx, server_hostname="cloudflare.com"),
                timeout=timeout_sec,
            )
            writer.write(
                b"GET /cdn-cgi/trace HTTP/1.1\r\n"
                b"Host: cloudflare.com\r\n"
                b"User-Agent: Mozilla/5.0 Chrome/131.0.0.0\r\n"
                b"Connection: close\r\n\r\n"
            )
            await asyncio.wait_for(writer.drain(), timeout=timeout_sec)
            raw = await asyncio.wait_for(reader.read(1536), timeout=timeout_sec)
            rtts.append(round((time.perf_counter() - t0) * 1000.0, 1))
            text = raw.decode("latin1", errors="ignore")
            if "200 OK" not in text and "colo=" not in text:
                return None
            if not colo:
                for line in text.splitlines():
                    if line.startswith("colo="):
                        colo = line.split("=", 1)[1].strip().upper()
                        break
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            writer = None

        rtt_ms = min(rtts)
        jitter_ms = round(abs(rtts[-1] - rtts[0]), 1)
        colo_bonus = 10.0 if colo in IRAN_PREFERRED_COLOS else 0.0
        base_score = round(max(10.0, min(75.0, 55.0 - (rtt_ms / 10.0) - (jitter_ms / 8.0) + colo_bonus)), 2)
        return {
            "ip": clean_ip, "port": port, "ip_version": ver,
            "latency_ms": rtt_ms, "jitter_ms": jitter_ms,
            "speed_mbps": 0.0, "upload_mbps": 0.0,
            "colo": colo or "CF", "score": base_score,
            "verified_trace": True, "tested_at": datetime.now(timezone.utc).isoformat(),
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


# ==================== STAGE 3: FOCUSED BIDIRECTIONAL SPEED TEST (TOP 8 FINALISTS ONLY, ~2.5s) ====================
async def measure_edge_download_mbps(ip: str, byte_count: int = 1048576, timeout_sec: float = 3.0) -> float:
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip.strip("[]"), 443, ssl=ssl_ctx, server_hostname="speed.cloudflare.com"),
            timeout=timeout_sec,
        )
        req = (
            f"GET /__down?bytes={byte_count} HTTP/1.1\r\n"
            "Host: speed.cloudflare.com\r\n"
            "User-Agent: Mozilla/5.0 Chrome/131.0.0.0\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(req)
        await asyncio.wait_for(writer.drain(), timeout=timeout_sec)
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout_sec)
        t0 = time.perf_counter()
        total = 0
        while total < byte_count:
            chunk = await asyncio.wait_for(reader.read(65536), timeout=timeout_sec)
            if not chunk:
                break
            total += len(chunk)
        elapsed = max(0.01, time.perf_counter() - t0)
        return round((total * 8.0) / (elapsed * 1_000_000.0), 2)
    except Exception:
        return 0.0
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def measure_edge_upload_mbps(ip: str, byte_count: int = 262144, timeout_sec: float = 3.0) -> float:
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip.strip("[]"), 443, ssl=ssl_ctx, server_hostname="speed.cloudflare.com"),
            timeout=timeout_sec,
        )
        body = b"0" * byte_count
        req = (
            f"POST /__up HTTP/1.1\r\n"
            f"Host: speed.cloudflare.com\r\n"
            f"User-Agent: Mozilla/5.0 Chrome/131.0.0.0\r\n"
            f"Content-Length: {byte_count}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        t0 = time.perf_counter()
        writer.write(req)
        writer.write(body)
        await asyncio.wait_for(writer.drain(), timeout=timeout_sec)
        await asyncio.wait_for(reader.read(256), timeout=timeout_sec)
        elapsed = max(0.01, time.perf_counter() - t0)
        return round((byte_count * 8.0) / (elapsed * 1_000_000.0), 2)
    except Exception:
        return 0.0
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def run_turbo_funnel_scan(
    cand_map: dict[str, str],
    max_trace: int = 24,
    max_speed: int = 8,
) -> tuple[list[dict[str, Any]], int]:
    """
    CloudflareST-Inspired 3-Stage High-Speed Funnel Scanner:
      Stage 1: 120x concurrent TCP SYN probe (1.1s) on ALL candidates -> drops dead/slow IPs in ~1.5s!
      Stage 2: 36x concurrent 2-sample TLS `/cdn-cgi/trace` on top survivors -> verifies Edge + Colo + Jitter in ~2s!
      Stage 3: 4x concurrent 1MB DL + 256KB UL ONLY on Top 8 finalists -> avoids rate-limits, finishes in ~2.5s!
    Returns `(sorted_valid_ips, total_probed_count)`.
    """
    items = list(cand_map.items())
    total_probed = len(items)
    if not items:
        return [], 0

    # Stage 1: Fast TCP Sweep (120 concurrent)
    sem1 = asyncio.Semaphore(120)
    async def _s1(ip_s: str, src: str):
        async with sem1:
            rtt = await fast_tcp_probe(ip_s, 443, timeout_sec=1.1)
            return (ip_s, src, rtt) if rtt is not None else None

    s1_raw = await asyncio.gather(*(_s1(ip_s, src) for ip_s, src in items))
    s1_ok = [x for x in s1_raw if x is not None]
    # Keep Tier-1 Iran IPs prioritized + fastest TCP survivors
    s1_ok.sort(key=lambda x: (-source_tier_rank(x[1]), x[2]))
    stage2_targets = s1_ok[:max_trace]

    # Stage 2: TLS + Trace + Jitter (36 concurrent)
    sem2 = asyncio.Semaphore(36)
    async def _s2(ip_s: str, src: str):
        async with sem2:
            res = await verify_cf_trace_tls(ip_s, 443, timeout_sec=1.8)
            if res:
                res["source"] = src
            return res

    s2_raw = await asyncio.gather(*(_s2(ip_s, src) for ip_s, src, _ in stage2_targets))
    s2_ok = [x for x in s2_raw if x is not None]
    if not s2_ok:
        return [], total_probed

    s2_ok.sort(key=lambda x: (source_tier_rank(x.get("source", "")), x["score"], -(x["latency_ms"] or 999)), reverse=True)

    # Stage 3: Focused Bidirectional Bandwidth Benchmark (4 concurrent on Top 8 finalists ONLY!)
    finalists = s2_ok[:max_speed]
    sem3 = asyncio.Semaphore(4)
    async def _s3(it: dict[str, Any]):
        async with sem3:
            dl, ul = await asyncio.gather(
                measure_edge_download_mbps(it["ip"], byte_count=1048576, timeout_sec=3.0),
                measure_edge_upload_mbps(it["ip"], byte_count=262144, timeout_sec=3.0),
            )
            it["speed_mbps"] = dl
            it["upload_mbps"] = ul
            dl_b = min(25.0, dl * 0.55)
            ul_b = min(25.0, ul * 1.0)
            it["score"] = round(min(100.0, it["score"] * 0.65 + dl_b + ul_b), 2)
            return it

    await asyncio.gather(*(_s3(it) for it in finalists))

    # Re-sort with Tier priority + measured DL/UL speed + low latency
    s2_ok.sort(
        key=lambda x: (
            source_tier_rank(x.get("source", "")),
            1 if (x.get("speed_mbps", 0) >= 1.5 and x.get("upload_mbps", 0) >= 0.5) else 0,
            x["score"],
            -(x["latency_ms"] or 9999),
        ),
        reverse=True,
    )
    return s2_ok[:25], total_probed


async def verify_cloudflare_edge_ip(ip: str, port: int = 443, timeout_sec: float = 2.0) -> dict[str, Any] | None:
    """Single-IP verifier wrapper (backward compat)."""
    res = await verify_cf_trace_tls(ip, port, timeout_sec=timeout_sec)
    if not res:
        return None
    dl, ul = await asyncio.gather(
        measure_edge_download_mbps(res["ip"], byte_count=524288, timeout_sec=2.5),
        measure_edge_upload_mbps(res["ip"], byte_count=131072, timeout_sec=2.5),
    )
    res["speed_mbps"] = dl
    res["upload_mbps"] = ul
    return res


async def probe_proxy_ip(host_port: str, timeout_sec: float = 2.0) -> dict[str, Any] | None:
    s = host_port.strip()
    if not s:
        return None
    host, port = s, 443
    if ":" in s and not s.startswith("["):
        parts = s.rsplit(":", 1)
        if parts[1].isdigit():
            host, port = parts[0], int(parts[1])
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    writer = None
    try:
        t0 = time.perf_counter()
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ssl_ctx, server_hostname=host),
            timeout=timeout_sec,
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {"proxy_ip": s, "latency_ms": ms, "ok": True, "tested_at": datetime.now(timezone.utc).isoformat()}
    except Exception:
        return None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
