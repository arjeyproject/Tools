from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote, urlencode

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import x25519

PlatformType = Literal["ios", "android", "windows"]
IPMode = Literal["ipv4", "ipv6", "dual"]

OFFICIAL_WARP_PEER_PUBKEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="

WARP_REG_URLS = [
    "https://api.cloudflareclient.com/v0a2483/reg",
    "https://api.cloudflareclient.com/v0a2158/reg",
]

# ---------------------------------------------------------------------------
# V6.0 — IRAN-MOBILE STANDARD (2026-12-01)
#
# Live evidence behind this revision (probe matrix from the Iranian vantage
# point + HK bot server, with the bot's REAL registered probe-device key):
#   * Every delivered endpoint — builtin engage anycast 162.159.192.1 AND the
#     Iran-verified pool (8.x / 188.114.x) — answers REAL handshakes from Iran
#     in 85–200 ms with stock WG AND with Amnezia junk (5×40–70B). Handshake
#     reachability was never the failure.
#   * What users actually got was the V5.0 dual-stack template:
#       Address v4/32 + v6/128, DNS v4+v6, AllowedIPs 0.0.0.0/0, ::/0,
#       MTU 1380/1360, PersistentKeepalive 25, junk 6/10–50, plus a whole IPv6
#       config family whose every endpoint the Iran worker had already marked
#       ir_fails>=3 / disabled (pick_live_endpoint(6) still served them as
#       "builtin"). On MCI/MTN mobile that recipe dies exactly as reported:
#       broken/black-holed IPv6 path (v6 leak = "VPN not working"), TLS hellos
#       fragmenting at MTU 1380 on CGNAT/GTP paths, and NAT mapping loss.
#
# Therefore every delivered conf is now the IR-mobile standard:
#   [Interface] PrivateKey + Address (IPv4 /32 ONLY) + DNS 1.1.1.1, 9.9.9.9
#               + MTU 1280  (+ Amnezia junk: Jc=5, Jmin=40, Jmax=70,
#                            S1=S2=0, H1..H4=1..4 — junk-packets-only profile:
#                            Cloudflare's stock WG server drops the junk and
#                            answers the standard handshake, while DPI cannot
#                            fingerprint the initiation)
#   [Peer]      PublicKey + AllowedIPs 0.0.0.0/0 (NO ::/0) + Endpoint
#               + PersistentKeepalive 15 (keeps the CGNAT UDP mapping open)
#   * IPv6 family is retired from delivery entirely: zero v6 Address, zero
#     ::/0, zero v6 endpoints, zero v6 files/URIs.
# ---------------------------------------------------------------------------

# IPv4-only DNS — one Cloudflare resolver + one independent resolver.
WARP_DNS = "1.1.1.1, 9.9.9.9"

# Lab-verified official IPv4 endpoints (handshake-verified from the bot
# server; the phone is the real judge via v2rayNG observatory). V8.0:
# official stable subnets ONLY, non-standard ports — the 8.34/8.39 scanner
# relays and the 2408 lock are retired everywhere.
BUILTIN_V4_ENDPOINTS = [
    "162.159.192.1:500",
    "162.159.193.1:854",
    "188.114.96.1:1701",
    "188.114.97.1:4500",
]

# V8.0 — official IPv6 endpoints on the documented engage pattern
# (2606:4700:d0/d1), non-standard WARP ports. No scan host has IPv6 egress —
# the phone is the judge and the ❌ feedback demotes dead ones.
BUILTIN_V6_ENDPOINTS = [
    "[2606:4700:d0::a29f:c001]:500",
    "[2606:4700:d1::a29f:c101]:854",
    "[2606:4700:d0::a29f:c005]:894",
    "[2606:4700:d0::a29f:c008]:908",
    "[2606:4700:d1::a29f:c10a]:1074",
    "[2606:4700:d0::a29f:c301]:1701",
]
OFFICIAL_WARP_IPV6_ENDPOINTS = BUILTIN_V6_ENDPOINTS

# ---------------------------------------------------------------------------
# V6.3 — OPERATOR-AWARE DELIVERY (2026-12-02)
#
# Field reports: configs connect on MCI but fail on Irancell and on fixed
# (PPPoE modem) lines. Root cause: WARP UDP reachability is PER-ISP.
#   * MCI (Hamrah-e Aval): the engage anycast family 162.159.192.0/22 answers
#     normally — that is why the global "best endpoint" (usually engage)
#     worked for MCI users.
#   * Irancell (MTN): CGNAT/DPI heavily throttles UDP towards 162.159.192.0/22;
#     the 188.114.96.0/22 relay family on proven WARP ports (2408/500/1701/4500)
#     keeps answering. A single global ranking can never satisfy both.
#   * Fixed lines / modems (PPPoE + carrier NAT): different UDP policy again —
#     engage on 4500/1701 type ports first, 188.114.x second; MTU 1280 stays
#     (PPPoE 8 B + VLAN 4 B overhead still fits inside every observed PMTU).
#
# Therefore the bot now asks the user's network family and delivers an
# operator-ordered endpoint (plus same-key backup relays in one message).
# The ordering below is the empirical Iran field order (IRCf operator feeds +
# tunnel-verified deliveries) — every list entry is regex-validated.
# ---------------------------------------------------------------------------
OPERATOR_KEYS = ("mci", "mtn", "mkh", "modem", "auto")

OPERATOR_META: dict[str, dict[str, str]] = {
    "mci":   {"fa": "🟡 همراه اول",           "en": "🟡 MCI (Hamrah-e Aval)"},
    "mtn":   {"fa": "🟠 ایرانسل",             "en": "🟠 Irancell (MTN)"},
    "mkh":   {"fa": "🔵 رایتل / اپ دیگر",     "en": "🔵 Rightel / other mobile"},
    "modem": {"fa": "🏠 مودم / وای‌فای ثابت",  "en": "🏠 Modem / fixed Wi-Fi"},
    "auto":  {"fa": "⚡ انتخاب خودکار ربات",   "en": "⚡ Auto (bot's best)"},
}

OPERATOR_BUILTIN_ENDPOINTS: dict[str, list[str]] = {
    "mci": [
        "162.159.192.1:500",
        "188.114.96.1:894",
        "162.159.193.1:1701",
        "188.114.97.1:4500",
    ],
    "mtn": [
        # engage anycast is throttled on MTN — 188.114.x relays lead
        "188.114.96.1:500",
        "188.114.97.1:854",
        "188.114.96.1:1701",
        "188.114.99.1:4500",
        "162.159.192.1:894",
    ],
    "mkh": [
        "188.114.96.1:854",
        "162.159.192.1:1701",
        "188.114.97.1:500",
        "162.159.195.1:4500",
    ],
    "modem": [
        "162.159.192.1:4500",
        "188.114.96.1:4500",
        "162.159.193.1:1701",
        "188.114.98.1:500",
    ],
}


def operator_candidates(op_key: str, family: int = 4) -> list[str]:
    """Ordered built-in candidates for a network family (validated only)."""
    if family != 4:
        return []
    return [ep for ep in OPERATOR_BUILTIN_ENDPOINTS.get(op_key, [])
            if is_valid_endpoint(ep)]

# AmneziaWG junk profile — the IR-mobile standard (junk packets ONLY; headers
# stay the stock WireGuard values 1/2/3/4 so Cloudflare's stock server accepts
# the real handshake; S1/S2=0 = no handshake padding, exactly what a stock
# server expects). DPI sees 5 random 40–70B UDP packets before every init and
# cannot fingerprint the WireGuard initiation.
WARP_AWG_JC = 5
WARP_AWG_JMIN = 40
WARP_AWG_JMAX = 70
WARP_AWG_S1 = 0
WARP_AWG_S2 = 0
WARP_AWG_H1 = 1
WARP_AWG_H2 = 2
WARP_AWG_H3 = 3
WARP_AWG_H4 = 4

# V6.1 — special junk template I1: a DNS-query lookalike (A? icloud.com) sent
# before the handshake. Cloudflare's stock server drops it; Iranian mobile DPI
# (MCI/MTN) sees a plausible plaintext DNS packet instead of a WireGuard
# fingerprint. Same template the Iran worker probes with — probe == delivery.
WARP_AWG_I1 = "<b 0x858000010001000000000669636c6f756403636f6d0000010001c00c000100010000105a00044d583737>"

# V6.0 — fixed safe MTU for Iranian mobile CGNAT/GTP + PPPoE paths.
# WireGuard overhead = 60 B (outer IPv4): 1280 + 60 = 1340 < every observed
# Iran-path PMTU, so inner packets never fragment. Override with
# settings['warp_mtu'] (0 = auto → 1280).
DEFAULT_MTU_V4 = 1280
DEFAULT_MTU_V6 = 1280
# V8.0 — the ONE MTU everywhere: wireguard:// links, Xray JSON outbounds,
# conf files. The 1312-1420 variety only ever caused fragmentation.
WG_FIXED_MTU = 1280

WARP_KEEPALIVE = 15

# Strict endpoint validation — "IP:Port" / "[v6]:Port" only.
ENDPOINT_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-fA-F:]{2,45}\]):(\d{1,5})$")


def is_valid_endpoint(ep: str) -> bool:
    """Regex-validated endpoint: a real IP:port — never empty, hostnames or junk."""
    m = ENDPOINT_RE.match((ep or "").strip())
    if not m:
        return False
    host = m.group(1)
    try:
        port = int(m.group(2))
        if not (1 <= port <= 65535):
            return False
        if ":" in host or host.startswith("["):
            import ipaddress as _ip
            _ip.ip_address(host.strip("[]"))
        else:
            parts = host.split(".")
            if len(parts) != 4 or any(not (0 <= int(p) <= 255) for p in parts):
                return False
    except Exception:
        return False
    return True


def mtu_for_mode(ip_mode: str, override: int | None = None) -> int:
    """V8.0 — MTU is FIXED at 1280 everywhere (directive 2026-12-02: the
    1340/1380/1420 variety fragmented on CGNAT/GTP and PPPoE paths and never
    helped). Overrides are clamped down to the safe value."""
    if override and 1200 <= int(override) <= 1280:
        return int(override)
    return DEFAULT_MTU_V4


@dataclass
class WarpRegistration:
    ok: bool
    private_key: str = ""
    public_key: str = ""
    peer_public_key: str = OFFICIAL_WARP_PEER_PUBKEY
    ipv4: str = "172.16.0.2/32"
    ipv6: str = ""
    reserved: list[int] | None = None
    device_id: str = ""
    token: str = ""
    warp_activated: bool = False
    error: str | None = None


def generate_x25519_keypair() -> tuple[str, str]:
    priv = x25519.X25519PrivateKey.generate()
    pub = priv.public_key()
    return (
        base64.b64encode(priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode("ascii"),
        base64.b64encode(pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii"),
    )


async def register_real_warp_device(timeout_sec: float = 12.0) -> WarpRegistration:
    """REAL registration against the Cloudflare WARP API: the client's public
    key must exist in Cloudflare's device database or every handshake is
    silently dropped. Verified live from this server (HTTP 200)."""
    priv_key, pub_key = generate_x25519_keypair()
    payload = {
        "key": pub_key, "install_id": "", "fcm_token": "",
        "tos": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "model": "Android", "serial_number": "", "locale": "en_US",
    }
    headers = {"User-Agent": "okhttp/3.12.1", "CF-Client-Version": "a-6.33-3874", "Content-Type": "application/json; charset=UTF-8"}
    last_err = "Cloudflare WARP API در دسترس نبود."
    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        for reg_url in WARP_REG_URLS:
            try:
                resp = await client.post(reg_url, json=payload, headers=headers)
                if resp.status_code not in (200, 201):
                    last_err = f"HTTP {resp.status_code}"
                    continue
                data = resp.json()
                dev_id, token = data.get("id", ""), data.get("token", "")
                cfg = data.get("config") or {}
                peers = cfg.get("peers") or [{}]
                iface = cfg.get("interface", {}).get("addresses") or {}
                cid_b64 = cfg.get("client_id", "")
                reserved = list(base64.b64decode(cid_b64)[:3]) if cid_b64 else [0, 0, 0]
                warp_activated = False
                if dev_id and token:
                    try:
                        act = await client.patch(
                            f"{reg_url}/{dev_id}", json={"warp_enabled": True},
                            headers={**headers, "Authorization": f"Bearer {token}"},
                        )
                        warp_activated = act.status_code in (200, 201)
                    except Exception:
                        pass
                ipv4 = iface.get("v4", "172.16.0.2")
                ipv6 = iface.get("v6", "")
                return WarpRegistration(
                    ok=True, private_key=priv_key, public_key=pub_key,
                    peer_public_key=peers[0].get("public_key") or OFFICIAL_WARP_PEER_PUBKEY,
                    ipv4=f"{ipv4}/32" if "/" not in ipv4 else ipv4,
                    ipv6=f"{ipv6}/128" if ipv6 and "/" not in ipv6 else ipv6,
                    reserved=reserved, device_id=dev_id, token=token, warp_activated=warp_activated,
                )
            except Exception as exc:
                last_err = str(exc)
    return WarpRegistration(ok=False, error=f"خطا در ثبت دستگاه WARP: {last_err}")


def split_endpoint(ep: str) -> tuple[str, int]:
    ep = ep.strip()
    if ep.startswith("["):
        host, port_s = ep.rsplit("]:", 1)
        return host[1:], int(port_s)
    host, port_s = ep.rsplit(":", 1)
    return host, int(port_s)


def format_endpoint_hostport(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def format_beautiful_name(prefix: str, proto: str, ping_ms: float | None = None, extra: str = "") -> str:
    if ping_ms is not None and ping_ms > 0:
        p = int(round(ping_ms))
        dot = "🟢" if p < 120 else ("🟡" if p < 240 else "🟠")
        ping_str = f"{dot}{p}ms"
    else:
        ping_str = "⚡Auto"
    parts = [prefix, proto, ping_str]
    if extra:
        parts.append(extra)
    return " • ".join(parts)


# ---------------------------------------------------------------------------
# V6.0 IR-mobile renderer
# ---------------------------------------------------------------------------

def _render_template_conf(reg: WarpRegistration, endpoint_hp: str, mtu: int,
                          awg: bool, label: str, family: int = 4) -> str:
    """The IR-mobile standard every delivered config carries:

    [Interface] PrivateKey + Address + DNS (1.1.1.1, 9.9.9.9) + MTU 1280
      * family 4 (default): Address = IPv4 /32 ONLY, AllowedIPs = 0.0.0.0/0 —
        no v6 anywhere: the MCI/MTN v6 blackhole can no longer eat the tunnel.
      * family 6 (alternative path, explicit tap): Endpoint is an IPv6 relay,
        Address = v4/32 + v6/128, AllowedIPs 0.0.0.0/0 + ::/0 so the tunnel
        itself carries both families over the carrier's IPv6 route.
      (+ Jc/Jmin/Jmax/S1/S2/H1-H4/I1 for the Amnezia flavor — REQUIRED by
        AmneziaVPN 5.x (error 1000 without them), silently ignored by
        official WireGuard/WireSock apps. I1 = DNS-lookalike junk template.)
    [Peer] PublicKey + AllowedIPs + Endpoint
      + PersistentKeepalive 15 — keeps the carrier CGNAT UDP mapping alive.
    """
    if family == 6:
        addr_lines = [f"Address = {reg.ipv4}"]
        if reg.ipv6:
            addr_lines.append(f"Address = {reg.ipv6}")
        allowed = "0.0.0.0/0, ::/0"
        head_note = "# Cloudflare WARP | IPv6 alternative path: MTU 1280, keepalive 15"
    else:
        addr_lines = [f"Address = {reg.ipv4}"]
        allowed = "0.0.0.0/0"
        head_note = "# Cloudflare WARP | IR-mobile: IPv4-only, MTU 1280, keepalive 15"
    lines = [
        f"# {label}",
        head_note,
        "[Interface]",
        f"PrivateKey = {reg.private_key}",
        *addr_lines,
        f"DNS = {WARP_DNS}",
        f"MTU = {mtu}",
    ]
    if awg:
        lines += [
            f"Jc = {WARP_AWG_JC}",
            f"Jmin = {WARP_AWG_JMIN}",
            f"Jmax = {WARP_AWG_JMAX}",
            f"S1 = {WARP_AWG_S1}",
            f"S2 = {WARP_AWG_S2}",
            f"H1 = {WARP_AWG_H1}",
            f"H2 = {WARP_AWG_H2}",
            f"H3 = {WARP_AWG_H3}",
            f"H4 = {WARP_AWG_H4}",
            f"I1 = {WARP_AWG_I1}",
        ]
    lines += [
        "",
        "[Peer]",
        f"PublicKey = {reg.peer_public_key}",
        f"AllowedIPs = {allowed}",
        f"Endpoint = {endpoint_hp}",
        f"PersistentKeepalive = {WARP_KEEPALIVE}",
    ]
    return "\n".join(lines) + "\n"


def _wireguard_uri(reg: WarpRegistration, endpoint_hp: str, mtu: int, label: str) -> str:
    """wireguard:// deep link — imports into v2rayNG / MahsaNG / Hiddify /
    Karing / WireSock. V8.0: MTU fixed at 1280, the redundant `dns=` query
    param is GONE (clients resolve DNS themselves through the tunnel) and
    reserved carries the device's REAL client_id bytes — Cloudflare checks
    these in every handshake initiation, so "0,0,0" gets the tunnel silently
    dropped in clients that honour reserved (v2rayNG/Xray)."""
    reserved = ",".join(str(b) for b in (reg.reserved or [0, 0, 0]))
    wg_query = urlencode({
        "address": reg.ipv4,
        "reserved": reserved,
        "publickey": reg.peer_public_key,
        "mtu": str(mtu_for_mode("ipv4", mtu)),
        "keepalive": str(WARP_KEEPALIVE),
        "jc": str(WARP_AWG_JC),
        "jmin": str(WARP_AWG_JMIN),
        "jmax": str(WARP_AWG_JMAX),
    })
    return f"wireguard://{quote(reg.private_key, safe='')}@{endpoint_hp}?{wg_query}#{quote(label)}"


def build_operator_backups(reg: WarpRegistration, endpoints: list[str], platform: PlatformType,
                           mtu_override: int | None = None) -> list[dict]:
    """V6.3 — tap-to-import backup links on ALTERNATIVE relays using the SAME
    registration (a WARP key is valid on every relay). Delivered inside the
    config message so a user whose ISP blocks the primary endpoint can switch
    without regenerating."""
    mtu = mtu_for_mode("ipv4", mtu_override)
    plat_tag = {"ios": "🍏iOS", "android": "🤖Android", "windows": "🪟Win"}[platform]
    out: list[dict] = []
    seen: set[str] = set()
    for i, ep in enumerate(endpoints, 1):
        ep = (ep or "").strip()
        if not ep or ep in seen or not is_valid_endpoint(ep):
            continue
        seen.add(ep)
        label = f"Alt{i} • {plat_tag}"
        out.append({"endpoint": ep, "label": label,
                    "uri": _wireguard_uri(reg, ep, mtu, label)})
    return out[:3]


# ---------------------------------------------------------------------------
# V6.4 — v2rayNG-NATIVE LINK FORMAT (V8.0 revised)
#
# Verified against the official v2rayNG parser (2dust/v2rayNG, WireguardFmt.kt
# + CoreOutboundBuilder.toOutboundWireguard):
#   wireguard://<privkey percent-encoded>@<host>:<port>
#       ?publickey=<peer>&address=<csv>&mtu=1280&reserved=n,n,n
#       &wnoise=quic&wnoisecount=12&wnoisedelay=10-16&wpayloadsize=1-8#<label>
# * `address` is ONE comma-joined param — the builder splits localAddress on
#   "," and drops v6 entries unless the app's IPv6 switch is on.
# * V8.0: `dns` is REMOVED (the redundant query param poisoned strict parsers;
#   clients resolve DNS through the tunnel), `mtu` is FIXED at 1280 and the
#   anti-DPI noise parameters (wnoise/wnoisecount/wnoisedelay/wpayloadsize)
#   are ALWAYS present — MahsaNG / Karing / Hiddify wrap every handshake in
#   QUIC-lookalike noise exactly like the Xray JSON file does.
# * The private key stays standard base64 but percent-encoded in the userinfo
#   ("/" is illegal there) — java.net.URI decodes it back automatically.
# ---------------------------------------------------------------------------
WG_NOISE_PARAMS = {
    "wnoise": "quic",
    "wnoisecount": "12",
    "wnoisedelay": "10-16",
    "wpayloadsize": "1-8",
}


def build_v2rayng_uri(reg: WarpRegistration, endpoint_hp: str, label: str,
                      family: int = 4, mtu: int | None = None) -> str:
    """Ready-to-import wireguard:// link in the format v2rayNG's parser
    accepts (also imports into Hiddify / v2rayN / Karing). family=6 joins the
    v6 local address after the v4 one — v2rayNG keeps whichever family the
    user's IPv6 switch allows. V8.0: MTU locked to 1280, no dns=, real
    reserved, built-in handshake-noise parameters."""
    host, port = split_endpoint(endpoint_hp)
    hp = format_endpoint_hostport(host, port)
    if family == 6 and reg.ipv6:
        address = f"{reg.ipv4},{reg.ipv6}"
    else:
        address = reg.ipv4
    q = urlencode({
        "publickey": reg.peer_public_key,
        "address": address,
        "mtu": str(WG_FIXED_MTU),
        "reserved": ",".join(str(b) for b in (reg.reserved or [0, 0, 0])),
        **WG_NOISE_PARAMS,
    })
    return f"wireguard://{quote(reg.private_key, safe='')}@{hp}?{q}#{quote(label)}"


def build_warp_bundle(
    reg: WarpRegistration, ep_v4: str, ep_v6: str | None, platform: PlatformType,
    ip_mode: IPMode = "ipv4", ping_ms: float | None = None, brand: str = "FreeWG",
    profile_id: str = "none", mtu_override: int | None = None,
) -> dict:
    """V6.1 IR-mobile bundle.

    * ip_mode="ipv4" (default): the IPv4 family ONLY — 2 files (stock + Amnezia).
    * ip_mode="ipv6": the IPv6 ALTERNATIVE family (ep_v6 must be a [v6]:port
      endpoint) — 2 files, same MTU/keepalive/DNS/AWG standard.
    ep_v6 is ignored in the v4 mode. All output keys stay backward compatible.
    """
    plat_tag = {"ios": "🍏iOS", "android": "🤖Android", "windows": "🪟Win"}[platform]
    brand = (brand or "FreeWG").strip() or "FreeWG"
    mtu = mtu_for_mode("ipv4", mtu_override)
    ping_str = format_beautiful_name(f"🛡️{brand}", "WG", ping_ms).split(" • ")[-1]

    if ip_mode == "ipv6" and ep_v6:
        h6, p6 = split_endpoint(ep_v6)
        hp6 = format_endpoint_hostport(h6, p6)
        label6 = f"{brand} • WG-IPv6 • {plat_tag}"
        conf6 = _render_template_conf(reg, hp6, mtu, awg=False, label=label6, family=6)
        awg6 = _render_template_conf(reg, hp6, mtu, awg=True, label=f"{label6} • AmneziaWG", family=6)
        uri6 = _wireguard_uri(reg, hp6, mtu, label6)
        fn_stock6 = f"warp_wg_ipv6_{platform}.conf"
        fn_awg6 = f"warp_awg_ipv6_{platform}.conf"
        noise_q = "ifp=40-80&ifps=40-100&ifpd=4-8&ifpm=m4"
        auto_label = format_beautiful_name(f"🎯{brand}", "WARP-Noise-IPv6", None, plat_tag)
        return {
            "label": label6,
            "endpoint": hp6,
            "endpoint_v4": "",
            "endpoint_v6": hp6,
            "ip_mode": "ipv6",
            "profile": "ir-mobile-v6",
            "profile_note": "مسیر جایگزین IPv6 — MTU 1280، Keepalive 15، نویز AWG مقاوم",
            "conf_v4": "", "awg_v4": "",
            "conf_v6": conf6, "awg_v6": awg6,
            "wireguard_uri": uri6,
            "wireguard_uri_v4": "",
            "wireguard_uri_v6": uri6,
            "warp_auto_uri": f"warp://{hp6}?{noise_q}#{quote(auto_label)}",
            "wow_uri": "",
            "amnezia_conf": conf6,
            "amnezia_filename": fn_stock6,
            "amnezia_filename_v4": "",
            "amnezia_filename_v6": fn_stock6,
            "awg_conf": awg6,
            "awg_filename": fn_awg6,
            "awg_filename_v4": "",
            "awg_filename_v6": fn_awg6,
            "stock_conf": conf6,
            "stock_filename": fn_stock6,
            "files": [
                {"filename": fn_stock6, "content": conf6, "tag": "IPv6 • WireGuard/WireSock"},
                {"filename": fn_awg6, "content": awg6, "tag": "IPv6 • Amnezia (AmneziaWG)"},
            ],
            "reserved": reg.reserved or [0, 0, 0],
            "dns": WARP_DNS,
            "mtu": mtu,
            "mtu_v4": None,
            "mtu_v6": mtu,
            "keepalive": WARP_KEEPALIVE,
        }

    h4, p4 = split_endpoint(ep_v4)
    hp4 = format_endpoint_hostport(h4, p4)
    label_v4 = f"{brand} • WG-IPv4 • {ping_str} • {plat_tag}"
    conf_v4 = _render_template_conf(reg, hp4, mtu, awg=False, label=label_v4, family=4)
    awg_v4 = _render_template_conf(reg, hp4, mtu, awg=True, label=f"{label_v4} • AmneziaWG", family=4)
    uri_v4 = _wireguard_uri(reg, hp4, mtu, label_v4)

    wg_label = label_v4
    wow_label = format_beautiful_name(f"🌀{brand}", "WoW-Iran-IPv4", ping_ms, plat_tag)
    auto_label = format_beautiful_name(f"🎯{brand}", "WARP-Noise-IPv4", None, plat_tag)

    fn_stock_v4 = f"warp_wg_ipv4_{platform}.conf"
    fn_awg_v4 = f"warp_awg_ipv4_{platform}.conf"

    files = [
        {"filename": fn_stock_v4, "content": conf_v4, "tag": "IPv4 • WireGuard/WireSock"},
        {"filename": fn_awg_v4, "content": awg_v4, "tag": "IPv4 • Amnezia (AmneziaWG)"},
    ]

    # Iran-tuned Hiddify / Karing Noise WARP URI (IPv4)
    noise_q = "ifp=40-80&ifps=40-100&ifpd=4-8&ifpm=m4"
    warp_auto_uri = f"warp://{hp4}?{noise_q}#{quote(auto_label)}"
    wow_uri = f"warp://{hp4}?{noise_q}#{quote(wow_label)}"

    return {
        "label": wg_label,
        "endpoint": hp4,
        "endpoint_v4": hp4,
        "endpoint_v6": "",
        "ip_mode": "ipv4",
        "profile": "ir-mobile",
        "profile_note": "استاندارد ایران‌موبایل: فقط IPv4، MTU 1280، Keepalive 15، DNS 1.1.1.1/9.9.9.9، نویز AWG مقاوم",
        "conf_v4": conf_v4,
        "conf_v6": "",
        "awg_v4": awg_v4,
        "awg_v6": "",
        "wireguard_uri": uri_v4,
        "wireguard_uri_v4": uri_v4,
        "wireguard_uri_v6": "",
        "warp_auto_uri": warp_auto_uri,
        "wow_uri": wow_uri,
        "amnezia_conf": conf_v4,
        "amnezia_filename": fn_stock_v4,
        "amnezia_filename_v4": fn_stock_v4,
        "amnezia_filename_v6": "",
        "awg_conf": awg_v4,
        "awg_filename": fn_awg_v4,
        "awg_filename_v4": fn_awg_v4,
        "awg_filename_v6": "",
        "stock_conf": conf_v4,
        "stock_filename": fn_stock_v4,
        "files": files,
        "reserved": reg.reserved or [0, 0, 0],
        "dns": WARP_DNS,
        "mtu": mtu,
        "mtu_v4": mtu,
        "mtu_v6": None,
        "keepalive": WARP_KEEPALIVE,
    }
