"""V8.0 — one-click SELF-SCANNING Xray JSON for v2rayNG (WARP + UDP noise).

The phone, not the Hong Kong server, is the vantage point. The delivered
file makes v2rayNG probe all 14 WireGuard outbounds itself (observatory →
leastPing balancer) and automatically switch to the best one — while every
WireGuard handshake is wrapped in randomised UDP noise (freedom `noise`
outbounds via sockopt.dialerProxy) so Iranian DPI cannot fingerprint the
WireGuard initiation.

Structure (senior-engineer directive, 2026-12-02):
  * 1 socks inbound 127.0.0.1:10808 (udp, sniffing http/tls/quic)
  * 2 freedom noise outbounds: warp-noise-rand (10-20B / 10-16ms)
                              + warp-noise-heavy (20-40B / 10-20ms)
  * 14 wireguard outbounds: wg-v4-1..10 + wg-v6-1..4 — ONE real pooled
    account (real key, REAL reserved client_id array), both v4/32 + v6/128
    addresses, mtu 1280 fixed, every outbound on a different official
    Cloudflare relay (subnet × port diversity, no 2408) chained to a noise
    profile through streamSettings.sockopt.dialerProxy
  * observatory: subjectSelector ["wg-"], probeURL gstatic generate_204,
    probeInterval 2m, enableConcurrency
  * routing: geoip:private → direct, everything else → balancer
    warp-balancer (selector ["wg-"], strategy leastPing,
    fallbackTag wg-v4-1 so traffic flows before the first probe finishes)
"""
from __future__ import annotations

import json
from typing import Any

from app.bot.warp_builder import format_endpoint_hostport, split_endpoint
from app.bot.warp_endpoints import is_valid_endpoint

PROBE_URL = "https://www.gstatic.com/generate_204"
WG_MTU = 1280
WG_KEEPALIVE = 15
SOCKS_PORT = 10808
FILE_NAME = "WARP_AutoScan_v2rayNG.json"

# NOTE: Xray-core >= v25 migrated the freedom noise feature from the old
# single-object `noise` to the repeated `noises` ARRAY — verified live with
# xray 26.11.9 ("The feature noise = { ... } has been removed and migrated
# to noises = [ { ... } ]"). v2rayNG's latest WARP template uses the same.
NOISE_OUTBOUNDS = [
    {
        "tag": "warp-noise-rand",
        "protocol": "freedom",
        "settings": {
            "domainStrategy": "AsIs",
            "userLevel": 0,
            "noises": [{"type": "rand", "packet": "10-20", "delay": "10-16"}],
        },
    },
    {
        "tag": "warp-noise-heavy",
        "protocol": "freedom",
        "settings": {
            "domainStrategy": "AsIs",
            "userLevel": 0,
            "noises": [{"type": "rand", "packet": "20-40", "delay": "10-20"}],
        },
    },
]


def _wg_outbound(tag: str, endpoint: str, reg, noise_tag: str) -> dict[str, Any]:
    host, port = split_endpoint(endpoint)
    return {
        "tag": tag,
        "protocol": "wireguard",
        "settings": {
            "secretKey": reg.private_key,
            "address": [reg.ipv4, reg.ipv6] if reg.ipv6 else [reg.ipv4],
            "mtu": WG_MTU,
            "peers": [{
                "publicKey": reg.peer_public_key,
                "endpoint": format_endpoint_hostport(host, port),
                "allowedIps": ["0.0.0.0/0", "::/0"],
                "reserved": list(reg.reserved or [0, 0, 0]),
                "keepAlive": WG_KEEPALIVE,
            }],
        },
        "streamSettings": {"sockopt": {"dialerProxy": noise_tag}},
    }


def build_autoscan_config(reg, eps_v4: list[str], eps_v6: list[str]) -> dict[str, Any]:
    """Full Xray config dict. `reg` is a WarpRegistration from a REAL pooled
    account; eps_v4/eps_v6 come from warp_endpoints.pick_set (official
    subnets × non-standard ports, ISP-proven relays first)."""
    v4 = [ep for ep in eps_v4 if ep and is_valid_endpoint(ep)][:10]
    v6 = [ep for ep in eps_v6 if ep and is_valid_endpoint(ep)][:4]
    if not v4:
        raise ValueError("no valid IPv4 endpoints supplied")

    outbounds: list[dict[str, Any]] = list(NOISE_OUTBOUNDS)
    for i, ep in enumerate(v4, 1):
        # alternate the two noise profiles so DPI never sees one pattern
        noise = "warp-noise-rand" if i % 2 == 1 else "warp-noise-heavy"
        outbounds.append(_wg_outbound(f"wg-v4-{i}", ep, reg, noise))
    for i, ep in enumerate(v6, 1):
        noise = "warp-noise-heavy" if i % 2 == 0 else "warp-noise-rand"
        outbounds.append(_wg_outbound(f"wg-v6-{i}", ep, reg, noise))
    outbounds.append({"tag": "direct", "protocol": "freedom",
                      "settings": {"domainStrategy": "AsIs"}})

    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{
            "tag": "socks-in",
            "listen": "127.0.0.1",
            "port": SOCKS_PORT,
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": True, "userLevel": 0},
            "sniffing": {
                "enabled": True,
                "destOverride": ["http", "tls", "quic"],
                "routeOnly": False,
            },
        }],
        "outbounds": outbounds,
        "observatory": {
            "subjectSelector": ["wg-"],
            "probeUrl": PROBE_URL,
            "probeInterval": "2m",
            "enableConcurrency": True,
        },
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [
                {"type": "field", "ip": ["geoip:private"], "outboundTag": "direct"},
                {"type": "field", "network": "tcp,udp", "balancerTag": "warp-balancer"},
            ],
            "balancers": [{
                "tag": "warp-balancer",
                "selector": ["wg-"],
                "strategy": {"type": "leastPing"},
                "fallbackTag": "wg-v4-1",
            }],
        },
    }


def autoscan_file_bytes(config: dict[str, Any]) -> bytes:
    """Pretty-printed JSON file bytes for the Telegram document delivery."""
    return json.dumps(config, indent=2, ensure_ascii=False).encode("utf-8")


def summarize(config: dict[str, Any]) -> dict[str, Any]:
    """Sanitised structure summary for logs / admin (secretKey censored)."""
    wg = [o for o in config["outbounds"] if o.get("protocol") == "wireguard"]
    sample = json.loads(json.dumps(wg[0]))
    sample["settings"]["secretKey"] = "***"
    return {
        "inbounds": len(config["inbounds"]),
        "outbounds": len(config["outbounds"]),
        "wg_outbounds": len(wg),
        "tags": [o["tag"] for o in config["outbounds"]],
        "dialerProxy_map": {o["tag"]: o["streamSettings"]["sockopt"]["dialerProxy"] for o in wg},
        "reserved": wg[0]["settings"]["peers"][0]["reserved"],
        "mtu": wg[0]["settings"]["mtu"],
        "balancer": config["routing"]["balancers"][0],
        "observatory": config["observatory"],
        "sample_wg_outbound": sample,
    }
