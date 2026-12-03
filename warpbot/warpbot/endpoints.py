"""Official Cloudflare WARP ranges, ports and candidate generators."""
from __future__ import annotations

import ipaddress
import random

# Official WARP IPv4 subnets (anycast — every address terminates at CF edge).
WARP_V4_SUBNETS: list[str] = [
    "162.159.192.0/24",
    "162.159.193.0/24",
    "162.159.195.0/24",
    "188.114.96.0/24",
    "188.114.97.0/24",
    "188.114.98.0/24",
    "188.114.99.0/24",
]

# Official WARP IPv6 prefixes (anycast /48s).
WARP_V6_PREFIXES: list[str] = [
    "2606:4700:d0::/48",
    "2606:4700:d1::/48",
]

# Official + non-standard WARP UDP ports (anti port-filter diversity).
WARP_PORTS: list[int] = [
    500, 854, 859, 864, 878, 880, 890, 891, 894, 903, 908, 928, 934, 939,
    942, 943, 945, 946, 955, 968, 987, 988, 1002, 1010, 1014, 1018, 1070,
    1074, 1180, 1387, 1701, 1843, 2371, 2408, 2506, 3138, 3476, 3581, 3854,
    4177, 4198, 4233, 4500, 5279, 5956, 7103, 7152, 7156, 7281, 7559, 8319,
    8742, 8854, 8886,
]

# Well-known bootstrap endpoints — used only to seed an empty pool at startup.
SEED_ENDPOINTS_V4: list[tuple[str, int]] = [
    ("162.159.192.1", 2408),
    ("162.159.193.10", 500),
    ("162.159.195.1", 1701),
    ("188.114.96.1", 2408),
    ("188.114.97.1", 500),
    ("188.114.98.1", 4500),
    ("188.114.99.1", 894),
]

SEED_ENDPOINTS_V6: list[tuple[str, int]] = [
    ("2606:4700:d0::a29f:c001", 2408),   # engage.cloudflareclient.com AAAA
    ("2606:4700:d1::a29f:c101", 2408),
    ("2606:4700:d0::a29f:c005", 854),
    ("2606:4700:d1::a29f:c10a", 908),
]

_V4_NETS = [ipaddress.ip_network(s) for s in WARP_V4_SUBNETS]
_V6_NETS = [ipaddress.ip_network(s) for s in WARP_V6_PREFIXES]


def random_v4_candidate(rng: random.Random | None = None) -> tuple[str, int]:
    """Random (host, port) inside the official IPv4 subnets."""
    rng = rng or random
    net = rng.choice(_V4_NETS)
    host = str(net.network_address + rng.randrange(net.num_addresses))
    return host, rng.choice(WARP_PORTS)


def random_v6_candidate(rng: random.Random | None = None) -> tuple[str, int]:
    """Random (host, port) inside the official IPv6 prefixes.

    The /48 prefixes are far too large to enumerate; we sample a random /64
    within the prefix and a random interface identifier inside it, which is
    the standard approach for anycast probing of CF v6 ranges.
    """
    rng = rng or random
    net = rng.choice(_V6_NETS)
    base = int(net.network_address)              # 48 bits set
    # random next 16 bits (subnet within /48) + random 64-bit interface id
    subnet = rng.getrandbits(16) << 64
    iface = rng.getrandbits(64)
    host = str(ipaddress.IPv6Address(base | subnet | iface))
    return host, rng.choice(WARP_PORTS)


def is_in_warp_v4(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv4Address) and any(ip in n for n in _V4_NETS)


def is_in_warp_v6(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv6Address) and any(ip in n for n in _V6_NETS)


def v4_subnet_of(host: str) -> str:
    """/24 key for diversity-aware selection."""
    return ".".join(host.split(".")[:3])


def v6_subnet_of(host: str) -> str:
    """/64 key for diversity-aware selection."""
    ip = ipaddress.IPv6Address(host)
    return str(ipaddress.IPv6Network(f"{ip}/64", strict=False).network_address)


def is_valid_endpoint(host: str, port: int) -> bool:
    """Strict validation: real IP (v4 or v6) + sane UDP port."""
    if not (1 <= int(port) <= 65535):
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
