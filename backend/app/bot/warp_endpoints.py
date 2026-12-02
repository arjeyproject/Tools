"""V8.0 — official-subnet endpoint engine (replaces scan-derived delivery).

Why this module exists (senior-network-engineer directive, 2026-12-02):
  * The Hong Kong server has no Iranian vantage point — scanned endpoints
    (8.34.x.x / 8.39.x.x on port 2408) answered the SCANNER but are dead for
    MCI/MTN/Rightel users behind DPI. Endpoint testing belongs to the user's
    phone (v2rayNG observatory + leastPing), not to the bot.
  * Delivery therefore uses ONLY the official, stable Cloudflare WARP relay
    families with NON-STANDARD ports:

      IPv4 /24s : 162.159.192.0/24 · 162.159.193.0/24 · 162.159.195.0/24
                  188.114.96.0/24 · 188.114.97.0/24 · 188.114.98.0/24
                  188.114.99.0/24
      IPv6 /48s : 2606:4700:d0::/48 · 2606:4700:d1::/48
                  (engage-pattern interface IDs: a29f:c0xx / a29f:c1xx)
      Ports     : the 52 documented WARP UDP ports — 2408 is NEVER generated
                  (max-one-2408 rule satisfied at zero).

  * Crowdsourced ISP learning: endpoints that real users marked ✅ for an
    operator (mci/mtn/mkh/modem) are delivered FIRST to the next user of the
    same operator (see bot.py feedback callbacks writing warp_ep_scores).
"""
from __future__ import annotations

import random
import re

ENDPOINT_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-fA-F:]{2,45}\]):(\d{1,5})$")

V4_SUBNETS = (
    "162.159.192.0/24",
    "162.159.193.0/24",
    "162.159.195.0/24",
    "188.114.96.0/24",
    "188.114.97.0/24",
    "188.114.98.0/24",
    "188.114.99.0/24",
)

V6_PREFIXES = (
    "2606:4700:d0::/48",
    "2606:4700:d1::/48",
)

# Official WARP UDP port matrix (warp-scout documented list, 2408 excluded —
# DPI everywhere already fingerprints the stock port).
NONSTD_PORTS = (
    500, 854, 859, 864, 878, 880, 890, 891, 894, 903, 908, 928, 934, 939, 942,
    943, 945, 946, 955, 968, 987, 988, 1002, 1010, 1014, 1018, 1070, 1074,
    1180, 1387, 1701, 1843, 2371, 2506, 3138, 3476, 3581, 3854, 4177, 4198,
    4233, 4500, 5279, 5956, 7103, 7152, 7156, 7281, 7559, 8319, 8742, 8854,
    8886,
)

ISP_KEYS = ("mci", "mtn", "mkh", "modem", "auto")


def is_valid_endpoint(ep: str) -> bool:
    """Strict IP:Port / [v6]:Port validation — hostnames and junk never pass."""
    m = ENDPOINT_RE.match((ep or "").strip())
    if not m:
        return False
    host, port = m.group(1), int(m.group(2))
    if not (1 <= port <= 65535):
        return False
    try:
        import ipaddress as _ip
        if ":" in host or host.startswith("["):
            _ip.ip_address(host.strip("[]"))
        else:
            parts = host.split(".")
            if len(parts) != 4 or any(not (0 <= int(p) <= 255) for p in parts):
                return False
    except Exception:
        return False
    return True


_NET_CACHE: dict = {}


def _network(cidr: str):
    import ipaddress
    if cidr not in _NET_CACHE:
        _NET_CACHE[cidr] = ipaddress.ip_network(cidr)
    return _NET_CACHE[cidr]


def gen_v4_host(subnet_cidr: str) -> str:
    """A random relay address inside an official /24 (octets 1-254; intra-/24
    behaviour is identical — warp-scout EndpointPool observation)."""
    net = _network(subnet_cidr)
    octets = str(net.network_address).split(".")
    return f"{octets[0]}.{octets[1]}.{octets[2]}.{random.randint(1, 254)}"


def gen_v6_endpoint(prefix_cidr: str, port: int) -> str:
    """engage-pattern IPv6 relay: 2606:4700:d0::a29f:c0xx (d0) / d1::a29f:c1xx
    (d1) — the documented anycast layout, xx randomised."""
    prefix = prefix_cidr.split("::")[0]          # 2606:4700:d0
    tail = "c0" if prefix.endswith("d0") else "c1"
    xx = f"{random.randint(0, 255):02x}"
    return f"[{prefix}::a29f:{tail}{xx}]:{port}"


def gen_v4_endpoint(subnet_cidr: str, port: int) -> str:
    return f"{gen_v4_host(subnet_cidr)}:{port}"


def _scored_endpoints(scores: dict | None, isp: str) -> list[str]:
    """Endpoints the same operator's users voted ✅, best-first (ok-bad desc)."""
    if not scores:
        return []
    bucket = scores.get(isp) or {}
    ranked = sorted(
        bucket.items(),
        key=lambda kv: (int((kv[1] or {}).get("ok") or 0) - int((kv[1] or {}).get("bad") or 0),
                        int((kv[1] or {}).get("ok") or 0)),
        reverse=True,
    )
    out = []
    for ep, v in ranked:
        if int((v or {}).get("ok") or 0) <= int((v or {}).get("bad") or 0):
            continue
        if is_valid_endpoint(ep):
            out.append(ep)
    return out


def pick_diverse(family: int, count: int, exclude: set[str] | None = None,
                 prefer: list[str] | None = None) -> list[str]:
    """A diverse endpoint set for one family.

    Order: proven/preferred endpoints first, then fresh random relays spread
    across official subnets with UNIQUE ports inside the set (subnet×port
    diversity — at most one relay per port, subnets round-robin)."""
    count = max(0, count)
    exclude = set(exclude or ())
    out: list[str] = []

    for ep in (prefer or []):
        ep = (ep or "").strip()
        if len(out) >= count:
            break
        if ep in exclude or ep in out or not is_valid_endpoint(ep):
            continue
        out.append(ep)

    subnets = list(V4_SUBNETS if family == 4 else V6_PREFIXES)
    ports = list(NONSTD_PORTS)
    random.shuffle(subnets)
    random.shuffle(ports)
    guard = 0
    while len(out) < count and guard < count * 60:
        guard += 1
        j = len(out)
        subnet = subnets[j % len(subnets)]          # subnets round-robin
        port = ports[j % len(ports)]                # ports unique inside the set
        ep = (gen_v4_endpoint(subnet, port) if family == 4
              else gen_v6_endpoint(subnet, port))
        if ep in exclude or ep in out:
            continue
        out.append(ep)
    return out[:count]


def pick_set(scores: dict | None = None, isp: str = "auto",
             n_v4: int = 10, n_v6: int = 4,
             exclude: set[str] | None = None,
             manual_v4: list[str] | None = None,
             manual_v6: list[str] | None = None) -> dict:
    """The full delivery set: 10 IPv4 + 4 IPv6 official relays.

    `scores` is the hub-store warp_ep_scores map; `manual_*` are admin-pinned
    clean relays — both are served ahead of fresh randoms."""
    isp = isp if isp in ISP_KEYS else "auto"
    proven = _scored_endpoints(scores, isp)
    if isp != "auto":
        # auto users also benefit from every operator's proven relays
        for op, bucket in (scores or {}).items():
            if op in ("mci", "mtn", "mkh", "modem"):
                for ep, v in (bucket or {}).items():
                    if int((v or {}).get("ok") or 0) >= 2 and int((v or {}).get("bad") or 0) == 0:
                        if ep not in proven:
                            proven.append(ep)
    prefer_v4 = list(dict.fromkeys((manual_v4 or []) + proven))
    prefer_v6 = list(dict.fromkeys((manual_v6 or []) + proven))
    return {
        "v4": pick_diverse(4, n_v4, exclude=exclude, prefer=prefer_v4),
        "v6": pick_diverse(6, n_v6, exclude=exclude, prefer=[
            ep for ep in prefer_v6 if ep.startswith("[")]),
    }


def record_feedback(scores: dict, isp: str, endpoint: str, ok: bool) -> None:
    """Crowdsourced ISP pool update (mutates the store dict in place)."""
    isp = isp if isp in ISP_KEYS else "auto"
    bucket = scores.setdefault(isp, {}).setdefault(endpoint, {"ok": 0, "bad": 0})
    bucket["ok"] = int(bucket.get("ok") or 0) + (1 if ok else 0)
    bucket["bad"] = int(bucket.get("bad") or 0) + (0 if ok else 1)
