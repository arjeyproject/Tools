"""V8.0 — client for the headless WARP account-pool service (/opt/warpbot).

The Hong Kong bot server MUST NOT register WARP accounts at request time
anymore and MUST NOT run endpoint scans (both are worthless from this
vantage point). Instead every delivery leases a REAL, pre-registered
Cloudflare WARP device (valid 32-byte key, non-zero reserved client_id,
both v4+v6 addresses) from the account-pool API running on the docker
bridge address (172.17.0.1:8899) — never exposed to the public internet.

API contract (X-Agent-Token guarded, see /opt/warpbot/warpbot/webapi.py):
  GET /api/v1/status    -> pool health (accounts_ready, pool_v4, pool_v6)
  GET /api/v1/accounts?count=N -> atomically leases N ready accounts
"""
from __future__ import annotations

import logging
import os

import httpx

from app.bot.warp_builder import (
    OFFICIAL_WARP_PEER_PUBKEY,
    WarpRegistration,
)

logger = logging.getLogger(__name__)

# docker-compose `env_file` injects these into the container environment;
# the bridge address is docker0 (172.17.0.1) — reachable from every compose
# network, invisible from the public internet.
BASE_URL = os.getenv("IRAN_GATE_URL", "http://172.17.0.1:8899").rstrip("/")
AGENT_TOKEN = os.getenv("IRAN_GATE_TOKEN", "")


async def status(timeout: float = 5.0) -> dict | None:
    """Pool health snapshot or None when the service is unreachable."""
    if not AGENT_TOKEN:
        logger.warning("warp_gate: IRAN_GATE_TOKEN is empty — gate disabled")
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.get(f"{BASE_URL}/api/v1/status",
                                 headers={"X-Agent-Token": AGENT_TOKEN})
            if r.status_code == 200:
                return r.json()
            logger.warning("warp_gate status HTTP %s", r.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("warp_gate status failed: %s", exc)
    return None


async def take_accounts(count: int = 1, timeout: float = 8.0) -> list[dict] | None:
    """Lease `count` REAL registered WARP accounts (None = gate unavailable)."""
    if not AGENT_TOKEN:
        return None
    count = max(1, min(int(count), 10))
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.get(
                f"{BASE_URL}/api/v1/accounts",
                params={"count": str(count)},
                headers={"X-Agent-Token": AGENT_TOKEN},
            )
            if r.status_code != 200:
                logger.warning("warp_gate lease HTTP %s: %s", r.status_code, r.text[:120])
                return None
            data = r.json()
            if not data.get("ok"):
                return None
            accounts = data.get("accounts") or []
            logger.info("warp_gate: leased %d account(s), %d ready left",
                        len(accounts), data.get("ready_left", -1))
            return accounts
    except Exception as exc:  # noqa: BLE001
        logger.warning("warp_gate lease failed: %s", exc)
        return None


def _parse_reserved(raw) -> list[int]:
    """reserved arrives as "142,35,219" (or already a list) — normalise."""
    if isinstance(raw, (list, tuple)):
        out = [int(x) for x in raw]
    else:
        out = [int(x) for x in str(raw or "").split(",") if x.strip()]
    if len(out) != 3 or any(not (0 <= b <= 255) for b in out):
        return [0, 0, 0]
    return out


# ---------------------------------------------------------- clean-IP pool
# The ranked clean-IP pool (25 IPv4 + 25 IPv6, best ping first) that the
# Iran gate agent verifies daily + re-probes hourly. Cached briefly — the
# pool changes at most hourly and every delivery wants the SAME current
# ranking, not a fresh round-trip per user.
CLEAN_TTL_S = 600
_clean_cache: dict = {"t": 0.0, "data": None}


async def clean_ips(timeout: float = 6.0) -> dict | None:
    """{"v4": [rows ping-ranked], "v6": [...]} or None (gate down/empty).
    Rows: {host (no brackets), port, avg_rtt, jitter, loss, score, age_h}."""
    import time as _time
    if _clean_cache["data"] and _time.time() - _clean_cache["t"] < CLEAN_TTL_S:
        return _clean_cache["data"]
    if not AGENT_TOKEN:
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.get(f"{BASE_URL}/api/v1/cleanips",
                                 headers={"X-Agent-Token": AGENT_TOKEN})
            if r.status_code == 200:
                d = r.json()
                if d.get("ok"):
                    data = {"v4": d.get("v4") or [], "v6": d.get("v6") or []}
                    _clean_cache["data"] = data
                    _clean_cache["t"] = _time.time()
                    logger.info("warp_gate: clean pool refreshed "
                                "(v4=%d v6=%d)", len(data["v4"]), len(data["v6"]))
                    return data
            logger.warning("warp_gate cleanips HTTP %s", r.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("warp_gate cleanips failed: %s", exc)
    return _clean_cache["data"]  # serve the last known ranking on failure


def clean_endpoints(data: dict | None) -> tuple[list[str], list[str]]:
    """Normalise clean-IP rows into validated endpoint strings
    ([v6] braced, official-range validated downstream by warp_endpoints)."""
    if not data:
        return [], []
    from app.bot.warp_endpoints import is_valid_endpoint

    def _fmt(fam_rows: list[dict]) -> list[str]:
        out = []
        for r in fam_rows:
            host = str(r.get("host", "")).strip()
            try:
                port = int(r.get("port"))
            except (TypeError, ValueError):
                continue
            ep = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            if is_valid_endpoint(ep):
                out.append(ep)
        return out

    return _fmt(data.get("v4") or []), _fmt(data.get("v6") or [])


def to_registration(acc: dict) -> WarpRegistration:
    """Convert a leased pool account into the WarpRegistration every builder
    consumes. reserved==[0,0,0] can never come back from a healthy pool but
    is still guarded against."""
    reserved = _parse_reserved(acc.get("reserved"))
    if reserved == [0, 0, 0] and acc.get("reserved_raw"):
        reserved = _parse_reserved(acc.get("reserved_raw"))
    addr_v4 = str(acc.get("addr_v4") or "172.16.0.2").split("/")[0]
    addr_v6 = str(acc.get("addr_v6") or "").split("/")[0]
    return WarpRegistration(
        ok=True,
        private_key=acc.get("private_key", ""),
        public_key=acc.get("public_key", ""),
        peer_public_key=acc.get("peer_pubkey") or OFFICIAL_WARP_PEER_PUBKEY,
        ipv4=f"{addr_v4}/32",
        ipv6=f"{addr_v6}/128" if addr_v6 else "",
        reserved=reserved,
        device_id="", token="",
        warp_activated=True,
    )


async def healthy(min_ready: int = 5) -> bool:
    """True when the pool service answers and still holds enough accounts."""
    st = await status(timeout=4.0)
    return bool(st and st.get("ok") and int(st.get("accounts_ready") or 0) >= min_ready)
