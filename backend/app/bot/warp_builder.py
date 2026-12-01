from __future__ import annotations

import base64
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
# V5.0 — TEMPLATE-MATCHED ARCHITECTURE
#
# Field evidence (2026-12-01/02):
#   * The admin's reference WireGuard config (the one that WORKS on Hamrah-e-Aval
#     5G) has exactly this DNA:
#       [Interface] PrivateKey + Address (v4/32 + v6/128) + DNS (v4 + v6) + MTU
#       [Peer]      PublicKey + AllowedIPs 0.0.0.0/0, ::/0 + Endpoint
#                   + PersistentKeepalive = 25
#   * Every endpoint (official 162.159.192.1 AND the admin's 8.x manual IPs) put
#     up FULL tunnels from an Iranian vantage point — plain WG and AWG junk
#     alike (warpscout socks, warp=on, 6/6 tests).
#   * AmneziaVPN 5.x REJECTS any WireGuard artifact without AWG params
#     ("Parameter jc is undefined" -> ErrorCode 1000, GitHub issue #2890) —
#     so every Amnezia-targeted artifact MUST carry Jc/Jmin/Jmax.
#
# Therefore: every conf in this bundle is the working template; only the
# Endpoint family differs (IPv4 vs IPv6 variant), and every family ships in a
# stock flavor (official WireGuard / WireSock / wg-quick) and an AWG flavor
# (Amnezia / AmneziaWG — required by their 5.x engine).
# ---------------------------------------------------------------------------

# Dual-stack DNS — template DNA (a Cloudflare resolver for each family).
WARP_DNS_DUAL = "1.1.1.1, 2606:4700:4700::1111"

# Lab-verified official IPv4 endpoints (full-tunnel verified from an Iranian
# vantage point + handshake-verified from the bot server). These lead every
# IPv4 delivery: engage.cloudflareclient.com's A record is the globally
# anycasted default every WARP client uses, hence the best-behaved choice on
# unknown carrier networks.
BUILTIN_V4_ENDPOINTS = [
    "162.159.192.1:2408",
    "162.159.192.1:500",
    "162.159.192.1:1701",
    "162.159.192.1:4500",
]

# Official IPv6 endpoints (engage AAAA + documented WARP ports). NOTE: neither
# server has IPv6 egress, so these CANNOT be lab-verified — the phone's own
# IPv6 path is the real test bench; the user's reference v6-endpoint config
# proves IPv6 works on his carrier.
BUILTIN_V6_ENDPOINTS = [
    "[2606:4700:d0::a29f:c001]:2408",  # engage.cloudflareclient.com AAAA
    "[2606:4700:d1::a29f:c101]:2408",
    "[2606:4700:d0::a29f:c005]:854",
    "[2606:4700:d0::a29f:c008]:894",
    "[2606:4700:d1::a29f:c10a]:908",
    "[2606:4700:d0::a29f:c301]:1074",
]

# Backward-compatible alias (bg_engine fallbacks reference it).
OFFICIAL_WARP_IPV6_ENDPOINTS = BUILTIN_V6_ENDPOINTS

# AmneziaWG junk parameters (junk packets only, standard H1-H4 — the Cloudflare
# server drops the junk and answers the standard handshake, DPI cannot
# fingerprint the initiation). Re-validated 2026-12-02: full tunnels from an
# Iranian vantage point with exactly these params.
WARP_AWG_JC = 6
WARP_AWG_JMIN = 10
WARP_AWG_JMAX = 50

# V4.5 — tuned MTUs for Iranian networks (mobile CGNAT/GTP + PPPoE home lines):
#   WireGuard overhead = 60 B (outer IPv4) / 80 B (outer IPv6).
#   Iran-path PMTU = 1440 -> WG MTU <= 1380 (measured with DF pings to the very
#   endpoints we serve; see the Iran lab archive). 1420 (WG default) hangs on
#   many mobile paths; 1280 is safest but slow.
# Override with settings['warp_mtu'] (0 = auto).
DEFAULT_MTU_V4 = 1380
DEFAULT_MTU_V6 = 1360


def mtu_for_mode(ip_mode: str, override: int | None = None) -> int:
    if override and 1200 <= int(override) <= 1500:
        return int(override)
    return DEFAULT_MTU_V6 if ip_mode == "ipv6" else DEFAULT_MTU_V4


@dataclass
class WarpRegistration:
    ok: bool
    private_key: str = ""
    public_key: str = ""
    peer_public_key: str = OFFICIAL_WARP_PEER_PUBKEY
    ipv4: str = "172.16.0.2/32"
    ipv6: str = "2606:4700:110:8a36:df92:102a:9602:fa18/128"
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
# V5.0 template renderers — the working config's exact DNA
# ---------------------------------------------------------------------------

def _dual_address(reg: WarpRegistration) -> str:
    return ", ".join(a for a in (reg.ipv4, reg.ipv6) if a)


def _render_template_conf(reg: WarpRegistration, endpoint_hp: str, mtu: int,
                          awg: bool, label: str) -> str:
    """The reference template that WORKS on Iranian mobile networks:

    [Interface] PrivateKey + dual-stack Address + dual-stack DNS + MTU
      (+ Jc/Jmin/Jmax junk for the Amnezia flavor — REQUIRED by AmneziaVPN 5.x
       engines, silently ignored by everything else)
    [Peer] PublicKey + AllowedIPs 0.0.0.0/0, ::/0 + Endpoint + Keepalive 25

    Dual-stack everywhere means a single conf covers the whole phone: no IPv6
    leak outside the tunnel (a v4-only conf on a dual-stack 5G phone sends all
    v6 traffic BARE — instant "VPN not working" symptoms).
    """
    lines = [
        f"# {label}",
        "# Cloudflare WARP | template: dual-stack full tunnel, keepalive 25",
        "[Interface]",
        f"PrivateKey = {reg.private_key}",
        f"Address = {_dual_address(reg)}",
        f"DNS = {WARP_DNS_DUAL}",
        f"MTU = {mtu}",
    ]
    if awg:
        lines += [
            f"Jc = {WARP_AWG_JC}",
            f"Jmin = {WARP_AWG_JMIN}",
            f"Jmax = {WARP_AWG_JMAX}",
        ]
    lines += [
        "",
        "[Peer]",
        f"PublicKey = {reg.peer_public_key}",
        "AllowedIPs = 0.0.0.0/0, ::/0",
        f"Endpoint = {endpoint_hp}",
        "PersistentKeepalive = 25",
    ]
    return "\n".join(lines) + "\n"


def _wireguard_uri(reg: WarpRegistration, endpoint_hp: str, mtu: int, label: str) -> str:
    """wireguard:// deep link — imports into v2rayNG / MahsaNG / Hiddify /
    Karing / WireSock. Carries the FULL template (dual address + DNS + MTU +
    reserved=0,0,0) plus the AWG junk params (Amnezia-5.x-safe if parsed,
    ignored by WireSock-family apps) and client-side wnoise (WireSock noise)."""
    wg_query = urlencode({
        "address": _dual_address(reg),
        "dns": WARP_DNS_DUAL,
        "reserved": "0,0,0",
        "publickey": reg.peer_public_key,
        "mtu": str(mtu),
        "jc": str(WARP_AWG_JC),
        "jmin": str(WARP_AWG_JMIN),
        "jmax": str(WARP_AWG_JMAX),
        "wnoise": "quic",
        "wnoisecount": "15",
        "wnoisedelay": "10-20",
        "wpayloadsize": "10-20",
    })
    return f"wireguard://{quote(reg.private_key, safe='')}@{endpoint_hp}?{wg_query}#{quote(label)}"


def build_warp_bundle(
    reg: WarpRegistration, ep_v4: str, ep_v6: str, platform: PlatformType,
    ip_mode: IPMode = "ipv6", ping_ms: float | None = None, brand: str = "FreeWG",
    profile_id: str = "none", mtu_override: int | None = None,
) -> dict:
    """V5.0 template-matched dual-family bundle.

    Output keys (backward compatible + new):
      * conf_v4 / conf_v6        — clean template confs (official WireGuard,
                                   WireSock, wg-quick, Streisand)
      * awg_v4 / awg_v6          — same + Jc/Jmin/Jmax junk (Amnezia/AmneziaWG —
                                   their 5.x engine REJECTS confs without them)
      * amnezia_conf / awg_conf / stock_conf — the PRIMARY family (ip_mode)
                                   artifacts, same shape as V4.x consumers expect
      * wireguard_uri(_v4/_v6)   — deep links carrying the full template
      * files                    — ordered [(filename, content, tag)] for the
                                   4-file delivery album
      * warp_auto_uri, wow_uri   — warp:// Hiddify/Karing URIs (primary family)
    """
    plat_tag = {"ios": "🍏iOS", "android": "🤖Android", "windows": "🪟Win"}[platform]
    brand = (brand or "FreeWG").strip() or "FreeWG"

    h4, p4 = split_endpoint(ep_v4)
    h6, p6 = split_endpoint(ep_v6)
    hp4 = format_endpoint_hostport(h4, p4)
    hp6 = format_endpoint_hostport(h6, p6)

    mtu4 = mtu_for_mode("ipv4", mtu_override)
    mtu6 = mtu_for_mode("ipv6", mtu_override)

    ping_str = format_beautiful_name(f"🛡️{brand}", "WG", ping_ms).split(" • ")[-1]

    label_v4 = f"{brand} • WG-IPv4 • {ping_str} • {plat_tag}"
    label_v6 = f"{brand} • WG-IPv6 • {ping_str} • {plat_tag}"

    conf_v4 = _render_template_conf(reg, hp4, mtu4, awg=False, label=label_v4)
    awg_v4 = _render_template_conf(reg, hp4, mtu4, awg=True, label=f"{label_v4} • AmneziaWG")
    conf_v6 = _render_template_conf(reg, hp6, mtu6, awg=False, label=label_v6)
    awg_v6 = _render_template_conf(reg, hp6, mtu6, awg=True, label=f"{label_v6} • AmneziaWG")

    uri_v4 = _wireguard_uri(reg, hp4, mtu4, label_v4)
    uri_v6 = _wireguard_uri(reg, hp6, mtu6, label_v6)

    primary6 = ip_mode == "ipv6"
    primary_hp = hp6 if primary6 else hp4
    secondary_hp = hp4 if primary6 else hp6
    mode_tag = "IPv6" if primary6 else "IPv4"
    mtu = mtu6 if primary6 else mtu4
    wg_label = f"🛡️{brand} • WG-{mode_tag} • {ping_str} • {plat_tag}"
    wow_label = format_beautiful_name(f"🌀{brand}", f"WoW-Iran-{mode_tag}", ping_ms, plat_tag)
    auto_label = format_beautiful_name(f"🎯{brand}", f"WARP-Noise-{mode_tag}", None, plat_tag)

    fn_stock_v4 = f"warp_wg_ipv4_{platform}.conf"
    fn_awg_v4 = f"warp_awg_ipv4_{platform}.conf"
    fn_stock_v6 = f"warp_wg_ipv6_{platform}.conf"
    fn_awg_v6 = f"warp_awg_ipv6_{platform}.conf"

    files = [
        {"filename": fn_stock_v4, "content": conf_v4, "tag": "IPv4 • WireGuard/WireSock"},
        {"filename": fn_awg_v4, "content": awg_v4, "tag": "IPv4 • Amnezia"},
        {"filename": fn_stock_v6, "content": conf_v6, "tag": "IPv6 • WireGuard/WireSock"},
        {"filename": fn_awg_v6, "content": awg_v6, "tag": "IPv6 • Amnezia"},
    ]

    # Iran-tuned Hiddify / Karing Noise WARP URI (primary family)
    noise_q = "ifp=40-80&ifps=40-100&ifpd=4-8&ifpm=m4"
    warp_auto_uri = f"warp://{primary_hp}?{noise_q}#{quote(auto_label)}"
    wow_uri = (
        f"warp://{primary_hp}?{noise_q}#{quote(wow_label)}"
        f"&&detour=warp://{secondary_hp}?{noise_q}#{quote(f'🌍Exit•{brand}')}"
    )

    return {
        "label": wg_label,
        "endpoint": primary_hp,
        "endpoint_v4": hp4,
        "endpoint_v6": hp6,
        "ip_mode": ip_mode,
        "profile": "clean",
        "profile_note": "الگوی کانفیگ کارا: dual-stack کامل + اندپوینت رسمی تست‌شده — استوک و Amnezia برای هر دو خانواده",
        "conf_v4": conf_v4,
        "conf_v6": conf_v6,
        "awg_v4": awg_v4,
        "awg_v6": awg_v6,
        "wireguard_uri": uri_v6 if primary6 else uri_v4,
        "wireguard_uri_v4": uri_v4,
        "wireguard_uri_v6": uri_v6,
        "warp_auto_uri": warp_auto_uri,
        "wow_uri": wow_uri,
        "amnezia_conf": conf_v6 if primary6 else conf_v4,
        "amnezia_filename": fn_stock_v6 if primary6 else fn_stock_v4,
        "amnezia_filename_v4": fn_stock_v4,
        "amnezia_filename_v6": fn_stock_v6,
        "awg_conf": awg_v6 if primary6 else awg_v4,
        "awg_filename": fn_awg_v6 if primary6 else fn_awg_v4,
        "awg_filename_v4": fn_awg_v4,
        "awg_filename_v6": fn_awg_v6,
        "stock_conf": conf_v6 if primary6 else conf_v4,
        "stock_filename": fn_stock_v6 if primary6 else fn_stock_v4,
        "files": files,
        "reserved": reg.reserved or [0, 0, 0],
        "dns": WARP_DNS_DUAL,
        "mtu": mtu,
        "mtu_v4": mtu4,
        "mtu_v6": mtu6,
    }
