from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import secrets
import shutil
import tempfile
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from aiohttp import web

from app.bot.mtproto_manager import fetch_and_test_mtproto_proxies
from app.bot.warp_builder import build_warp_bundle, register_real_warp_device
from app.bot.webapp_ui import MINI_APP_HTML
from app.bot.yt_service import (
    choice_label as yt_choice_label,
    download as yt_download,
    extract_info as yt_extract_info,
    parse_url as yt_parse_url,
    pick_choices as yt_pick_choices,
    safe_filename as yt_safe_filename,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# V4.1 Mini App — mirrors the bot menu ONLY:
# WG maker (device -> IPv4/IPv6 -> link+file+fresh IP), MTProto, Clean IPs,
# YouTube downloader, Apps, Guide, Support, Language.
# Everything else (panel deploy/admin/scanner/subs) was removed for good.

_WG_AUTO_PROFILE = "fortress"  # strongest multi-layer mask, same as the bot

_WEB_YT_JOBS: dict[str, dict] = {}
_WEB_YT_BUSY: set[int] = set()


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


async def start_mini_app_server(store, bg_engine, cf_service, bot=None, port: int = 8080) -> web.AppRunner:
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
            chat_id = int(chan) if (chan.startswith("-") and chan[1:].isdigit()) else (chan if chan.startswith("@") else f"@{chan}")
            is_member = False
            try:
                mem = await bot.get_chat_member(chat_id=chat_id, user_id=uid)
                is_member = mem.status in ("member", "administrator", "creator")
            except Exception:
                is_member = False
            if not is_member:
                join_url = f"https://t.me/{chan.lstrip('@')}" if not chan.startswith("-") else ""
                return {"locked": True, "lock_type": "tg", "lock_text": cfg.get("tg_lock_text", ""), "lock_url": join_url}
        if cfg.get("yt_lock_enabled") and not store.is_yt_verified(uid):
            yt_url = str(cfg.get("yt_lock_url") or "https://youtube.com").strip()
            if not yt_url.startswith("http"):
                yt_url = "https://" + yt_url
            return {"locked": True, "lock_type": "yt", "lock_text": cfg.get("yt_lock_text", ""), "lock_url": yt_url}
        return None

    async def handle_index(request: web.Request) -> web.Response:
        return web.Response(text=MINI_APP_HTML, content_type="text/html", charset="utf-8", headers={"Cache-Control": "no-store"})

    async def handle_health(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "autovless_miniapp", "v": "v4.1"})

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
        return web.json_response({
            "ok": True,
            "authenticated": True,
            "lang": store.get_lang(uid),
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
        body = await _safe_json(request)
        ip_mode = str(body.get("ip_mode", "ipv4")).lower()
        platform = str(body.get("platform", "android")).lower()
        if ip_mode not in ("ipv4", "ipv6"):
            ip_mode = "ipv4"
        if platform not in ("ios", "android", "windows"):
            platform = "android"
        reg = await register_real_warp_device()
        if not reg.ok:
            return web.json_response({"ok": False, "error": reg.error or "WARP registration failed"}, status=502)
        ep4, ep6, ping = bg_engine.get_best_warp_endpoints()
        bundle = build_warp_bundle(reg, ep4, ep6, platform, ip_mode=ip_mode, ping_ms=ping, brand="AutoVless", profile_id=_WG_AUTO_PROFILE)
        bundle["ping_ms"] = ping
        store.increment_stat(u["id"], "wg_generated")
        store.increment_stat(u["id"], "warp_generated")
        return web.json_response({"ok": True, **bundle})

    async def handle_ips(request: web.Request) -> web.Response:
        op = request.query.get("op", "mci").strip().lower()
        if op not in ("mci", "mtn", "mkh"):
            op = "mci"
        return web.json_response({"ok": True, "ips": bg_engine.get_best_operator_ips(op, 12), "ipv6": bg_engine.get_best_operator_ipv6(op, 6)})

    async def handle_mtproto(request: web.Request) -> web.Response:
        force = request.query.get("refresh", "0") == "1"
        proxies = await fetch_and_test_mtproto_proxies(force=force, limit=12)
        return web.json_response({"ok": True, "proxies": proxies, "count": len(proxies)})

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

    # ---------- YouTube ----------
    async def handle_yt_info(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        body = await _safe_json(request)
        url = yt_parse_url(str(body.get("url", "")))
        if not url:
            return web.json_response({"ok": False, "error": "Invalid YouTube URL"}, status=400)
        try:
            info = await asyncio.to_thread(yt_extract_info, url)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:200]}, status=502)
        choices = yt_pick_choices(info)
        if not choices:
            return web.json_response({"ok": False, "error": "No deliverable quality (too long or restricted)"}, status=400)
        jid = secrets.token_urlsafe(8)
        title = str(info.get("title") or "video")[:70]
        duration = int(info.get("duration") or 0)
        _WEB_YT_JOBS[jid] = {"uid": u["id"], "url": url, "title": title, "choices": choices}
        out = []
        for fid, ch in choices.items():
            out.append({
                "id": fid,
                "kind": ch["kind"],
                "height": ch.get("height"),
                "size_mb": round(ch["size_bytes"] / (1024 * 1024)),
                "label": yt_choice_label(ch),
            })
        return web.json_response({"ok": True, "job_id": jid, "title": title, "duration": duration, "choices": out})

    async def handle_yt_file(request: web.Request) -> web.Response:
        # The jid is an unguessable single-use capability token bound to a uid,
        # so downloads also work via window.open() inside the Telegram webview.
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        fid = request.query.get("fid", "").strip()
        job = _WEB_YT_JOBS.get(jid)
        if u is None and not job:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        if not job or (u and job["uid"] != u["id"]):
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        if fid not in job["choices"]:
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        if job["uid"] in _WEB_YT_BUSY:
            return web.json_response({"ok": False, "error": "Another download is running"}, status=429)
        choice = job["choices"][fid]
        if choice["size_bytes"] > 46 * 1024 * 1024:
            return web.json_response({"ok": False, "error": "Too large"}, status=400)
        job_uid = job["uid"]
        _WEB_YT_BUSY.add(job_uid)
        tmp_dir = tempfile.mkdtemp(prefix=f"ytweb_{job_uid}_")
        path = ""
        try:
            path = await asyncio.to_thread(yt_download, job["url"], choice, tmp_dir)
            ext = "mp3" if choice["kind"] == "mp3" else "mp4"
            with open(path, "rb") as fh:
                data = fh.read()
            _WEB_YT_JOBS.pop(jid, None)
            fname = yt_safe_filename(job["title"], ext)
            ctype = "audio/mpeg" if ext == "mp3" else "video/mp4"
            return web.Response(
                body=data,
                content_type=ctype,
                headers={"Content-Disposition": f'attachment; filename="{fname}"'},
            )
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:200]}, status=502)
        finally:
            _WEB_YT_BUSY.discard(job_uid)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ---------- routes ----------
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    # Bare aliases so the app also answers /bootstrap, /warp/generate ... directly.
    for pref in ("/api/v4.1", "/api/v3.6", ""):
        app.router.add_get(f"{pref}/bootstrap", handle_bootstrap)
        app.router.add_post(f"{pref}/lock/verify", handle_lock_verify)
        app.router.add_post(f"{pref}/lang", handle_lang)
        app.router.add_post(f"{pref}/warp/generate", handle_warp_generate)
        app.router.add_get(f"{pref}/ips", handle_ips)
        app.router.add_get(f"{pref}/mtproto", handle_mtproto)
        app.router.add_post(f"{pref}/support/ticket", handle_support_ticket)
        app.router.add_post(f"{pref}/yt/info", handle_yt_info)
        app.router.add_get(f"{pref}/yt/file", handle_yt_file)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("Mini App server (V4.1) listening on :%s", port)
    return runner
