from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlparse

import httpx
from aiohttp import web

from app.bot import ig_service
from app.bot.bg_engine import _rank_pooled as _rank_pooled_w
from app.bot.ir_probe_agent import render_agent_script
from app.bot.mtproto_manager import fetch_and_test_mtproto_proxies
from app.bot.warp_builder import OPERATOR_KEYS, build_warp_bundle
from app.bot import warp_gate
from app.bot import warp_pool
from app.bot import warp_config
from app.bot import warp_engine as warpx
from app.bot import toolbox
from app.bot.webapp_ui import MINI_APP_HTML
from app.bot.yt_service import (
    WEB_MAX_MB,
    choice_label as yt_choice_label,
    download as yt_download,
    extract_info as yt_extract_info,
    parse_url as yt_parse_url,
    pick_choices as yt_pick_choices,
    safe_filename as yt_safe_filename,
    web_cap_mb,
)
from app.core.config import get_settings
from app.services.monitoring import collect_system_health

logger = logging.getLogger(__name__)

# BUGFIX (RUF006): strong references for background job tasks (downloads,
# panel scans, conversions) so they can never be GC'd mid-run.
_BG_TASKS: set[asyncio.Task] = set()


def _spawn_task(coro, name: str | None = None) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task

# V4.4 Mini App — mirrors the bot menu:
# WG maker (WARP clean endpoints + AmneziaWG anti-DPI noise, all free,
# no server-routed traffic), MTProto with 1-tap connect, Clean IPs,
# YouTube downloader with thumbnails (served through the origin /thumb proxy
# so they render inside Iran), Instagram downloader, in-app downloads and
# HTTP file delivery (bypasses the Telegram 45 MB cap), support, language,
# and a full admin area (overview, WarpScout scan, user management).

# --------------------------- media job store ---------------------------
# Both the Mini App HTTP handlers and the Telegram bot (same process) use
# these module-level helpers, so a big download started from the bot is
# delivered through the same HTTP file endpoint as an in-app download.

_WEB_YT_JOBS: dict[str, dict] = {}   # jid -> job (kind=yt)
_WEB_IG_JOBS: dict[str, dict] = {}   # jid -> job (kind=ig)
_WEB_CONV_JOBS: dict[str, dict] = {}  # jid -> job (kind=conv — toolbox converter)
_JOBS_TTL_SEC = 45 * 60
_YT_SEM = asyncio.Semaphore(2)
_IG_SEM = asyncio.Semaphore(2)
_YT_CACHE_DIR = Path("/app/data/ytcache")
_IG_CACHE_DIR = Path("/app/data/igcache")
_CONV_CACHE_DIR = Path("/app/data/toolboxweb")
_CONV_MAX_MB = 95
_CONV_SEM = asyncio.Semaphore(3)

_THUMB_CACHE: dict[str, tuple[float, str, bytes]] = {}
_THUMB_TTL_SEC = 3600
_THUMB_MAX_BYTES = 6 * 1024 * 1024
_THUMB_OK_HOSTS = (
    "i.ytimg.com", "img.youtube.com", "i9.ytimg.com", "yt3.ggpht.com",
    "yt3.googleusercontent.com",
)
_THUMB_OK_SUFFIXES = (".cdninstagram.com", ".fbcdn.net", ".cdninstagram.net")

_UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    if not init_data or not bot_token:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True)
        data_dict = dict(pairs)
        received_hash = data_dict.pop("hash", None)
        if not received_hash:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(data_dict.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        computed = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(computed, received_hash):
            return None
        user_raw = data_dict.get("user")
        if not user_raw:
            return None
        return dict(json.loads(user_raw))
    except Exception:
        return None


async def _safe_json(request: web.Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def _content_disposition(fname: str) -> str:
    ascii_name = fname.encode("ascii", "ignore").decode() or "download.bin"
    utf8_name = quote(fname)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"


def _free_disk_mb() -> float:
    try:
        return shutil.disk_usage("/app/data").free / (1024 * 1024)
    except Exception:
        return 99_999.0


def _disk_ok(size_bytes: float, merge_factor: float = 2.35, extra_mb: float = 250) -> bool:
    """Enough head-room for download + ffmpeg merge + safety."""
    need = size_bytes / (1024 * 1024) * merge_factor + extra_mb
    return _free_disk_mb() >= max(need, 400)


# --------------------------- shared job helpers ---------------------------

def _new_job(kind: str, uid: int, url: str, title: str, thumbnail: str,
             who: str, duration: int, cache_dir: Path) -> tuple[str, dict]:
    jid = secrets.token_urlsafe(9)
    job_dir = cache_dir / jid
    job_dir.mkdir(parents=True, exist_ok=True)
    job = {
        "kind": kind, "uid": uid, "url": url, "title": title,
        "thumbnail": thumbnail, "who": who, "duration": duration,
        "created_ts": time.time(), "dir": str(job_dir),
        "dl": {"status": "idle", "fid": "", "pct": 0, "speed": 0, "eta": 0,
               "error": "", "filepath": "", "size": 0},
    }
    if kind == "yt":
        _WEB_YT_JOBS[jid] = job
    else:
        _WEB_IG_JOBS[jid] = job
    return jid, job


def _jobs_cleanup() -> None:
    now = time.time()
    for store_ in (_WEB_YT_JOBS, _WEB_IG_JOBS, _WEB_CONV_JOBS):
        stale = [jid for jid, j in store_.items() if now - j.get("created_ts", now) > _JOBS_TTL_SEC]
        for jid in stale:
            job = store_.pop(jid, None)
            if job:
                shutil.rmtree(job.get("dir") or "", ignore_errors=True)
    for cache in (_YT_CACHE_DIR, _IG_CACHE_DIR, _CONV_CACHE_DIR):
        try:
            if cache.exists():
                for p in cache.iterdir():
                    try:
                        if now - p.stat().st_mtime > _JOBS_TTL_SEC:
                            shutil.rmtree(p, ignore_errors=True)
                    except Exception:
                        continue
        except Exception:
            pass


def _spawn_media_download(jid: str, job: dict, fid: str, sem: asyncio.Semaphore,
                          runner_fn, merge_factor: float) -> dict:
    """Common download kickoff: guards + background task + status dict."""
    dl = job["dl"]
    if dl["status"] == "downloading":
        return {"ok": True, "already": True}
    if dl["status"] == "done" and dl["fid"] == fid:
        return {"ok": True, "already": True, "ready": True}
    choice = job.get("choices", {}).get(fid) if job["kind"] == "yt" else _ig_item(job, fid)
    size_bytes = (choice or {}).get("size_bytes") or 0
    merge = 1.35 if (choice or {}).get("kind") in ("photo", "mp3", "audio") else merge_factor
    if size_bytes and not _disk_ok(size_bytes, merge_factor=merge):
        return {"ok": False, "error": "Server disk busy — try again later", "status": 503}
    busy = sum(1 for j in (_WEB_YT_JOBS | _WEB_IG_JOBS).values() if j["dl"]["status"] == "downloading")
    if busy >= 2:
        return {"ok": False, "error": "Servers are busy — try again in a minute", "status": 429}
    dl.update({"status": "downloading", "fid": fid, "pct": 0, "speed": 0, "eta": 0, "error": "", "filepath": ""})

    def _pcb(state: dict) -> None:
        dl.update(state)

    async def _runner() -> None:
        try:
            async with sem:
                path = await asyncio.to_thread(runner_fn, job, fid, _pcb)
            size = 0
            try:
                size = Path(path).stat().st_size
            except Exception:
                pass
            dl.update({"status": "done", "pct": 100, "filepath": path, "size": size, "eta": 0})
        except Exception as exc:
            dl.update({"status": "error", "error": str(exc)[:220]})
            logger.warning("web %s job %s failed: %s", job["kind"], jid, str(exc)[:180])

    _spawn_task(_runner())
    return {"ok": True}


def _job_status_payload(job: dict) -> dict:
    dl = job["dl"]
    return {
        "ok": True, "status": dl["status"], "fid": dl["fid"], "pct": dl["pct"],
        "speed": dl["speed"], "eta": dl["eta"], "error": dl["error"],
        "size": dl["size"], "title": job["title"], "thumbnail": job["thumbnail"],
        "kind": job["kind"],
    }


# --------------------------- YouTube job helpers (bot + web) ---------------------------

async def yt_create_job(uid: int, url: str, info: dict | None = None,
                        choices: dict | None = None, max_mb: int | None = None) -> dict:
    """Extract (when needed) + register a YT job. Raises RuntimeError."""
    if max_mb is None:
        max_mb = max(WEB_MAX_MB, web_cap_mb())
    if info is None:
        info = await asyncio.to_thread(yt_extract_info, url)
    if choices is None:
        choices = yt_pick_choices(info, max_mb=max_mb)
    if not choices:
        raise RuntimeError("هیچ خروجی قابل ارسالی پیدا نشد — ویدیو خیلی طولانی یا محدود است.")
    jid, job = _new_job(
        "yt", uid, url, str(info.get("title") or "video")[:90],
        str(info.get("thumbnail") or ""), str(info.get("uploader") or info.get("channel") or "")[:60],
        int(info.get("duration") or 0), _YT_CACHE_DIR,
    )
    job["choices"] = choices
    return {"jid": jid, "job": job}


def yt_register_job(uid: int, url: str, info: dict, choices: dict) -> dict:
    jid, job = _new_job(
        "yt", uid, url, str(info.get("title") or "video")[:90],
        str(info.get("thumbnail") or ""), str(info.get("uploader") or info.get("channel") or "")[:60],
        int(info.get("duration") or 0), _YT_CACHE_DIR,
    )
    job["choices"] = choices
    return {"jid": jid, "job": job}


def _yt_runner(job: dict, fid: str, pcb) -> str:
    return yt_download(job["url"], job["choices"][fid], job["dir"], pcb)


async def yt_begin_download(jid: str, fid: str) -> dict:
    job = _WEB_YT_JOBS.get(jid)
    if job is None or fid not in job.get("choices", {}):
        return {"ok": False, "error": "Job expired — fetch info again", "status": 404}
    return _spawn_media_download(jid, job, fid, _YT_SEM, _yt_runner, merge_factor=2.35)


def yt_job_status(jid: str) -> dict:
    job = _WEB_YT_JOBS.get(jid)
    if job is None:
        return {"ok": False, "error": "Job expired", "status": 404}
    return _job_status_payload(job)


# --------------------------- Instagram job helpers (bot + web) ---------------------------

async def ig_create_job(uid: int, url: str, media: dict | None = None) -> dict:
    """Extract (when needed) + register an IG job. Raises RuntimeError."""
    if media is None:
        media = await asyncio.to_thread(ig_service.extract_media, url)
    items = media.get("items") or []
    if not items:
        raise RuntimeError("رسانه‌ای برای این پست پیدا نشد — پست عمومی است؟")
    jid, job = _new_job(
        "ig", uid, url, str(media.get("title") or "instagram")[:90],
        str(media.get("thumbnail") or ""), str(media.get("owner") or "")[:60],
        int(media.get("duration") or 0), _IG_CACHE_DIR,
    )
    choices: dict[str, dict] = {}
    for idx, it in enumerate(items):
        size = await asyncio.to_thread(ig_service.probe_size, it["url"]) if it.get("kind") == "video" else 0
        it = dict(it)
        it["size_bytes"] = size
        choices[f"i{idx}"] = it
    job["choices"] = choices
    job["shortcode"] = media.get("shortcode", "")
    return {"jid": jid, "job": job}


def ig_register_job(uid: int, url: str, media: dict) -> dict:
    """Register a job from already-extracted media (sizes probed lazily)."""
    items = media.get("items") or []
    jid, job = _new_job(
        "ig", uid, url, str(media.get("title") or "instagram")[:90],
        str(media.get("thumbnail") or ""), str(media.get("owner") or "")[:60],
        int(media.get("duration") or 0), _IG_CACHE_DIR,
    )
    job["choices"] = {
        f"i{idx}": dict(it, size_bytes=0) for idx, it in enumerate(items)
    }
    job["shortcode"] = media.get("shortcode", "")
    return {"jid": jid, "job": job}


def _ig_item(job: dict, fid: str) -> dict | None:
    return job.get("choices", {}).get(fid)


def _ig_runner(job: dict, fid: str, pcb) -> str:
    item = job["choices"][fid]
    return ig_service.download(item, job["dir"], pcb, base_name=job.get("shortcode") or "instagram")


async def ig_begin_download(jid: str, fid: str) -> dict:
    job = _WEB_IG_JOBS.get(jid)
    if job is None or fid not in job.get("choices", {}):
        return {"ok": False, "error": "Job expired — fetch info again", "status": 404}
    item = job["choices"][fid]
    if item.get("kind") == "video" and not item.get("size_bytes"):
        item["size_bytes"] = await asyncio.to_thread(ig_service.probe_size, item["url"])
    return _spawn_media_download(jid, job, fid, _IG_SEM, _ig_runner, merge_factor=1.35)


def ig_job_status(jid: str) -> dict:
    job = _WEB_IG_JOBS.get(jid)
    if job is None:
        return {"ok": False, "error": "Job expired", "status": 404}
    return _job_status_payload(job)


def media_file_url(kind: str, jid: str, fid: str, base_url: str) -> str:
    base = (base_url or "").rstrip("/")
    return f"{base}/api/v4.1/{kind}/file?jid={quote(jid)}&fid={quote(fid)}"


# --------------------------- server ---------------------------

# ---------------------------------------------------------------------------
# V8.1 — Iran Clean-IP Gate (HMAC-signed public transport for the pool agent)
#
# The pool agent runs INSIDE Iran (the only honest vantage point for Iranian
# ISPs) and pushes daily clean-IP refills (25 IPv4 + 25 IPv6) plus hourly
# health passes of the whole pool. This public /gate/* surface proxies the
# requests to the INTERNAL warpbot pool API (172.17.0.1:8899 — never exposed).
#
# No secret on the wire: sign = HMAC-SHA256(IRAN_GATE_TOKEN,
#   METHOD \n path \n timestamp \n nonce \n sha256(body))
# Replay-safe (timestamp skew + nonce store), token never leaves the agent.
# ---------------------------------------------------------------------------
GATE_MAX_SKEW = 120
_gate_nonces: dict[str, float] = {}


def _gate_verify(request: web.Request, body: bytes) -> bool:
    token = os.getenv("IRAN_GATE_TOKEN", "")
    if not token:
        return False
    ts = request.headers.get("X-Gate-Timestamp", "")
    nonce = request.headers.get("X-Gate-Nonce", "")
    sig = request.headers.get("X-Gate-Sign", "")
    if not ts or not nonce or not sig:
        return False
    try:
        ts_i = int(ts)
    except ValueError:
        return False
    if abs(time.time() - ts_i) > GATE_MAX_SKEW:
        return False
    body_hash = hashlib.sha256(body or b"").hexdigest()
    msg = f"{request.method}\n{request.path}\n{ts}\n{nonce}\n{body_hash}"
    expected = hmac.new(token.encode(), msg.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False
    now = time.time()
    for stale in [k for k, v in _gate_nonces.items() if v < now - 600]:
        _gate_nonces.pop(stale, None)
    if nonce in _gate_nonces:
        return False
    _gate_nonces[nonce] = now
    return True


def _gate_pool_target() -> tuple[str, str]:
    base = os.getenv("IRAN_GATE_URL", "http://172.17.0.1:8899").rstrip("/")
    return base, os.getenv("IRAN_GATE_TOKEN", "")


async def handle_gate_push(request: web.Request) -> web.Response:
    """Agent results → warpbot /api/v1/agent/gatepush (health|daily)."""
    body = await request.read()
    if not _gate_verify(request, body):
        return web.json_response({"ok": False, "error": "bad gate signature"}, status=401)
    try:
        payload = json.loads(body.decode() or "{}")
    except Exception:
        return web.json_response({"ok": False, "error": "bad json"}, status=400)
    base, token = _gate_pool_target()
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            r = await client.post(f"{base}/api/v1/agent/gatepush", json=payload,
                                  headers={"X-Agent-Token": token})
        return web.json_response(r.json(), status=r.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("gate push proxy failed: %s", exc)
        return web.json_response({"ok": False, "error": "pool unreachable"}, status=502)


async def handle_gate_pool(request: web.Request) -> web.Response:
    """Agent health pass → warpbot /api/v1/cleanips (ranked pool, best ping first)."""
    if not _gate_verify(request, b""):
        return web.json_response({"ok": False, "error": "bad gate signature"}, status=401)
    base, token = _gate_pool_target()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{base}/api/v1/cleanips",
                                 headers={"X-Agent-Token": token})
        return web.json_response(r.json(), status=r.status_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("gate pool proxy failed: %s", exc)
        return web.json_response({"ok": False, "error": "pool unreachable"}, status=502)


async def start_mini_app_server(store, bg_engine, bot=None, port: int = 8080) -> web.AppRunner:
    app = web.Application(client_max_size=2 * 1024 * 1024)
    settings = get_settings()
    admin_ids = set(settings.owner_telegram_ids)

    def _auth_user(request: web.Request) -> dict | None:
        init_data = request.headers.get("X-Telegram-Init-Data", "").strip()
        u = verify_telegram_init_data(init_data, settings.telegram_bot_token or "")
        if u and u.get("id"):
            uid = int(u["id"])
            full_name = " ".join(x for x in [u.get("first_name", ""), u.get("last_name", "")] if x).strip()
            store.touch_user(uid, u.get("username"), full_name)
            return {"id": uid, "username": u.get("username", ""), "full_name": full_name, "is_admin": uid in admin_ids}
        return None

    async def _check_locks_for(uid: int, is_admin: bool) -> dict | None:
        if is_admin:
            return None
        cfg = store.data["settings"]
        if cfg.get("tg_lock_enabled") and cfg.get("tg_lock_channel") and bot is not None:
            chan = str(cfg["tg_lock_channel"]).strip()
            if chan:
                chat_id = int(chan) if (chan.startswith("-") and chan[1:].isdigit()) else (chan if chan.startswith("@") else f"@{chan}")
                is_member = False
                try:
                    mem = await bot.get_chat_member(chat_id=chat_id, user_id=uid)
                    is_member = mem.status in ("member", "administrator", "creator", "restricted")
                except Exception:
                    is_member = False
                if not is_member:
                    join_url = f"https://t.me/{chan.lstrip('@')}" if not chan.startswith("-") else ""
                    txt = str(cfg.get("tg_lock_text") or "").strip() or "برای استفاده از ربات، ابتدا در کانال تلگرام ما عضو شوید."
                    return {"locked": True, "lock_type": "tg", "lock_text": txt, "lock_url": join_url}
        if cfg.get("yt_lock_enabled") and not store.is_yt_verified(uid):
            yt_url = str(cfg.get("yt_lock_url") or "https://youtube.com").strip()
            if not yt_url.startswith("http"):
                yt_url = "https://" + yt_url
            txt = str(cfg.get("yt_lock_text") or "").strip() or "برای باز شدن ربات، کانال یوتیوب ما را سابسکرایب کنید."
            return {"locked": True, "lock_type": "yt", "lock_text": txt, "lock_url": yt_url}
        return None

    async def _api_locked(u: dict) -> dict | None:
        """HTTP gate for the action endpoints — join locks must be enforceable
        server-side, not only cosmetic in the UI."""
        if u.get("is_admin"):
            return None
        return await _check_locks_for(u["id"], u.get("is_admin", False))

    async def handle_index(request: web.Request) -> web.Response:
        return web.Response(text=MINI_APP_HTML, content_type="text/html", charset="utf-8", headers={"Cache-Control": "no-store"})

    async def handle_health(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "autovless_miniapp", "v": "v4.7"})

    async def handle_bootstrap(request: web.Request) -> web.Response:
        cfg = store.data["settings"]
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": True, "authenticated": False, "lang": "fa"})

        uid = u["id"]
        if store.is_banned(uid) and not u["is_admin"]:
            return web.json_response({"ok": False, "error": "Access restricted"}, status=403)
        if cfg.get("maintenance_mode") and not u["is_admin"]:
            return web.json_response({"ok": False, "error": "Maintenance mode"}, status=503)

        lock_res = await _check_locks_for(uid, u["is_admin"])
        if lock_res:
            return web.json_response({"ok": True, "authenticated": True, "lang": store.get_lang(uid), **lock_res})

        pools = store.data.get("operator_pools", {})
        ep4, ep6, ping = bg_engine.get_best_warp_endpoints()
        sup_u = str(cfg.get("support_username") or "").lstrip("@")
        sup_url = f"https://t.me/{sup_u}" if sup_u else ""
        ws = bg_engine.get_warpscout_status()
        brand = str(cfg.get("brand_name") or "").strip()
        return web.json_response({
            "ok": True,
            "authenticated": True,
            "lang": store.get_lang(uid),
            "is_admin": bool(u["is_admin"]),
            "brand": brand,
            "pools": {
                "mci": len(pools.get("mci", [])),
                "mtn": len(pools.get("mtn", [])),
                "mkh": len(pools.get("mkh", [])),
            },
            "warp": {
                "ep4": ep4,
                "ep6": ep6,
                "ping": ping,
                "v4_count": len(store.data.get("warp_v4_pool", [])),
                "v6_count": len(store.data.get("warp_v6_pool", [])),
            },
            "warpscout": {
                "available": ws.get("available", False),
                "last_scan_at": ws.get("last_scan_at"),
                "interval_hours": ws.get("interval_hours", 12),
                "best_v4": ws.get("best_v4"),
                "best_v6": ws.get("best_v6"),
            } if u["is_admin"] else None,
            "support_url": sup_url,
        })

    async def handle_lock_verify(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        if store.data["settings"].get("yt_lock_enabled"):
            store.set_yt_verified(u["id"], True)
        lock_res = await _check_locks_for(u["id"], u["is_admin"])
        return web.json_response({"ok": True, "unlocked": lock_res is None})

    async def handle_lang(request: web.Request) -> web.Response:
        u = _auth_user(request)
        body = await _safe_json(request)
        if not u:
            return web.json_response({"ok": True, "lang": body.get("lang", "fa")})
        req_lang = body.get("lang")
        if req_lang in ("fa", "en"):
            store.data["users"].setdefault(str(u["id"]), {"telegram_id": u["id"]})["lang"] = req_lang
            store.save()
            return web.json_response({"ok": True, "lang": req_lang})
        return web.json_response({"ok": True, "lang": store.toggle_lang(u["id"])})

    async def handle_warp_generate(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Open inside Telegram"}, status=401)
        lock = await _api_locked(u)
        if lock:
            return web.json_response(lock, status=423)
        body = await _safe_json(request)
        # V9 — WarpEP engine: family choice (4 / 6 / both), top ping-ranked
        # endpoints straight from the live pools, standard wireguard:// links
        # (URL-encoded keys, real reserved, MTU 1280) + QR data URIs.
        platform = str(body.get("platform", "android")).lower()
        if platform not in ("ios", "android", "windows"):
            platform = "android"
        family = str(body.get("family", body.get("ip_mode", "both"))).lower()
        if family in ("v4", "ipv4", "4"):
            family = "4"
        elif family in ("v6", "ipv6", "6"):
            family = "6"
        else:
            family = "both"
        op_key = str(body.get("op", "auto")).lower()
        if op_key not in OPERATOR_KEYS:
            op_key = "auto"
        cfg = store.data["settings"]
        brand = str(cfg.get("brand_name") or "").strip() or "FreeWG"
        result = await warp_config.generate_configs(
            family_choice=family, per_family=4, label_prefix=brand, pool_client=warpx)
        if not result.get("ok"):
            return web.json_response(
                {"ok": False, "error": result.get("error") or "No healthy endpoint right now — please retry shortly."},
                status=503)
        configs = []
        for c in result["configs"]:
            configs.append({
                "uri": c["uri"], "endpoint": c["endpoint"], "mtu": 1280, "fam": c["family"],
                "ping_ms": c.get("ping_ms"), "badge": c.get("badge") or "",
                "source": c.get("source") or "scan",
                "qr": warp_config.qr_data_uri(c["uri"]),
            })
        reg = result["reg"]
        bundle = build_warp_bundle(reg, configs[0]["endpoint"], None, platform,
                                   ip_mode="ipv4", ping_ms=None,
                                   brand=brand, profile_id="none", mtu_override=1280)
        bundle["ping_ms"] = None
        bundle["ir_ok"] = False
        bundle["op"] = op_key
        bundle["family"] = family
        bundle["configs"] = configs
        store.increment_stat(u["id"], "wg_generated")
        store.increment_stat(u["id"], "warp_generated")
        return web.json_response({"ok": True, **bundle})

    async def handle_warp_pools(request: web.Request) -> web.Response:
        """Live WarpEP pool snapshot for the Mini App UI (worker, pools, pings)."""
        if not _auth_user(request):
            return web.json_response({"ok": False, "error": "Open inside Telegram"}, status=401)
        return web.json_response({"ok": True, "warpx": warpx.dashboard_stats()})

    async def handle_ips(request: web.Request) -> web.Response:
        op = request.query.get("op", "mci").strip().lower()
        if op not in ("mci", "mtn", "mkh"):
            op = "mci"
        return web.json_response({"ok": True, "ips": bg_engine.get_best_operator_ips(op, 12), "ipv6": bg_engine.get_best_operator_ipv6(op, 6)})

    # ---------- V4.4 admin API (Telegram initData guarded) ----------
    def _admin_guard(request: web.Request) -> dict | None:
        u = _auth_user(request)
        if not u or not u.get("is_admin"):
            return None
        return u

    async def handle_admin_overview(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        users = store.data.get("users", {})
        now_iso = datetime.now(timezone.utc)
        active_24h = 0
        configs_total = 0
        for u_ in users.values():
            configs_total += int(u_.get("configs_generated", 0) or 0)
            ls = u_.get("last_seen")
            if ls:
                try:
                    if (now_iso - datetime.fromisoformat(ls)).total_seconds() < 86400:
                        active_24h += 1
                except Exception:
                    pass
        pools = store.data.get("operator_pools", {})
        sys_h = collect_system_health()
        cfg = store.data["settings"]
        tickets = store.data.get("support_tickets", [])
        return web.json_response({
            "ok": True,
            "users": {"total": len(users), "active_24h": active_24h, "configs_total": configs_total,
                      "banned": sum(1 for u_ in users.values() if u_.get("is_banned")),
                      "yt_verified": sum(1 for u_ in users.values() if u_.get("yt_verified"))},
            "pools": {"mci": len(pools.get("mci", [])), "mtn": len(pools.get("mtn", [])), "mkh": len(pools.get("mkh", []))},
            "warp": {"v4": len(store.data.get("warp_v4_pool", [])), "v6": len(store.data.get("warp_v6_pool", [])),
                     "wg": len(store.data.get("warp_wg_pool", [])),
                     "manual_v4": len(store.data.get("manual_warp_v4_pool", [])),
                     "manual_v6": len(store.data.get("manual_warp_v6_pool", [])),
                     "ir": bg_engine.ir_stats()},
            "warpscout": bg_engine.get_warpscout_status(),
            "system": {"cpu_percent": sys_h.get("cpu_percent"), "memory_percent": sys_h.get("memory_percent"),
                       "disk_percent": sys_h.get("disk_percent")},
            "settings": {"auto_scan_interval_hours": cfg.get("auto_scan_interval_hours", 12),
                         "auto_scan_enabled": cfg.get("auto_scan_enabled", True),
                         "warpscout_enabled": cfg.get("warpscout_enabled", True),
                         "maintenance_mode": cfg.get("maintenance_mode", False),
                         "tg_lock_enabled": cfg.get("tg_lock_enabled", False),
                         "yt_lock_enabled": cfg.get("yt_lock_enabled", False)},
            "tickets": len(tickets),
        })

    async def handle_admin_users(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        try:
            page = max(0, int(request.query.get("page", "0")))
        except Exception:
            page = 0
        q = (request.query.get("q", "") or "").strip().lower().lstrip("@")
        per = 20
        all_users = list(store.data.get("users", {}).values())
        if q:
            all_users = [u_ for u_ in all_users if q in str(u_.get("telegram_id", "")) or q in (u_.get("username") or "").lower() or q in (u_.get("full_name") or "").lower()]
        all_users.sort(key=lambda x: x.get("last_seen", ""), reverse=True)
        total = len(all_users)
        pages = max(1, (total + per - 1) // per)
        chunk = all_users[page * per:(page + 1) * per]
        items = [{
            "telegram_id": u_.get("telegram_id"), "username": u_.get("username", ""),
            "full_name": u_.get("full_name", ""), "lang": u_.get("lang", "fa"),
            "is_banned": bool(u_.get("is_banned")), "yt_verified": bool(u_.get("yt_verified")),
            "joined_at": u_.get("joined_at"), "last_seen": u_.get("last_seen"),
            "configs_generated": u_.get("configs_generated", 0), "warp_generated": u_.get("warp_generated", 0),
        } for u_ in chunk]
        return web.json_response({"ok": True, "total": total, "page": page, "pages": pages, "items": items})

    async def handle_admin_user_action(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        body = await _safe_json(request)
        try:
            uid = int(body.get("uid") or 0)
        except Exception:
            uid = 0
        action = str(body.get("action", "")).lower()
        if not uid:
            return web.json_response({"ok": False, "error": "uid required"}, status=400)
        settings_ids = set(get_settings().owner_telegram_ids)
        if uid in settings_ids:
            return web.json_response({"ok": False, "error": "Cannot modify the owner"}, status=400)
        if action == "ban":
            store.set_ban(uid, True)
        elif action == "unban":
            store.set_ban(uid, False)
        else:
            return web.json_response({"ok": False, "error": "Unknown action"}, status=400)
        return web.json_response({"ok": True, "uid": uid, "action": action})

    # ---------- V4.7 admin warp API (single-card management) ----------
    def _ranked_rows_w(fam: int, limit: int = 12):
        """Combined ranked rows (manual -> ir-verified -> scanned) with pool coordinates."""
        rows = []
        for kind, key in (("manual", f"manual_warp_v{fam}_pool"), ("scan", f"warp_v{fam}_pool")):
            for idx, e in enumerate(store.data.get(key, [])):
                rows.append((_rank_pooled_w(e), kind, idx, e))
        rows.sort(key=lambda x: x[0])
        return [(kind, idx, e) for _r, kind, idx, e in rows[:limit]]

    def _pool_payload(fam: int, kind: str) -> list[dict]:
        key = f"manual_warp_v{fam}_pool" if kind == "manual" else f"warp_v{fam}_pool"
        out = []
        for idx, e in enumerate(store.data.get(key, [])):
            out.append({
                "i": idx, "endpoint": e.get("endpoint"), "kind": kind,
                "pinned": bool(e.get("pinned") or e.get("manual")), "enabled": e.get("enabled", True),
                "ir_ok": bool(e.get("ir_ok")), "ir_rtt": e.get("ir_rtt"), "ir_fails": e.get("ir_fails", 0),
                "ir_votes_ok": e.get("ir_votes_ok", 0), "ir_votes_bad": e.get("ir_votes_bad", 0),
                "ping": e.get("tun_ping_ms") if e.get("source") == "warpscout" else e.get("latency_ms"),
            })
        return out

    async def handle_admin_warp_scan(request: web.Request) -> web.Response:
        """V6.2 admin auto-scan button: POST kicks a real WarpScout cycle in the
        background — family-specific ({"family": "4"|"6"}) or full ({"family":"all"});
        GET polls progress."""
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        if request.method == "POST":
            body = await _safe_json(request)
            fam = str(body.get("family", "all")).lower()
            if fam not in ("4", "6", "all"):
                fam = "all"
            if bg_engine.is_scanning or bg_engine._scan_lock.locked():
                return web.json_response({"ok": False, "status": "already_running",
                                          "telemetry": bg_engine.get_scanner_telemetry()})
            async def _run() -> None:
                try:
                    await bg_engine.run_warpscout_scan_cycle(
                        trigger="panel_btn",
                        do_v4=(fam in ("4", "all")), do_v6=(fam in ("6", "all")),
                        do_wg=(fam == "all"),
                    )
                except Exception:
                    logger.exception("panel-kick scan error")
            _spawn_task(_run(), name="panel_scan_kick")
            return web.json_response({"ok": True, "status": "started", "family": fam,
                                      "telemetry": bg_engine.get_scanner_telemetry()})
        tel = bg_engine.get_scanner_telemetry()
        return web.json_response({
            "ok": True, "telemetry": tel,
            "v4_count": len(store.data.get("warp_v4_pool", [])),
            "v6_count": len(store.data.get("warp_v6_pool", [])),
            "wg_count": len(store.data.get("warp_wg_pool", [])),
            "last_warp_scan_at": store.data.get("last_warp_scan_at"),
        })

    async def handle_admin_endpoints(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        ir = bg_engine.ir_stats()
        gate = bg_engine.gate_status()
        # V4.7: combined ranked view (the exact order configs are handed out in)
        ranked = []
        for fam in (4, 6):
            for kind, idx, e in _ranked_rows_w(fam, 12):
                ranked.append({
                    "family": fam, "kind": kind, "i": idx,
                    "endpoint": e.get("endpoint"),
                    "ir_ok": bool(e.get("ir_ok")), "ir_rtt": e.get("ir_rtt"),
                    "ping": e.get("tun_ping_ms") if e.get("source") == "warpscout" else e.get("latency_ms"),
                    "manual": bool(e.get("pinned") or e.get("manual")),
                    "enabled": e.get("enabled", True), "fails": int(e.get("ir_fails") or 0),
                })
        return web.json_response({
            "ok": True,
            "v4": _pool_payload(4, "manual") + _pool_payload(4, "scan"),
            "v6": _pool_payload(6, "manual") + _pool_payload(6, "scan"),
            "ranked": ranked,
            "ir": ir,
            "gate": gate,
        })

    async def handle_admin_endpoint_action(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        body = await _safe_json(request)
        action = str(body.get("action", ""))
        try:
            fam = int(body.get("family") or 4)
        except Exception:
            fam = 4
        if fam not in (4, 6):
            fam = 4
        if action == "clear_all":
            counts = bg_engine.clear_all_warp_pools()
            return web.json_response({"ok": True, "cleared": sum(counts.values())})
        if action == "remove_dead":
            return web.json_response({"ok": True, "removed": bg_engine.remove_dead_endpoints()})
        if action == "check_pings":
            res = await bg_engine.test_all_pings()
            return web.json_response({"ok": True, "summary": res, "gate": bg_engine.gate_status()})
        if action == "add":
            res = await bg_engine.add_manual_warp_endpoint(fam, str(body.get("endpoint") or ""))
            return web.json_response(res)
        kind = "manual" if str(body.get("kind", "scan")) == "manual" else "scan"
        try:
            idx = int(body.get("index") or -1)
        except Exception:
            idx = -1
        res = bg_engine.endpoint_action(fam, kind, idx, action)
        return web.json_response(res)

    async def handle_admin_probe_file(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        tok = str(store.data["settings"].get("probe_token") or "")
        if not tok:
            tok = secrets.token_hex(16)
            store.data["settings"]["probe_token"] = tok
            store.save()
        webapp_url = str(store.data["settings"].get("webapp_url") or "").strip() or request.scheme + "://" + (request.host or "")
        script = render_agent_script(webapp_url, tok)
        return web.json_response({"ok": True, "script": script, "token": tok, "panel": webapp_url})

    async def handle_mtproto(request: web.Request) -> web.Response:
        force = request.query.get("refresh", "0") == "1"
        proxies = await fetch_and_test_mtproto_proxies(force=force, limit=12)
        return web.json_response({"ok": True, "proxies": proxies, "count": len(proxies)})

    # ---------- V4.6 user feedback (the user IS the Iranian vantage point) ----------
    async def handle_warp_feedback(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Open inside Telegram"}, status=401)
        body = await _safe_json(request)
        ep = str(body.get("endpoint") or "").strip()
        ok = bool(body.get("ok"))
        if not ep:
            return web.json_response({"ok": False, "error": "endpoint required"}, status=400)
        res = bg_engine.record_user_feedback(ep, ok)
        return web.json_response({**res, "ok": True})

    # ---------- V4.6 Iran probe agent API (token-guarded, no Telegram initData) ----------
    def _probe_token_ok(given: str) -> bool:
        expected = str(store.data["settings"].get("probe_token") or "")
        return bool(expected) and bool(given) and hmac.compare_digest(str(given), expected)

    async def handle_probe_queue(request: web.Request) -> web.Response:
        if not _probe_token_ok(request.query.get("token", "")):
            return web.json_response({"ok": False, "error": "bad token"}, status=403)
        try:
            limit = int(request.query.get("limit", "40"))
        except Exception:
            limit = 40
        fam_q = request.query.get("family")
        family = int(fam_q) if fam_q in ("4", "6") else None
        dev = await bg_engine._ensure_probe_device()
        return web.json_response({
            "ok": True,
            "device": {"private_key": dev["private_key"], "peer_public_key": dev["peer_public_key"], "reserved": dev["reserved"]},
            "candidates": bg_engine.get_probe_candidates(limit=limit, family=family),
        })

    async def handle_probe_results(request: web.Request) -> web.Response:
        body = await _safe_json(request)
        if not _probe_token_ok(str(body.get("token") or "")):
            return web.json_response({"ok": False, "error": "bad token"}, status=403)
        results = body.get("results") or []
        src = str(body.get("src") or "probe").strip()
        if src not in ("probe", "urgent", "tunnel", "gate"):
            src = "probe"
        # mark the Iranian worker as alive (it just reached us over HTTPS)
        store.data["worker_last_seen"] = {"ts": time.time(), "agent": str(body.get("agent") or "ir-warp")}
        summary = bg_engine.apply_ir_results(results, src=src)
        return web.json_response({"ok": True, **summary})

    async def handle_probe_urgent(request: web.Request) -> web.Response:
        """V4.9: PASSIVE leftover queue (always empty) — the bot is fully
        standalone and never initiates any Iran-side verification. The Iranian
        server was research-only (config architecture: MTU/noise), never a
        runtime dependency."""
        if not _probe_token_ok(request.query.get("token", "")):
            return web.json_response({"ok": False, "error": "bad token"}, status=403)
        store.data["worker_last_seen"] = {"ts": time.time(), "agent": "ir-warp"}
        store.save()
        urgent = list(store.data.get("ir_urgent") or [])
        store.data["ir_urgent"] = []
        dev = await bg_engine._ensure_probe_device()
        return web.json_response({
            "ok": True,
            "urgent": urgent,
            "device": {"private_key": dev["private_key"], "peer_public_key": dev["peer_public_key"], "reserved": dev["reserved"]},
        })

    async def handle_support_ticket(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        body = await _safe_json(request)
        txt = str(body.get("text", "")).strip()
        if not txt:
            return web.json_response({"ok": False, "error": "Empty message"}, status=400)
        tno = len(store.data.get("support_tickets", [])) + 1
        store.data["support_tickets"].append({"id": tno, "user_id": u["id"], "text": txt, "at": datetime.now(timezone.utc).isoformat()})
        store.save()
        if bot is not None:
            for oid in admin_ids:
                try:
                    await bot.send_message(oid, f"📩 <b>Ticket #{tno}</b> from <a href='tg://user?id={u['id']}'>{html.escape(u['full_name'] or str(u['id']))}</a> (<code>{u['id']}</code>):\n{html.escape(txt)}", parse_mode="HTML")
                except Exception:
                    pass
        return web.json_response({"ok": True, "ticket_id": tno})

    # ---------- thumbnail proxy (renders inside Iran: i.ytimg.com is blocked there) ----------
    def _thumb_host_ok(host: str) -> bool:
        host = (host or "").lower()
        return host in _THUMB_OK_HOSTS or any(host.endswith(sfx) for sfx in _THUMB_OK_SUFFIXES)

    async def handle_thumb(request: web.Request) -> web.Response:
        u_raw = request.query.get("url", "").strip()
        if not u_raw.startswith("https://"):
            return web.json_response({"ok": False, "error": "bad url"}, status=400)
        pr = urlparse(u_raw)
        if not _thumb_host_ok(pr.hostname or ""):
            return web.json_response({"ok": False, "error": "host not allowed"}, status=403)
        hit = _THUMB_CACHE.get(u_raw)
        now = time.time()
        if hit and now - hit[0] < _THUMB_TTL_SEC:
            return web.Response(body=hit[2], content_type=hit[1],
                                headers={"Cache-Control": "public, max-age=1800"})
        headers = {"User-Agent": _UA_BROWSER, "Accept": "image/*,*/*;q=0.8",
                   "Referer": "https://www.instagram.com/"}
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=True, headers=headers) as cl:
                r = await cl.get(u_raw)
        except Exception:
            return web.json_response({"ok": False, "error": "fetch failed"}, status=504)
        ctype = (r.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
        if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) > _THUMB_MAX_BYTES:
            return web.json_response({"ok": False, "error": "no thumb"}, status=404)
        if len(_THUMB_CACHE) > 140:
            for k in sorted(_THUMB_CACHE, key=lambda k: _THUMB_CACHE[k][0])[:60]:
                _THUMB_CACHE.pop(k, None)
        _THUMB_CACHE[u_raw] = (now, ctype, r.content)
        return web.Response(body=r.content, content_type=ctype,
                            headers={"Cache-Control": "public, max-age=1800"})

    # ---------- YouTube (thumbnail + in-app download + big files) ----------
    async def handle_yt_info(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        lock = await _api_locked(u)
        if lock:
            return web.json_response(lock, status=423)
        _jobs_cleanup()
        body = await _safe_json(request)
        url = yt_parse_url(str(body.get("url", "")))
        if not url:
            return web.json_response({"ok": False, "error": "Invalid YouTube URL"}, status=400)
        try:
            desc = await yt_create_job(u["id"], url, max_mb=max(WEB_MAX_MB, web_cap_mb()))
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:200]}, status=502)
        job = desc["job"]
        out = []
        for fid, ch in job["choices"].items():
            mb = ch["size_bytes"] / (1024 * 1024)
            out.append({
                "id": fid,
                "kind": ch["kind"],
                "height": ch.get("height"),
                "size_mb": round(mb),
                "label": yt_choice_label(ch),
                "tg_ok": mb <= 45,
            })
        return web.json_response({
            "ok": True, "job_id": desc["jid"], "title": job["title"],
            "duration": job["duration"], "channel": job["who"],
            "thumbnail": job["thumbnail"], "choices": out,
        })

    async def handle_yt_start(request: web.Request) -> web.Response:
        u = _auth_user(request)
        body = await _safe_json(request)
        jid = str(body.get("job_id", "")).strip()
        fid = str(body.get("fid", "")).strip()
        job = _WEB_YT_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        if u and job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        res = await yt_begin_download(jid, fid)
        if not res.get("ok"):
            return web.json_response({"ok": False, "error": res.get("error", "failed")}, status=res.get("status", 500))
        return web.json_response(res)

    async def handle_yt_status(request: web.Request) -> web.Response:
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        job = _WEB_YT_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired"}, status=404)
        if u and job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        return web.json_response(yt_job_status(jid))

    def _serve_media_file(request: web.Request, job: dict, fid: str) -> web.Response:
        dl = job["dl"]
        if fid != dl.get("fid") or dl.get("status") != "done" or not dl.get("filepath"):
            return web.json_response({
                "ok": False,
                "error": "still_downloading" if dl.get("status") == "downloading" else "File not ready — start the download first",
            }, status=409 if dl.get("status") == "downloading" else 404)
        path = Path(dl["filepath"])
        if not path.exists():
            return web.json_response({"ok": False, "error": "File expired"}, status=404)
        ch = job.get("choices", {}).get(fid, {})
        kind = ch.get("kind", "mp4")
        ext = {"mp3": "mp3", "photo": "jpg", "audio": "mp3"}.get(kind, "mp4")
        fname = yt_safe_filename(job["title"], ext) if job["kind"] == "yt" else ig_service.safe_filename(job["title"], ext)
        ctype = {"mp3": "audio/mpeg", "photo": "image/jpeg"}.get(kind, "video/mp4")
        return web.FileResponse(path, headers={
            "Content-Disposition": _content_disposition(fname),
            "Content-Type": ctype,
            "Accept-Ranges": "bytes",
        })

    async def handle_yt_file(request: web.Request) -> web.Response:
        # The jid is an unguessable capability token, so window.open() downloads
        # also work inside the Telegram webview (no init-data header there).
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        fid = request.query.get("fid", "").strip()
        job = _WEB_YT_JOBS.get(jid)
        if u is None and not job:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        if not job or (u and job["uid"] != u["id"] and not u.get("is_admin")):
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        return _serve_media_file(request, job, fid)

    # ---------- Instagram (thumbnail + in-app download + HTTP delivery) ----------
    async def handle_ig_info(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        lock = await _api_locked(u)
        if lock:
            return web.json_response(lock, status=423)
        _jobs_cleanup()
        body = await _safe_json(request)
        url = ig_service.parse_url(str(body.get("url", "")))
        if not url:
            return web.json_response({"ok": False, "error": "Invalid Instagram URL"}, status=400)
        try:
            desc = await ig_create_job(u["id"], url)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:200]}, status=502)
        job = desc["job"]
        out = []
        for fid, it in job["choices"].items():
            mb = (it.get("size_bytes") or 0) / (1024 * 1024)
            out.append({
                "id": fid,
                "kind": it.get("kind", "video"),
                "size_mb": round(mb),
                "label": ("Video (MP4)" if it.get("kind") == "video" else "Photo"),
                "duration": int(it.get("duration") or 0),
                "tg_ok": mb <= 45 or mb == 0,
            })
        return web.json_response({
            "ok": True, "job_id": desc["jid"], "title": job["title"],
            "owner": job["who"], "duration": job["duration"],
            "thumbnail": job["thumbnail"], "items": out,
        })

    async def handle_ig_start(request: web.Request) -> web.Response:
        u = _auth_user(request)
        body = await _safe_json(request)
        jid = str(body.get("job_id", "")).strip()
        fid = str(body.get("fid", "")).strip()
        job = _WEB_IG_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        if u and job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        res = await ig_begin_download(jid, fid)
        if not res.get("ok"):
            return web.json_response({"ok": False, "error": res.get("error", "failed")}, status=res.get("status", 500))
        return web.json_response(res)

    async def handle_ig_status(request: web.Request) -> web.Response:
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        job = _WEB_IG_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired"}, status=404)
        if u and job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        return web.json_response(ig_job_status(jid))

    async def handle_ig_file(request: web.Request) -> web.Response:
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        fid = request.query.get("fid", "").strip()
        job = _WEB_IG_JOBS.get(jid)
        if u is None and not job:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        if not job or (u and job["uid"] != u["id"] and not u.get("is_admin")):
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        return _serve_media_file(request, job, fid)

    # ---------- V6.3 Toolbox — real file format converter ----------
    async def handle_conv_upload(request: web.Request) -> web.Response:
        """Multipart upload -> detect category -> return real target formats."""
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        lock = await _api_locked(u)
        if lock:
            return web.json_response(lock, status=423)
        if request.content_length and request.content_length > (_CONV_MAX_MB + 5) * 1024 * 1024:
            return web.json_response({"ok": False, "error": f"فایل بزرگ‌تر از {_CONV_MAX_MB}MB است"}, status=413)
        if not _disk_ok(request.content_length or 0):
            return web.json_response({"ok": False, "error": "Server busy — try later"}, status=503)
        try:
            reader = await request.multipart()
        except Exception:
            return web.json_response({"ok": False, "error": "multipart required"}, status=400)
        fname, mime, part = "", "", None
        while True:
            p = await reader.next()
            if p is None:
                break
            if p.name == "file":
                part = p
                break
        if part is None:
            return web.json_response({"ok": False, "error": "no file field"}, status=400)
        fname = part.filename or "file"
        mime = (part.headers.get("Content-Type") or "").split(";")[0].strip()
        _jobs_cleanup()
        jid = secrets.token_urlsafe(9)
        job_dir = _CONV_CACHE_DIR / jid
        job_dir.mkdir(parents=True, exist_ok=True)
        src = job_dir / f"src_{Path(fname).name}"[:150]
        total, cap = 0, _CONV_MAX_MB * 1024 * 1024
        try:
            with src.open("wb") as fh:
                while True:
                    chunk = await part.read_chunk(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > cap:
                        raise ValueError(f"oversize >{_CONV_MAX_MB}MB")
                    fh.write(chunk)
        except Exception as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            return web.json_response({"ok": False, "error": str(exc)[:120]}, status=413)
        info = toolbox.detect(fname, mime)
        if not info.get("ok") or total == 0:
            shutil.rmtree(job_dir, ignore_errors=True)
            return web.json_response({"ok": False, "error": "فرمت پشتیبانی نمی‌شود"}, status=415)
        targets = [{"f": f, "l": l} for f, l in toolbox.targets_for(info["category"], info["ext"])]
        _WEB_CONV_JOBS[jid] = {
            "kind": "conv", "uid": u["id"], "name": fname, "dir": str(job_dir),
            "src": str(src), "size": total, "category": info["category"],
            "cat_label": info.get("cat_label", ""), "targets": targets,
            "created_ts": time.time(),
            "conv": {"status": "idle"},
        }
        return web.json_response({
            "ok": True, "jid": jid, "name": fname, "size": total,
            "category": info["category"], "cat_label": info.get("cat_label", ""),
            "cat_label_en": info.get("cat_label_en", ""), "targets": targets,
        })

    async def _conv_job_guard(request: web.Request) -> dict | None:
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        job = _WEB_CONV_JOBS.get(jid)
        if u is None and not job:
            return None
        if not job or (u and job["uid"] != u["id"] and not u.get("is_admin")):
            return None
        return job

    async def handle_conv_start(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        lock = await _api_locked(u)
        if lock:
            return web.json_response(lock, status=423)
        body = await _safe_json(request)
        jid = str(body.get("jid", "")).strip()
        fmt = "".join(c for c in str(body.get("fmt", "")).lower() if c.isalnum())[:8]
        job = _WEB_CONV_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired — upload again"}, status=404)
        if job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        # "compress"/"minfo" are toolbox presets, "cut<N>" the trim preset;
        # everything else must be a real target of the uploaded file
        _cut_ok = fmt.startswith("cut") and fmt[3:].isdigit()
        if fmt not in {t["f"] for t in job.get("targets", [])} and fmt not in ("compress", "minfo") and not _cut_ok:
            return web.json_response({"ok": False, "error": "فرمت مقصد مجاز نیست"}, status=400)
        if fmt == "compress" and job.get("category") != "image":
            return web.json_response({"ok": False, "error": "فشرده‌سازی فقط برای عکس"}, status=400)
        if _cut_ok and job.get("category") not in ("video", "audio"):
            return web.json_response({"ok": False, "error": "برش فقط برای ویدیو یا صوت"}, status=400)
        if job["conv"].get("status") == "working":
            return web.json_response({"ok": False, "error": "در حال تبدیل…"}, status=409)

        if fmt == "minfo":
            # ffprobe is quick — run inline and answer with the info card
            res = await toolbox.media_info(job["src"])
            if res.get("ok"):
                job["conv"] = {"status": "done_info", "fmt": fmt, "info": res["info"]}
                return web.json_response({"ok": True, "status": "done_info"})
            job["conv"] = {"status": "error", "fmt": fmt, "error": res.get("error", "failed")}
            return web.json_response({"ok": False, "error": res.get("error", "failed")}, status=500)

        job["conv"] = {"status": "working", "fmt": fmt, "started": time.time()}

        async def _runner() -> None:
            async with _CONV_SEM:
                try:
                    if fmt == "compress":
                        res = await toolbox.compress_image(job["src"])
                    elif fmt.startswith("cut") and fmt[3:].isdigit():
                        res = await toolbox.trim_media(job["src"], int(fmt[3:]))
                    else:
                        res = await toolbox.convert(job["src"], fmt)
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)[:200]}
                if res.get("ok"):
                    job["conv"] = {"status": "done", "fmt": fmt, "out_name": res["out_name"],
                                   "out_path": res["out_path"], "size": res["size"],
                                   "elapsed": res.get("elapsed", 0)}
                else:
                    job["conv"] = {"status": "error", "fmt": fmt, "error": res.get("error", "failed")}

        _spawn_task(_runner(), name=f"conv_{jid}")
        return web.json_response({"ok": True, "status": "working", "fmt": fmt})

    async def handle_conv_status(request: web.Request) -> web.Response:
        job = await _conv_job_guard(request)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired"}, status=404)
        c = dict(job.get("conv") or {})
        c.pop("out_path", None)  # never leak server paths
        return web.json_response({"ok": True, "conv": c})

    async def handle_conv_file(request: web.Request) -> web.Response:
        """Serve the converted file — jid is an unguessable capability token."""
        job = await _conv_job_guard(request)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired"}, status=404)
        c = job.get("conv") or {}
        if c.get("status") != "done" or not c.get("out_path"):
            return web.json_response({"ok": False, "error": "not ready"}, status=409)
        out = Path(c["out_path"])
        if not out.exists():
            return web.json_response({"ok": False, "error": "file gone"}, status=410)
        ctype = {
            "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg",
            "webp": "image/webp", "gif": "image/gif", "svg": "image/svg+xml",
            "compress": "image/jpeg",
            "mp3": "audio/mpeg", "m4a": "audio/mp4", "wav": "audio/wav",
            "ogg": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac",
            "mp4": "video/mp4", "webm": "video/webm", "mkv": "video/x-matroska",
            "txt": "text/plain", "csv": "text/csv", "html": "text/html",
        }.get(job.get("conv", {}).get("fmt", ""), "application/octet-stream")
        return web.FileResponse(out, headers={
            "Content-Disposition": _content_disposition(str(c.get("out_name") or out.name)),
            "Content-Type": ctype,
            "Accept-Ranges": "bytes",
        })

    # ---------- legacy subscription links (old worker deployments) ----------
    async def handle_sub(request: web.Request) -> web.Response:
        return web.Response(
            status=410,
            text=("This subscription endpoint is no longer served here.\n"
                  "Open the bot and use the Mini App for the current configs.\n"
                  "این لینک اشتراک قدیمی دیگر سرو نمی‌شود — ربات را باز کنید."),
            content_type="text/plain", charset="utf-8",
        )

    # ---------- V9 admin API — WarpEP pool management (Telegram initData guarded) ----------
    async def handle_admin_warpx_overview(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        return web.json_response({"ok": True, "warpx": warpx.dashboard_stats(),
                                  "top_v4": warpx.top_endpoints(4, 25),
                                  "top_v6": warpx.top_endpoints(6, 25)})

    async def handle_admin_warpx_scan(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        body = await _safe_json(request)
        fam = body.get("family", 4)
        fam = int(str(fam).replace("v", "").replace("ipv", "").replace("ip", "") or 4)
        if fam not in (4, 6):
            fam = 4
        running = warpx.running_job()
        if running:
            return web.json_response({"ok": False, "error": "busy", "job": running})
        jid = warpx.request_scan(fam)
        if not jid:
            return web.json_response({"ok": False, "error": "pool db unavailable"}, status=503)
        return web.json_response({"ok": True, "job_id": jid, "family": fam})

    async def handle_admin_warpx_job(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        try:
            jid = int(request.query.get("id", "0"))
        except ValueError:
            jid = 0
        job = warpx.job(jid) if jid else warpx.running_job()
        if not job:
            return web.json_response({"ok": False, "error": "no such job"}, status=404)
        return web.json_response({"ok": True, "job": job})

    async def handle_admin_warpx_endpoint(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        body = await _safe_json(request)
        action = str(body.get("action", "add")).lower()
        fam = int(str(body.get("family", 4)).replace("v", "").replace("ipv", "").replace("ip", "") or 4)
        if fam not in (4, 6):
            fam = 4
        if action == "add":
            lines = body.get("lines") or []
            if isinstance(lines, str):
                lines = [ln for ln in lines.replace(",", "\n").splitlines() if ln.strip()]
            lines = [str(ln).strip() for ln in lines if str(ln).strip()]
            if not lines:
                return web.json_response({"ok": False, "error": "no endpoints submitted"}, status=400)
            jid = warpx.request_add_manual(fam, lines)
            if not jid:
                return web.json_response({"ok": False, "error": "pool db unavailable"}, status=503)
            return web.json_response({"ok": True, "job_id": jid})
        if action == "delete":
            host = str(body.get("host", "")).strip()
            try:
                port = int(body.get("port", 0))
            except (TypeError, ValueError):
                port = 0
            if not host or not port:
                return web.json_response({"ok": False, "error": "host/port required"}, status=400)
            ok = warpx.delete_endpoint(fam, host, port)
            return web.json_response({"ok": ok})
        if action == "clear":
            fams = body.get("families", [fam])
            if isinstance(fams, str):
                fams = [int(x) for x in fams.replace("both", "4,6").split(",") if x.strip()]
            fams = [f for f in (int(x) for x in fams) if f in (4, 6)] or [4, 6]
            jid = warpx.request_clear(fams)
            if jid is None:
                # fall back to direct clear (worker unreachable)
                for f in fams:
                    warpx.clear_pool(f)
                return web.json_response({"ok": True, "cleared": fams, "direct": True})
            return web.json_response({"ok": True, "job_id": jid})
        return web.json_response({"ok": False, "error": "unknown action"}, status=400)

    async def handle_admin_warpx_intervals(request: web.Request) -> web.Response:
        if not _admin_guard(request):
            return web.json_response({"ok": False, "error": "Admin only"}, status=403)
        body = await _safe_json(request)
        scan_h = body.get("scan_hours")
        health_h = body.get("health_hours")
        try:
            scan_h = float(scan_h) if scan_h is not None else None
            health_h = float(health_h) if health_h is not None else None
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "invalid hours"}, status=400)
        for v in (scan_h, health_h):
            if v is not None and not (0.5 <= v <= 168):
                return web.json_response({"ok": False, "error": "hours out of range (0.5-168)"}, status=400)
        jid = warpx.set_intervals(scan_h, health_h)
        if scan_h is not None:
            warpx.set_cfg("scan_interval_hours", scan_h)
        if health_h is not None:
            warpx.set_cfg("health_interval_hours", health_h)
        return web.json_response({"ok": True, "job_id": jid,
                                  "warpx": warpx.dashboard_stats()})

    # ---------- routes ----------
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    # Iran Clean-IP Gate (V8.1) — HMAC-signed agent transport, public but
    # never leaking the token; proxies to the internal warpbot pool API.
    app.router.add_post("/gate/push", handle_gate_push)
    app.router.add_get("/gate/pool", handle_gate_pool)
    # Bare aliases so the app also answers /bootstrap, /warp/generate ... directly.
    for pref in ("/api/v4.1", "/api/v3.6", ""):
        app.router.add_get(f"{pref}/bootstrap", handle_bootstrap)
        app.router.add_post(f"{pref}/lock/verify", handle_lock_verify)
        app.router.add_post(f"{pref}/lang", handle_lang)
        app.router.add_post(f"{pref}/warp/generate", handle_warp_generate)
        app.router.add_get(f"{pref}/ips", handle_ips)
        app.router.add_get(f"{pref}/mtproto", handle_mtproto)
        app.router.add_post(f"{pref}/support/ticket", handle_support_ticket)
        app.router.add_get(f"{pref}/thumb", handle_thumb)
        app.router.add_post(f"{pref}/yt/info", handle_yt_info)
        app.router.add_post(f"{pref}/yt/start", handle_yt_start)
        app.router.add_get(f"{pref}/yt/status", handle_yt_status)
        app.router.add_get(f"{pref}/yt/file", handle_yt_file)
        app.router.add_post(f"{pref}/ig/info", handle_ig_info)
        app.router.add_post(f"{pref}/ig/start", handle_ig_start)
        app.router.add_get(f"{pref}/ig/status", handle_ig_status)
        app.router.add_get(f"{pref}/ig/file", handle_ig_file)
        app.router.add_post(f"{pref}/warp/feedback", handle_warp_feedback)
        app.router.add_get(f"{pref}/warp/pools", handle_warp_pools)
        # V6.3 toolbox converter
        app.router.add_post(f"{pref}/tools/convert/upload", handle_conv_upload)
        app.router.add_post(f"{pref}/tools/convert/start", handle_conv_start)
        app.router.add_get(f"{pref}/tools/convert/status", handle_conv_status)
        app.router.add_get(f"{pref}/tools/convert/file", handle_conv_file)
        # V4.4 admin API
        app.router.add_get(f"{pref}/admin/overview", handle_admin_overview)
        app.router.add_get(f"{pref}/admin/users", handle_admin_users)
        app.router.add_post(f"{pref}/admin/user", handle_admin_user_action)
        # V4.7 endpoint manager + Iran gate
        app.router.add_get(f"{pref}/admin/warp/scan", handle_admin_warp_scan)
        app.router.add_get(f"{pref}/admin/endpoints", handle_admin_endpoints)
        app.router.add_post(f"{pref}/admin/endpoint", handle_admin_endpoint_action)
        app.router.add_post(f"{pref}/admin/warp/scan", handle_admin_warp_scan)
        app.router.add_get(f"{pref}/admin/probe/file", handle_admin_probe_file)
        # V9 WarpEP pool management
        app.router.add_get(f"{pref}/admin/warpx/overview", handle_admin_warpx_overview)
        app.router.add_post(f"{pref}/admin/warpx/scan", handle_admin_warpx_scan)
        app.router.add_get(f"{pref}/admin/warpx/job", handle_admin_warpx_job)
        app.router.add_post(f"{pref}/admin/warpx/endpoint", handle_admin_warpx_endpoint)
        app.router.add_post(f"{pref}/admin/warpx/intervals", handle_admin_warpx_intervals)
    # V4.6 Iran probe agent (external, token-guarded, no initData)
    app.router.add_get("/api/probe/queue", handle_probe_queue)
    app.router.add_get("/api/probe/urgent", handle_probe_urgent)
    app.router.add_post("/api/probe/results", handle_probe_results)
    app.router.add_route("*", "/sub/{tail:.*}", handle_sub)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("Mini App server (V4.7) listening on :%s", port)
    return runner
