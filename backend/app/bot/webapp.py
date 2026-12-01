from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import secrets
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, quote

from aiohttp import web

from app.bot import awg_manager
from app.bot.mtproto_manager import fetch_and_test_mtproto_proxies
from app.bot.warp_builder import build_warp_bundle, register_real_warp_device
from app.bot.webapp_ui import MINI_APP_HTML
from app.bot.yt_service import (
    WEB_MAX_MB,
    choice_label as yt_choice_label,
    download as yt_download,
    extract_info as yt_extract_info,
    parse_url as yt_parse_url,
    pick_choices as yt_pick_choices,
    safe_filename as yt_safe_filename,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# V4.2 Mini App — mirrors the bot menu:
# WG maker (WARP clean endpoints), Anti-Filter AmneziaWG configs (own server),
# MTProto, Clean IPs, YouTube downloader with thumbnails, in-app downloads and
# HTTP file delivery (bypasses the Telegram 45 MB cap), support, language.

_WEB_YT_JOBS: dict[str, dict] = {}
_YT_SEM = asyncio.Semaphore(2)
_YT_TTL_SEC = 45 * 60
_YT_CACHE_DIR = Path("/app/data/ytcache")
_YT_MIN_FREE_MB = 2300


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

    def _yt_cleanup() -> None:
        now = time.time()
        stale = [jid for jid, j in _WEB_YT_JOBS.items() if now - j.get("created_ts", now) > _YT_TTL_SEC]
        for jid in stale:
            job = _WEB_YT_JOBS.pop(jid, None)
            if job:
                shutil.rmtree(job.get("dir") or "", ignore_errors=True)
        try:
            if _YT_CACHE_DIR.exists():
                for p in _YT_CACHE_DIR.iterdir():
                    try:
                        if now - p.stat().st_mtime > _YT_TTL_SEC:
                            shutil.rmtree(p, ignore_errors=True)
                    except Exception:
                        continue
        except Exception:
            pass

    async def handle_index(request: web.Request) -> web.Response:
        return web.Response(text=MINI_APP_HTML, content_type="text/html", charset="utf-8", headers={"Cache-Control": "no-store"})

    async def handle_health(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "autovless_miniapp", "v": "v4.2"})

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
        awg = awg_manager.server_summary()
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
            "awg": {"endpoint": awg.get("endpoint", "-"), "peers": awg.get("peers", 0)},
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
        bundle = build_warp_bundle(reg, ep4, ep6, platform, ip_mode=ip_mode, ping_ms=ping, brand="AutoVless", profile_id="none")
        bundle["ping_ms"] = ping
        store.increment_stat(u["id"], "wg_generated")
        store.increment_stat(u["id"], "warp_generated")
        return web.json_response({"ok": True, **bundle})

    async def handle_awg_generate(request: web.Request) -> web.Response:
        """Anti-filter AmneziaWG config issued from OUR OWN obfuscated server."""
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Open inside Telegram"}, status=401)
        body = await _safe_json(request)
        platform = str(body.get("platform", "android")).lower()
        if platform not in ("ios", "android", "windows"):
            platform = "android"
        res = await asyncio.to_thread(awg_manager.issue_config, u["id"], platform, "mini-app")
        if not res.get("ok"):
            return web.json_response({"ok": False, "error": res.get("error", "AWG issue failed")}, status=502)
        store.increment_stat(u["id"], "wg_generated")
        return web.json_response({"ok": True, "engine": "awg", **res})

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

    # ---------- YouTube (thumbnail + in-app download + big files) ----------
    async def handle_yt_info(request: web.Request) -> web.Response:
        u = _auth_user(request)
        if not u:
            return web.json_response({"ok": False, "error": "Unauthorized"}, status=401)
        _yt_cleanup()
        body = await _safe_json(request)
        url = yt_parse_url(str(body.get("url", "")))
        if not url:
            return web.json_response({"ok": False, "error": "Invalid YouTube URL"}, status=400)
        try:
            info = await asyncio.to_thread(yt_extract_info, url)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)[:200]}, status=502)
        choices = yt_pick_choices(info, max_mb=WEB_MAX_MB)
        if not choices:
            return web.json_response({"ok": False, "error": "No deliverable quality (too long or restricted)"}, status=400)
        jid = secrets.token_urlsafe(9)
        title = str(info.get("title") or "video")[:90]
        duration = int(info.get("duration") or 0)
        job_dir = _YT_CACHE_DIR / jid
        job_dir.mkdir(parents=True, exist_ok=True)
        _WEB_YT_JOBS[jid] = {
            "uid": u["id"], "url": url, "title": title, "choices": choices,
            "thumbnail": str(info.get("thumbnail") or ""),
            "channel": str(info.get("uploader") or info.get("channel") or "")[:60],
            "duration": duration, "created_ts": time.time(), "dir": str(job_dir),
            "dl": {"status": "idle", "fid": "", "pct": 0, "speed": 0, "eta": 0,
                   "error": "", "filepath": "", "size": 0},
        }
        out = []
        for fid, ch in choices.items():
            mb = ch["size_bytes"] / (1024 * 1024)
            out.append({
                "id": fid,
                "kind": ch["kind"],
                "height": ch.get("height"),
                "size_mb": round(mb),
                "label": yt_choice_label(ch),
                "tg_ok": mb <= 45,
            })
        thumb = _WEB_YT_JOBS[jid]["thumbnail"]
        return web.json_response({
            "ok": True, "job_id": jid, "title": title, "duration": duration,
            "channel": _WEB_YT_JOBS[jid]["channel"], "thumbnail": thumb, "choices": out,
        })

    async def handle_yt_start(request: web.Request) -> web.Response:
        u = _auth_user(request)
        jid = str((await _safe_json(request)).get("job_id", "")).strip()
        fid = str((await _safe_json(request)).get("fid", "")).strip()
        job = _WEB_YT_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        if u and job["uid"] != u["id"] and not (u and u.get("is_admin")):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        if fid not in job["choices"]:
            return web.json_response({"ok": False, "error": "Job expired — fetch info again"}, status=404)
        dl = job["dl"]
        if dl["status"] == "downloading":
            return web.json_response({"ok": True, "already": True})
        if dl["status"] == "done" and dl["fid"] == fid:
            return web.json_response({"ok": True, "already": True, "ready": True})
        try:
            free_mb = shutil.disk_usage("/app/data").free / (1024 * 1024)
        except Exception:
            free_mb = 99999
        need_mb = job["choices"][fid]["size_bytes"] / (1024 * 1024) * 1.15 + 150
        if free_mb < max(_YT_MIN_FREE_MB, need_mb):
            return web.json_response({"ok": False, "error": "Server disk busy — try again later"}, status=503)
        busy = sum(1 for j in _WEB_YT_JOBS.values() if j["dl"]["status"] == "downloading")
        if busy >= 2:
            return web.json_response({"ok": False, "error": "Servers are busy — try again in a minute"}, status=429)
        dl.update({"status": "downloading", "fid": fid, "pct": 0, "speed": 0, "eta": 0, "error": "", "filepath": ""})

        def _pcb(state: dict) -> None:
            dl.update(state)

        async def _runner() -> None:
            try:
                async with _YT_SEM:
                    path = await asyncio.to_thread(
                        yt_download, job["url"], job["choices"][fid], job["dir"], _pcb,
                    )
                size = 0
                try:
                    size = Path(path).stat().st_size
                except Exception:
                    pass
                dl.update({"status": "done", "pct": 100, "filepath": path, "size": size, "eta": 0})
            except Exception as exc:
                dl.update({"status": "error", "error": str(exc)[:220]})
                logger.warning("web yt job %s failed: %s", jid, str(exc)[:180])

        asyncio.create_task(_runner())
        return web.json_response({"ok": True})

    async def handle_yt_status(request: web.Request) -> web.Response:
        u = _auth_user(request)
        jid = request.query.get("jid", "").strip()
        job = _WEB_YT_JOBS.get(jid)
        if job is None:
            return web.json_response({"ok": False, "error": "Job expired"}, status=404)
        if u and job["uid"] != u["id"] and not u.get("is_admin"):
            return web.json_response({"ok": False, "error": "Not your job"}, status=403)
        dl = job["dl"]
        return web.json_response({
            "ok": True, "status": dl["status"], "fid": dl["fid"], "pct": dl["pct"],
            "speed": dl["speed"], "eta": dl["eta"], "error": dl["error"],
            "size": dl["size"], "title": job["title"], "thumbnail": job["thumbnail"],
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
        dl = job["dl"]
        if fid != dl.get("fid") or dl.get("status") != "done" or not dl.get("filepath"):
            return web.json_response({
                "ok": False,
                "error": "still_downloading" if dl.get("status") == "downloading" else "File not ready — start the download first",
            }, status=409 if dl.get("status") == "downloading" else 404)
        path = Path(dl["filepath"])
        if not path.exists():
            return web.json_response({"ok": False, "error": "File expired"}, status=404)
        kind = job["choices"].get(fid, {}).get("kind", "mp4")
        ext = "mp3" if kind == "mp3" else "mp4"
        fname = yt_safe_filename(job["title"], ext)
        ctype = "audio/mpeg" if ext == "mp3" else "video/mp4"
        resp = web.FileResponse(path, headers={
            "Content-Disposition": _content_disposition(fname),
            "Content-Type": ctype,
            "Accept-Ranges": "bytes",
        })
        return resp

    # ---------- routes ----------
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    # Bare aliases so the app also answers /bootstrap, /warp/generate ... directly.
    for pref in ("/api/v4.1", "/api/v3.6", ""):
        app.router.add_get(f"{pref}/bootstrap", handle_bootstrap)
        app.router.add_post(f"{pref}/lock/verify", handle_lock_verify)
        app.router.add_post(f"{pref}/lang", handle_lang)
        app.router.add_post(f"{pref}/warp/generate", handle_warp_generate)
        app.router.add_post(f"{pref}/awg/generate", handle_awg_generate)
        app.router.add_get(f"{pref}/ips", handle_ips)
        app.router.add_get(f"{pref}/mtproto", handle_mtproto)
        app.router.add_post(f"{pref}/support/ticket", handle_support_ticket)
        app.router.add_post(f"{pref}/yt/info", handle_yt_info)
        app.router.add_post(f"{pref}/yt/start", handle_yt_start)
        app.router.add_get(f"{pref}/yt/status", handle_yt_status)
        app.router.add_get(f"{pref}/yt/file", handle_yt_file)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("Mini App server (V4.2) listening on :%s", port)
    return runner
