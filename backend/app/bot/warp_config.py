"""Standard WireGuard/WARP config engine.

Produces the canonical, client-safe `wireguard://` deep link shared by the
Telegram bot and the Mini App:

    wireguard://<URL_ENCODED_PRIVATE_KEY>@<ENDPOINT_HOST>:<PORT>
        ?address=<URL_ENCODED_ADDRESSES>
        &reserved=<R1>,<R2>,<R3>
        &publickey=<URL_ENCODED_PEER_PUBLIC_KEY>
        &mtu=1280#<URL_ENCODED_REMARK>

Critical details handled here:
  * `quote(..., safe="")` percent-encodes +, / and = in both keys (%2B, %2F,
    %3D) so v2rayNG / Streisand / V2Box never mis-decode the base64.
  * IPv6 endpoints are bracketed: [2606:4700:d0::xxxx]:2408
  * reserved = the 3 client_id bytes as decimal CSV (never 0,0,0)
  * mtu locked to 1280 (no fragmentation on Iranian mobile networks)
  * address: IPv4 endpoint -> 172.16.0.2/32; IPv6 endpoint -> IPv4/32,IPv6/128
  * WARP registration comes from the pooled account system (headless gate ->
    local SQLite pool -> live Cloudflare API) with retry + 429 back-off.
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

WARP_PEER_PUBKEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="
WG_MTU = 1280

try:
    from app.bot.warp_builder import WarpRegistration, register_real_warp_device
except Exception:  # pragma: no cover - used only outside the app package
    WarpRegistration = None  # type: ignore
    register_real_warp_device = None  # type: ignore


# ---------------------------------------------------------------------------
# registration acquisition (retry + rate-limit aware)
# ---------------------------------------------------------------------------

async def acquire_registration(retries: int = 3, backoff_s: float = 6.0):
    """Get a REAL WARP registration. Order: headless gate pool -> local SQLite
    pool -> live Cloudflare registration. Retries with back-off; HTTP 429 gets
    an extra-long wait so the server IP is never blocked by Cloudflare."""
    from app.bot import warp_pool

    reg = None
    for attempt in range(1, retries + 1):
        reg = await warp_pool.get().acquire()
        if reg is not None and getattr(reg, "ok", False):
            return reg
        err = str(getattr(reg, "error", "") or "")
        wait = backoff_s * attempt
        if "429" in err or "rate" in err.lower():
            wait = max(wait, 30.0 * attempt)  # Cloudflare rate limit — back off hard
        logger.warning("warp registration attempt %d/%d failed (%s) — retry in %.0fs",
                       attempt, retries, err[:120], wait)
        await asyncio.sleep(wait)
        if register_real_warp_device is not None and attempt == retries - 1:
            try:
                reg = await register_real_warp_device(timeout_sec=15.0)
                if getattr(reg, "ok", False):
                    return reg
            except Exception as exc:
                logger.error("live Cloudflare registration failed: %s", exc)
    return reg


# ---------------------------------------------------------------------------
# reserved normalisation
# ---------------------------------------------------------------------------

def normalize_reserved(value: Any) -> Optional[str]:
    """Return 'R1,R2,R3' decimal CSV from any supported representation:
    [1,2,3] / '[1,2,3]' / '1,2,3' / 3-byte blob / base64 client_id. None if
    unusable (e.g. all zeros)."""
    if value is None:
        return None
    raw: Optional[bytes] = None
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    elif isinstance(value, (list, tuple)):
        try:
            vals = [int(v) for v in value]
        except Exception:
            return None
        raw = bytes(max(0, min(255, v)) for v in vals)
    else:
        s = str(value).strip()
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        parts = [p.strip() for p in s.replace(" ", "").split(",") if p.strip()]
        if len(parts) == 3:
            try:
                vals = [int(p) for p in parts]
                if all(0 <= v <= 255 for v in vals):
                    raw = bytes(vals)
            except ValueError:
                raw = None
        if raw is None:
            # base64 client_id (3 bytes) or raw latin-1 blob
            try:
                raw = base64.b64decode(s, validate=True)
                if len(raw) != 3:
                    raw = None
            except Exception:
                if len(s) == 3:
                    raw = s.encode("latin-1", "ignore")
    if not raw or len(raw) != 3:
        return None
    if raw == b"\x00\x00\x00":
        return None
    return ",".join(str(b) for b in raw)


def reserved_csv_from_registration(reg) -> str:
    csv = normalize_reserved(getattr(reg, "reserved", None))
    return csv or "0,0,0"


# ---------------------------------------------------------------------------
# endpoint + URI builders
# ---------------------------------------------------------------------------

_ENDPOINT_RE = re.compile(
    r"^\s*(\[[0-9A-Fa-f:.]+\]|(?:\d{1,3}\.){3}\d{1,3}):(\d{1,5})\s*$"
)


def split_endpoint(endpoint: str) -> tuple[str, int]:
    """'1.2.3.4:2408' / '[v6]:2408' -> (host, port). Raises ValueError."""
    m = _ENDPOINT_RE.match(endpoint or "")
    if not m:
        raise ValueError(f"invalid endpoint: {endpoint!r}")
    host = m.group(1).strip("[]")
    port = int(m.group(2))
    if not (1 <= port <= 65535):
        raise ValueError("port out of range")
    return host, port


def endpoint_hostport(endpoint: str) -> str:
    """Canonical host:port with brackets for IPv6."""
    host, port = split_endpoint(endpoint)
    if ":" in host:
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def build_wireguard_uri(reg, endpoint: str, label: str = "WARP",
                        family: int = 4, mtu: int = WG_MTU,
                        include_ipv6_address: Optional[bool] = None) -> str:
    """The one canonical standard wireguard:// link (bot + Mini App shared)."""
    host, port = split_endpoint(endpoint)
    hp = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    if include_ipv6_address is None:
        include_ipv6_address = family == 6
    address = getattr(reg, "ipv4", "") or "172.16.0.2/32"
    if include_ipv6_address:
        v6 = getattr(reg, "ipv6", "") or ""
        if v6:
            address = f"{address},{v6}"
    reserved = reserved_csv_from_registration(reg)
    peer = getattr(reg, "peer_public_key", None) or WARP_PEER_PUBKEY
    priv = getattr(reg, "private_key", "") or ""
    mtu = int(mtu or WG_MTU)
    return (
        f"wireguard://{quote(priv, safe='')}@{hp}"
        f"?address={quote(address, safe='')}"
        f"&reserved={reserved}"
        f"&publickey={quote(peer, safe='')}"
        f"&mtu={mtu}"
        f"#{quote(label, safe='')}"
    )


# ---------------------------------------------------------------------------
# config generation from the live pools
# ---------------------------------------------------------------------------

async def generate_configs(family_choice: str = "both", per_family: int = 4,
                           label_prefix: str = "WARP",
                           pool_client=None) -> Dict[str, Any]:
    """Build ready-to-deliver configs from the live WarpEP pools.

    family_choice: '4' | '6' | 'both'
    Returns {ok, reg, configs: [{uri, endpoint, family, ping_ms, badge}], error}
    Falls back to legacy sources (gate clean IPs + official-subnet randoms)
    when the new pools are still empty, so delivery never breaks.
    """
    from app.bot import warp_engine

    pool_client = pool_client or warp_engine
    reg = await acquire_registration()
    if reg is None or not getattr(reg, "ok", False):
        return {"ok": False, "error": str(getattr(reg, "error", "registration failed") or "registration failed"),
                "configs": [], "reg": None}

    fams = {"4": [4], "6": [6], "both": [4, 6]}.get(str(family_choice), [4, 6])
    configs: List[Dict[str, Any]] = []
    used: set = set()
    for fam in fams:
        rows = pool_client.pick_endpoints(fam, per_family) if pool_client else []
        for row in rows:
            ep = f"{row['host']}:{row['port']}" if fam == 4 else f"[{row['host']}]:{row['port']}"
            if ep in used:
                continue
            used.add(ep)
            ping = row.get("avg_ms") or row.get("best_ms")
            configs.append({
                "uri": build_wireguard_uri(
                    reg, ep, f"{label_prefix} • IPv{fam}", family=fam),
                "endpoint": ep,
                "family": fam,
                "ping_ms": round(float(ping)) if ping else None,
                "badge": row.get("badge") or "",
                "source": row.get("source") or "scan",
            })
    if not configs:
        # legacy fallback: official-subnet randoms from the existing engine
        try:
            from app.bot.warp_endpoints import pick_set as wg_pick_set

            eps = wg_pick_set(scores=None, isp="auto",
                              n_v4=per_family if 4 in fams else 0,
                              n_v6=per_family if 6 in fams else 0)
            for fam in fams:
                for ep in (eps.get("v4" if fam == 4 else "v6") or []):
                    if ep in used:
                        continue
                    used.add(ep)
                    configs.append({
                        "uri": build_wireguard_uri(
                            reg, ep, f"{label_prefix} • IPv{fam}", family=fam),
                        "endpoint": ep, "family": fam, "ping_ms": None,
                        "badge": "", "source": "official",
                    })
        except Exception as exc:
            logger.error("legacy endpoint fallback failed: %s", exc)
    return {"ok": bool(configs), "configs": configs, "reg": reg,
            "error": None if configs else "no endpoints available"}


# ---------------------------------------------------------------------------
# QR
# ---------------------------------------------------------------------------

def qr_png_bytes(text: str, box_size: int = 10, border: int = 2) -> Optional[bytes]:
    """QR PNG for a wireguard:// link (bot photo / Mini App data URI)."""
    try:
        import qrcode

        img = qrcode.make(text, box_size=box_size, border=border)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as exc:
        logger.error("qr generation failed: %s", exc)
        return None


def qr_data_uri(text: str) -> Optional[str]:
    data = qr_png_bytes(text)
    if not data:
        return None
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def validate_uri(uri: str) -> Dict[str, Any]:
    """Structural self-check used by tests and the delivery report."""
    issues: List[str] = []
    m = re.match(r"^wireguard://([^@]+)@(\[[^\]]+\]|[^:]+):(\d+)\?([^#]+)#(.*)$", uri)
    if not m:
        return {"ok": False, "issues": ["structure mismatch"]}
    priv, host, port, query, label = m.groups()
    if "%" not in priv or re.search(r"[+/=]", priv):
        issues.append("private key not fully percent-encoded")
    if ":" in host and not (host.startswith("[") and host.endswith("]")):
        issues.append("IPv6 host missing brackets")
    params: Dict[str, str] = {}
    for chunk in query.split("&"):
        if "=" in chunk:
            k, v = chunk.split("=", 1)
            params[k] = v
    res = params.get("reserved", "")
    if not re.match(r"^\d{1,3},\d{1,3},\d{1,3}$", res):
        issues.append(f"reserved malformed: {res!r}")
    elif res == "0,0,0":
        issues.append("reserved is 0,0,0")
    if params.get("mtu") != "1280":
        issues.append(f"mtu != 1280: {params.get('mtu')!r}")
    if "publickey" not in params or re.search(r"[+/=]", params["publickey"]):
        issues.append("publickey missing / not percent-encoded")
    if "address" not in params:
        issues.append("address missing")
    return {"ok": not issues, "issues": issues, "host": host, "port": int(port)}
