from __future__ import annotations

import asyncio
import html
import logging
import os
import shutil
from datetime import datetime, timezone

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, InputMediaDocument, Message

from app.bot.bg_engine import BackgroundScannerEngine, _rank_pooled
from app.bot import ig_service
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
    """V5.0 delivery — the reference template in BOTH families for every user:

    One text message (both deep links + import guidance) and ONE album with
    four conf files: stock+AWG x IPv4+IPv6. AmneziaVPN 5.x rejects confs
    without AWG params (ErrorCode 1000, "Parameter jc is undefined") — hence
    the dedicated awg_ file per family; official WireGuard rejects confs WITH
    them — hence the stock file per family. Apps pick their own file."""
    _wg_record_delivery(out_msg.chat.id, b, platform)
    ping = b.get("ping_ms")
    ping_lbl = f"🟢 {int(round(ping))}ms" if ping else ("🟢 سالم" if lang == "fa" else "🟢 healthy")
    ep4, ep6 = b.get("endpoint_v4", ""), b.get("endpoint_v6", "")
    mtu4, mtu6 = b.get("mtu_v4", "?"), b.get("mtu_v6", "?")
    uri4, uri6 = b.get("wireguard_uri_v4", ""), b.get("wireguard_uri_v6", "")
    if lang == "fa":
        txt = (
            f"✅ <b>کانفیگ وایرگارد آماده است — IPv4 + IPv6 (الگوی تست‌شده)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 IPv4: <code>{html.escape(ep4)}</code> — MTU {mtu4} — {ping_lbl}\n"
            f"🎯 IPv6: <code>{html.escape(ep6)}</code> — MTU {mtu6}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <b>لینک IPv4</b> (v2rayNG/MahsaNG/Hiddify):\n<code>{html.escape(uri4)}</code>\n"
            f"🔗 <b>لینک IPv6</b>:\n<code>{html.escape(uri6)}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📄 <b>۴ فایل کانفیگ در پیام بعدی:</b>\n"
            "① <code>warp_wg_ipv4</code> — وایرگارد رسمی / WireSock\n"
            "② <code>warp_awg_ipv4</code> — Amnezia\n"
            "③ <code>warp_wg_ipv6</code> — وایرگارد رسمی / WireSock\n"
            "④ <code>warp_awg_ipv6</code> — Amnezia\n"
            "💡 اپ Amnezia فقط فایل <code>awg_</code> را ایمپورت کند — نسخه 5.x بدون پارامترهای AWG با خطای 1000 مواجه می‌شود.\n"
            "💡 اگر یک خانواده وصل نشد، خانواده دیگر را تست کنید؛ بعد «اندپوینت تازه»."
        )
        cap = "📄 باندل ۴ کانفیگ — هر خانواده: استوک (WireGuard/WireSock) + AWG (Amnezia)"
        fb_ok, fb_bad = "✅ وصل شد", "❌ وصل نشد"
        fresh = "🔄 اندپوینت تازه"
    else:
        txt = (
            f"✅ <b>WireGuard config ready — IPv4 + IPv6 (proven template)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 IPv4: <code>{html.escape(ep4)}</code> — MTU {mtu4} — {ping_lbl}\n"
            f"🎯 IPv6: <code>{html.escape(ep6)}</code> — MTU {mtu6}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <b>IPv4 link</b> (v2rayNG/MahsaNG/Hiddify):\n<code>{html.escape(uri4)}</code>\n"
            f"🔗 <b>IPv6 link</b>:\n<code>{html.escape(uri6)}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📄 <b>4 config files in the next message:</b>\n"
            "① <code>warp_wg_ipv4</code> — official WireGuard / WireSock\n"
            "② <code>warp_awg_ipv4</code> — Amnezia\n"
            "③ <code>warp_wg_ipv6</code> — official WireGuard / WireSock\n"
            "④ <code>warp_awg_ipv6</code> — Amnezia\n"
            "💡 In Amnezia import ONLY the <code>awg_</code> file — 5.x builds fail without AWG params (error 1000).\n"
            "💡 If one family fails, try the other; then “Fresh endpoint”."
        )
        cap = "📄 4-config bundle — per family: stock (WireGuard/WireSock) + AWG (Amnezia)"
        fb_ok, fb_bad = "✅ Connected", "❌ Not working"
        fresh = "🔄 Fresh endpoint"
    await out_msg.answer(
        txt, parse_mode="HTML", disable_web_page_preview=True,
        reply_markup=kb([
            [btn(fb_ok, callback_data="wg:fb:ok", style="success"),
             btn(fb_bad, callback_data="wg:fb:bad", style="danger")],
            [btn(fresh, callback_data=retry_cb, style="success")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]),
    )
    album = [
        InputMediaDocument(
            media=BufferedInputFile(f["content"].encode("utf-8"), filename=f["filename"]),
            caption=cap if i == 0 else None,
        )
        for i, f in enumerate(b.get("files") or [])
    ]
    if album:
        await out_msg.answer_media_group(album)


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
    man = bg_engine.get_manual_warp_overview()
    ep4, ep6, ping = bg_engine.get_best_warp_endpoints()
    scan_st = f"⏳ {bg_engine.current_stage}" if bg_engine.is_scanning else "🟢 آماده"
    last_s = bg_engine.last_scan_at[:16].replace("T", " ") if bg_engine.last_scan_at else "-"

    text = (
        f"🛠️ <b>پنل مدیریت ({CURRENT_WORKER_VERSION.upper()})</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 برند: <b>{html.escape(_brand_label('-'))}</b>\n"
        f"🛰 وارپ: دستی <b>{len(man['v4'])}</b>v4/<b>{len(man['v6'])}</b>v6 • تحویل مستقل از ایران\n"
        f"🏆 بهترین: <code>{html.escape(str(ep4))}</code>\n"
        f"📶 IP اپراتورها: 🔵{len(pools.get('mci', []))} 🟡{len(pools.get('mtn', []))} 🟢{len(pools.get('mkh', []))}\n"
        f"👥 کاربران: <b>{len(users)}</b>\n"
        f"💻 CPU <b>{sys_h['cpu_percent']}%</b> | RAM <b>{sys_h['memory_percent']}%</b> | اسکنر: {scan_st} ({last_s})"
    )
    markup = kb([
        [btn("🛰 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="success"),
         btn("🏷 نام برند ربات", callback_data="adm:brand", style="primary")],
        [btn("👥 مدیریت کاربران", callback_data="adm:users:0", style="primary"),
         btn("📢 ارسال همگانی", callback_data="adm:broadcast", style="success")],
        [btn("⚙️ تنظیمات", callback_data="adm:settings", style="primary"),
         btn("🔒 قفل تلگرام و یوتیوب", callback_data="adm:locks", style="primary")],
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
        f"➕ <b>جایگذاری دستی IPهای تمیز (IPv{'4' if fam == '4' else '6'})</b>\n\n"
        "IPها را بفرستید — <b>چند خطی هم می‌شود</b> و خانواده (v4/v6) هوشمند تشخیص داده می‌شود:\n"
        "<code>162.159.192.1:2408</code>\n"
        "<code>[2606:4700:d0::a29f:c001]:2408</code>\n"
        "<code>162.159.192.1</code> — پورت پیش‌فرض 2408\n\n"
        "🇮🇷 هر IP بلافاصله از <b>سرور تست ایران</b> Handshake واقعی می‌گیرد؛\n"
        "فقط IPهای جواب‌داده از ایران اولویت اول کانفیگ همه کاربران می‌شوند."
    ), kb([[btn("❌ انصراف", callback_data="adm:warp", style="danger")]]))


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
        await message.answer("❌ هیچ اندپوینت معتبری پیدا نشد.", reply_markup=back_home_kb("adm:warp"))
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
        elif r.get("ir_ok"):
            ok_rows.append(f"🇮🇷 <code>{html.escape(r['endpoint'])}</code> — تأیید از ایران: {int(round(r.get('ir_rtt') or 0))}ms")
        elif r.get("gate"):
            ok_rows.append(f"🟡 <code>{html.escape(r['endpoint'])}</code> — از ایران جواب نداد؛ ذخیره شد (اولویت نمی‌گیرد)")
        elif r.get("alive"):
            ok_rows.append(f"🟡 <code>{html.escape(r['endpoint'])}</code> — سرور جواب داد؛ گیت ایران در دسترس نبود")
        else:
            ok_rows.append(f"⚪ <code>{html.escape(r['endpoint'])}</code> — ذخیره شد؛ در اولین «بررسی پینگ‌ها» از ایران تست می‌شود")
    txt = (
        f"✅ <b>{len(results) - len(bad_rows)} اندپوینت جایگذاری شد</b> (v4: {added_v4} | v6: {added_v6})\n"
        "🇮🇷 IPهای تأییدشده از ایران روی کانفیگ همه کاربران اعمال شدند.\n\n"
        + "\n".join(ok_rows[:24]) + ("\n\n" + "\n".join(bad_rows[:10]) if bad_rows else "")
    )
    await wait.edit_text(txt, parse_mode="HTML", reply_markup=kb([
        [btn("🛰 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="success")],
        [btn("🔎 بررسی پینگ‌ها", callback_data="adm:pingcheck", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]))


def _ep_badge(e: dict) -> str:
    """V4.7 compact badge: 🇮🇷 ir-rtt, ⚡ server rtt, ✋ manual, ⛔ disabled."""
    parts = []
    if e.get("ir_ok"):
        rtt = e.get("ir_rtt")
        parts.append(f"🇮🇷{int(round(float(rtt)))}ms" if rtt else "🇮🇷")
    if e.get("pinned") or e.get("manual"):
        parts.append("✋")
    if e.get("enabled") is False:
        parts.append("⛔")
    if not e.get("ir_ok"):
        sp = e.get("tun_ping_ms") if e.get("source") == "warpscout" else e.get("latency_ms")
        if sp:
            parts.append(f"⚡{int(round(float(sp)))}ms")
        elif int(e.get("ir_fails") or 0) > 0:
            parts.append(f"❌x{e['ir_fails']}")
    return " ".join(parts) if parts else "—"


def _ranked_rows(fam: int, limit: int = 14) -> list[tuple[str, int, dict]]:
    """Combined ranked (manual -> ir-verified -> scanned) rows with pool coordinates."""
    rows: list[tuple[tuple, str, int, dict]] = []
    for kind, key in (("manual", f"manual_warp_v{fam}_pool"), ("scan", f"warp_v{fam}_pool")):
        for idx, e in enumerate(store.data.get(key, [])):
            rows.append((_rank_pooled(e), kind, idx, e))
    rows.sort(key=lambda x: x[0])
    return [(kind, idx, e) for _r, kind, idx, e in rows[:limit]]


def _render_warp_view() -> tuple[str, object]:
    man = bg_engine.get_manual_warp_overview()
    c4 = bg_engine._family_candidates(4)
    c6 = bg_engine._family_candidates(6)
    top4 = c4[0] if c4 else None
    top6 = c6[0] if c6 else None
    top4_line = f"<code>{html.escape(str(top4['endpoint']))}</code> {_ep_badge(top4)}" if top4 else "—"
    top6_line = f"<code>{html.escape(str(top6['endpoint']))}</code> {_ep_badge(top6)}" if top6 else "—"
    text = (
        "🛰 <b>وارپ و اندپوینت‌ها</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"✋ دستی: <b>{len(man['v4'])}</b> v4 / <b>{len(man['v6'])}</b> v6 | 🛰 اسکن‌شده: <b>{len(store.data.get('warp_v4_pool', []))}</b> v4 / <b>{len(store.data.get('warp_v6_pool', []))}</b> v6\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 برترین IPv4: {top4_line}\n"
        f"🏆 برترین IPv6: {top6_line}\n\n"
        "⚡ تحویل کانفیگ <b>کاملاً مستقل</b> است — هیچ وابستگی به سرور ایران وجود ندارد؛\n"
        "آرشیتکتور کانفیگ (MTU 1380/1360 + نویز AWG) از تست‌های ایران ثابت شده و پوینت‌های دستی شما اولویت اول تحویل هستند."
    )
    rows = [
        [btn("➕ جایگذاری IP تمیز", callback_data="adm:addep:4", style="success"),
         btn("🏆 برترین‌ها + حذف", callback_data="adm:top", style="primary")],
        [btn("🔎 بررسی پینگ‌ها", callback_data="adm:pingcheck", style="primary"),
         btn("🧹 پاک کردن همه", callback_data="adm:epclear", style="danger")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]
    return text, kb(rows)


@router.callback_query(F.data == "adm:warp")
async def cb_adm_warp(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await state.clear()
    await _safe_answer(cb)
    t, m = _render_warp_view()
    await _edit(cb, t, m)


@router.callback_query(F.data == "adm:top")
async def cb_adm_top(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    rows4 = _ranked_rows(4)
    rows6 = _ranked_rows(6)
    if not rows4 and not rows6:
        await _edit(cb, "🏆 استخر خالی است — با «جایگذاری IP تمیز» شروع کنید.",
                    kb([[btn("➕ جایگذاری IP تمیز", callback_data="adm:addep:4", style="success")],
                        [btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")]]))
        return
    lines = [
        "🏆 <b>برترین اندپوینت‌ها (همان ترتیب تحویل به کاربران)</b>",
        "🥇 اولویت: ✋ دستی ادمین > 🇮🇷 تأیید ایران > ⚡ اسکن سرور",
        "🗑 برای حذف، روی خود اندپوینت بزنید:", "",
        "<b>IPv4:</b>",
    ]
    kb_rows: list = []
    for kind, idx, e in rows4:
        lines.append(f"• <code>{html.escape(e['endpoint'])}</code> {_ep_badge(e)}")
        kb_rows.append([btn(f"🗑 {e['endpoint']}  {_ep_badge(e)}", callback_data=f"adm:epdel:4:{kind}:{idx}",
                            style="primary" if e.get("enabled", True) else "danger")])
    lines.append("")
    lines.append("<b>IPv6:</b>")
    for kind, idx, e in rows6:
        lines.append(f"• <code>{html.escape(e['endpoint'])}</code> {_ep_badge(e)}")
        kb_rows.append([btn(f"🗑 {e['endpoint']}  {_ep_badge(e)}", callback_data=f"adm:epdel:6:{kind}:{idx}",
                            style="primary" if e.get("enabled", True) else "danger")])
    kb_rows.append([btn("🔄 بررسی پینگ‌ها", callback_data="adm:pingcheck", style="success")])
    kb_rows.append([btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")])
    await _edit(cb, "\n".join(lines), kb(kb_rows))


@router.callback_query(F.data.startswith("adm:epdel:"))
async def cb_adm_epdel(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    _, _, fam, kind, idx = cb.data.split(":")
    res = bg_engine.endpoint_action(int(fam), kind, int(idx), "delete")
    await _safe_answer(cb, "🗑 حذف شد" if res.get("ok") else "⚠️")
    await cb_adm_top(cb)


@router.callback_query(F.data == "adm:pingcheck")
async def cb_adm_pingcheck(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    await _edit(cb, "🔎 <b>در حال بررسی پینگ همه اندپوینت‌ها...</b>\nتست Handshake واقعی از سرور خود ربات — بدون هیچ وابستگی به ایران.",
                kb([[btn("⏳...", callback_data="cf:noop", style="primary")]]))
    res = await bg_engine.test_all_pings()
    lines = [
        "✅ <b>بررسی پینگ کامل شد</b> (🖥 سرور ربات)",
        f"🟢 سالم: <b>{res.get('ir_ok', 0)}</b> | 🔴 قطع: <b>{res.get('ir_fail', 0)}</b>",
    ]
    if res.get("removed_dead"):
        lines.append(f"🧯 {res['removed_dead']} اندپوینت مرده خودکار حذف شد.")
    c4 = bg_engine._family_candidates(4)
    c6 = bg_engine._family_candidates(6)
    lines.append("")
    lines.append(f"🏆 برترین v4: <code>{html.escape(str(c4[0]['endpoint']))}</code> {_ep_badge(c4[0])}" if c4 else "🏆 v4: —")
    lines.append(f"🏆 برترین v6: <code>{html.escape(str(c6[0]['endpoint']))}</code> {_ep_badge(c6[0])}" if c6 else "🏆 v6: —")
    await _edit(cb, "\n".join(lines), kb([
        [btn("🏆 برترین‌ها", callback_data="adm:top", style="primary")],
        [btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")],
    ]))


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
        [btn("❌ انصراف", callback_data="adm:warp", style="primary")],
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
        f"🧹 <b>{total} پوینت پاک شد.</b>\n\nهمه استخرها خالی است. حالا IPهای تمیز خودتان را جایگذاری کنید —\nبعد از تست از ایران، اولویت اول کانفیگ همه کاربران می‌شوند.",
        kb([
            [btn("➕ جایگذاری IP تمیز", callback_data="adm:addep:4", style="success")],
            [btn("🛰 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")],
        ]),
    )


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
                logger.info("Starting AutoVless V4.7 Bot (Always-Alive).")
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
