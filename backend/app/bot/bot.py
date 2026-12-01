from __future__ import annotations

import asyncio
import html
import logging
import os
import secrets
import shutil
from datetime import datetime, timezone

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, Message

from app.bot.bg_engine import BackgroundScannerEngine
from app.bot import ig_service
from app.bot.ir_probe_agent import render_agent_script
from app.bot.mtproto_manager import fetch_and_test_mtproto_proxies
from app.bot.i18n import op_label, tr
from app.bot.operator_scanner import OPERATOR_LABELS, is_restricted_1034_ip
from app.bot.store import PersistentHubStore
from app.bot.ui import (
    back_home_kb,
    btn,
    kb,
    main_menu_kb,
)
from app.bot.warp_builder import build_warp_bundle, register_real_warp_device
from app.bot.webapp import (
    ig_begin_download,
    ig_create_job,
    ig_job_status,
    media_file_url,
    start_mini_app_server,
    yt_begin_download,
    yt_create_job,
    yt_job_status,
)
from app.bot.worker_template import CURRENT_WORKER_VERSION
from app.bot.yt_service import (
    MAX_MB as yt_MAX_MB,
    choice_label as yt_choice_label,
    download as yt_download,
    extract_info as yt_extract_info,
    parse_url as yt_parse_url,
    pick_choices as yt_pick_choices,
    safe_filename as yt_safe_filename,
    web_cap_mb as yt_web_cap_mb,
)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.monitoring import collect_system_health

logger = logging.getLogger(__name__)
router = Router()


class AccessControlMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, 'from_user', None)
        if user and not _is_admin(user.id):
            lang = store.get_lang(user.id)
            if store.is_banned(user.id):
                if isinstance(event, CallbackQuery):
                    await _safe_answer(event, tr(lang, 'banned'), show_alert=True)
                elif isinstance(event, Message):
                    await event.answer(tr(lang, 'banned'))
                return None
            if store.data['settings'].get('maintenance_mode'):
                if isinstance(event, CallbackQuery):
                    await _safe_answer(event, tr(lang, 'maintenance'), show_alert=True)
                elif isinstance(event, Message):
                    await event.answer(tr(lang, 'maintenance'))
                return None
            cb_data = getattr(event, 'data', '') or ''
            is_lock_cb = isinstance(event, CallbackQuery) and cb_data.startswith('lock:')
            is_start = isinstance(event, Message) and (event.text or '').startswith('/start')
            if not is_lock_cb and not is_start:
                bot_inst = data.get('bot') or getattr(event, 'bot', None)
                if bot_inst is not None:
                    ok_lock, lock_txt, lock_kb = await _check_access_locks(bot_inst, user.id)
                    if not ok_lock:
                        if isinstance(event, CallbackQuery):
                            await _safe_answer(event)
                            await _edit(event, lock_txt, lock_kb)
                        elif isinstance(event, Message):
                            await event.answer(lock_txt, reply_markup=lock_kb, parse_mode='HTML')
                        return None
        return await handler(event, data)

store = PersistentHubStore()
bg_engine = BackgroundScannerEngine(store)
_webapp_runner = None


class Flow(StatesGroup):
    adm_add_ep = State()
    waiting_support_msg = State()
    yt_link = State()
    ig_link = State()
    adm_user_search = State()
    adm_dm_text = State()
    adm_broadcast = State()
    adm_set_support = State()
    adm_set_tg_channel = State()
    adm_set_tg_text = State()
    adm_set_yt_url = State()
    adm_set_yt_text = State()
    adm_set_webapp_url = State()
    adm_brand = State()


def _is_admin(tg_id: int) -> bool:
    return tg_id in set(get_settings().owner_telegram_ids)


def _has_panel(tg_id: int) -> bool:
    return str(tg_id) in store.data.get("panels", {})




def _progress_bar(pct: int) -> str:
    filled = max(0, min(10, pct // 10))
    return f"[{'█' * filled}{'░' * (10 - filled)}] {pct}%"


async def _check_access_locks(bot: Bot, tg_id: int) -> tuple[bool, str, object | None]:
    if _is_admin(tg_id):
        return True, "", None
    cfg = store.data["settings"]
    if cfg.get("tg_lock_enabled") and cfg.get("tg_lock_channel"):
        chan = str(cfg["tg_lock_channel"]).strip()
        chat_id = int(chan) if (chan.startswith("-") and chan[1:].isdigit()) else (chan if chan.startswith("@") else f"@{chan}")
        is_member = False
        try:
            mem = await bot.get_chat_member(chat_id=chat_id, user_id=tg_id)
            is_member = mem.status in ("member", "administrator", "creator")
        except Exception:
            is_member = False
        if not is_member:
            join_url = f"https://t.me/{chan.lstrip('@')}" if not chan.startswith("-") else None
            rows = []
            if join_url:
                rows.append([btn("📢 عضویت در کانال / Join Channel", url=join_url, style="primary")])
            rows.append([btn("🔄 بررسی عضویت / Verify", callback_data="lock:check", style="success")])
            return False, f"🔒 <b>Channel Lock</b>\n━━━━━━━━━━━━━━━━━━━━\n{html.escape(cfg.get('tg_lock_text', ''))}", kb(rows)

    if cfg.get("yt_lock_enabled") and not store.is_yt_verified(tg_id):
        yt_url = str(cfg.get("yt_lock_url") or "https://youtube.com").strip()
        if not yt_url.startswith("http"):
            yt_url = "https://" + yt_url
        rows = [
            [btn("▶️ YouTube Channel", url=yt_url, style="danger")],
            [btn("✅ تایید عضویت / Confirm", callback_data="lock:yt_confirm", style="success")],
        ]
        return False, f"🎬 <b>YouTube Support</b>\n━━━━━━━━━━━━━━━━━━━━\n{html.escape(cfg.get('yt_lock_text', ''))}", kb(rows)
    return True, "", None


async def _safe_answer(cb: CallbackQuery, text: str | None = None, show_alert: bool = False) -> None:
    try:
        await cb.answer(text=text, show_alert=show_alert)
    except Exception:
        pass


async def _edit(cb: CallbackQuery, text: str, markup) -> None:
    if not cb.message:
        return
    try:
        await cb.message.edit_text(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        try:
            await cb.message.answer(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            pass
    except Exception:
        try:
            await cb.message.answer(text, reply_markup=markup, parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            pass


def _brand() -> str:
    """Current bot brand (set by admin via panel); neutral fallback."""
    return str(store.data.get("settings", {}).get("brand_name") or "").strip()


def _brand_label(fallback: str = "FreeWG") -> str:
    return _brand() or fallback


def _home_text(tg_id: int) -> str:
    lang = store.get_lang(tg_id)
    brand = _brand()
    if lang == "en":
        welcome = f"👋 Welcome to <b>{html.escape(brand)}</b>!" if brand else "👋 <b>Welcome!</b> Everything is free."
        lines = [
            ("🛡️ <b>WireGuard Config</b> — free WARP config with a clean endpoint + anti-DPI noise"),
            ("✈️ <b>Telegram Proxy</b> — one-tap MTProto connect"),
            ("🌐 <b>Mini App</b> — all services in a clean professional UI"),
            ("📶 <b>Clean IPs</b> — best IPs for your operator"),
            ("🎬 <b>YouTube Downloader</b> — MP4/MP3 up to ~2 GB"),
            ("📸 <b>Instagram Downloader</b> — reels, posts & carousels"),
            ("📱 <b>Apps</b> — the right client app for your device"),
            ("📖 <b>Guide</b> — quick step-by-step connection help"),
            ("💬 <b>Support</b> — message us anytime"),
        ]
        pick = "👇 Choose an option:"
    else:
        welcome = f"👋 خوش آمدید به <b>{html.escape(brand)}</b>!" if brand else "👋 <b>خوش آمدید!</b> همه سرویس‌ها رایگان‌اند."
        lines = [
            ("🛡️ <b>کانفیگ وایرگارد</b> — ساخت کانفیگ رایگان WARP با اندپوینت تمیز و نویز ضد اختلال"),
            ("✈️ <b>پروکسی تلگرام</b> — اتصال فوری با یک کلیک"),
            ("🌐 <b>مینی‌اپ</b> — همه سرویس‌ها با ظاهر حرفه‌ای"),
            ("📶 <b>آی‌پی تمیز اپراتورها</b> — بهترین IP برای اپراتور شما"),
            ("🎬 <b>دانلودر یوتیوب</b> — ویدیو و موزیک تا حدود ۲ گیگ"),
            ("📸 <b>اینستاگرام دانلودر</b> — ریلز، پست و کروسل با کیفیت اصلی"),
            ("📱 <b>برنامه‌ها</b> — اپ مناسب دستگاه شما"),
            ("📖 <b>آموزش اتصال</b> — راهنمای قدم‌به‌قدم"),
            ("💬 <b>پشتیبانی</b> — هر وقت مشکل داشتی پیام بده"),
        ]
        pick = "👇 گزینه مورد نظر را انتخاب کنید:"
    return welcome + "\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(lines) + "\n━━━━━━━━━━━━━━━━━━━━\n" + pick


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    u = message.from_user
    if not u:
        return
    store.touch_user(u.id, u.username, u.full_name)
    lang = store.get_lang(u.id)
    if store.is_banned(u.id) and not _is_admin(u.id):
        await message.answer(tr(lang, "banned"))
        return
    if store.data["settings"].get("maintenance_mode") and not _is_admin(u.id):
        await message.answer(tr(lang, "maintenance"))
        return
    ok_lock, lock_txt, lock_kb = await _check_access_locks(message.bot, u.id)
    if not ok_lock:
        await message.answer(lock_txt, reply_markup=lock_kb, parse_mode="HTML")
        return
    await message.answer(
        _home_text(u.id),
        reply_markup=main_menu_kb(_is_admin(u.id), _has_panel(u.id), lang, store.data["settings"].get("webapp_url", "")),
        parse_mode="HTML",
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not message.from_user or not _is_admin(message.from_user.id):
        return
    t, m = _build_admin_dashboard()
    await message.answer(t, reply_markup=m, parse_mode="HTML")


@router.callback_query(F.data == "lock:check")
async def cb_lock_check(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    ok_lock, lock_txt, lock_kb = await _check_access_locks(cb.bot, uid)
    if not ok_lock:
        await _safe_answer(cb, "⚠️ Not verified yet.", show_alert=True)
        await _edit(cb, lock_txt, lock_kb)
        return
    await _safe_answer(cb, "✅ Verified!", show_alert=True)
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), store.get_lang(uid), store.data["settings"].get("webapp_url", "")))


@router.callback_query(F.data == "lock:yt_confirm")
async def cb_lock_yt_confirm(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    store.set_yt_verified(uid, True)
    ok_lock, lock_txt, lock_kb = await _check_access_locks(cb.bot, uid)
    if not ok_lock:
        await _safe_answer(cb, "✅")
        await _edit(cb, lock_txt, lock_kb)
        return
    await _safe_answer(cb, "✅ Unlocked!", show_alert=True)
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), store.get_lang(uid), store.data["settings"].get("webapp_url", "")))


@router.callback_query(F.data == "m:home")
async def cb_home(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _safe_answer(cb)
    uid = cb.from_user.id
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), store.get_lang(uid), store.data["settings"].get("webapp_url", "")))


@router.callback_query(F.data == "m:lang")
async def cb_lang(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    lang = store.toggle_lang(uid)
    await _safe_answer(cb, "English" if lang == "en" else "فارسی")
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), lang, store.data["settings"].get("webapp_url", "")))


# ==================== 1. WG FLOW (WARP + ANTI-FILTER AWG) ====================


# ==================== 2.5. TELEGRAM MTPROTO PROXIES (AutoVless) ====================
@router.callback_query(F.data.in_({"m:mtproto", "m:mtproto:refresh"}))
async def cb_mtproto_proxies(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    force = cb.data.endswith(":refresh")
    await _safe_answer(cb, "🔍 در حال تست زنده پروکسی‌ها..." if force else "⏳...")
    if force:
        await _edit(cb, "⏳ <b>در حال دریافت و تست پینگ زنده پروکسی‌های MTProto...</b>", kb([[btn("⏳...", callback_data="cf:noop", style="primary")]]))

    proxies = await fetch_and_test_mtproto_proxies(force=force, limit=8)
    lines = []
    rows = []
    for idx, p in enumerate(proxies, start=1):
        ms_txt = f"🟢 {int(round(p['ms']))}ms" if p.get("ms") is not None else "⚡ Auto"
        lines.append(f"{idx}. <code>{html.escape(p['server'])}:{p['port']}</code> — <b>{ms_txt}</b>")
        rows.append([btn(f"✈️ اتصال پروکسی #{idx} ({ms_txt})", url=p["web"], style="success")])

    rows.append([btn("🔄 تست و بروزرسانی زنده", callback_data="m:mtproto:refresh", style="primary")])
    rows.append([btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")])
    text = (
        f"{tr(lang, 'mtproto_title')}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{tr(lang, 'mtproto_desc')}\n\n"
        + ("\n".join(lines) or "⚠️ پروکسی یافت نشد.")
    )
    await _edit(cb, text, kb(rows))


# ==================== 2.6 YOUTUBE DOWNLOADER (MP4 / MP3) ====================
_YT_JOBS: dict[int, dict] = {}   # uid -> pending job {url, title, choices}
_YT_BUSY: set[int] = set()


@router.callback_query(F.data == "yt:open")
async def cb_yt_open(cb: CallbackQuery, state: FSMContext) -> None:
    """YouTube downloader entry — wait for a link."""
    await state.clear()
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    if lang == "fa":
        text = (
            "🎬 <b>دانلودر یوتیوب</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "لینک ویدیوی یوتیوب را بفرستید تا با کیفیت‌های مختلف\n"
            "<b>MP4 (ویدیو)</b> و <b>MP3 (فقط صوت)</b> آماده دانلود شود.\n\n"
            "📎 مثال:\n<code>https://youtu.be/dQw4w9WgXcQ</code>\n\n"
            "💡 تا ۴۵ مگابایت داخل تلگرام ارسال می‌شود؛\n"
            "فایل‌های بزرگ‌تر (تا حدود ۲ گیگ) به‌صورت <b>لینک دانلود مستقیم</b> تحویل داده می‌شوند."
        )
    else:
        text = (
            "🎬 <b>YouTube Downloader</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Send a YouTube link and pick a quality —\n"
            "<b>MP4 (video)</b> or <b>MP3 (audio only)</b>.\n\n"
            "📎 Example:\n<code>https://youtu.be/dQw4w9WgXcQ</code>\n\n"
            "💡 Up to 45 MB is sent inside Telegram;\n"
            "bigger files (up to ~2 GB) are delivered as a <b>direct download link</b>."
        )
    await _edit(cb, text, kb([[btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="yt:cancel", style="danger")]]))
    await state.set_state(Flow.yt_link)


@router.callback_query(F.data == "yt:cancel")
async def cb_yt_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    _YT_JOBS.pop(cb.from_user.id, None)
    await _safe_answer(cb)
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), lang, store.data["settings"].get("webapp_url", "")))


@router.message(Flow.yt_link)
async def handle_yt_link(message: Message, state: FSMContext) -> None:
    u = message.from_user
    if not u or not message.text:
        return
    uid = u.id
    lang = store.get_lang(uid)
    url = yt_parse_url(message.text)
    if not url:
        await message.answer(
            "⚠️ <b>لینک معتبر نیست.</b> لطفاً فقط لینک یوتیوب بفرستید (ویدیو، Shorts یا Live).\n\n🎬 دوباره تلاش کنید:"
            if lang == "fa" else
            "⚠️ <b>Invalid link.</b> Send a YouTube video / Shorts / Live link only.\n\n🎬 Try again:",
            parse_mode="HTML",
        )
        return  # stay in Flow.yt_link so the user can retry
    wait = await message.answer(
        "🔎 <b>در حال دریافت اطلاعات ویدیو...</b>" if lang == "fa" else "🔎 <b>Fetching video info...</b>",
        parse_mode="HTML",
    )
    try:
        info = await asyncio.to_thread(yt_extract_info, url)
    except Exception as exc:
        msg = str(exc)
        if "یوتیوب موقتاً" in msg or "در دسترس نیست" in msg:  # friendly error from yt_service
            await wait.edit_text(
                f"⏳ <b>{html.escape(msg)}</b>\n\n💡 چند لحظه بعد لینک را دوباره بفرستید."
                if lang == "fa" else
                f"⏳ <b>{html.escape(msg)}</b>\n\n💡 Send the link again in a few minutes.",
                parse_mode="HTML",
            )
            return
        await wait.edit_text(
            f"❌ <b>دریافت اطلاعات ناموفق بود.</b>\n<code>{html.escape(msg[:180])}</code>\n\nدوباره لینک را بفرستید."
            if lang == "fa" else
            f"❌ <b>Failed to fetch video info.</b>\n<code>{html.escape(msg[:180])}</code>",
            parse_mode="HTML",
        )
        return
    thumb = str(info.get("thumbnail") or "")
    if thumb:
        try:
            await message.answer_photo(thumb, caption=f"🎬 <b>{html.escape(str(info.get('title') or ''))[:160]}</b>", parse_mode="HTML")
        except Exception:
            pass
    choices = yt_pick_choices(info, max_mb=max(yt_MAX_MB, yt_web_cap_mb()))
    if not choices:
        await wait.edit_text(
            "❌ <b>هیچ خروجی قابل ارسالی پیدا نشد</b> — ویدیو خیلی طولانی یا محدود است. ویدیوی کوتاه‌تری امتحان کنید."
            if lang == "fa" else
            "❌ <b>No deliverable quality found</b> — the video is too long or restricted. Try a shorter one.",
            parse_mode="HTML",
        )
        return
    await state.clear()
    _YT_JOBS[uid] = {"url": url, "title": str(info.get("title") or "video")[:70], "choices": choices, "info": info}
    dur = int(info.get("duration") or 0)
    dur_lbl = f"{dur // 60}:{dur % 60:02d}" if dur else "-"
    rows = []
    for fid, ch in choices.items():
        emo = "🎬" if ch["kind"] == "mp4" else "🎵"
        mb = ch["size_bytes"] / (1024 * 1024)
        big = " 🔗" if mb > yt_MAX_MB else ""
        rows.append([btn(f"{emo} {yt_choice_label(ch)}{big}", callback_data=f"yt:dl:{fid}", style="primary")])
    rows.append([btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="yt:cancel", style="danger")])
    title = html.escape(_YT_JOBS[uid]["title"])
    hint_big = (
        "\n💡 کیفیت‌های با نشان 🔗 (بیش از ۴۵ مگ) به‌صورت لینک دانلود تحویل می‌شوند."
        if lang == "fa" else
        "\n💡 Qualities marked 🔗 (>45 MB) are delivered as a download link."
    ) if any(c["size_bytes"] / (1024 * 1024) > yt_MAX_MB for c in choices.values()) else ""
    txt = (
        f"✅ <b>{title}</b>\n⏱ مدت: {dur_lbl}\n\n👇 کیفیت مورد نظر را انتخاب کنید:{hint_big}"
        if lang == "fa" else
        f"✅ <b>{title}</b>\n⏱ Duration: {dur_lbl}\n\n👇 Pick a quality:{hint_big}"
    )
    try:
        await wait.edit_text(txt, parse_mode="HTML", reply_markup=kb(rows), disable_web_page_preview=True)
    except TelegramBadRequest:
        try:
            await wait.delete()
        except Exception:
            pass
        await message.answer(txt, parse_mode="HTML", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("yt:dl:"))
async def cb_yt_dl(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    job = _YT_JOBS.get(uid)
    fid = cb.data.split(":")[2] if cb.data and cb.data.count(":") >= 2 else ""
    if not job or fid not in job["choices"]:
        await _safe_answer(cb, "⏳ این پیشنهاد منقضی شده — لینک را دوباره بفرستید." if lang == "fa" else "Expired — send the link again.", show_alert=True)
        return
    if uid in _YT_BUSY:
        await _safe_answer(cb, "⏳ یک دانلود دیگر در جریان است — کمی صبر کنید." if lang == "fa" else "Another download is running — please wait.", show_alert=True)
        return
    choice = job["choices"][fid]
    mb = choice["size_bytes"] / (1024 * 1024)
    if mb > yt_MAX_MB:
        await _safe_answer(cb, "🔗 دانلود بزرگ شروع شد...")
        await _yt_bigfile_flow(cb, job, fid, choice, lang)
        return
    await _safe_answer(cb, "⏳ دانلود شروع شد...")
    if not cb.message:
        return
    _YT_BUSY.add(uid)
    status = await cb.message.answer(
        f"⏳ <b>در حال دانلود {yt_choice_label(choice)} ...</b>\n💡 بسته به حجم ممکن است تا یک دقیقه طول بکشد."
        if lang == "fa" else
        f"⏳ <b>Downloading {yt_choice_label(choice)} ...</b>\n💡 This can take up to a minute.",
        parse_mode="HTML",
    )
    tmp_dir = f"/tmp/yt_{uid}"
    path = ""
    try:
        path = await asyncio.to_thread(yt_download, job["url"], choice, tmp_dir)
        title = job["title"]
        if choice["kind"] == "mp4":
            await cb.message.answer_video(
                FSInputFile(path, filename=yt_safe_filename(title, "mp4")),
                caption=f"🎬 <b>{html.escape(title)}</b>"[:250],
                parse_mode="HTML",
                supports_streaming=True,
            )
        else:
            await cb.message.answer_audio(
                FSInputFile(path, filename=yt_safe_filename(title, "mp3")),
                title=title[:60],
                performer="YouTube",
            )
        try:
            await status.delete()
        except Exception:
            pass
        _YT_JOBS.pop(uid, None)
        await cb.message.answer(
            "✅ <b>آماده شد!</b> برای دانلود بعدی دوباره لینک یوتیوب بفرستید."
            if lang == "fa" else
            "✅ <b>Done!</b> Send another YouTube link anytime.",
            parse_mode="HTML",
            reply_markup=back_home_kb("m:home", lang),
        )
    except Exception as exc:
        logger.exception("YouTube download failed for %s", uid)
        msg = str(exc)
        try:
            if "یوتیوب موقتاً" in msg or "در دسترس نیست" in msg:  # friendly error from yt_service
                await status.edit_text(
                    f"⏳ <b>{html.escape(msg)}</b>\n\n💡 چند لحظه بعد دوباره امتحان کنید."
                    if lang == "fa" else
                    f"⏳ <b>{html.escape(msg)}</b>\n\n💡 Try again in a few minutes.",
                    parse_mode="HTML",
                )
            else:
                await status.edit_text(
                    f"❌ <b>دانلود ناموفق بود:</b>\n<code>{html.escape(msg[:200])}</code>\n\n💡 کیفیت پایین‌تر را امتحان کنید."
                    if lang == "fa" else
                    f"❌ <b>Download failed:</b>\n<code>{html.escape(msg[:200])}</code>\n\n💡 Try a lower quality.",
                    parse_mode="HTML",
                )
        except Exception:
            pass
    finally:
        _YT_BUSY.discard(uid)
        if path:
            try:
                import os as _os
                _os.remove(path)
            except Exception:
                pass
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


async def _yt_bigfile_flow(cb: CallbackQuery, job: dict, fid: str, choice: dict, lang: str) -> None:
    """Files above the Telegram 45 MB cap: download on the server through the
    shared web-job system, then hand the user a direct HTTPS download link
    (same pipeline the Mini App uses)."""
    uid = cb.from_user.id
    if uid in _YT_BUSY:
        await _safe_answer(cb, "⏳ یک دانلود دیگر در جریان است — کمی صبر کنید." if lang == "fa" else "Another download is running — please wait.", show_alert=True)
        return
    base = str(store.data["settings"].get("webapp_url") or "").strip()
    if not base.startswith("https://"):
        await _safe_answer(cb, "⚠️ برای فایل‌های بزرگ لینک مینی‌اپ تنظیم نشده — از مینی‌اپ استفاده کنید." if lang == "fa" else "⚠️ Mini App URL is not configured for big files — use the Mini App.", show_alert=True)
        return
    _YT_BUSY.add(uid)
    status: Message | None = None
    try:
        if not cb.message:
            return
        status = await cb.message.answer(
            f"⏳ <b>در حال دانلود {yt_choice_label(choice)} روی سرور...</b>\n💡 فایل بزرگ است — لینک دانلود مستقیم برایتان ساخته می‌شود."
            if lang == "fa" else
            f"⏳ <b>Downloading {yt_choice_label(choice)} on the server...</b>\n💡 Big file — a direct download link will be generated.",
            parse_mode="HTML",
        )
        desc = await yt_create_job(uid, job["url"], info=job.get("info") or {}, choices=job["choices"])
        jid = desc["jid"]
        res = await yt_begin_download(jid, fid)
        if not res.get("ok"):
            msg = res.get("error", "failed")
            if status:
                await status.edit_text(f"❌ <code>{html.escape(str(msg)[:200])}</code>", parse_mode="HTML")
            return
        deadline = asyncio.get_event_loop().time() + 30 * 60
        last_pct = -1
        while True:
            await asyncio.sleep(4)
            st = yt_job_status(jid)
            if not st.get("ok"):
                break
            if st.get("status") == "done":
                link = media_file_url("yt", jid, fid, base)
                mb_lbl = f" (~{choice['size_bytes'] / (1024 * 1024):.0f}MB)"
                txt = (
                    f"✅ <b>آماده شد!</b>{mb_lbl}\n👇 برای ذخیره روی دکمه بزنید (در مرورگر دانلود می‌شود):"
                    if lang == "fa" else
                    f"✅ <b>Ready!</b>{mb_lbl}\n👇 Tap to save (downloads in your browser):"
                )
                rows = [[btn("⬇️ دانلود فایل / Save file", url=link, style="success")],
                        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]
                if status:
                    try:
                        await status.edit_text(txt, parse_mode="HTML", reply_markup=kb(rows), disable_web_page_preview=True)
                    except TelegramBadRequest:
                        await cb.message.answer(txt, parse_mode="HTML", reply_markup=kb(rows))
                else:
                    await cb.message.answer(txt, parse_mode="HTML", reply_markup=kb(rows))
                _YT_JOBS.pop(uid, None)
                return
            if st.get("status") == "error":
                msg = str(st.get("error") or "")
                friendly = msg if ("یوتیوب" in msg or "در دسترس" in msg) else None
                txt = (
                    f"❌ <b>دانلود ناموفق بود:</b>\n<code>{html.escape((friendly or msg)[:200])}</code>\n\n💡 کیفیت پایین‌تر را امتحان کنید."
                    if lang == "fa" else
                    f"❌ <b>Download failed:</b>\n<code>{html.escape((friendly or msg)[:200])}</code>\n\n💡 Try a lower quality."
                )
                if status:
                    try:
                        await status.edit_text(txt, parse_mode="HTML")
                    except TelegramBadRequest:
                        pass
                return
            pct = int(st.get("pct") or 0)
            if pct != last_pct and status:
                last_pct = pct
                try:
                    filled = max(0, min(10, pct // 10))
                    bar = f"[{'█' * filled}{'░' * (10 - filled)}] {pct}%"
                    await status.edit_text(
                        f"⏳ <b>در حال دانلود {yt_choice_label(choice)} روی سرور...</b>\n<code>{bar}</code>"
                        if lang == "fa" else
                        f"⏳ <b>Downloading {yt_choice_label(choice)} on the server...</b>\n<code>{bar}</code>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            if asyncio.get_event_loop().time() > deadline:
                if status:
                    try:
                        await status.edit_text("⏳ <b>زمان انتظار تمام شد</b> — از مینی‌اپ برای فایل‌های بسیار بزرگ استفاده کنید.", parse_mode="HTML")
                    except Exception:
                        pass
                return
    except Exception as exc:
        logger.exception("big YT download failed for %s", uid)
        if status:
            try:
                await status.edit_text(f"❌ <code>{html.escape(str(exc)[:200])}</code>", parse_mode="HTML")
            except Exception:
                pass
    finally:
        _YT_BUSY.discard(uid)


# ==================== 2.7 INSTAGRAM DOWNLOADER (real, anonymous) ====================
_IG_JOBS: dict[int, dict] = {}   # uid -> pending job {url, title, owner, media, sizes}
_IG_BUSY: set[int] = set()


@router.callback_query(F.data == "ig:open")
async def cb_ig_open(cb: CallbackQuery, state: FSMContext) -> None:
    """Instagram downloader entry — wait for a link."""
    await state.clear()
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    if lang == "fa":
        text = (
            "📸 <b>دانلودر اینستاگرام</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "لینک پست، ریلز یا IGTV اینستاگرام را بفرستید تا ویدیو/عکس\n"
            "با کیفیت اصلی آماده دانلود شود (پست‌های عمومی).\n\n"
            "📎 مثال:\n<code>https://www.instagram.com/reel/XXXXXXXXXXX/</code>\n\n"
            "💡 کروسل (چند عکس/ویدیو) هم پشتیبانی می‌شود."
        )
    else:
        text = (
            "📸 <b>Instagram Downloader</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Send a public Instagram post / Reel / IGTV link and the\n"
            "video or photo is prepared at original quality.\n\n"
            "📎 Example:\n<code>https://www.instagram.com/reel/XXXXXXXXXXX/</code>\n\n"
            "💡 Carousels (multiple media) are supported."
        )
    await _edit(cb, text, kb([[btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="ig:cancel", style="danger")]]))
    await state.set_state(Flow.ig_link)


@router.callback_query(F.data == "ig:cancel")
async def cb_ig_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    _IG_JOBS.pop(cb.from_user.id, None)
    await _safe_answer(cb)
    uid = cb.from_user.id
    await _edit(cb, _home_text(uid), main_menu_kb(_is_admin(uid), _has_panel(uid), store.get_lang(uid), store.data["settings"].get("webapp_url", "")))


@router.message(Flow.ig_link)
async def handle_ig_link(message: Message, state: FSMContext) -> None:
    u = message.from_user
    if not u or not message.text:
        return
    uid = u.id
    lang = store.get_lang(uid)
    url = ig_service.parse_url(message.text)
    if not url:
        await message.answer(
            "⚠️ <b>لینک معتبر نیست.</b> لطفاً فقط لینک اینستاگرام بفرستید (پست، ریلز یا IGTV عمومی).\n\n📸 دوباره تلاش کنید:"
            if lang == "fa" else
            "⚠️ <b>Invalid link.</b> Send a public Instagram post / Reel / IGTV link only.\n\n📸 Try again:",
            parse_mode="HTML",
        )
        return  # stay in Flow.ig_link so the user can retry
    wait = await message.answer(
        "🔎 <b>در حال دریافت اطلاعات پست...</b>" if lang == "fa" else "🔎 <b>Fetching the post...</b>",
        parse_mode="HTML",
    )
    try:
        media = await asyncio.to_thread(ig_service.extract_media, url)
    except Exception as exc:
        msg = str(exc)
        await wait.edit_text(
            f"❌ <b>دریافت اطلاعات ناموفق بود.</b>\n<code>{html.escape(msg[:180])}</code>\n\nدوباره لینک را بفرستید."
            if lang == "fa" else
            f"❌ <b>Failed to fetch the post.</b>\n<code>{html.escape(msg[:180])}</code>\n\nSend the link again.",
            parse_mode="HTML",
        )
        return
    items = media.get("items") or []
    if not items:
        await wait.edit_text(
            "❌ رسانه‌ای پیدا نشد — پست عمومی است؟"
            if lang == "fa" else "❌ No media found — is the post public?",
            parse_mode="HTML",
        )
        return
    thumb = str(media.get("thumbnail") or "")
    if thumb:
        try:
            cap = f"📸 <b>{html.escape(str(media.get('owner') or ''))}</b>\n{html.escape(str(media.get('title') or '')[:140])}"
            await message.answer_photo(thumb, caption=cap[:480], parse_mode="HTML")
        except Exception:
            pass
    await state.clear()
    _IG_JOBS[uid] = {"url": url, "title": str(media.get("title") or "instagram")[:70],
                     "owner": str(media.get("owner") or ""), "media": media}
    rows = []
    for idx, it in enumerate(items):
        emo = "🎬" if it.get("kind") == "video" else "🖼"
        rows.append([btn(f"{emo} {'ویدیو' if it.get('kind') == 'video' else 'عکس'} #{idx + 1}",
                         callback_data=f"ig:dl:{idx}", style="primary")])
    rows.append([btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="ig:cancel", style="danger")])
    n_vid = sum(1 for it in items if it.get("kind") == "video")
    n_pic = len(items) - n_vid
    txt = (
        f"✅ <b>@{html.escape(str(media.get('owner') or ''))}</b>\n"
        f"🎬 {n_vid} ویدیو | 🖼 {n_pic} عکس\n\n👇 رسانه مورد نظر را انتخاب کنید:"
        if lang == "fa" else
        f"✅ <b>@{html.escape(str(media.get('owner') or ''))}</b>\n"
        f"🎬 {n_vid} video | 🖼 {n_pic} photo\n\n👇 Pick a media:"
    )
    try:
        await wait.edit_text(txt, parse_mode="HTML", reply_markup=kb(rows), disable_web_page_preview=True)
    except TelegramBadRequest:
        try:
            await wait.delete()
        except Exception:
            pass
        await message.answer(txt, parse_mode="HTML", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("ig:dl:"))
async def cb_ig_dl(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    job = _IG_JOBS.get(uid)
    try:
        idx = int(cb.data.split(":")[2])
    except Exception:
        idx = -1
    items = ((job or {}).get("media") or {}).get("items") or []
    if not job or idx < 0 or idx >= len(items):
        await _safe_answer(cb, "⏳ این پیشنهاد منقضی شده — لینک را دوباره بفرستید." if lang == "fa" else "Expired — send the link again.", show_alert=True)
        return
    if uid in _IG_BUSY:
        await _safe_answer(cb, "⏳ یک دانلود دیگر در جریان است — کمی صبر کنید." if lang == "fa" else "Another download is running — please wait.", show_alert=True)
        return
    item = items[idx]
    await _safe_answer(cb, "⏳ دانلود شروع شد...")
    if not cb.message:
        return
    _IG_BUSY.add(uid)
    status = await cb.message.answer(
        f"⏳ <b>در حال دانلود از اینستاگرام...</b>\n💡 بسته به حجم ممکن است تا یک دقیقه طول بکشد."
        if lang == "fa" else
        f"⏳ <b>Downloading from Instagram...</b>\n💡 This can take up to a minute.",
        parse_mode="HTML",
    )
    tmp_dir = f"/tmp/ig_{uid}"
    path = ""
    try:
        # Big videos: deliver through the server job system as a direct link
        size = await asyncio.to_thread(ig_service.probe_size, item["url"]) if item.get("kind") == "video" else 0
        mb = size / (1024 * 1024)
        if item.get("kind") == "video" and mb > ig_service.MAX_TG_MB:
            base = str(store.data["settings"].get("webapp_url") or "").strip()
            if base.startswith("https://"):
                desc = await ig_create_job(uid, job["url"], media=job["media"])
                jid, fid = desc["jid"], f"i{idx}"
                res = await ig_begin_download(jid, fid)
                if not res.get("ok"):
                    raise RuntimeError(res.get("error", "failed"))
                deadline = asyncio.get_event_loop().time() + 20 * 60
                while True:
                    await asyncio.sleep(4)
                    st = ig_job_status(jid)
                    if not st.get("ok") or st.get("status") == "error":
                        raise RuntimeError(str(st.get("error") or "download failed"))
                    if st.get("status") == "done":
                        break
                    if asyncio.get_event_loop().time() > deadline:
                        raise RuntimeError("timeout")
                link = media_file_url("ig", jid, fid, base)
                txt = (
                    f"✅ <b>آماده شد!</b> (~{mb:.0f}MB)\n👇 برای ذخیره روی دکمه بزنید:"
                    if lang == "fa" else
                    f"✅ <b>Ready!</b> (~{mb:.0f}MB)\n👇 Tap to save:"
                )
                try:
                    await status.edit_text(txt, parse_mode="HTML", reply_markup=kb([
                        [btn("⬇️ دانلود فایل / Save file", url=link, style="success")],
                        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
                    ]), disable_web_page_preview=True)
                except TelegramBadRequest:
                    await cb.message.answer(txt, parse_mode="HTML", reply_markup=kb([
                        [btn("⬇️ دانلود فایل / Save file", url=link, style="success")]]))
                _IG_JOBS.pop(uid, None)
                return
        path = await asyncio.to_thread(ig_service.download, item, tmp_dir,
                                       base_name=job.get("title") or "instagram")
        title = (job.get("title") or "instagram")[:60]
        if item.get("kind") == "video":
            await cb.message.answer_video(
                FSInputFile(path, filename=ig_service.safe_filename(title, "mp4")),
                caption=f"📸 @{html.escape(job.get('owner') or '')}"[:200],
                parse_mode="HTML",
                supports_streaming=True,
            )
        else:
            await cb.message.answer_photo(
                FSInputFile(path, filename=ig_service.safe_filename(title, "jpg")),
                caption=f"📸 @{html.escape(job.get('owner') or '')}"[:200],
                parse_mode="HTML",
            )
        try:
            await status.delete()
        except Exception:
            pass
        _IG_JOBS.pop(uid, None)
        await cb.message.answer(
            "✅ <b>آماده شد!</b> برای دانلود بعدی لینک اینستاگرام بفرستید."
            if lang == "fa" else
            "✅ <b>Done!</b> Send another Instagram link anytime.",
            parse_mode="HTML",
            reply_markup=back_home_kb("m:home", lang),
        )
    except Exception as exc:
        logger.exception("Instagram download failed for %s", uid)
        msg = str(exc)
        try:
            await status.edit_text(
                f"❌ <b>دانلود ناموفق بود:</b>\n<code>{html.escape(msg[:200])}</code>\n\n💡 دوباره لینک را بفرستید."
                if lang == "fa" else
                f"❌ <b>Download failed:</b>\n<code>{html.escape(msg[:200])}</code>\n\n💡 Send the link again.",
                parse_mode="HTML",
            )
        except Exception:
            pass
    finally:
        _IG_BUSY.discard(uid)
        if path:
            try:
                os.remove(path)
            except Exception:
                pass
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


# ==================== 3. WIREGUARD (WARP) — MAIN ENGINE (WarpScout architecture) ====================

# Strong anti-censorship applied automatically — users never pick profiles.
_WG_AUTO_PROFILE = "none"  # real WARP speaks stock WireGuard — junk lines break the handshake; use the AWG engine for obfuscation

_WG_PLATFORMS = ("android", "ios", "windows")


def _wg_plat_label(lang: str, platform: str) -> str:
    fa = {"android": "🤖 اندروید", "ios": "🍏 آیفون / آیپد", "windows": "🪟 ویندوز"}
    en = {"android": "🤖 Android", "ios": "🍏 iPhone / iPad", "windows": "🪟 Windows"}
    return (fa if lang == "fa" else en).get(platform, platform)


def _wg_plat_apps(lang: str, platform: str) -> str:
    fa = {
        "android": "🤖 <b>اپ‌های مناسب:</b> v2rayNG / MahsaNG",
        "ios": "🍏 <b>اپ مناسب:</b> Streisand",
        "windows": "🪟 <b>اپ‌های مناسب:</b> AmneziaWG / Hiddify",
    }
    en = {
        "android": "🤖 <b>Apps:</b> v2rayNG / MahsaNG",
        "ios": "🍏 <b>App:</b> Streisand",
        "windows": "🪟 <b>Apps:</b> AmneziaWG / Hiddify",
    }
    return (fa if lang == "fa" else en).get(platform, fa["android"])


def _wg_mode_title(lang: str, ip_mode: str) -> str:
    return {
        "ipv4": "🌐 IPv4",
        "ipv6": "🌐 IPv6",
        "dual": "🌐 IPv4 + IPv6",
    }.get(ip_mode, ip_mode)


@router.callback_query(F.data.in_({"wg:home", "m:warp"}))
async def cb_wg_home(cb: CallbackQuery, state: FSMContext) -> None:
    """Step 1/3 — device picker. Minimal flow: device -> IP mode -> config."""
    await state.clear()
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    ep4, ep6, ping = bg_engine.get_best_warp_endpoints()
    shortlist = bg_engine.get_warp_shortlist()
    ping_lbl = f"⚡ {int(round(ping))}ms" if ping else "—"
    if lang == "fa":
        text = (
            f"🛡️ <b>کانفیگ‌ساز رایگان وایرگارد</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📱 <b>دستگاه خود را انتخاب کنید:</b>\n\n"
            f"🟢 استخر سالم: <b>{len(shortlist)}</b> اندپوینت | بهترین پینگ: {ping_lbl}\n"
            "🔎 همه اندپوینت‌ها با تونل واقعی تست و رتبه‌بندی می‌شوند."
        )
    else:
        text = (
            f"🛡️ <b>Free WireGuard Config Maker</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📱 <b>Select your device:</b>\n\n"
            f"🟢 Healthy pool: <b>{len(shortlist)}</b> endpoints | best ping: {ping_lbl}\n"
            "🔎 Every endpoint is verified through a real tunnel and ranked."
        )
    markup = kb([
        [btn(_wg_plat_label(lang, "android"), callback_data="wg:plat:android", style="primary")],
        [btn(_wg_plat_label(lang, "ios"), callback_data="wg:plat:ios", style="primary")],
        [btn(_wg_plat_label(lang, "windows"), callback_data="wg:plat:windows", style="primary")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ])
    await _edit(cb, text, markup)


@router.callback_query(F.data.startswith("wg:plat:"))
async def cb_wg_plat(cb: CallbackQuery) -> None:
    """Step 2/3 — IP mode picker (IPv4 / IPv6 only, clean & simple)."""
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    platform = cb.data.split(":")[2]
    if platform not in _WG_PLATFORMS:
        platform = "android"
    if lang == "fa":
        text = (
            f"📱 <b>{_wg_plat_label(lang, platform)}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🌐 <b>یکی از دو مدل آی‌پی را انتخاب کنید:</b>\n\n"
            "• <b>IPv4</b> — مسیر اصلی، سازگار با اکثر اپراتورها\n"
            "• <b>IPv6</b> — مسیر جایگزین؛ وقتی IPv4 کند یا قطع است امتحانش کنید\n\n"
            "🎯 انتخاب اندپوینت سالم خودکار است؛ کانفیگ با <b>نویز ضد اختلال AmneziaWG</b>\n"
            "(بسته‌های فریب DPI) تحویل داده می‌شود و DNS هم داخل کانفیگ ساخته می‌شود."
        )
    else:
        text = (
            f"📱 <b>{_wg_plat_label(lang, platform)}</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🌐 <b>Pick one of the two IP modes:</b>\n\n"
            "• <b>IPv4</b> — main path, works on most carriers\n"
            "• <b>IPv6</b> — alternative path; try it when IPv4 is slow or blocked\n\n"
            "🎯 Endpoint selection is automatic; the config ships with <b>AmneziaWG anti-DPI noise</b>\n"
            "(junk packets that fool DPI) and DNS is built in."
        )
    markup = kb([
        [btn("🌐 IPv4", callback_data=f"wg:mode:ipv4:{platform}", style="primary"),
         btn("🌐 IPv6", callback_data=f"wg:mode:ipv6:{platform}", style="primary")],
        [btn("🔄 تغییر دستگاه" if lang == "fa" else "🔄 Change device", callback_data="wg:home", style="success")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ])
    await _edit(cb, text, markup)


@router.callback_query(F.data.startswith("wg:mode:"))
async def cb_wg_mode(cb: CallbackQuery) -> None:
    """Step 3/3 — one tap = fresh key + clean IP + ONE link + noise conf + stock conf."""
    parts = cb.data.split(":")
    if len(parts) != 4 or parts[2] not in ("ipv4", "ipv6") or parts[3] not in _WG_PLATFORMS:
        await _safe_answer(cb, "⚠️")
        return
    await _send_wg_config(cb, parts[2], parts[3], _WG_AUTO_PROFILE)


async def _send_wg_config(cb: CallbackQuery, ip_mode: str, platform: str, profile_id: str, exclude: set[str] | None = None) -> None:
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    await _safe_answer(cb, "⏳...")
    if not cb.message:
        return
    wait = await cb.message.answer(
        "⏳ <b>در حال ساخت کانفیگ و انتخاب اندپوینت سالم...</b>" if lang == "fa"
        else "⏳ <b>Building config & picking a healthy endpoint...</b>",
        parse_mode="HTML",
    )
    reg = await register_real_warp_device()
    if not reg.ok:
        await wait.edit_text(f"❌ <code>{html.escape(reg.error or '')}</code>", parse_mode="HTML", reply_markup=back_home_kb("wg:home", lang))
        return

    # V4.6 pre-delivery gate: the chosen endpoint must answer a REAL handshake NOW.
    fam = 6 if ip_mode == "ipv6" else 4
    picked = await bg_engine.pick_live_endpoint(fam, exclude=exclude)
    picked4 = picked if fam == 4 else await bg_engine.pick_live_endpoint(4, exclude=exclude)
    picked6 = picked if fam == 6 else await bg_engine.pick_live_endpoint(6, exclude=exclude)
    ep4, ep6, ping = picked4["endpoint"], picked6["endpoint"], (picked.get("rtt") if fam in (4, 6) else None)
    mtu_override = store.data["settings"].get("warp_mtu") or None
    b = build_warp_bundle(reg, ep4, ep6, platform, ip_mode=ip_mode, ping_ms=ping, brand=_brand_label(), profile_id=profile_id,  # type: ignore[arg-type]
                          mtu_override=int(mtu_override) if mtu_override else None)
    b["ping_ms"] = ping
    b["ir_ok"] = bool(picked.get("ir_ok"))
    b["ip_mode"] = ip_mode
    store.increment_stat(uid, "wg_generated")
    store.increment_stat(uid, "warp_generated")
    try:
        await wait.delete()
    except Exception:
        pass
    await _wg_send_bundle(cb.message, lang, b, ip_mode, platform, retry_cb=f"wg:mode:{ip_mode}:{platform}")


def _wg_record_delivery(uid: int, b: dict, platform: str) -> None:
    """Remember the last delivered endpoint so feedback buttons can act on it."""
    wl = store.data.setdefault("wg_last", {})
    wl[str(uid)] = {
        "endpoint": b.get("endpoint", ""), "ip_mode": b.get("ip_mode", "ipv4"),
        "platform": platform, "at": datetime.now(timezone.utc).isoformat(),
    }
    if len(wl) > 400:
        for k in sorted(wl.keys(), key=lambda x: wl[x].get("at", ""))[:len(wl) - 300]:
            wl.pop(k, None)
    store.save()


async def _wg_send_bundle(out_msg: Message, lang: str, b: dict, ip_mode: str, platform: str, retry_cb: str) -> None:
    """Minimal delivery: ONE wireguard:// link + ONE clean config file. No clutter."""
    _wg_record_delivery(out_msg.chat.id, b, platform)
    mode_title = _wg_mode_title(lang, ip_mode)
    ping = b.get("ping_ms")
    ping_lbl = f"🟢 {int(round(ping))}ms" if ping else ("🟢 سالم" if lang == "fa" else "🟢 healthy")
    ir_badge = " 🇮🇷" if b.get("ir_ok") else ""
    mtu = b.get("mtu") or "auto"
    if lang == "fa":
        txt = (
            f"✅ <b>کانفیگ وایرگارد {mode_title} آماده است</b>\n"
            f"🎯 {html.escape(b['endpoint'])}{ir_badge} — {ping_lbl} — MTU {mtu}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <code>{html.escape(b['wireguard_uri'])}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📄 فایل کانفیگ در پیام بعدی — در اپ وایرگارد یا Amnezia ایمپورت کنید.\n"
            "💡 اگر وصل نشد، دکمه «اندپوینت تازه» را بزنید."
        )
        cap = "📄 فایل کانفیگ وایرگارد — لینک بالا یا این فایل را ایمپورت کنید"
        fb_ok, fb_bad = "✅ وصل شد", "❌ وصل نشد"
    else:
        txt = (
            f"✅ <b>WireGuard config {mode_title} is ready</b>\n"
            f"🎯 {html.escape(b['endpoint'])}{ir_badge} — {ping_lbl} — MTU {mtu}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <code>{html.escape(b['wireguard_uri'])}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📄 Config file arrives next — import it into WireGuard or Amnezia.\n"
            "💡 If it fails, tap “Fresh endpoint”."
        )
        cap = "📄 WireGuard config file — import the link above or this file"
        fb_ok, fb_bad = "✅ Connected", "❌ Not working"
    await out_msg.answer(txt, parse_mode="HTML", disable_web_page_preview=True)
    await out_msg.answer_document(
        document=BufferedInputFile(b["awg_conf"].encode("utf-8"), filename=b["awg_filename"]),
        caption=cap,
        parse_mode="HTML",
        reply_markup=kb([
            [btn(fb_ok, callback_data="wg:fb:ok", style="success"),
             btn(fb_bad, callback_data="wg:fb:bad", style="danger")],
            [btn("🔄 اندپوینت تازه" if lang == "fa" else "🔄 Fresh endpoint", callback_data=retry_cb, style="success")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]),
    )


@router.callback_query(F.data.in_({"wg:fb:ok", "wg:fb:bad"}))
async def cb_wg_feedback(cb: CallbackQuery) -> None:
    """V4.6 live Iranian telemetry: the user IS the Iranian vantage point."""
    uid = str(cb.from_user.id)
    lang = store.get_lang(cb.from_user.id)
    rec = (store.data.get("wg_last") or {}).get(uid) or {}
    ep = rec.get("endpoint", "")
    if not ep:
        await _safe_answer(cb, "⚠️")
        return
    ok = cb.data == "wg:fb:ok"
    bg_engine.record_user_feedback(ep, ok)
    await _safe_answer(cb, "🇮🇷")
    if lang == "fa":
        good = "✅ <b>ممنون!</b> این اندپوینت برای همه کاربران اولویت گرفت."
        bad = (
            "😔 <b>ثبت شد.</b> این اندپوینت از لیست اولویت پایین می‌آید.\n\n"
            "❓ <b>با کدام اپ تست کردید؟</b>"
        )
    else:
        good = "✅ <b>Thanks!</b> This endpoint is now prioritized for everyone."
        bad = "😔 <b>Noted.</b> This endpoint is demoted.\n\n❓ <b>Which app did you test with?</b>"
    if ok:
        await cb.message.answer(good, parse_mode="HTML")
        return
    await cb.message.answer(
        bad,
        parse_mode="HTML",
        reply_markup=kb([
            [btn("📱 WireGuard رسمی", callback_data="wg:fb:app:wg", style="primary"),
             btn("🟢 v2rayNG/MahsaNG", callback_data="wg:fb:app:v2ray", style="primary")],
            [btn("🟣 Amnezia/AmneziaWG", callback_data="wg:fb:app:amnezia", style="primary"),
             btn("🔷 Hiddify", callback_data="wg:fb:app:hiddify", style="primary")],
            [btn("🔄 کانفیگ جایگزین با اندپوینت دیگر" if lang == "fa" else "🔄 Replacement config", callback_data="wg:fb:alt", style="success")],
        ]),
    )


@router.callback_query(F.data.startswith("wg:fb:app:"))
async def cb_wg_fb_app(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    app = cb.data.split(":")[2]
    rec = (store.data.get("wg_last") or {}).get(str(uid)) or {}
    platform = rec.get("platform", "android")
    ip_mode = rec.get("ip_mode", "ipv4")
    if app == "wg":
        # Official WireGuard app cannot import the noised conf — that is an app
        # mismatch, not a dead endpoint. Hand over a stock conf right away.
        await _safe_answer(cb)
        await cb.message.answer(
            "📲 اپ رسمی WireGuard فایل نویزدار را قبول نمی‌کند؛ فایل استاندارد برایتان ساختم:"
            if lang == "fa" else "📲 Official WireGuard can't import the noised file — here is a stock one:",
            parse_mode="HTML",
        )
        await _send_wg_config(cb, ip_mode, platform, "stock")
        return
    # Noise-capable app + still failing -> the endpoint is genuinely bad from Iran.
    ep = rec.get("endpoint", "")
    if ep:
        bg_engine.record_user_feedback(ep, False)
    await _safe_answer(cb, "🇮🇷")
    if lang == "fa":
        txt = (
            f"🧪 ثبت شد — <code>{html.escape(ep)}</code> از سمت اینترنت شما جواب نمی‌دهد.\n"
            "این اندپوینت خودکار از چرخه کانفیگ کاربران خارج می‌شود.\n\n"
            "👇 کانفیگ جایگزین با اندپوینت دیگر بسازم؟"
        )
        alt = "🔄 بله، کانفیگ جایگزین بده"
    else:
        txt = (f"🧪 Noted — <code>{html.escape(ep)}</code> does not answer from your network.\n"
               "It is being retired from the user pool automatically.\n\n👇 Build a replacement config?")
        alt = "🔄 Yes, build a replacement"
    await cb.message.answer(txt, parse_mode="HTML", reply_markup=kb([
        [btn(alt, callback_data="wg:fb:alt", style="success")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ]))


@router.callback_query(F.data == "wg:fb:alt")
async def cb_wg_fb_alt(cb: CallbackQuery) -> None:
    """Replacement config on a DIFFERENT endpoint (exclude the failed one)."""
    uid = cb.from_user.id
    rec = (store.data.get("wg_last") or {}).get(str(uid)) or {}
    ip_mode = rec.get("ip_mode", "ipv4")
    platform = rec.get("platform", "android")
    failed = rec.get("endpoint", "")
    await _safe_answer(cb, "⏳...")
    await _send_wg_config(cb, ip_mode, platform, _WG_AUTO_PROFILE, exclude={failed} if failed else None)


@router.callback_query(F.data.in_({"warp:scan_live", "wg:scan"}))
async def cb_warp_scan_live(cb: CallbackQuery) -> None:
    """Admin-only live WARP scan (WarpScout engine, tunnel-verified)."""
    if not _is_admin(cb.from_user.id):
        await _safe_answer(cb)
        return
    lang = store.get_lang(cb.from_user.id)
    if bg_engine.is_scanning:
        await _safe_answer(cb, f"⏳ {bg_engine.progress_pct}%", show_alert=True)
        return
    await _safe_answer(cb, "🔍 Scanning WARP...")
    await _edit(cb, f"🔍 <b>WARP Handshake Scan (WarpScout)</b>\n<code>{_progress_bar(10)}</code>", kb([[btn("⏳...", callback_data="cf:noop", style="primary")]]))

    async def _on_p(pct: int, msg: str) -> None:
        await _edit(cb, f"🔍 <b>WARP Handshake Scan (WarpScout)</b>\n<code>{_progress_bar(pct)}</code>\n{html.escape(msg)}", kb([[btn(f"⏳ {pct}%", callback_data="cf:noop", style="primary")]]))

    res = await bg_engine.run_warp_only_scan(on_progress=_on_p)
    ep4, ep6, ping = bg_engine.get_best_warp_endpoints()
    store.data["last_warp_scan_at"] = datetime.now(timezone.utc).isoformat()
    store.save()
    await _edit(
        cb,
        f"✅ <b>{tr(lang, 'wg_scan_done')}</b>\n<code>{_progress_bar(100)}</code>\n"
        f"IPv4: <code>{html.escape(ep4)}</code> ({res.get('warp_v4', 0)})\n"
        f"IPv6: <code>{html.escape(ep6)}</code> ({res.get('warp_v6', 0)}) | ⚡ {ping or 'Auto'}ms",
        kb([
            [btn("🛡️ ساخت کانفیگ وایرگارد" if lang == "fa" else "🛡️ Build WireGuard config", callback_data="wg:home", style="success")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="primary")],
        ]),
    )
# ==================== 4. CLEAN IPS, APPS, GUIDE, SUPPORT ====================
@router.callback_query(F.data == "m:isp")
async def cb_isp(cb: CallbackQuery) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    pools = store.data.get("operator_pools", {})
    text = (
        f"{tr(lang, 'isp_title')}\n━━━━━━━━━━━━━━━━━━━━\n"
        f"{tr(lang, 'home_pools', mci=len(pools.get('mci', [])), mtn=len(pools.get('mtn', [])), mkh=len(pools.get('mkh', [])))}"
    )
    markup = kb([
        [btn(op_label("mci", lang), callback_data="isp:show:mci", style="primary")],
        [btn(op_label("mtn", lang), callback_data="isp:show:mtn", style="primary")],
        [btn(op_label("mkh", lang), callback_data="isp:show:mkh", style="success")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="primary")],
    ])
    await _edit(cb, text, markup)


@router.callback_query(F.data.startswith("isp:show:"))
async def cb_isp_show(cb: CallbackQuery) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    op = cb.data.split(":")[2]
    ips = bg_engine.get_best_operator_ips(op, 10)
    lbl = op_label(op, lang)
    body = "\n".join(
        f"{i+1}. <code>{x['ip']}</code> | 🟢<b>{x.get('latency_ms') or 'Auto'}ms</b> | {x.get('colo', 'CF')}"
        for i, x in enumerate(ips)
    ) or "⏳..."
    v6 = bg_engine.get_best_operator_ipv6(op, 5)
    v6_body = "\n".join(f"🌐 <code>{x['ip']}</code>" for x in v6)
    rows = [[btn(tr(lang, "btn_back"), callback_data="m:isp", style="primary")]]
    await _edit(cb, f"📶 <b>{lbl}</b>\n━━━━━━━━━━━━━━━━━━━━\n{body}\n\n{v6_body}", kb(rows))


@router.callback_query(F.data == "m:apps")
async def cb_apps(cb: CallbackQuery) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    markup = kb([
        [btn("🔥 Hiddify (iOS / Android / Windows)", url="https://github.com/hiddify/hiddify-app/releases/latest", style="success")],
        [btn("🛡️ AmneziaWG (WARP Anti-DPI)", url="https://github.com/amnezia-vpn/amneziawg-android/releases/latest", style="primary")],
        [btn("🤖 v2rayNG (Android)", url="https://github.com/2dust/v2rayNG/releases/latest", style="primary")],
        [btn("🍏 Streisand (iOS)", url="https://apps.apple.com/app/streisand/id6450534064", style="primary")],
        [btn("🪟 v2rayN (Windows)", url="https://github.com/2dust/v2rayN/releases/latest", style="primary")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="primary")],
    ])
    await _edit(cb, tr(lang, "apps_title"), markup)


@router.callback_query(F.data == "m:guide")
async def cb_guide(cb: CallbackQuery) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    await _edit(cb, f"{tr(lang, 'guide_title')}\n━━━━━━━━━━━━━━━━━━━━\n{tr(lang, 'guide_body')}", back_home_kb("m:home", lang))


@router.callback_query(F.data == "m:support")
async def cb_support(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    cfg = store.data["settings"]
    sup_u = cfg.get("support_username", "").lstrip("@")
    sup_id = cfg.get("support_user_id") or (get_settings().owner_telegram_ids[0] if get_settings().owner_telegram_ids else 0)
    rows = []
    if sup_u:
        rows.append([btn(f"{tr(lang, 'btn_direct_chat')} (@{sup_u})", url=f"https://t.me/{sup_u}", style="success")])
        line = f"👤 @{html.escape(sup_u)}"
    elif sup_id:
        rows.append([btn(tr(lang, "btn_direct_chat"), url=f"tg://user?id={sup_id}", style="success")])
        line = f"👤 ID: <code>{sup_id}</code>"
    else:
        line = "👤 Online"
    rows.append([btn(tr(lang, "btn_send_ticket"), callback_data="sup:ticket", style="primary")])
    rows.append([btn(tr(lang, "btn_home"), callback_data="m:home", style="primary")])
    await _edit(cb, f"{tr(lang, 'support_title')}\n━━━━━━━━━━━━━━━━━━━━\n{line}", kb(rows))


@router.callback_query(F.data == "sup:ticket")
async def cb_sup_ticket(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    await state.set_state(Flow.waiting_support_msg)
    await _edit(cb, tr(lang, "ticket_prompt"), kb([[btn(tr(lang, "btn_cancel"), callback_data="m:support", style="danger")]]))


@router.message(Flow.waiting_support_msg)
async def handle_sup_msg(message: Message, state: FSMContext) -> None:
    u = message.from_user
    if not u:
        return
    lang = store.get_lang(u.id)
    tno = len(store.data.get("support_tickets", [])) + 1
    store.data["support_tickets"].append({"id": tno, "user_id": u.id, "text": message.text or "", "at": datetime.now(timezone.utc).isoformat()})
    store.save()
    await state.clear()
    for oid in get_settings().owner_telegram_ids:
        try:
            await message.bot.send_message(oid, f"📩 <b>Ticket #{tno}</b> from <a href='tg://user?id={u.id}'>{html.escape(u.full_name)}</a> (<code>{u.id}</code>):\n{html.escape(message.text or '')}", parse_mode="HTML")
        except Exception:
            pass
    await message.answer(tr(lang, "ticket_sent", id=tno), parse_mode="HTML", reply_markup=back_home_kb("m:home", lang))


# ==================== 5. ADMIN PANEL ====================
def _build_admin_dashboard() -> tuple[str, object]:
    sys_h = collect_system_health()
    pools = store.data.get("operator_pools", {})
    users = store.data.get("users", {})
    scan_st = f"⏳ {bg_engine.current_stage}" if bg_engine.is_scanning else "🟢 آماده"
    last_s = bg_engine.last_scan_at[:16].replace("T", " ") if bg_engine.last_scan_at else "-"
    man = bg_engine.get_manual_warp_overview()
    ws = bg_engine.get_warpscout_status()
    ws_last = (ws.get("last_scan_at") or "-")[:16].replace("T", " ")

    text = (
        f"🛠️ <b>پنل مدیریت ({CURRENT_WORKER_VERSION.upper()})</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 برند: <b>{html.escape(_brand_label('-'))}</b>\n"
        f"🛰 WarpScout: <b>{'🟢 فعال' if ws.get('available') else '🔴 نصب نیست'}</b> | آخرین اسکن: <code>{ws_last}</code>\n"
        f"🛡️ WARP: <b>{ws.get('v4_count', 0)}</b> v4 • <b>{ws.get('v6_count', 0)}</b> v6 | دستی: <b>{len(man['v4'])}</b>/<b>{len(man['v6'])}</b> | بهترین v4: <code>{html.escape(str(ws.get('best_v4') or '-'))}</code>\n"
        f"📶 IP اپراتورها: 🔵{len(pools.get('mci', []))} 🟡{len(pools.get('mtn', []))} 🟢{len(pools.get('mkh', []))}\n"
        f"👥 کاربران: <b>{len(users)}</b>\n"
        f"💻 CPU <b>{sys_h['cpu_percent']}%</b> | RAM <b>{sys_h['memory_percent']}%</b> | اسکنر: {scan_st} ({last_s})"
    )
    markup = kb([
        [btn("🛰 WarpScout (موتور اسکن)", callback_data="adm:wscout", style="success")],
        [btn("📋 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="primary"),
         btn("🇮🇷 تست ایرانی", callback_data="adm:irp", style="primary")],
        [btn("➕ اندپوینت تمیز", callback_data="adm:addep:4", style="primary"),
         btn("🏷 نام برند ربات", callback_data="adm:brand", style="primary")],
        [btn("🔄 اسکن کامل آی‌پی", callback_data="adm:scan_now", style="primary"),
         btn("👥 مدیریت کاربران", callback_data="adm:users:0", style="primary")],
        [btn("📢 ارسال همگانی", callback_data="adm:broadcast", style="success"),
         btn("⚙️ تنظیمات", callback_data="adm:settings", style="primary")],
        [btn("🔒 قفل تلگرام و یوتیوب", callback_data="adm:locks", style="primary")],
        [btn("🔙 صفحه اول", callback_data="m:home", style="danger")],
    ])
    return text, markup


@router.callback_query(F.data == "adm:home")
async def cb_adm_home(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        await _safe_answer(cb)
        return
    await state.clear()
    await _safe_answer(cb)
    t, m = _build_admin_dashboard()
    await _edit(cb, t, m)


@router.callback_query(F.data == "adm:brand")
async def cb_adm_brand(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    cur = _brand()
    await state.set_state(Flow.adm_brand)
    await _edit(
        cb,
        (
            "🏷 <b>تعیین نام برند ربات</b>\n\n"
            f"نام فعلی: <b>{html.escape(cur or '— (بدون برند)')}</b>\n\n"
            "نام جدید را بفرستید. این نام در صفحه اول ربات، لینک و فایل کانفیگ‌ها،\n"
            "مینی‌اپ و پیام‌های خوش‌آمد نمایش داده می‌شود.\n\n"
            "برای حذف برند، <code>-</code> را بفرستید."
        ),
        kb([[btn("❌ انصراف", callback_data="adm:home", style="danger")]]),
    )


@router.message(Flow.adm_brand)
async def handle_adm_brand(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if raw == "-":
        store.data["settings"]["brand_name"] = ""
        store.save()
        await state.clear()
        await message.answer("✅ برند حذف شد — نمایش بدون برند.", reply_markup=back_home_kb("adm:home"))
        return
    if not (1 <= len(raw) <= 32):
        await message.answer("⚠️ نام برند باید بین ۱ تا ۳۲ کاراکتر باشد. دوباره بفرستید:")
        return
    store.data["settings"]["brand_name"] = raw
    store.save()
    await state.clear()
    await message.answer(
        f"✅ برند روی <b>{html.escape(raw)}</b> تنظیم شد.\n"
        "این نام از این به بعد در صفحه اول، کانفیگ‌ها و مینی‌اپ نمایش داده می‌شود.",
        parse_mode="HTML",
        reply_markup=back_home_kb("adm:home"),
    )


@router.callback_query(F.data == "adm:scan_now")
async def cb_adm_scan(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    if bg_engine.is_scanning:
        await _safe_answer(cb, f"⏳ {bg_engine.progress_pct}%", show_alert=True)
        return
    await _safe_answer(cb, "🚀 اسکن آغاز شد!")
    await _edit(cb, f"🔍 <b>اسکن زنده</b>\n<code>{_progress_bar(5)}</code>", kb([[btn("⏳...", callback_data="cf:noop", style="primary")]]))

    async def _on_prog(pct: int, stage_msg: str) -> None:
        await _edit(cb, f"🔍 <b>اسکن زنده</b>\n<code>{_progress_bar(pct)}</code>\n{html.escape(stage_msg)}", kb([[btn(f"⏳ {pct}%", callback_data="cf:noop", style="primary")]]))

    res = await bg_engine.run_full_cycle(trigger="admin_live", on_progress=_on_prog)
    st = bg_engine.get_scanner_telemetry()
    await _edit(
        cb,
        f"✅ <b>اسکن توربو V4.0 کامل شد ({res.get('elapsed_sec', 0)}s)</b>\n"
        f"<code>{_progress_bar(100)}</code>\n"
        f"🔵 همراه اول: <b>{res.get('mci', 0)}</b> | 🟡 ایرانسل: <b>{res.get('mtn', 0)}</b> | 🟢 مخابرات: <b>{res.get('mkh', 0)}</b>\n"
        f"🌐 IPv6: <b>{res.get('v6_total', 0)}</b> | ⚡ بهترین پینگ: <b>{st.get('best_ping_ms', 0)}ms</b> | 🚀 اوج سرعت: <b>{st.get('peak_dl_mbps', 0)}M</b>\n"
        f"🛡 WARP: <b>{res.get('warp_v4', 0)}</b> v4 • <b>{res.get('warp_v6', 0)}</b> v6",
        kb([[btn("🔄 اسکن مجدد", callback_data="adm:scan_now", style="success")], [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")]]),
    )


@router.callback_query(F.data.startswith("adm:addep:"))
async def cb_adm_add_ep(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    fam = cb.data.split(":")[2]
    if fam not in ("4", "6"):
        return
    await state.update_data(ep_family=int(fam))
    await state.set_state(Flow.adm_add_ep)
    await _edit(cb, (
        f"➕ <b>جایگذاری دستی پوینت‌های تمیز (IPv{'4' if fam == '4' else '6'})</b>\n\n"
        "پوینت‌ها را بفرستید — <b>چند خطی هم می‌شود</b> و خانواده (v4/v6) خودکار تشخیص داده می‌شود:\n"
        "<code>162.159.192.1:2408</code>\n"
        "<code>[2606:4700:d0::a29f:c001]:2408</code>\n"
        "<code>162.159.192.1</code> — پورت پیش‌فرض 2408\n\n"
        "🔎 هر پوینت با <b>Handshake واقعی وایرگارد</b> تست می‌شود و به <b>اولویت اول</b> کانفیگ همه کاربران می‌رود.\n"
        "💡 برای تست از داخل ایران، بعد از جایگذاری «🇮🇷 تست ایرانی» را اجرا کنید."
    ), kb([[btn("❌ انصراف", callback_data="adm:eps", style="danger")]]))


@router.message(Flow.adm_add_ep)
async def handle_adm_add_ep(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    fam_pref = (await state.get_data()).get("ep_family", 4)
    raw = (message.text or "").strip()
    if not raw:
        return
    await state.clear()
    # V4.6: multi-line paste + auto family detection (v4/v6 pools get filled together).
    lines = [ln.strip() for ln in raw.replace(",", "\n").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    import ipaddress as _ipa

    def _detect_family(ln: str) -> int | None:
        host = ln.split(":", 1)[0].strip("[]") if not ln.startswith("[") else ln.rsplit("]:", 1)[0][1:]
        try:
            return _ipa.ip_address(host).version
        except Exception:
            return None

    targets: list[tuple[int, str]] = []
    for ln in lines:
        fam = _detect_family(ln) or fam_pref
        targets.append((fam, ln))
    if not targets:
        await message.answer("❌ هیچ اندپوینت معتبری پیدا نشد.", reply_markup=back_home_kb("adm:eps"))
        return
    wait = await message.answer(f"🔎 <b>در حال تست Handshake واقعی برای {len(targets)} اندپوینت...</b>", parse_mode="HTML")
    sem = asyncio.Semaphore(6)
    results: list[dict] = []

    async def _one(fam: int, ln: str) -> None:
        async with sem:
            res = await bg_engine.add_manual_warp_endpoint(fam, ln)
            res["_req"] = ln
            results.append(res)

    await asyncio.gather(*(_one(f, ln) for f, ln in targets))
    added_v4 = sum(1 for r in results if r.get("ok") and ":[" not in str(r.get("endpoint", "")) and "]" not in str(r.get("endpoint", "")))
    added_v6 = sum(1 for r in results if r.get("ok") and "]" in str(r.get("endpoint", "")))
    ok_rows, bad_rows = [], []
    for r in results:
        if not r.get("ok"):
            bad_rows.append(f"❌ {html.escape(r['_req'])} — {html.escape(str(r.get('error', 'خطا')))}")
        elif r.get("alive"):
            ok_rows.append(f"🟢 <code>{html.escape(r['endpoint'])}</code> — {int(round(r.get('rtt') or 0))}ms")
        else:
            ok_rows.append(f"🟡 <code>{html.escape(r['endpoint'])}</code> — از سمت سرور جواب نداد؛ ذخیره شد (اگر از ایران جواب بدهد اولویت می‌گیرد)")
    txt = (
        f"✅ <b>{len(results) - len(bad_rows)} اندپوینت جایگذاری شد</b> (v4: {added_v4} | v6: {added_v6})\n"
        "📌 همه پوینت‌های دستی <b>اولویت اول</b> کانفیگ کاربران می‌شوند.\n\n"
        + "\n".join(ok_rows[:24]) + ("\n\n" + "\n".join(bad_rows[:10]) if bad_rows else "")
    )
    await wait.edit_text(txt, parse_mode="HTML", reply_markup=kb([
        [btn("📋 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="success")],
        [btn("🇮🇷 تست ایرانی این پوینت‌ها", callback_data="adm:irp", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]))


def _ep_badge(e: dict) -> str:
    """V4.6 compact badge: 🇮🇷 ir-rtt, ⚡ server rtt, 📌 pinned, ⛔ disabled, 🔴 dead."""
    parts = []
    if e.get("ir_ok"):
        rtt = e.get("ir_rtt")
        parts.append(f"🇮🇷{int(round(float(rtt)))}ms" if rtt else "🇮🇷")
    if e.get("pinned") or e.get("manual"):
        parts.append("📌")
    if e.get("enabled") is False:
        parts.append("⛔")
    elif e.get("manual") and e.get("alive") is False:
        parts.append("🔴")
    if not e.get("ir_ok"):
        sp = e.get("tun_ping_ms") if e.get("source") == "warpscout" else e.get("latency_ms")
        if sp:
            parts.append(f"⚡{int(round(float(sp)))}ms")
        elif int(e.get("ir_fails") or 0) > 0:
            parts.append(f"❌x{e['ir_fails']}")
    return " ".join(parts) if parts else "—"


def _ep_pool_rows(fam: int, kind: str) -> list:
    key = f"manual_warp_v{fam}_pool" if kind == "manual" else f"warp_v{fam}_pool"
    pool = store.data.get(key, [])
    rows: list = []
    for idx, e in enumerate(pool):
        rows.append([btn(
            f"{e['endpoint']} • {_ep_badge(e)}",
            callback_data=f"adm:epact:{fam}:{kind}:{idx}",
            style="primary" if e.get("enabled", True) else "danger",
        )])
    return rows


@router.callback_query(F.data == "adm:eps")
async def cb_adm_eps(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ov = bg_engine.get_manual_warp_overview()
    ir = bg_engine.ir_stats()
    text = (
        "📋 <b>مدیریت اندپوینت‌های WARP</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "🥇 پوینت‌های <b>دستی/سنجاق‌شده</b> اول همه کانفیگ‌ها می‌روند.\n"
        "🇮🇷 پوینت‌های <b>تأییدشده از ایران</b> بعد از آن‌ها اولویت دارند.\n\n"
        f"✋ دستی: <b>{len(ov['v4'])}</b> v4 / <b>{len(ov['v6'])}</b> v6\n"
        f"🛰 اسکن‌شده: <b>{len(store.data.get('warp_v4_pool', []))}</b> v4 / <b>{len(store.data.get('warp_v6_pool', []))}</b> v6\n"
        f"🇮🇷 تأیید از ایران: <b>{ir['ir_ok']}</b> | ناموفق: <b>{ir['ir_fail']}</b> | رأی کاربران: 👍{ir['votes_ok']} 👎{ir['votes_bad']}"
    )
    rows = [
        [btn("➕ افزودن دستی", callback_data="adm:addep:4", style="success"),
         btn("🧹 پاک کردن همه", callback_data="adm:epclear", style="danger")],
        [btn(f"🌐 پوینت‌های IPv4 ({len(ov['v4']) + len(store.data.get('warp_v4_pool', []))})", callback_data="adm:eps:4", style="primary"),
         btn(f"🛰 پوینت‌های IPv6 ({len(ov['v6']) + len(store.data.get('warp_v6_pool', []))})", callback_data="adm:eps:6", style="primary")],
        [btn("🇮🇷 تست ایرانی", callback_data="adm:irp", style="success"),
         btn("🧯 حذف پوینت‌های مرده", callback_data="adm:epclean", style="primary")],
        [btn("🔁 تست سرور دستی‌ها", callback_data="adm:eptest", style="primary")],
        [btn("🛰 بخش WarpScout", callback_data="adm:wscout", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]
    await _edit(cb, text, kb(rows))


@router.callback_query(F.data.startswith("adm:eps:"))
async def cb_adm_eps_list(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    fam = int(cb.data.split(":")[2]) if cb.data.split(":")[2] in ("4", "6") else 4
    await _safe_answer(cb)
    rows = _ep_pool_rows(fam, "manual") + _ep_pool_rows(fam, "scan")
    if not rows:
        rows = [[btn("(empty) — استخر خالی است", callback_data="cf:noop", style="danger")]]
    rows.append([btn("➕ افزودن به این استخر", callback_data=f"adm:addep:{fam}", style="success")])
    rows.append([btn("🔙 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="primary")])
    text = (
        f"🌐 <b>اندپوینت‌های IPv{fam}</b>\n"
        "🥇 اولویت: 📌 دستی/سنجاق > 🇮🇷 تأیید ایران > بقیه\n"
        "روی هر پوینت بزنید تا مدیریتش کنید (سنجاق/قطع/حذف)."
    )
    await _edit(cb, text, kb(rows))


@router.callback_query(F.data.startswith("adm:epact:"))
async def cb_adm_epact(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    _, _, fam, kind, idx = cb.data.split(":")
    fam, idx = int(fam), int(idx)
    key = f"manual_warp_v{fam}_pool" if kind == "manual" else f"warp_v{fam}_pool"
    pool = store.data.get(key, [])
    if not (0 <= idx < len(pool)):
        await _safe_answer(cb, "⚠️")
        return
    e = pool[idx]
    st_en = e.get("enabled", True)
    st_pin = bool(e.get("pinned") or e.get("manual"))
    ir = e.get("ir_rtt")
    detail = (
        f"<code>{html.escape(e['endpoint'])}</code>\n\n"
        f"🇮🇷 تأیید ایران: <b>{'✅ ' + str(int(float(ir))) + 'ms' if ir else '—'}</b>\n"
        f"⚡ تست سرور: <b>{e.get('tun_ping_ms') or e.get('latency_ms') or '—'}</b>\n"
        f"👎 شکست‌ها: <b>{e.get('ir_fails', 0)}</b> | 👍 موفق: <b>{e.get('ir_votes_ok', 0)}</b>\n"
        f"وضعیت: {'⛔ قطع از سرویس' if not st_en else ('📌 اولویت اول' if st_pin else '🟢 فعال')}"
    )
    rows = [
        [btn("📌 سنجاق به صدر" if not st_pin else "📌 برداشتن سنجاق", callback_data=f"adm:epdo:{fam}:{kind}:{idx}:{'unpin' if st_pin else 'pin'}", style="success")],
        [btn("⛔ قطع از سرویس" if st_en else "✅ فعال‌سازی", callback_data=f"adm:epdo:{fam}:{kind}:{idx}:{'enable' if not st_en else 'disable'}", style="primary")],
        [btn("🧪 پاک کردن نتیجه تست ایران", callback_data=f"adm:epdo:{fam}:{kind}:{idx}:clear_ir", style="primary")],
        [btn("🗑 حذف کامل", callback_data=f"adm:epdo:{fam}:{kind}:{idx}:delete", style="danger")],
        [btn("🔙 بازگشت به لیست", callback_data=f"adm:eps:{fam}", style="primary")],
    ]
    await _edit(cb, detail, kb(rows))


@router.callback_query(F.data.startswith("adm:epdo:"))
async def cb_adm_epdo(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    _, _, fam, kind, idx, action = cb.data.split(":")
    res = bg_engine.endpoint_action(int(fam), kind, int(idx), action)
    await _safe_answer(cb, "✅" if res.get("ok") else "⚠️")
    if action == "delete":
        await cb_adm_eps(cb)
    else:
        await cb_adm_eps_list(cb)


@router.callback_query(F.data == "adm:epclear")
async def cb_adm_epclear(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    text = (
        "🧹 <b>پاک کردن همه پوینت‌ها</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "این کار <b>همه</b> استخرهای اندپوینت را خالی می‌کند:\n"
        f"🛰 اسکن‌شده: {len(store.data.get('warp_v4_pool', []))} v4 + {len(store.data.get('warp_v6_pool', []))} v6\n"
        f"✋ دستی: {len(store.data.get('manual_warp_v4_pool', []))} v4 + {len(store.data.get('manual_warp_v6_pool', []))} v6\n\n"
        "بعد از پاک‌کردن، تا اسکن بعدی کانفیگ‌ها با اندپوینت رسمی کلودفلر ساخته می‌شوند.\n"
        "⚠️ مطمئنید؟"
    )
    await _edit(cb, text, kb([
        [btn("🗑 بله، همه را پاک کن", callback_data="adm:epclear:go", style="danger")],
        [btn("❌ انصراف", callback_data="adm:eps", style="primary")],
    ]))


@router.callback_query(F.data == "adm:epclear:go")
async def cb_adm_epclear_go(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    counts = bg_engine.clear_all_warp_pools()
    total = sum(counts.values())
    await _safe_answer(cb, "🧹")
    await _edit(
        cb,
        f"🧹 <b>{total} پوینت پاک شد.</b>\n\nهمه استخرها خالی است. حالا یا دکمه «🛰 اسکن WarpScout» را بزنید،\nیا پوینت‌های خودتان را دستی جایگذاری کنید — همان‌ها اولویت اول می‌شوند.",
        kb([
            [btn("➕ جایگذاری دستی پوینت‌ها", callback_data="adm:addep:4", style="success")],
            [btn("🛰 اسکن WarpScout", callback_data="adm:wscout_run", style="primary")],
            [btn("📋 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="primary")],
        ]),
    )


@router.callback_query(F.data == "adm:epclean")
async def cb_adm_epclean(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    removed = bg_engine.remove_dead_endpoints()
    await _safe_answer(cb, "🧯")
    await _edit(
        cb,
        f"🧯 <b>{removed} پوینت مرده حذف شد</b> (تست سرور ندادند یا ۳ بار از ایران شکست خوردند).",
        kb([[btn("📋 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="primary")],
            [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")]]),
    )


@router.callback_query(F.data == "adm:eptest")
async def cb_adm_eptest(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb, "🔎 Testing...")
    await _edit(cb, "🔎 <b>در حال تست Handshake همه اندپوینت‌های دستی...</b>", kb([[btn("⏳...", callback_data="noop", style="primary")]]))
    res = await bg_engine.test_manual_warp_endpoints()
    await _edit(
        cb,
        f"✅ <b>تست کامل شد</b> — 🟢 سالم: <b>{res['alive']}</b> | 🔴 قطع: <b>{res['dead']}</b>\n"
        "اندپوینت‌های سالم بالای لیست اولویت قرار می‌گیرند.",
        kb([
            [btn("📋 لیست اندپوینت‌ها", callback_data="adm:eps", style="success")],
            [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
        ]),
    )


# ==================== V4.6 IRAN-VERIFIED POOL ====================
def _ensure_probe_token() -> str:
    tok = str(store.data["settings"].get("probe_token") or "")
    if not tok:
        tok = secrets.token_hex(16)
        store.data["settings"]["probe_token"] = tok
        store.save()
    return tok


def _render_irp_view() -> tuple[str, object]:
    ir = bg_engine.ir_stats()
    log = store.data.get("ir_log") or []
    last = log[-1] if log else None
    last_line = ""
    if last:
        last_line = f"آخرین نتیجه: <code>{str(last.get('at'))[:16].replace('T', ' ')}</code> — ✅{last.get('ok', 0)} / ❌{last.get('fail', 0)} ({last.get('src', '')})\n"
    text = (
        "🇮🇷 <b>تست ایرانی اندپوینت‌ها (Iran-Verified Pool)</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "اسکن سرور در فنلاند است؛ چیزی که مهم است این است که پوینت از <b>اینترنت ایران</b> جواب بدهد.\n"
        "این سیستم دقیقاً همین را می‌سنجد:\n\n"
        "۱️⃣ فایل ابزار را بگیرید و روی <b>یک اینترنت ایرانی</b> (لپ‌تاپ خودتان با اینترنت همراه اول/ایرانسل/مخابرات یا یک VPS ایران) اجرا کنید.\n"
        "۲️⃣ ابزار روی هر اندپوینت <b>Handshake واقعی WireGuard</b> می‌زند و نتیجه را به پنل برمی‌گرداند.\n"
        "۳️⃣ پوینت‌های سالم خودکار 🇮🇷 علامت می‌خورند و <b>روی کانفیگ همه کاربران</b> اولویت می‌گیرند.\n"
        "۴️⃣ دکمه‌های «✅ وصل شد / ❌ وصل نشد» بعد از هر کانفیگ هم همین کار را خودکار انجام می‌دهند.\n\n"
        f"🟢 تأییدشده از ایران: <b>{ir['ir_ok']}</b>\n"
        f"🔴 ناموفق از ایران: <b>{ir['ir_fail']}</b>\n"
        f"⚪ هنوز تست‌نشده: <b>{ir['untested']}</b> از <b>{ir['total']}</b>\n"
        f"🤝 رأی مستقیم کاربران: 👍 <b>{ir['votes_ok']}</b> | 👎 <b>{ir['votes_bad']}</b>\n"
        f"{last_line}\n"
        "دستور اجرا: <code>pip install cryptography</code> بعد <code>python iran_probe.py</code>"
    )
    rows = [
        [btn("📨 دریافت فایل ابزار تست", callback_data="adm:irp_file", style="success")],
        [btn("🔑 توکن جدید", callback_data="adm:irp_token", style="primary"),
         btn("📋 مدیریت اندپوینت‌ها", callback_data="adm:eps", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]
    return text, kb(rows)


@router.callback_query(F.data == "adm:irp")
async def cb_adm_irp(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await state.clear()
    await _safe_answer(cb)
    t, m = _render_irp_view()
    await _edit(cb, t, m)


@router.callback_query(F.data == "adm:irp_token")
async def cb_adm_irp_token(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    store.data["settings"]["probe_token"] = secrets.token_hex(16)
    store.save()
    await _safe_answer(cb, "🔑")
    t, m = _render_irp_view()
    await _edit(cb, t, m)


@router.callback_query(F.data == "adm:irp_file")
async def cb_adm_irp_file(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    token = _ensure_probe_token()
    webapp_url = str(store.data["settings"].get("webapp_url") or "").strip()
    if not webapp_url.startswith("http"):
        webapp_url = str(get_settings().public_base_url or "").strip() if hasattr(get_settings(), "public_base_url") else ""
    if not webapp_url:
        await _edit(cb, "❌ لینک مینی‌اپ (webapp_url) تنظیم نیست — اول از «⚙️ تنظیمات» لینک HTTPS مینی‌اپ را ست کنید.", kb([[btn("🔙 بازگشت", callback_data="adm:irp", style="primary")]]))
        return
    script = render_agent_script(webapp_url, token)
    await cb.message.answer_document(
        document=BufferedInputFile(script.encode("utf-8"), filename="iran_probe.py"),
        caption=(
            "🇮🇷 <b>ابزار تست ایرانی اندپوینت‌ها</b>\n"
            "۱) فایل را روی یک دستگاه با اینترنت ایران بگذارید (ویندوز/مک/لینوکس)\n"
            "۲) <code>pip install cryptography</code>\n"
            "۳) <code>python iran_probe.py</code>\n"
            "🔁 مداوم: <code>python iran_probe.py --watch 30</code>\n\n"
            "نتایج خودکار به پنل برمی‌گردد و پوینت‌های سالم 🇮🇷 روی کانفیگ همه کاربران اولویت می‌گیرند."
        ),
        parse_mode="HTML",
    )


# ==================== 5.1 WARPSCOUT ENGINE (admin) ====================
def _fmt_ts(ts: str | None) -> str:
    if not ts:
        return "-"
    try:
        return ts[:16].replace("T", " ") + " UTC"
    except Exception:
        return "-"


def _render_warpscout_view() -> tuple[str, object]:
    ws = bg_engine.get_warpscout_status()
    last = store.data.get("warpscout_last") or {}
    summ = ws.get("summaries") or {}
    def _s(key: str) -> str:
        s = summ.get(key) or {}
        if s.get("ok"):
            node = f" ({s.get('best_node') or '?'}/{s.get('best_country') or '?'})" if s.get("best_node") else ""
            ping = f" • ⚡{int(s['best_ping'])}ms" if s.get("best_ping") else ""
            return f"🟢 {s.get('working_count', 0)} سالم{node}{ping}"
        return f"🔴 {s.get('error') or 'اجرا نشده'}"
    text = (
        "🛰 <b>موتور اسکن WarpScout</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ وضعیت: <b>{'🟢 فعال' if ws.get('available') else '🔴 باینری نصب نیست'}</b>"
        f" | نسخه: <code>{html.escape(str(ws.get('version') or '?'))}</code>\n"
        f"🗂 اکانت WARP: <b>{'🟢 آماده' if ws.get('account') else '🟡 ثبت نشده (اولین اسکن خودش می‌سازد)'}</b>\n"
        f"⏱ اسکن خودکار: <b>هر {ws.get('interval_hours', 12)} ساعت</b> | آخرین اسکن: <code>{_fmt_ts(ws.get('last_scan_at'))}</code>\n"
        f"⌛ طول آخرین اسکن: <b>{ws.get('last_elapsed_sec') or '-'}s</b> | محرک: <code>{html.escape(str(ws.get('last_trigger') or '-'))}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🛡 AWG IPv4: {_s('awg_v4')}\n"
        f"🛡 AWG IPv6: {_s('awg_v6')}\n"
        f"🌐 WG استوک IPv4: {_s('wg_v4')}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 بهترین v4: <code>{html.escape(str(ws.get('best_v4') or '-'))}</code>\n"
        f"🏆 بهترین v6: <code>{html.escape(str(ws.get('best_v6') or '-'))}</code>\n"
        f"📦 استخر: <b>{ws.get('v4_count', 0)}</b> v4 • <b>{ws.get('v6_count', 0)}</b> v6 • <b>{ws.get('wg_count', 0)}</b> wg\n\n"
        "<i>هر اندپوینت با تونل واقعی (AWG/WG) و پینگ داخلی + LOSS تست می‌شود؛\n"
        "اندپوینت‌هایی که DPI وسط کار قطعشان می‌کند کنار گذاشته می‌شوند.</i>"
    )
    rows = [
        [btn("🚀 اسکن کامل الان (AWG v4+v6 + WG)", callback_data="adm:wscout_run", style="success")],
        [btn("🌐 فقط اسکن IPv6", callback_data="adm:wscout_v6", style="primary")],
        [btn("🏆 برترین اندپوینت‌ها", callback_data="adm:wscout_list", style="primary")],
        [btn("⏱ فاصله اسکن خودکار", callback_data="adm:wscout_int", style="primary")],
        [btn(f"{'⏸ غیرفعال‌سازی' if ws.get('enabled') else '▶️ فعال‌سازی'} اسکن WarpScout", callback_data="adm:wscout_tog", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="danger")],
    ]
    return text, kb(rows)


@router.callback_query(F.data == "adm:wscout")
async def cb_adm_wscout(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await state.clear()
    await _safe_answer(cb)
    t, m = _render_warpscout_view()
    await _edit(cb, t, m)


async def _run_warpscout_with_progress(cb: CallbackQuery, do_v4: bool, do_v6: bool, do_wg: bool) -> None:
    last_edit = {"pct": -10}

    async def _on_p(pct: int, msg: str) -> None:
        if pct - last_edit["pct"] < 8 and pct < 100:
            return
        last_edit["pct"] = pct
        try:
            await _edit(
                cb,
                f"🛰 <b>اسکن WarpScout در حال اجرا...</b>\n<code>{_progress_bar(pct)}</code>\n{html.escape(msg)}",
                kb([[btn(f"⏳ {pct}%", callback_data="cf:noop", style="primary")]]),
            )
        except Exception:
            pass

    res = await bg_engine.run_warpscout_scan_cycle(trigger="admin_live", do_v4=do_v4, do_v6=do_v6, do_wg=do_wg, on_progress=_on_p)
    if res.get("status") == "already_running":
        await _edit(cb, "⏳ یک اسکن دیگر در حال اجراست.", kb([[btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")]]))
        return
    if not res.get("ok"):
        await _edit(
            cb,
            f"❌ اسکن ناموفق: <code>{html.escape(str(res.get('error', '?')))}</code>",
            kb([[btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")]]),
        )
        return
    summ = res.get("summaries") or {}
    a4 = summ.get("awg_v4") or {}
    a6 = summ.get("awg_v6") or {}
    wg4 = summ.get("wg_v4") or {}
    lines = [f"✅ <b>اسکن WarpScout کامل شد ({res.get('elapsed_sec', 0)}s)</b>", f"<code>{_progress_bar(100)}</code>", ""]
    if a4:
        lines.append(f"🛡 AWG v4: <b>{a4.get('working_count', 0)}</b> سالم | بهترین: <code>{html.escape(str(a4.get('best') or '-'))}</code> {a4.get('best_node') or ''}")
    if a6:
        lines.append(f"🛡 AWG v6: <b>{a6.get('working_count', 0)}</b> سالم | بهترین: <code>{html.escape(str(a6.get('best') or '-'))}</code> {a6.get('best_node') or ''}")
    if wg4:
        lines.append(f"🌐 WG v4: <b>{wg4.get('working_count', 0)}</b> سالم | بهترین: <code>{html.escape(str(wg4.get('best') or '-'))}</code>")
    lines.append(f"\n📦 استخر نهایی: <b>{len(store.data.get('warp_v4_pool', []))}</b> v4 • <b>{len(store.data.get('warp_v6_pool', []))}</b> v6")
    await _edit(
        cb, "\n".join(lines),
        kb([
            [btn("🏆 برترین اندپوینت‌ها", callback_data="adm:wscout_list", style="primary")],
            [btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")],
            [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
        ]),
    )


@router.callback_query(F.data == "adm:wscout_run")
async def cb_adm_wscout_run(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    if bg_engine.is_scanning:
        await _safe_answer(cb, f"⏳ {bg_engine.progress_pct}%", show_alert=True)
        return
    await _safe_answer(cb, "🚀 اسکن WarpScout آغاز شد!")
    await _edit(
        cb,
        f"🛰 <b>اسکن WarpScout در حال اجرا...</b>\n<code>{_progress_bar(3)}</code>\nفاز ۱: آماده‌سازی اکانت و رنج‌ها...",
        kb([[btn("⏳ 3%", callback_data="cf:noop", style="primary")]]),
    )
    await _run_warpscout_with_progress(cb, do_v4=True, do_v6=True, do_wg=True)


@router.callback_query(F.data == "adm:wscout_v6")
async def cb_adm_wscout_v6(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    if bg_engine.is_scanning:
        await _safe_answer(cb, f"⏳ {bg_engine.progress_pct}%", show_alert=True)
        return
    await _safe_answer(cb, "🚀 اسکن IPv6 آغاز شد!")
    await _edit(
        cb,
        "🌐 <b>بررسی مسیر IPv6 و اجرای اسکن...</b>\n<code>" + _progress_bar(3) + "</code>",
        kb([[btn("⏳ 3%", callback_data="cf:noop", style="primary")]]),
    )
    has_v6 = await bg_engine.v6_capability_fresh()
    if not has_v6:
        await _edit(
            cb,
            "⚠️ <b>سرور هنوز مسیر خروجی IPv6 ندارد.</b>\n\n"
            "تونل‌تأییدِ اندپوینت‌های IPv6 نیاز به خروجی IPv6 از سرور دارد.\n"
            "تا زمانی که IPv6 از سمت ارائه‌دهنده واقعاً مسیر داده شود، استخر IPv6\n"
            "منتخب رسمی (Cloudflare) استفاده می‌شود و به‌محض فعال شدن مسیر،\n"
            "این دکمه اسکن واقعی v6 را اجرا و استخر را پر می‌کند.",
            kb([
                [btn("🔁 بررسی مجدد", callback_data="adm:wscout_v6", style="success")],
                [btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")],
            ]),
        )
        return
    await _run_warpscout_with_progress(cb, do_v4=False, do_v6=True, do_wg=False)


@router.callback_query(F.data == "adm:wscout_list")
async def cb_adm_wscout_list(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    v4 = store.data.get("warp_v4_pool", [])[:10]
    v6 = store.data.get("warp_v6_pool", [])[:8]
    lines = ["🏆 <b>برترین اندپوینت‌های WARP (تست تونل واقعی)</b>", "━━━━━━━━━━━━━━━━━━━━", "<b>IPv4:</b>"]
    for i, e in enumerate(v4, 1):
        ms = e.get("tun_ping_ms") or e.get("latency_ms")
        ms_s = f"{int(ms)}ms" if ms else "—"
        loss = e.get("loss_pct")
        loss_s = f" • LOSS {loss}%" if loss is not None else ""
        node = f" • {e.get('node')}/{e.get('node_country')}" if e.get("node") else ""
        proto = f" • {str(e.get('protocol') or '').upper()}" if e.get("protocol") else ""
        src = "🛰" if e.get("source") == "warpscout" else ("✋" if e.get("manual") else "🔧")
        lines.append(f"{src} <code>{html.escape(e['endpoint'])}</code> — ⚡{ms_s}{loss_s}{node}{proto}")
    lines.append("\n<b>IPv6:</b>")
    for i, e in enumerate(v6, 1):
        ms = e.get("tun_ping_ms") or e.get("latency_ms")
        ms_s = f"{int(ms)}ms" if ms else "—"
        node = f" • {e.get('node')}/{e.get('node_country')}" if e.get("node") else ""
        src = "🛰" if e.get("source") == "warpscout" else ("✋" if e.get("manual") else "🔧")
        lines.append(f"{src} <code>{html.escape(e['endpoint'])}</code> — ⚡{ms_s}{node}")
    lines.append("\n<i>🛰 = WarpScout • ✋ = دستی ادمین • 🔧 = اسکنر قدیمی\nاین لیست همان چیزی است که کانفیگ‌ساز به کاربران می‌دهد.</i>")
    await _edit(
        cb, "\n".join(lines),
        kb([
            [btn("🔄 اسکن مجدد", callback_data="adm:wscout_run", style="success")],
            [btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")],
            [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
        ]),
    )


@router.callback_query(F.data == "adm:wscout_int")
async def cb_adm_wscout_int(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    cur = int(store.data["settings"].get("auto_scan_interval_hours", 12))
    await _edit(
        cb,
        f"⏱ <b>فاصله اسکن خودکار WarpScout</b>\n\nفعلی: <b>هر {cur} ساعت</b>\n\nیک بازه انتخاب کنید:",
        kb([
            [btn("6 ساعت", callback_data="adm:wscout_int:6", style="primary"),
             btn("12 ساعت ✅" if cur == 12 else "12 ساعت", callback_data="adm:wscout_int:12", style="success"),
             btn("24 ساعت", callback_data="adm:wscout_int:24", style="primary")],
            [btn("48 ساعت", callback_data="adm:wscout_int:48", style="primary"),
             btn("3 ساعت", callback_data="adm:wscout_int:3", style="primary")],
            [btn("🛰 WarpScout", callback_data="adm:wscout", style="primary")],
        ]),
    )


@router.callback_query(F.data.startswith("adm:wscout_int:"))
async def cb_adm_wscout_int_set(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    try:
        hours = int(cb.data.split(":")[2])
    except Exception:
        hours = 12
    hours = max(1, min(72, hours))
    store.data["settings"]["auto_scan_interval_hours"] = hours
    store.save()
    await _safe_answer(cb, f"✅ هر {hours} ساعت", show_alert=True)
    t, m = _render_warpscout_view()
    await _edit(cb, t, m)


@router.callback_query(F.data == "adm:wscout_tog")
async def cb_adm_wscout_tog(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    cur = bool(store.data["settings"].get("warpscout_enabled", True))
    store.data["settings"]["warpscout_enabled"] = not cur
    store.save()
    await _safe_answer(cb, "✅", show_alert=True)
    t, m = _render_warpscout_view()
    await _edit(cb, t, m)


@router.callback_query(F.data.startswith("adm:users:"))
async def cb_adm_users(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    page = int(cb.data.split(":")[2])
    per_page = 6
    all_u = sorted(store.data.get("users", {}).values(), key=lambda x: x.get("last_seen", ""), reverse=True)
    chunk = all_u[page * per_page : (page + 1) * per_page]
    rows = []
    for u in chunk:
        uid = u["telegram_id"]
        b = "🚫" if u.get("is_banned") else ("🚀" if _has_panel(uid) else "👤")
        nm = f"@{u['username']}" if u.get("username") else (u.get("full_name") or str(uid))
        rows.append([btn(f"{b} {nm[:20]} | {uid}", callback_data=f"adm:uview:{uid}", style="primary")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️", callback_data=f"adm:users:{page-1}", style="primary"))
    if (page + 1) * per_page < len(all_u):
        nav.append(btn("➡️", callback_data=f"adm:users:{page+1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔎 جستجو", callback_data="adm:usearch", style="success")])
    rows.append([btn("🔙 پنل مدیریت", callback_data="adm:home", style="danger")])
    await _edit(cb, f"👥 <b>کاربران ({len(all_u)})</b>", kb(rows))


def _render_user_card(target_uid: int) -> tuple[str, object]:
    u = store.data.get("users", {}).get(str(target_uid))
    if not u:
        return "❌ یافت نشد.", back_home_kb("adm:users:0")
    p = store.data.get("panels", {}).get(str(target_uid))
    txt = (
        f"👤 <code>{target_uid}</code> | {html.escape(u.get('full_name') or '-')} (@{html.escape(u.get('username') or '-')})\n"
        f"🚦 {'🚫 مسدود' if u.get('is_banned') else '🟢 فعال'} | 🚀 <code>{html.escape(p['host']) if p else '-'}</code>\n"
        f"📊 {u.get('configs_generated', 0)} Cfg • {u.get('warp_generated', 0)} WARP"
    )
    ban_b = btn("✅ رفع مسدودی", callback_data=f"adm:uban:{target_uid}", style="success") if u.get("is_banned") else btn("🚫 مسدود", callback_data=f"adm:uban:{target_uid}", style="danger")
    rows = [[ban_b, btn("✉️ پیام", callback_data=f"adm:udm:{target_uid}", style="primary")]]
    if p:
        rows.append([btn("🗑️ حذف پنل کاربر", callback_data=f"adm:ureset:{target_uid}", style="danger")])
    rows.append([btn("🔙 لیست", callback_data="adm:users:0", style="primary")])
    return txt, kb(rows)


@router.callback_query(F.data.startswith("adm:uview:"))
async def cb_adm_uview(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    t, m = _render_user_card(int(cb.data.split(":")[2]))
    await _edit(cb, t, m)


@router.callback_query(F.data.startswith("adm:uban:"))
async def cb_adm_uban(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    tid = int(cb.data.split(":")[2])
    if not _is_admin(tid):
        store.set_ban(tid, not store.is_banned(tid))
    await _safe_answer(cb, "✅", show_alert=True)
    t, m = _render_user_card(tid)
    await _edit(cb, t, m)


@router.callback_query(F.data.startswith("adm:ureset:"))
async def cb_adm_ureset(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    tid = int(cb.data.split(":")[2])
    store.data["cf_accounts"].pop(str(tid), None)
    store.data["panels"].pop(str(tid), None)
    store.save()
    await _safe_answer(cb, "🗑️", show_alert=True)
    t, m = _render_user_card(tid)
    await _edit(cb, t, m)


@router.callback_query(F.data.startswith("adm:udm:"))
async def cb_adm_udm(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    tid = int(cb.data.split(":")[2])
    await state.update_data(dm_target=tid)
    await state.set_state(Flow.adm_dm_text)
    await _edit(cb, f"✉️ پیام برای <code>{tid}</code>:", kb([[btn("❌ انصراف", callback_data=f"adm:uview:{tid}", style="danger")]]))


@router.message(Flow.adm_dm_text)
async def handle_adm_dm(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    tid = int((await state.get_data()).get("dm_target", 0))
    await state.clear()
    try:
        await message.bot.send_message(tid, f"📩 <b>پیام مدیریت:</b>\n\n{html.escape(message.text or '')}", parse_mode="HTML")
        await message.answer("✅ ارسال شد.", reply_markup=back_home_kb(f"adm:uview:{tid}"))
    except Exception as exc:
        await message.answer(f"❌ {html.escape(str(exc))}", parse_mode="HTML", reply_markup=back_home_kb(f"adm:uview:{tid}"))


@router.callback_query(F.data == "adm:usearch")
async def cb_adm_usearch(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_user_search)
    await _edit(cb, "🔎 آیدی یا <code>@username</code>:", kb([[btn("❌ انصراف", callback_data="adm:users:0", style="danger")]]))


@router.message(Flow.adm_user_search)
async def handle_adm_usearch(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    u = store.find_user(message.text or "")
    await state.clear()
    if not u:
        await message.answer("❌ یافت نشد.", reply_markup=back_home_kb("adm:users:0"))
        return
    t, m = _render_user_card(int(u["telegram_id"]))
    await message.answer(t, parse_mode="HTML", reply_markup=m)


@router.callback_query(F.data == "adm:broadcast")
async def cb_adm_bc(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_broadcast)
    await _edit(cb, f"📢 متن پیام همگانی ({len(store.data.get('users', {}))}):", kb([[btn("❌ انصراف", callback_data="adm:home", style="danger")]]))


@router.message(Flow.adm_broadcast)
async def handle_adm_bc(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    txt = (message.text or "").strip()
    await state.clear()
    if not txt:
        await message.answer("⚠️ متن پیام خالی است.", reply_markup=back_home_kb("adm:home"))
        return
    sent, fail = 0, 0
    for uid_s in list(store.data.get("users", {}).keys()):
        try:
            await message.bot.send_message(int(uid_s), f"📢 <b>اطلاعیه:</b>\n\n{html.escape(txt)}", parse_mode="HTML")
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            fail += 1
    await message.answer(f"✅ موفق: {sent} | ❌ ناموفق: {fail}", reply_markup=back_home_kb("adm:home"))


@router.callback_query(F.data == "adm:settings")
async def cb_adm_settings(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    cfg = store.data["settings"]
    sup = f"@{cfg['support_username']}" if cfg.get("support_username") else f"ID:{cfg.get('support_user_id')}"
    text = (
        f"⚙️ <b>تنظیمات</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"💬 پشتیبانی: <b>{html.escape(str(sup))}</b>\n"
        f"🌐 مینی‌اپ: <code>{html.escape(str(cfg.get('webapp_url') or '-'))}</code>\n"
        f"🔄 اسکن: {'🟢' if cfg.get('auto_scan_enabled', True) else '🔴'} | 🛠️ تعمیرات: {'🔴' if cfg.get('maintenance_mode') else '🟢'}"
    )
    await _edit(cb, text, kb([
        [btn("🌐 لینک HTTPS مینی‌اپ", callback_data="adm:set_webapp", style="success")],
        [btn("💬 یوزرنیم پشتیبانی", callback_data="adm:set_sup", style="primary")],
        [btn("🔄 اسکن خودکار", callback_data="adm:tog_scan", style="primary"), btn("🛠️ تعمیرات", callback_data="adm:tog_maint", style="danger")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]))


@router.callback_query(F.data == "adm:tog_scan")
async def cb_adm_tog_scan(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    store.data["settings"]["auto_scan_enabled"] = not bool(store.data["settings"].get("auto_scan_enabled", True))
    store.save()
    await _safe_answer(cb, "✅")
    await cb_adm_settings(cb)


@router.callback_query(F.data == "adm:tog_maint")
async def cb_adm_tog_maint(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    store.data["settings"]["maintenance_mode"] = not bool(store.data["settings"].get("maintenance_mode", False))
    store.save()
    await _safe_answer(cb, "✅")
    await cb_adm_settings(cb)


@router.callback_query(F.data == "adm:set_sup")
async def cb_adm_set_sup(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_support)
    await _edit(cb, "💬 یوزرنیم پشتیبانی (مثال: <code>@YourID</code>):", kb([[btn("❌ انصراف", callback_data="adm:settings", style="danger")]]))


@router.message(Flow.adm_set_support)
async def handle_adm_set_sup(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    uname = (message.text or "").strip().lstrip("@")
    store.data["settings"]["support_username"] = uname
    store.save()
    await state.clear()
    await message.answer(f"✅ @{html.escape(uname)}", reply_markup=back_home_kb("adm:settings"))


@router.callback_query(F.data == "adm:locks")
async def cb_adm_locks(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await state.clear()
    await _safe_answer(cb)
    cfg = store.data["settings"]
    tg_st = "🟢" if cfg.get("tg_lock_enabled") else "🔴"
    yt_st = "🟢" if cfg.get("yt_lock_enabled") else "🔴"
    text = (
        f"🔒 <b>قفل کانال‌ها</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"📢 تلگرام: {tg_st} <code>{html.escape(str(cfg.get('tg_lock_channel') or '-'))}</code>\n"
        f"🎬 یوتیوب: {yt_st} <code>{html.escape(str(cfg.get('yt_lock_url') or '-'))}</code>"
    )
    await _edit(cb, text, kb([
        [btn(f"📢 تلگرام {tg_st}", callback_data="adm:tog_tg_lock", style="success" if cfg.get("tg_lock_enabled") else "danger"),
         btn(f"🎬 یوتیوب {yt_st}", callback_data="adm:tog_yt_lock", style="success" if cfg.get("yt_lock_enabled") else "danger")],
        [btn("✏️ کانال تلگرام", callback_data="adm:set_tg_ch", style="primary"), btn("📝 متن تلگرام", callback_data="adm:set_tg_txt", style="primary")],
        [btn("🔗 لینک یوتیوب", callback_data="adm:set_yt_url", style="primary"), btn("📝 متن یوتیوب", callback_data="adm:set_yt_txt", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]))


@router.callback_query(F.data == "adm:tog_tg_lock")
async def cb_adm_tog_tg_lock(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    cur = bool(store.data["settings"].get("tg_lock_enabled", False))
    if (not cur) and not store.data["settings"].get("tg_lock_channel"):
        await _safe_answer(cb, "⚠️ ابتدا کانال تلگرام را تنظیم کنید.", show_alert=True)
        return
    store.data["settings"]["tg_lock_enabled"] = not cur
    store.save()
    await _safe_answer(cb, "✅")
    await cb_adm_locks(cb, state)


@router.callback_query(F.data == "adm:tog_yt_lock")
async def cb_adm_tog_yt_lock(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    store.data["settings"]["yt_lock_enabled"] = not bool(store.data["settings"].get("yt_lock_enabled", False))
    store.save()
    await _safe_answer(cb, "✅")
    await cb_adm_locks(cb, state)


@router.callback_query(F.data == "adm:set_tg_ch")
async def cb_adm_set_tg_ch(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_tg_channel)
    await _edit(cb, "📢 آیدی کانال (<code>@Channel</code> یا <code>-100...</code>):", kb([[btn("❌ انصراف", callback_data="adm:locks", style="danger")]]))


@router.message(Flow.adm_set_tg_channel)
async def handle_adm_set_tg_ch(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    store.data["settings"]["tg_lock_channel"] = (message.text or "").strip()
    store.save()
    await state.clear()
    await message.answer("✅ ذخیره شد.", reply_markup=back_home_kb("adm:locks"))


@router.callback_query(F.data == "adm:set_tg_txt")
async def cb_adm_set_tg_txt(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_tg_text)
    await _edit(cb, "📝 متن قفل تلگرام:", kb([[btn("❌ انصراف", callback_data="adm:locks", style="danger")]]))


@router.message(Flow.adm_set_tg_text)
async def handle_adm_set_tg_txt(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    store.data["settings"]["tg_lock_text"] = (message.text or "").strip()
    store.save()
    await state.clear()
    await message.answer("✅ ذخیره شد.", reply_markup=back_home_kb("adm:locks"))


@router.callback_query(F.data == "adm:set_yt_url")
async def cb_adm_set_yt_url(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_yt_url)
    await _edit(cb, "🔗 لینک یوتیوب:", kb([[btn("❌ انصراف", callback_data="adm:locks", style="danger")]]))


@router.message(Flow.adm_set_yt_url)
async def handle_adm_set_yt_url(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    store.data["settings"]["yt_lock_url"] = (message.text or "").strip()
    store.save()
    await state.clear()
    await message.answer("✅ ذخیره شد.", reply_markup=back_home_kb("adm:locks"))


@router.callback_query(F.data == "adm:set_yt_txt")
async def cb_adm_set_yt_txt(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_yt_text)
    await _edit(cb, "📝 متن یوتیوب:", kb([[btn("❌ انصراف", callback_data="adm:locks", style="danger")]]))


@router.message(Flow.adm_set_yt_text)
async def handle_adm_set_yt_txt(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    store.data["settings"]["yt_lock_text"] = (message.text or "").strip()
    store.save()
    await state.clear()
    await message.answer("✅ ذخیره شد.", reply_markup=back_home_kb("adm:locks"))


@router.callback_query(F.data == "adm:set_webapp")
async def cb_adm_set_webapp(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await state.set_state(Flow.adm_set_webapp_url)
    await _edit(cb, "🌐 لینک HTTPS مینی‌اپ (مثال: <code>https://app.prostoreshop.site</code>):", kb([[btn("❌ انصراف", callback_data="adm:settings", style="danger")]]))


@router.message(Flow.adm_set_webapp_url)
async def handle_adm_set_webapp(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    val = (message.text or "").strip()
    if val and not val.startswith("https://"):
        await message.answer("⚠️ باید با https:// شروع شود.")
        return
    store.data["settings"]["webapp_url"] = val
    store.save()
    await state.clear()
    await message.answer(f"✅ <code>{html.escape(val)}</code>", parse_mode="HTML", reply_markup=back_home_kb("adm:settings"))


# ==================== LIFECYCLE (24/7 SELF-HEALING) ====================
async def run_polling() -> None:
    global _webapp_runner
    configure_logging()
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is required.")

    bot = Bot(token=settings.telegram_bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    mw = AccessControlMiddleware()
    router.message.middleware(mw)
    router.callback_query.middleware(mw)
    dp.include_router(router)

    bg_engine.start()
    try:
        _webapp_runner = await start_mini_app_server(store, bg_engine, bot=bot, port=8080)
    except Exception as exc:
        logger.exception("Mini App server could not bind port 8080: %s", exc)

    backoff = 3
    try:
        while True:
            try:
                logger.info("Starting AutoVless V4.1 Bot (Always-Alive).")
                await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), handle_signals=False)
                backoff = 3
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Polling interrupted (%s) — reconnecting in %ss...", exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(30, backoff * 2)
    finally:
        await bg_engine.stop()
        if _webapp_runner is not None:
            await _webapp_runner.cleanup()
        try:
            await bot.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(run_polling())
