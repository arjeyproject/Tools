"""Real Cloudflare WARP registration engine (Android client identity).

Registers a device against the official API:
    POST https://api.cloudflareclient.com/{version}/reg

Headers mimic the official Android client (values verified live against the
API from a datacenter IP — HTTP 200):
    User-Agent: okhttp/3.12.1
    CF-Client-Version: a-6.33-3874

Response parsing (strict validation):
  * config.client_id        -> base64 (standard or URL-safe) -> exactly 3 raw
                               bytes -> "b1,b2,b3" reserved string. Accounts
                               with 0,0,0 are REJECTED.
  * key/config.peers[0]     -> 32-byte peer public key.
  * config.interface.addresses -> v4 (/32) and v6 (/128).
"""
from __future__ import annotations

import asyncio
import base64
import random
from dataclasses import dataclass
from datetime import datetime, timezone

import aiohttp

from .log import setup_logging

log = setup_logging()

REGISTER_PATH = "https://api.cloudflareclient.com/{version}/reg"
REGISTER_HEADERS = {
    "User-Agent": "okhttp/3.12.1",
    "CF-Client-Version": "a-6.33-3874",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json",
}
KNOWN_PEER_PUBKEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="


class RegistrationError(Exception):
    pass


@dataclass
class WarpAccount:
    private_key: str
    public_key: str
    peer_pubkey: str
    reserved_raw: bytes          # exactly 3 bytes, never all-zero
    reserved: str                # "142,35,219"
    addr_v4: str                 # 172.16.0.2
    addr_v6: str                 # 2606:4700:110:...
    device_id: str = ""
    token: str = ""
    api_version: str = ""

    def as_db_row(self) -> dict:
        return {
            "private_key": self.private_key,
            "public_key": self.public_key,
            "peer_pubkey": self.peer_pubkey,
            "reserved": self.reserved,
            "reserved_raw": self.reserved_raw,
            "addr_v4": self.addr_v4,
            "addr_v6": self.addr_v6,
            "device_id": self.device_id,
            "token": self.token,
        }


def decode_reserved(client_id_b64: str) -> bytes:
    """Decode config.client_id (standard or URL-safe base64) to raw bytes."""
    cid = (client_id_b64 or "").strip()
    if not cid:
        raise RegistrationError("client_id خالی است")
    pad = "=" * (-len(cid) % 4)
    raw = None
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(cid + pad)
            break
        except Exception:  # noqa: BLE001
            continue
    if raw is None:
        raise RegistrationError("client_id قابل دیکد نبود")
    if len(raw) != 3:
        raise RegistrationError(f"client_id باید ۳ بایت باشد، دریافت‌شده {len(raw)}")
    if raw == b"\x00\x00\x00":
        raise RegistrationError("reserved برابر 0,0,0 است — اکانت رد شد")
    return raw


def _extract_account(payload: dict, priv: str, pub: str, api_version: str) -> WarpAccount:
    cfg = payload.get("config") or {}
    iface = (cfg.get("interface") or {}).get("addresses") or {}
    peers = cfg.get("peers") or []

    reserved_raw = decode_reserved(cfg.get("client_id", ""))
    reserved = ",".join(str(b) for b in reserved_raw)

    peer_pub = (peers[0].get("public_key") if peers else "") or KNOWN_PEER_PUBKEY
    if len(base64.b64decode(peer_pub)) != 32:
        raise RegistrationError("کلید عمومی سرور نامعتبر است")

    v4 = (iface.get("v4") or "").split("/")[0].strip()
    v6 = (iface.get("v6") or "").split("/")[0].strip()
    if not v4 or not v6:
        raise RegistrationError("آدرس v4/v6 از پاسخ API استخراج نشد")

    return WarpAccount(
        private_key=priv,
        public_key=pub,
        peer_pubkey=peer_pub,
        reserved_raw=reserved_raw,
        reserved=reserved,
        addr_v4=v4,
        addr_v6=v6,
        device_id=str(payload.get("id", "")),
        token=str(payload.get("token", "")),
        api_version=api_version,
    )


async def register_warp_account(session: aiohttp.ClientSession, *,
                                api_versions: list[str],
                                timeout: float = 15.0) -> WarpAccount:
    """Register one real WARP device. Raises RegistrationError on failure.

    `api_versions` is tried in order (Cloudflare rotates v0aXXXX paths).
    """
    from .handshake import generate_keypair

    priv, pub = generate_keypair()
    payload = {
        "key": pub,
        "install_id": "",
        "fcm_token": "",
        "tos": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "model": "Android",
        "serial_number": "",
        "locale": "en_US",
    }
    last_err = ""
    for version in api_versions:
        url = REGISTER_PATH.format(version=version)
        try:
            async with session.post(url, json=payload, headers=REGISTER_HEADERS,
                                    timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if resp.status in (200, 201):
                    data = await resp.json()
                    acc = _extract_account(data, priv, pub, version)
                    # Best-effort activation (enables WARP+ trials when offered).
                    if acc.device_id and acc.token:
                        try:
                            async with session.patch(
                                f"{url}/{acc.device_id}",
                                json={"warp_enabled": True},
                                headers={**REGISTER_HEADERS,
                                         "Authorization": f"Bearer {acc.token}"},
                                timeout=aiohttp.ClientTimeout(total=timeout),
                            ) as _:
                                pass
                        except Exception:  # noqa: BLE001 — activation is optional
                            pass
                    log.info("WARP account registered: reserved=%s v4=%s ver=%s",
                             acc.reserved, acc.addr_v4, version)
                    return acc
                text = (await resp.text())[:200]
                last_err = f"HTTP {resp.status} @ {version}: {text}"
                log.warning("WARP register failed: %s", last_err)
                if resp.status == 429:
                    raise RegistrationError(last_err)  # rate limited — bubble up for backoff
        except RegistrationError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
            log.warning("WARP register error @ %s: %s", version, last_err)
    raise RegistrationError(f"ثبت‌نام WARP ناموفق: {last_err or 'unknown'}")


# ---------------------------------------------------------------------------
# Sync fallback (used only when the pool is unexpectedly empty)
# ---------------------------------------------------------------------------
def register_warp_account_sync(api_versions: list[str], timeout: float = 15.0) -> WarpAccount:
    """Blocking variant — runs in an executor thread; pool worker is preferred."""
    import json as _json
    import urllib.error
    import urllib.request

    from .handshake import generate_keypair

    priv, pub = generate_keypair()
    payload = {
        "key": pub, "install_id": "", "fcm_token": "",
        "tos": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "model": "Android", "serial_number": "", "locale": "en_US",
    }
    body = _json.dumps(payload).encode()
    last_err = ""
    for version in api_versions:
        req = urllib.request.Request(
            REGISTER_PATH.format(version=version), data=body,
            headers={**REGISTER_HEADERS}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status in (200, 201):
                    return _extract_account(_json.loads(resp.read().decode()), priv, pub, version)
                last_err = f"HTTP {resp.status} @ {version}"
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code} @ {version}"
            if exc.code == 429:
                break
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
    raise RegistrationError(f"ثبت‌نام WARP ناموفق: {last_err}")


async def register_with_backoff(session: aiohttp.ClientSession, *, api_versions: list[str],
                                timeout: float = 15.0, attempt: int = 0,
                                backoff_base: float = 30.0,
                                backoff_max: float = 1800.0) -> WarpAccount:
    """Register with exponential backoff + random jitter on rate limits."""
    while True:
        try:
            return await register_warp_account(session, api_versions=api_versions,
                                               timeout=timeout)
        except RegistrationError as exc:
            if "429" not in str(exc) and "403" not in str(exc):
                delay = min(backoff_base * (2 ** min(attempt, 6)), backoff_max)
            else:
                delay = min(backoff_base * (2 ** min(attempt + 1, 6)), backoff_max)
            jitter = random.uniform(0.75, 1.5)
            wait = delay * jitter
            log.warning("Registration backoff: %.0fs (%s)", wait, exc)
            await asyncio.sleep(wait)
            attempt += 1
