"""v2rayNG wireguard:// URI builder.

Output format (exact):

  wireguard://<url_encoded_priv>@<host>:<port>
      ?address=<v4>/32,<v6>/128
      &reserved=<b1>,<b2>,<b3>
      &publickey=<url_encoded_peer_pub>
      &mtu=1280
      &wnoise=<quic|random>
      &wnoisecount=10-15
      &wnoisedelay=10-16
      &wpayloadsize=1-8
      #<remark>

IPv6 endpoints are bracketed per RFC 3986 (`@[2001:db8::1]:2408`) as required
by the v2rayNG parser. The private key and peer public key are percent-encoded
with safe="" ("/" and "+" are illegal raw in a URI). Commas / slashes / colons
inside query values stay raw exactly as v2rayNG's own generator emits them.

The `dns` parameter is intentionally NOT emitted (removed per spec).
MTU is fixed at 1280.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from .endpoints import is_valid_endpoint

MTU = 1280

# Tested anti-DPI noise matrix — rotated between configs for max ISP coverage.
NOISE_PROFILES: list[dict] = [
    {"wnoise": "quic",   "wnoisecount": "10-15", "wnoisedelay": "10-16", "wpayloadsize": "1-8"},
    {"wnoise": "random", "wnoisecount": "10-15", "wnoisedelay": "10-16", "wpayloadsize": "1-8"},
    {"wnoise": "quic",   "wnoisecount": "10-15", "wnoisedelay": "12-16", "wpayloadsize": "1-8"},
    {"wnoise": "random", "wnoisecount": "12-15", "wnoisedelay": "10-14", "wpayloadsize": "1-8"},
]


@dataclass
class WgUriParts:
    host: str
    port: int
    family: str          # 'v4' | 'v6'
    rtt_ms: float | None
    index: int
    noise: dict


def remark_of(parts: WgUriParts, brand: str) -> str:
    ping = f"{int(parts.rtt_ms)}ms" if parts.rtt_ms and parts.rtt_ms > 0 else "auto"
    fam = "IPv4" if parts.family == "v4" else "IPv6"
    return f"{brand}-{parts.index}-{fam}-{ping}"


def build_uri(*, private_key_b64: str, peer_pubkey_b64: str, reserved: tuple[int, int, int] | str,
              host: str, port: int, addr_v4: str, addr_v6: str,
              family: str, rtt_ms: float | None = None, index: int = 1,
              noise: dict | None = None, brand: str = "WARP") -> str:
    """Build one production wireguard:// URI for v2rayNG.

    reserved accepts "142,35,219" or a tuple/list of 3 ints.
    """
    if not is_valid_endpoint(host, port):
        raise ValueError(f"invalid endpoint {host}:{port}")
    if isinstance(reserved, str):
        bits = tuple(int(x) for x in reserved.split(","))
    else:
        bits = tuple(int(x) for x in reserved)
    if len(bits) != 3 or any(b < 0 or b > 255 for b in bits):
        raise ValueError(f"invalid reserved value: {reserved}")
    if bits == (0, 0, 0):
        raise ValueError("reserved 0,0,0 is forbidden — client_id must be real")

    host_disp = f"[{host}]" if family == "v6" else host
    noise = noise or NOISE_PROFILES[(index - 1) % len(NOISE_PROFILES)]
    parts = WgUriParts(host=host, port=port, family=family, rtt_ms=rtt_ms,
                       index=index, noise=noise)

    query_parts = [
        f"address={addr_v4}/32,{addr_v6}/128",
        f"reserved={bits[0]},{bits[1]},{bits[2]}",
        f"publickey={quote(peer_pubkey_b64, safe='')}",
        f"mtu={MTU}",
        f"wnoise={noise['wnoise']}",
        f"wnoisecount={noise['wnoisecount']}",
        f"wnoisedelay={noise['wnoisedelay']}",
        f"wpayloadsize={noise['wpayloadsize']}",
    ]
    remark = quote(remark_of(parts, brand), safe="")
    return (
        f"wireguard://{quote(private_key_b64, safe='')}@{host_disp}:{port}"
        f"?{'&'.join(query_parts)}#{remark}"
    )
