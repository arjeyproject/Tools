from __future__ import annotations

import asyncio
import html
import logging
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, InputMediaDocument, Message

from app.bot.bg_engine import BackgroundScannerEngine, _rank_pooled
from app.bot import ig_service
from app.bot import toolbox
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
from app.bot.warp_builder import build_v2rayng_uri
from app.bot.warp_endpoints import (
    is_valid_endpoint as wg_is_valid_endpoint,
    pick_set as wg_pick_set,
    record_feedback as wg_record_feedback,
)
from app.bot import warp_pool
from app.bot import warp_config
from app.bot import warp_engine as warpx
from app.bot.ai import boot_ai, ensure_ai_tables, shutdown_ai  # 🤖 AI Studio (free-only gateway)
from app.bot.ai.admin import router as ai_admin_router  # 🤖 AI Studio admin panel
from app.bot.ai.handlers import router as ai_user_router  # 🤖 AI Studio user UI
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
    conv_file = State()
    adm_user_search = State()
    adm_dm_text = State()
    adm_broadcast = State()
    wg_custom_ip = State()
    adm_set_support = State()
    adm_set_tg_channel = State()
    adm_set_tg_text = State()
    adm_set_yt_url = State()
    adm_set_yt_text = State()
    adm_set_webapp_url = State()
    adm_brand = State()
    warpx_scan_iv = State()
    warpx_health_iv = State()
    warpx_add_ep4 = State()
    warpx_add_ep6 = State()


def _is_admin(tg_id: int) -> bool:
    return tg_id in set(get_settings().owner_telegram_ids)


def _has_panel(tg_id: int) -> bool:
    return str(tg_id) in store.data.get("panels", {})




def _progress_bar(pct: int) -> str:
    filled = max(0, min(10, pct // 10))
    return f"[{'█' * filled}{'░' * (10 - filled)}] {pct}%"


async def _check_access_locks(bot: Bot, tg_id: int) -> tuple[bool, str, object | None]:
    """Force-join gate: Telegram channel lock + YouTube support lock.
    None-safe settings, bilingual texts, 'restricted' members count as members."""
    if _is_admin(tg_id):
        return True, "", None
    cfg = store.data["settings"]
    fa = store.get_lang(tg_id) == "fa"
    if cfg.get("tg_lock_enabled") and cfg.get("tg_lock_channel"):
        chan = str(cfg["tg_lock_channel"]).strip()
        if chan:
            chat_id = int(chan) if (chan.startswith("-") and chan[1:].isdigit()) else (chan if chan.startswith("@") else f"@{chan}")
            is_member = False
            try:
                mem = await bot.get_chat_member(chat_id=chat_id, user_id=tg_id)
                is_member = mem.status in ("member", "administrator", "creator", "restricted")
            except Exception:
                is_member = False
            if not is_member:
                join_url = f"https://t.me/{chan.lstrip('@')}" if not chan.startswith("-") else None
                rows = []
                if join_url:
                    rows.append([btn("📢 عضویت در کانال" if fa else "📢 Join Channel", url=join_url, style="primary")])
                rows.append([btn("✅ بررسی عضویت" if fa else "🔄 Verify", callback_data="lock:check", style="success")])
                txt = str(cfg.get("tg_lock_text") or "").strip() or \
                    ("برای استفاده از ربات، ابتدا در کانال تلگرام ما عضو شوید." if fa
                     else "Join our Telegram channel first to use the bot.")
                return False, (f"🔒 <b>{'قفل کانال' if fa else 'Channel Lock'}</b>\n"
                               f"━━━━━━━━━━━━━━━━━━━━\n{html.escape(txt)}"), kb(rows)

    if cfg.get("yt_lock_enabled") and not store.is_yt_verified(tg_id):
        yt_url = str(cfg.get("yt_lock_url") or "https://youtube.com").strip()
        if not yt_url.startswith("http"):
            yt_url = "https://" + yt_url
        rows = [
            [btn("▶️ کانال یوتیوب" if fa else "▶️ YouTube Channel", url=yt_url, style="danger")],
            [btn("✅ سابسکرایب کردم — بررسی" if fa else "✅ Subscribed — Verify", callback_data="lock:yt_confirm", style="success")],
        ]
        txt = str(cfg.get("yt_lock_text") or "").strip() or \
            ("برای باز شدن ربات، کانال یوتیوب ما را سابسکرایب کنید." if fa
             else "Subscribe to our YouTube channel to unlock the bot.")
        return False, (f"🎬 <b>{'حمایت یوتیوب' if fa else 'YouTube Support'}</b>\n"
                       f"━━━━━━━━━━━━━━━━━━━━\n{html.escape(txt)}"), kb(rows)
    return True, "", None


async def _gate(cb: CallbackQuery) -> bool:
    """Re-apply the join locks on menu entries — callback paths bypass /start,
    so every main-menu handler must pass through here."""
    ok, txt, mk = await _check_access_locks(cb.bot, cb.from_user.id)
    if ok:
        return True
    await _safe_answer(cb, "🔒")
    await _edit(cb, txt, mk)
    return False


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
            ("🎬 <b>YouTube Downloader</b> — MP4/MP3 up to ~2 GB"),
            ("📸 <b>Instagram Downloader</b> — reels, posts & carousels"),
            ("🧰 <b>Toolbox</b> — convert files: 60+ formats (audio/video/image/docs)"),
            ("💬 <b>Support</b> — message us anytime"),
        ]
        pick = "👇 Choose an option:"
    else:
        welcome = f"👋 خوش آمدید به <b>{html.escape(brand)}</b>!" if brand else "👋 <b>خوش آمدید!</b> همه سرویس‌ها رایگان‌اند."
        lines = [
            ("🛡️ <b>کانفیگ وایرگارد</b> — ساخت کانفیگ رایگان WARP با اندپوینت تمیز و نویز ضد اختلال"),
            ("✈️ <b>پروکسی تلگرام</b> — اتصال فوری با یک کلیک"),
            ("🎬 <b>دانلودر یوتیوب</b> — ویدیو و موزیک تا حدود ۲ گیگ"),
            ("📸 <b>اینستاگرام دانلودر</b> — ریلز، پست و کروسل با کیفیت اصلی"),
            ("🧰 <b>جعبه ابزار</b> — تبدیل فرمت فایل‌ها: بیش از ۶۰ فرمت صوتی، تصویری، ویدیویی و سند"),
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
    if not await _gate(cb):
        return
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
    if not await _gate(cb):
        return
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


# ==================== 2.55 TOOLBOX — REAL FILE FORMAT CONVERTER ====================
_TB_DIR = Path("/app/data/toolbox")
_TB_MAX_IN_MB = 20      # Telegram bot-API download limit
_TB_MAX_OUT_MB = 49     # Telegram bot-API upload limit


def _tb_dir(uid: int) -> Path:
    d = _TB_DIR / str(uid)
    d.mkdir(parents=True, exist_ok=True)
    # housekeeping: drop files older than 1h
    now = time.time()
    for p in d.iterdir():
        try:
            if p.is_file() and now - p.stat().st_mtime > 3600:
                p.unlink(missing_ok=True)
        except Exception:
            continue
    return d


def _fmt_btn_label(lang: str, fmt: str) -> str:
    if lang == "en":
        return {"m4r": "🔔 Ringtone", "gif": "🌀 GIF", "3gp": "📱 Mobile", "pdf": "📄 PDF"}.get(fmt, fmt.upper())
    return {"m4r": "🔔 زنگ گوشی", "gif": "🌀 GIF", "3gp": "📱 موبایل", "pdf": "📄 PDF"}.get(fmt, fmt.upper())


_TB_PROMPTS = {
    "pick": {
        "fa": ("فایل خود را <b>همین‌جا بفرستید</b> — سند، صوت، ویدیو، عکس یا ویس 📎\n\n"
               "۱️⃣ فایل را بفرستید\n۲️⃣ فرمت مقصد را از دکمه‌ها انتخاب کنید\n۳️⃣ فایل تبدیل‌شده را بگیرید ✅\n\n"
               "🎧 صوت: MP3 · M4A · WAV · FLAC · OGG · OPUS · AAC · AMR · WMA · M4R\n"
               "🎬 ویدیو: MP4 · MKV · WEBM · AVI · MOV · GIF · 3GP\n"
               "🖼 عکس: JPG · PNG · WEBP · BMP · TIFF · ICO · PDF\n"
               "📄 سند: PDF · DOCX · TXT · XLSX · CSV · ODT · RTF · HTML\n\n"
               f"⚠️ حداکثر حجم در ربات: <b>{_TB_MAX_IN_MB}MB</b> — فایل بزرگ‌تر را از مینی‌اپ بفرستید."),
        "en": ("Send your file <b>right here</b> — document, audio, video, photo or voice 📎\n\n"
               "1️⃣ Send the file\n2️⃣ Pick the target format\n3️⃣ Get the converted file ✅\n\n"
               f"⚠️ Bot limit: <b>{_TB_MAX_IN_MB}MB</b> — bigger files via the Mini App."),
    },
    "mp3": {
        "fa": ("ویدیوی خود را <b>همین‌جا بفرستید</b> (MP4، MKV، MOV، کلیپ…) 🎬\n\n"
               "صدا به‌صورت خودکار استخراج و <b>MP3 با کیفیت ۱۹۲k</b> تحویل داده می‌شود ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your video here (MP4, MKV, MOV…) 🎬\n"
               "Audio is auto-extracted as <b>192k MP3</b> ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "compress": {
        "fa": ("عکس خود را <b>همین‌جا بفرستید</b> (عکس، JPG، PNG، WEBP…) 🖼\n\n"
               "حجم فایل تا <b>حدود ۹۰٪</b> کاهش می‌یابد — با حفظ کیفیت (JPEG بهینه، حداکثر ۱۹۲۰px) ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your photo here 🖼\n"
               "Size shrinks up to ~90% — quality kept (optimized JPEG, max 1920px) ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "pdf": {
        "fa": ("عکس خود را <b>همین‌جا بفرستید</b> 📸 (عکس دوربین، اسکن مدارک، فایل تصویری)\n\n"
               "عکس به یک <b>فایل PDF</b> مرتب تبدیل می‌شود — عالی برای ارسال مدارک ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your photo here 📸\n"
               "It becomes a neat <b>PDF file</b> — perfect for documents ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "gif": {
        "fa": ("ویدیوی خود را <b>همین‌جا بفرستید</b> 🎬\n\n"
               "<b>۲۰ ثانیه اول</b> ویدیو به یک <b>GIF باکیفیت</b> تبدیل می‌شود\n"
               "(۱۰ فریم بر ثانیه، عرض ۴۸۰ — مناسب تلگرام و شبکه‌های اجتماعی) ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your video here 🎬\n"
               "First <b>20s</b> become a quality <b>GIF</b> (10fps, 480px) ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "trim": {
        "fa": ("ویدیو یا صدای خود را <b>همین‌جا بفرستید</b> 🎬🎵\n\n"
               "پس از دریافت، انتخاب می‌کنید <b>چقدر از ابتدای فایل</b> نگه داشته شود\n"
               "(۳۰ ثانیه، ۱، ۲ یا ۵ دقیقه) — برش سریع و بدون افت کیفیت ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your video or audio here 🎬🎵\n"
               "Then pick how much of the start to keep (30s / 1 / 2 / 5 min)\n"
               "— fast, lossless trim ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "minfo": {
        "fa": ("فایل خود را <b>همین‌جا بفرستید</b> 📎 (ویدیو، صوت، عکس)\n\n"
               "فایل کامل بررسی می‌شود: <b>مدت، رزولوشن، کدک، فریم‌ریت، حجم و بیت‌ریت</b> ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send any media file here 📎\n"
               "Get full details: <b>duration, resolution, codec, fps, size, bitrate</b> ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
    "p2i": {
        "fa": ("فایل <b>PDF</b> خود را <b>همین‌جا بفرستید</b> 📄\n\n"
               "صفحه اول PDF به یک <b>عکس JPG باکیفیت</b> تبدیل می‌شود —\n"
               "مناسب برای اشتراک‌گذاری سریع صفحات در چت‌ها ✅\n\n"
               f"⚠️ حداکثر حجم: <b>{_TB_MAX_IN_MB}MB</b>"),
        "en": ("Send your <b>PDF</b> here 📄\n"
               "Its first page becomes a quality <b>JPG image</b> ✅\n\n"
               f"⚠️ Limit: <b>{_TB_MAX_IN_MB}MB</b>"),
    },
}
_TB_TITLES = {
    "pick": {"fa": "🔄 تبدیل فرمت فایل‌ها", "en": "🔄 File Converter"},
    "mp3": {"fa": "🎬 ویدیو به MP3", "en": "🎬 Video → MP3"},
    "compress": {"fa": "🗜 فشرده‌سازی عکس", "en": "🗜 Image Compressor"},
    "pdf": {"fa": "📄 عکس به PDF", "en": "📄 Photo → PDF"},
    "gif": {"fa": "🌀 ساخت GIF از ویدیو", "en": "🌀 Video → GIF"},
    "trim": {"fa": "✂️ برش ویدیو / صوت", "en": "✂️ Trim Video / Audio"},
    "minfo": {"fa": "📊 اطلاعات فایل", "en": "📊 File Info"},
    "p2i": {"fa": "🖼 PDF به عکس", "en": "🖼 PDF → Image"},
}


@router.callback_query(F.data == "tb:home")
async def cb_tb_home(cb: CallbackQuery, state: FSMContext) -> None:
    """Toolbox hub — five real tools, one menu."""
    await state.clear()
    await _safe_answer(cb)
    if not await _gate(cb):
        return
    lang = store.get_lang(cb.from_user.id)
    if lang == "fa":
        text = (
            "🧰 <b>جعبه ابزار</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "۹ ابزار حرفه‌ای — همه رایگان و فوری:\n\n"
            "۱. 🔄 <b>تبدیل فرمت فایل‌ها</b> — بیش از ۶۰ فرمت\n"
            "۲. 🎬 <b>ویدیو به MP3</b> — استخراج صدا در یک کلیک\n"
            "۳. 🗜 <b>فشرده‌سازی عکس</b> — کاهش حجم تا ~۹۰٪\n"
            "۴. 📄 <b>عکس به PDF</b> — ساخت PDF از عکس و مدارک\n"
            "۵. 🔐 <b>تولید رمز امن</b> — رمز قوی و تصادفی\n"
            "۶. 🌀 <b>ساخت GIF از ویدیو</b> — ۲۰ ثانیه اول، باکیفیت\n"
            "۷. ✂️ <b>برش ویدیو / صوت</b> — کوتاه‌سازی بدون افت کیفیت\n"
            "۸. 📊 <b>اطلاعات فایل</b> — مدت، رزولوشن، کدک، حجم\n"
            "۹. 🖼 <b>PDF به عکس</b> — صفحات PDF به تصویر\n\n"
            "📚 ابزار مورد نظر را انتخاب کنید 👇"
        )
        rows = [
            [btn("۱. 🔄 تبدیل فرمت فایل‌ها", callback_data="tb:conv", style="success")],
            [btn("۲. 🎬 ویدیو به MP3", callback_data="tb:v2a", style="primary"),
             btn("۳. 🗜 فشرده‌سازی عکس", callback_data="tb:cmp", style="primary")],
            [btn("۴. 📄 عکس به PDF", callback_data="tb:i2p", style="primary"),
             btn("۵. 🔐 تولید رمز امن", callback_data="tb:pwd", style="primary")],
            [btn("۶. 🌀 ساخت GIF", callback_data="tb:gif", style="primary"),
             btn("۷. ✂️ برش ویدیو/صوت", callback_data="tb:trim", style="primary")],
            [btn("۸. 📊 اطلاعات فایل", callback_data="tb:info", style="primary"),
             btn("۹. 🖼 PDF به عکس", callback_data="tb:p2i", style="primary")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]
    else:
        text = (
            "🧰 <b>Toolbox</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "9 professional tools — all free & instant:\n\n"
            "1. 🔄 <b>File Converter</b> — 60+ formats\n"
            "2. 🎬 <b>Video → MP3</b> — one-tap audio extraction\n"
            "3. 🗜 <b>Image Compressor</b> — up to ~90% smaller\n"
            "4. 📄 <b>Photo → PDF</b> — turn photos into documents\n"
            "5. 🔐 <b>Password Generator</b> — strong random passwords\n"
            "6. 🌀 <b>Video → GIF</b> — first 20s, quality GIF\n"
            "7. ✂️ <b>Trim Video / Audio</b> — lossless cut\n"
            "8. 📊 <b>File Info</b> — duration, resolution, codec\n"
            "9. 🖼 <b>PDF → Image</b> — pages as JPG\n\n"
            "📚 Pick a tool below 👇"
        )
        rows = [
            [btn("1. 🔄 File Converter", callback_data="tb:conv", style="success")],
            [btn("2. 🎬 Video → MP3", callback_data="tb:v2a", style="primary"),
             btn("3. 🗜 Compress Image", callback_data="tb:cmp", style="primary")],
            [btn("4. 📄 Photo → PDF", callback_data="tb:i2p", style="primary"),
             btn("5. 🔐 Password Generator", callback_data="tb:pwd", style="primary")],
            [btn("6. 🌀 Video → GIF", callback_data="tb:gif", style="primary"),
             btn("7. ✂️ Trim", callback_data="tb:trim", style="primary")],
            [btn("8. 📊 File Info", callback_data="tb:info", style="primary"),
             btn("9. 🖼 PDF → Image", callback_data="tb:p2i", style="primary")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]
    await _edit(cb, text, kb(rows))


async def _tb_enter_tool(cb: CallbackQuery, state: FSMContext, mode: str) -> None:
    """Common entry for the file tools — arms the FSM with the tool mode."""
    if not await _gate(cb):
        return
    lang = store.get_lang(cb.from_user.id)
    title = _TB_TITLES[mode]["fa" if lang == "fa" else "en"]
    await state.set_state(Flow.conv_file)
    await state.update_data(conv_mode=mode)
    await _edit(cb, f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━\n{_TB_PROMPTS[mode][lang]}",
                kb([[btn("❌ انصراف" if lang == "fa" else "❌ Cancel",
                         callback_data="tb:cancel", style="danger")]]))


@router.callback_query(F.data == "tb:conv")
async def cb_tb_conv(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "pick")


@router.callback_query(F.data == "tb:v2a")
async def cb_tb_v2a(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "mp3")


@router.callback_query(F.data == "tb:cmp")
async def cb_tb_cmp(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "compress")


@router.callback_query(F.data == "tb:i2p")
async def cb_tb_i2p(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "pdf")


@router.callback_query(F.data == "tb:gif")
async def cb_tb_gif(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "gif")


@router.callback_query(F.data == "tb:trim")
async def cb_tb_trim(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "trim")


@router.callback_query(F.data == "tb:info")
async def cb_tb_info(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "minfo")


@router.callback_query(F.data == "tb:p2i")
async def cb_tb_p2i(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    await _tb_enter_tool(cb, state, "p2i")


# ---------- 5. password generator ----------
@router.callback_query(F.data == "tb:pwd")
async def cb_tb_pwd(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    if lang == "fa":
        text = (
            "🔐 <b>تولید رمز امن</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "طول رمز دلخواه را انتخاب کنید:\n\n"
            "⚙️ رمزها با موتور رمزنگاری امن سیستم‌عامل (CSPRNG) ساخته می‌شوند.\n"
            "✔️ ترکیب حروف بزرگ و کوچک، عدد و نماد — بدون حروف یکسان‌نما.\n"
            "💡 پس از تولید، روی رمز نگه دارید تا کپی کنید."
        )
        rows = [
            [btn("8", callback_data="tb:pwdg:8", style="primary"),
             btn("12", callback_data="tb:pwdg:12", style="primary"),
             btn("16", callback_data="tb:pwdg:16", style="success")],
            [btn("20", callback_data="tb:pwdg:20", style="primary"),
             btn("24", callback_data="tb:pwdg:24", style="primary"),
             btn("32", callback_data="tb:pwdg:32", style="primary")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]
    else:
        text = (
            "🔐 <b>Password Generator</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Pick a length — generated with the OS CSPRNG,\n"
            "mixed case + digits + symbols, no lookalike chars.\n"
            "💡 Long-press the password to copy it."
        )
        rows = [
            [btn("8", callback_data="tb:pwdg:8", style="primary"),
             btn("12", callback_data="tb:pwdg:12", style="primary"),
             btn("16", callback_data="tb:pwdg:16", style="success")],
            [btn("20", callback_data="tb:pwdg:20", style="primary"),
             btn("24", callback_data="tb:pwdg:24", style="primary"),
             btn("32", callback_data="tb:pwdg:32", style="primary")],
            [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
        ]
    await _edit(cb, text, kb(rows))


@router.callback_query(F.data.startswith("tb:pwdg:"))
async def cb_tb_pwd_gen(cb: CallbackQuery, state: FSMContext) -> None:
    await _safe_answer(cb)
    lang = store.get_lang(cb.from_user.id)
    try:
        length = int((cb.data or "tb:pwdg:16").rsplit(":", 1)[1])
    except Exception:
        length = 16
    pw = toolbox.generate_password(length)
    strength = ("بسیار قوی 💪" if length >= 24 else "قوی ✅" if length >= 14 else "خوب") if lang == "fa" \
        else ("Very strong 💪" if length >= 24 else "Strong ✅" if length >= 14 else "Good")
    sec_lbl = "امنیت" if lang == "fa" else "Strength"
    ln_lbl = "طول" if lang == "fa" else "Length"
    hint = "💡 برای کپی، روی رمز نگه دارید." if lang == "fa" else "💡 Long-press to copy."
    text = (f"🔐 <b>{'رمز امن شما' if lang == 'fa' else 'Your secure password'}:</b>\n\n"
            f"<code>{html.escape(pw)}</code>\n\n"
            f"📏 {ln_lbl}: {len(pw)} — {sec_lbl}: {strength}\n{hint}")
    again = "🔁 رمز دیگر" if lang == "fa" else "🔁 Another"
    await _edit(cb, text, kb([
        [btn(again, callback_data=f"tb:pwdg:{length}", style="success")],
        [btn("🧰 " + ("جعبه ابزار" if lang == "fa" else "Toolbox"), callback_data="tb:home", style="primary"),
         btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ]))


@router.callback_query(F.data == "tb:cancel")
async def cb_tb_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _safe_answer(cb, "✅")
    await cb_tb_home(cb, state)


@router.message(Flow.conv_file,
                F.document | F.audio | F.video | F.voice | F.photo | F.animation | F.video_note)
async def handle_conv_file(message: Message, state: FSMContext) -> None:
    """Receive the file, really download it — picker mode shows targets,
    auto tools (mp3/compress/pdf) convert right away."""
    uid = message.from_user.id if message.from_user else 0
    lang = store.get_lang(uid)
    fa = lang == "fa"
    ok_lock, lock_txt, lock_kb = await _check_access_locks(message.bot, uid)
    if not ok_lock:
        await state.clear()
        await message.answer(lock_txt, reply_markup=lock_kb, parse_mode="HTML")
        return
    data = await state.get_data()
    mode = data.get("conv_mode") or "pick"
    tg_file, name, mime = None, "", ""
    if message.document:
        tg_file, name, mime = message.document, message.document.file_name or "file", message.document.mime_type or ""
    elif message.audio:
        tg_file, name, mime = message.audio, message.audio.file_name or "audio.mp3", message.audio.mime_type or ""
    elif message.video:
        tg_file, name, mime = message.video, message.video.file_name or "video.mp4", message.video.mime_type or ""
    elif message.voice:
        tg_file, name, mime = message.voice, "voice.ogg", "audio/ogg"
    elif message.video_note:
        tg_file, name, mime = message.video_note, "video_note.mp4", "video/mp4"
    elif message.animation:
        tg_file, name, mime = message.animation, message.animation.file_name or "animation.mp4", "video/mp4"
    elif message.photo:
        tg_file, name, mime = message.photo[-1], "photo.jpg", "image/jpeg"
    if tg_file is None:
        return
    size_mb = (tg_file.file_size or 0) / (1024 * 1024)
    if size_mb > _TB_MAX_IN_MB:
        await message.answer(
            f"⚠️ حجم فایل <b>{size_mb:.1f}MB</b> است — حد ربات {_TB_MAX_IN_MB}MB.\n"
            "📱 فایل بزرگ‌تر را از <b>مینی‌اپ (جعبه ابزار)</b> بفرستید." if fa else
            f"⚠️ File is <b>{size_mb:.1f}MB</b> — bot limit is {_TB_MAX_IN_MB}MB.\n"
            "📱 Please send bigger files via the <b>Mini App (Toolbox)</b>.",
            parse_mode="HTML", reply_markup=back_home_kb("tb:home", lang))
        return
    info = toolbox.detect(name, mime)
    if not info.get("ok"):
        await message.answer(
            "❓ این فرمت را نمی‌شناسم — فرمت‌های پشتیبانی‌شده: صوت، ویدیو، عکس و سند (۶۰+ فرمت)." if fa else
            "❓ Unknown format — supported: audio, video, image and docs (60+ formats).",
            reply_markup=back_home_kb("tb:home", lang))
        return
    # per-tool category check
    if mode in ("mp3", "gif") and info["category"] != "video":
        await message.answer(
            "🎬 این ابزار برای <b>ویدیو</b> است — لطفاً یک فایل ویدیویی بفرستید\n"
            "(یا از ابزار «تبدیل فرمت فایل‌ها» استفاده کنید)." if fa else
            "🎬 This tool is for <b>videos</b> — please send a video file\n"
            "(or use the general File Converter).",
            reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox", callback_data="tb:home", style="primary")]]))
        return
    if mode in ("compress", "pdf") and info["category"] != "image":
        await message.answer(
            "🖼 این ابزار برای <b>عکس</b> است — لطفاً یک عکس بفرستید\n"
            "(یا از ابزار «تبدیل فرمت فایل‌ها» استفاده کنید)." if fa else
            "🖼 This tool is for <b>images</b> — please send a photo\n"
            "(or use the general File Converter).",
            reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox", callback_data="tb:home", style="primary")]]))
        return
    if mode == "trim" and info["category"] not in ("video", "audio"):
        await message.answer(
            "✂️ این ابزار برای <b>ویدیو یا صوت</b> است — لطفاً یک فایل رسانه‌ای بفرستید." if fa else
            "✂️ This tool is for <b>video or audio</b> — please send a media file.",
            reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox", callback_data="tb:home", style="primary")]]))
        return
    if mode == "p2i" and not (info["category"] == "doc" and info["ext"] == "pdf"):
        await message.answer(
            "📄 این ابزار برای <b>PDF</b> است — لطفاً یک فایل PDF بفرستید." if fa else
            "📄 This tool is for <b>PDF files</b> — please send a PDF.",
            reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox", callback_data="tb:home", style="primary")]]))
        return
    await _safe_answer_msg(message, "📥")
    workdir = _tb_dir(uid)
    stamp = int(time.time())
    src = workdir / f"{stamp}_{Path(name).name}"
    try:
        await message.bot.download(tg_file, destination=src)
    except Exception as exc:
        await message.answer(f"❌ دانلود فایل ناموفق بود: <code>{html.escape(str(exc)[:120])}</code>",
                             parse_mode="HTML", reply_markup=back_home_kb("tb:home", lang))
        return

    _AUTO_FMT = {"mp3": "mp3", "compress": "compress", "pdf": "pdf", "gif": "gif", "p2i": "jpg"}
    if mode in _AUTO_FMT:
        # auto tools — convert right away
        fmt = _AUTO_FMT[mode]
        again_cb = "tb:" + {"mp3": "v2a", "compress": "cmp", "pdf": "i2p", "gif": "gif", "p2i": "p2i"}[mode]
        again_lbl = {
            "mp3": "🎬 ویدیوی دیگر" if fa else "🎬 Another video",
            "compress": "🖼 عکس دیگر" if fa else "🖼 Another photo",
            "pdf": "📸 عکس دیگر" if fa else "📸 Another photo",
            "gif": "🎬 ویدیوی دیگر" if fa else "🎬 Another video",
            "p2i": "📄 PDF دیگر" if fa else "📄 Another PDF",
        }[mode]
        await state.update_data(conv_src=str(src), conv_name=Path(name).name)
        wait = await message.answer(
            f"🔄 <b>در حال پردازش...</b>\n{(_TB_TITLES[mode]['fa'] if fa else _TB_TITLES[mode]['en'])}" if fa
            else f"🔄 <b>Processing...</b>\n{_TB_TITLES[mode]['en']}",
            parse_mode="HTML")
        await _tb_run_deliver(wait, uid, str(src), Path(name).name, fmt, lang, again_cb, again_lbl)
        await state.clear()
        return

    if mode == "trim":
        # keep-first-N-seconds picker
        await state.update_data(conv_src=str(src), conv_name=Path(name).name)
        mb = src.stat().st_size / (1024 * 1024)
        head = (f"✅ <b>فایل دریافت شد</b> — {mb:.1f}MB\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "⏱ <b>چقدر از ابتدای فایل نگه داریم؟</b>" if fa else
                f"✅ <b>File received</b> — {mb:.1f}MB\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "⏱ <b>How much of the start should we keep?</b>")
        rows = [
            [btn("⏱ ۳۰ ثانیه" if fa else "⏱ 30s", callback_data="tb:cut:30", style="primary"),
             btn("⏱ ۱ دقیقه" if fa else "⏱ 1 min", callback_data="tb:cut:60", style="primary")],
            [btn("⏱ ۲ دقیقه" if fa else "⏱ 2 min", callback_data="tb:cut:120", style="primary"),
             btn("⏱ ۵ دقیقه" if fa else "⏱ 5 min", callback_data="tb:cut:300", style="primary")],
            [btn("❌ انصراف" if fa else "❌ Cancel", callback_data="tb:cancel", style="danger")],
        ]
        await message.answer(head, parse_mode="HTML", reply_markup=kb(rows))
        return

    if mode == "minfo":
        wait = await message.answer("📊 <b>در حال استخراج اطلاعات فایل...</b>" if fa
                                    else "📊 <b>Extracting file info...</b>", parse_mode="HTML")
        res = await toolbox.media_info(str(src))
        await state.clear()
        if not res.get("ok"):
            await wait.edit_text(
                f"❌ <code>{html.escape(str(res.get('error', ''))[:140])}</code>" if fa else
                f"❌ <code>{html.escape(str(res.get('error', ''))[:140])}</code>",
                reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox",
                                      callback_data="tb:home", style="primary")]]))
            return
        i = res["info"]
        mbv = (i.get("size") or 0) / (1024 * 1024)
        lines = ["📊 <b>اطلاعات فایل</b>" if fa else "📊 <b>File Info</b>",
                 "━━━━━━━━━━━━━━━━━━━━",
                 f"📎 <code>{html.escape(str(i.get('name') or ''))}</code> — {mbv:.2f}MB"]
        if i.get("duration_label"):
            lines.append(f"⏱ {'مدت' if fa else 'Duration'}: <b>{i['duration_label']}</b>")
        v = i.get("video")
        if v:
            vl = f"🎬 {'ویدیو' if fa else 'Video'}: <b>{str(v.get('codec') or '').upper()}</b> — {v.get('w')}×{v.get('h')}"
            if v.get("fps"):
                vl += f" — {v['fps']}fps"
            lines.append(vl)
        a = i.get("audio")
        if a:
            lines.append(f"🎵 {'صدا' if fa else 'Audio'}: <b>{str(a.get('codec') or '').upper()}</b>"
                         f" — {a.get('rate') or '?'}Hz" + (f" — {a['ch']}ch" if a.get("ch") else ""))
        if i.get("bitrate_kbps"):
            lines.append(f"📡 {'بیت‌ریت' if fa else 'Bitrate'}: ~{i['bitrate_kbps']} kbps")
        if fa:
            lines.append("💡 برای تبدیل یا فشرده‌سازی، از «جعبه ابزار» استفاده کنید.")
        await wait.edit_text("\n".join(lines), parse_mode="HTML",
                             reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox",
                                                   callback_data="tb:home", style="primary"),
                                               btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]))
        return

    # picker mode — offer real target formats
    targets = [f for f, _ in toolbox.targets_for(info["category"], info["ext"])]
    if not targets:
        await message.answer(
            "❓ برای این فایل فرمت مقصدی تعریف نشده." if fa else
            "❓ No target format defined for this file.", reply_markup=back_home_kb("tb:home", lang))
        return
    await state.update_data(conv_src=str(src), conv_name=Path(name).name,
                            conv_cat=info["category"], conv_ext=info["ext"],
                            conv_targets=targets)
    mb = src.stat().st_size / (1024 * 1024)
    rows: list[list] = []
    row: list = []
    for fmt in targets:
        row.append(btn(_fmt_btn_label(lang, fmt), callback_data=f"tb:f:{fmt}", style="primary"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="tb:cancel", style="danger")])
    cat_lbl = info.get("cat_label") if lang == "fa" else info.get("cat_label_en", "")
    if lang == "fa":
        head = (f"✅ <b>فایل دریافت شد</b> — {cat_lbl}\n"
                f"📎 <code>{html.escape(Path(name).name)}</code> — {mb:.1f}MB\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎯 <b>فرمت مقصد را انتخاب کنید:</b>")
    else:
        head = (f"✅ <b>File received</b> — {cat_lbl}\n"
                f"📎 <code>{html.escape(Path(name).name)}</code> — {mb:.1f}MB\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎯 <b>Pick the target format:</b>")
    await message.answer(head, parse_mode="HTML", reply_markup=kb(rows))


async def _safe_answer_msg(message: Message, txt: str) -> None:
    try:
        await message.answer(txt)
    except Exception:
        pass


async def _tb_run_deliver(wait: Message, uid: int, src: str, name: str,
                          fmt: str, lang: str, again_cb: str, again_lbl: str) -> None:
    """Really process `src` → `fmt` (convert / compress) and deliver the document.
    `wait` is the 'working…' message that gets replaced by the result."""
    fa = lang == "fa"
    stem = Path(name).stem or "file"
    out_name = f"{stem}_compressed.jpg" if fmt == "compress" else f"{stem}.{fmt}"
    try:
        if fmt == "compress":
            res = await toolbox.compress_image(src)
        elif fmt.startswith("cut") and fmt[3:].isdigit():
            res = await toolbox.trim_media(src, int(fmt[3:]))
        else:
            res = await toolbox.convert(src, fmt)
    except Exception as exc:
        res = {"ok": False, "error": str(exc)[:200]}
    if not res.get("ok"):
        if wait:
            await wait.edit_text(
                f"❌ <b>پردازش ناموفق بود</b>\n<code>{html.escape(str(res.get('error', ''))[:160])}</code>\n\n"
                "💡 فایل یا فرمت مقصد دیگری را امتحان کنید." if fa else
                f"❌ <b>Processing failed</b>\n<code>{html.escape(str(res.get('error', ''))[:160])}</code>\n\n"
                "💡 Try another file or target format.",
                parse_mode="HTML",
                reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox",
                                      callback_data="tb:home", style="primary")]]))
        return
    out = Path(res["out_path"])
    out_name = res.get("out_name") or out_name
    mb = res["size"] / (1024 * 1024)
    if mb > _TB_MAX_OUT_MB:
        if wait:
            await wait.edit_text(
                f"⚠️ خروجی <b>{mb:.1f}MB</b> است و از حد ارسال تلگرام (۵۰MB) بزرگ‌تر.\n"
                "📱 از <b>مینی‌اپ → جعبه ابزار</b> استفاده کنید تا با لینک دانلود بگیرید." if fa else
                f"⚠️ Output is <b>{mb:.1f}MB</b> — over the 50MB Telegram send limit.\n"
                "📱 Use the <b>Mini App → Toolbox</b> to get it as a download link.",
                parse_mode="HTML", reply_markup=back_home_kb("tb:home", lang))
        return
    if wait:
        try:
            await wait.delete()
        except Exception:
            pass
    if fmt == "compress":
        try:
            src_size = Path(src).stat().st_size
            old_mb = src_size / (1024 * 1024)
            pct = max(0, round((1 - res["size"] / max(1, src_size)) * 100))
        except Exception:
            old_mb, pct = mb, 0
        cap = (f"🗜 <b>عکس فشرده شد!</b> — {pct}٪ کوچکتر\n"
               f"📎 <code>{html.escape(out_name)}</code> — {old_mb:.2f}MB ← {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s"
               if fa else
               f"🗜 <b>Compressed!</b> — {pct}% smaller\n"
               f"📎 <code>{html.escape(out_name)}</code> — {old_mb:.2f}MB ← {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s")
    elif fmt.startswith("cut"):
        keep = fmt[3:]
        cap = (f"✂️ <b>فایل برش خورد!</b> — {keep} ثانیه اول\n"
               f"📎 <code>{html.escape(out_name)}</code> — {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s"
               if fa else
               f"✂️ <b>Trimmed!</b> — first {keep}s\n"
               f"📎 <code>{html.escape(out_name)}</code> — {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s")
    else:
        cap = (f"✅ <b>تبدیل انجام شد!</b>\n"
               f"📎 <code>{html.escape(out_name)}</code> — {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s"
               if fa else
               f"✅ <b>Converted!</b>\n"
               f"📎 <code>{html.escape(out_name)}</code> — {mb:.2f}MB — ⏱ {res.get('elapsed', 0)}s")
    try:
        await wait.answer_document(
            FSInputFile(out, filename=out_name),
            caption=cap, parse_mode="HTML",
            reply_markup=kb([[btn(again_lbl, callback_data=again_cb, style="success"),
                              btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]))
    except Exception as exc:
        await wait.answer(
            f"❌ ارسال فایل ناموفق بود: <code>{html.escape(str(exc)[:120])}</code>" if fa else
            f"❌ Send failed: <code>{html.escape(str(exc)[:120])}</code>",
            parse_mode="HTML", reply_markup=kb([[btn("🧰 جعبه ابزار" if fa else "🧰 Toolbox",
                                                      callback_data="tb:home", style="primary")]]))


@router.callback_query(F.data.in_({"tb:back"}), Flow.conv_file)
async def cb_tb_back(cb: CallbackQuery, state: FSMContext) -> None:
    """Show the target-format list again for the same file."""
    data = await state.get_data()
    src, targets = data.get("conv_src"), data.get("conv_targets") or []
    lang = store.get_lang(cb.from_user.id)
    if not src or not Path(src).exists():
        await state.clear()
        await _safe_answer(cb, "⚠️")
        await _edit(cb, "⌛ فایل قبلی منقضی شد — دوباره بفرستید." if lang == "fa"
                    else "⌛ Previous file expired — please send it again.",
                    kb([[btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]))
        return
    await _safe_answer(cb)
    rows, row = [], []
    for fmt in targets:
        row.append(btn(_fmt_btn_label(lang, fmt), callback_data=f"tb:f:{fmt}", style="primary"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("❌ انصراف" if lang == "fa" else "❌ Cancel", callback_data="tb:cancel", style="danger")])
    await _edit(cb, "🎯 <b>فرمت مقصد:</b>" if lang == "fa" else "🎯 <b>Target format:</b>",
                parse_mode="HTML", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("tb:f:"))
async def cb_tb_convert(cb: CallbackQuery, state: FSMContext) -> None:
    """Really convert the stored file to the picked format and deliver it."""
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    data = await state.get_data()
    src, name = data.get("conv_src"), data.get("conv_name") or "file"
    fmt = cb.data.split(":", 2)[2] if cb.data and ":" in cb.data else ""
    fmt = "".join(c for c in fmt if c.isalnum())[:8].lower()
    if not src or not Path(src).exists() or not fmt or fmt not in (data.get("conv_targets") or []):
        await state.clear()
        await _safe_answer(cb, "⚠️")
        await _edit(cb, "⌛ فایل قبلی منقضی شد — از «جعبه ابزار» دوباره شروع کنید." if lang == "fa"
                    else "⌛ File expired — start again from the Toolbox.",
                    kb([[btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]))
        return
    await _safe_answer(cb, "🔄...")
    if not cb.message:
        return
    wait = await cb.message.edit_text(
        f"🔄 <b>در حال تبدیل به {fmt.upper()}...</b>\n⏳ بسته به حجم فایل ممکن است چند ثانیه طول بکشد." if lang == "fa"
        else f"🔄 <b>Converting to {fmt.upper()}...</b>\n⏳ May take a few seconds depending on file size.",
        parse_mode="HTML", reply_markup=None)
    again_lbl = "🔄 فرمت دیگر" if lang == "fa" else "🔄 Another format"
    await _tb_run_deliver(wait, uid, src, name, fmt, lang, "tb:back", again_lbl)


@router.callback_query(F.data.startswith("tb:cut:"))
async def cb_tb_cut(cb: CallbackQuery, state: FSMContext) -> None:
    """Trim tool — keep the first N seconds of the stored file."""
    uid = cb.from_user.id
    lang = store.get_lang(uid)
    fa = lang == "fa"
    data = await state.get_data()
    src, name = data.get("conv_src"), data.get("conv_name") or "file"
    sec = (cb.data or "").rsplit(":", 1)[1]
    if not src or not Path(src).exists() or not sec.isdigit():
        await state.clear()
        await _safe_answer(cb, "⚠️")
        await _edit(cb, "⌛ فایل قبلی منقضی شد — از «جعبه ابزار» دوباره شروع کنید." if fa
                    else "⌛ File expired — start again from the Toolbox.",
                    kb([[btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")]]))
        return
    await _safe_answer(cb, "✂️...")
    if not cb.message:
        return
    wait = await cb.message.edit_text(
        "✂️ <b>در حال برش فایل...</b>\n⏳ برش سریع و بدون افت کیفیت است." if fa
        else "✂️ <b>Trimming...</b>\n⏳ Fast lossless trim in progress.",
        parse_mode="HTML", reply_markup=None)
    again_lbl = "✂️ فایل دیگر" if fa else "✂️ Trim another"
    await _tb_run_deliver(wait, uid, src, name, f"cut{sec}", lang, "tb:trim", again_lbl)
    await state.clear()


# ==================== 2.6 YOUTUBE DOWNLOADER (MP4 / MP3) ====================
_YT_JOBS: dict[int, dict] = {}   # uid -> pending job {url, title, choices}
_YT_BUSY: set[int] = set()


@router.callback_query(F.data == "yt:open")
async def cb_yt_open(cb: CallbackQuery, state: FSMContext) -> None:
    """YouTube downloader entry — wait for a link."""
    await state.clear()
    await _safe_answer(cb)
    if not await _gate(cb):
        return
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
    if not await _gate(cb):
        return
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
        "android": "🤖 <b>اپ‌های مناسب:</b> v2rayNG / MahsaNG / Karing",
        "ios": "🍏 <b>اپ مناسب:</b> Streisand / Karing / Hiddify",
        "windows": "🪟 <b>اپ‌های مناسب:</b> Hiddify / v2rayN / Karing",
    }
    en = {
        "android": "🤖 <b>Apps:</b> v2rayNG / MahsaNG / Karing",
        "ios": "🍏 <b>App:</b> Streisand / Karing / Hiddify",
        "windows": "🪟 <b>Apps:</b> Hiddify / v2rayN / Karing",
    }
    return (fa if lang == "fa" else en).get(platform, fa["android"])


# V6.8 — per-platform client matrix for the delivered wireguard:// links.
# Only clients that natively import WARP wireguard:// deep links (real
# reserved bytes) are listed. Every URL below was verified live (HTTP 200)
# on 2026-12-02 — no guessed links, no broken App-Store IDs.
WG_CLIENT_GUIDE: dict[str, dict[str, dict]] = {
    "android": {
        "fa": {
            "title": "🤖 کلاینت‌های مناسب اندروید (به ترتیب پیشنهاد)",
            "clients": [
                ("v2rayNG", "پیشنهاد اصلی — آخرین نسخه، پشتیبانی کامل WireGuard و reserved",
                 "https://github.com/2dust/v2rayNG/releases/latest"),
                ("Hiddify", "جایگزین — رابط ساده، هسته sing-box",
                 "https://github.com/hiddify/hiddify-app/releases/latest"),
                ("Karing", "جایگزین مدرن با پشتیبانی WireGuard",
                 "https://github.com/KaringX/karing/releases"),
            ],
            "steps": "➡️ روش اتصال: لینک wireguard:// را کپی کنید ← v2rayNG را باز کنید ← دکمه ➕ ← Import config from clipboard (یا اسکن QR Code) ← اتصال را روشن کنید. اگر لینک اول وصل نشد، لینک‌های بعدی را به‌ترتیب تست کنید.",
        },
        "en": {
            "title": "🤖 Recommended Android clients (in order)",
            "clients": [
                ("v2rayNG", "First pick — latest release, full WireGuard + reserved support",
                 "https://github.com/2dust/v2rayNG/releases/latest"),
                ("Hiddify", "Alternative — simple UI, sing-box core",
                 "https://github.com/hiddify/hiddify-app/releases/latest"),
                ("Karing", "Modern alternative with WireGuard support",
                 "https://github.com/KaringX/karing/releases"),
            ],
            "steps": "➡️ How to connect: copy the wireguard:// link ← open v2rayNG ← tap ➕ ← Import config from clipboard (or scan the QR code) ← connect. If the first link fails, try the next ones in order.",
        },
    },
    "ios": {
        "fa": {
            "title": "🍏 کلاینت‌های مناسب آیفون / آیپد (به ترتیب پیشنهاد)",
            "clients": [
                ("Streisand", "پیشنهاد اصلی — رایگان و پایدار، WireGuard کامل + Import از کلیپ‌بورد",
                 "https://apps.apple.com/app/streisand/id6450534064"),
                ("V2Box", "جایگزین سازگار — رایگان",
                 "https://apps.apple.com/app/v2box-v2ray-client/id6446814690"),
                ("Karing", "جایگزین سازگار — رایگان",
                 "https://github.com/KaringX/karing/releases"),
                ("Shadowrocket", "جایگزین — پولی",
                 "https://apps.apple.com/app/shadowrocket/id932747118"),
            ],
            "steps": "➡️ روش اتصال: لینک wireguard:// را کپی کنید ← Streisand یا V2Box را باز کنید ← دکمه ➕ ← Import from Clipboard (یا اسکن QR Code) ← اتصال.",
            "warning": "از اپلیکیشن رسمی WireGuard در آیفون استفاده نکنید — فیلد reserved کلودفلر را پشتیبانی نمی‌کند و کانفیگ وصل نمی‌شود.",
        },
        "en": {
            "title": "🍏 Recommended iOS clients (in order)",
            "clients": [
                ("Streisand", "First pick — free & stable, full WireGuard + clipboard import",
                 "https://apps.apple.com/app/streisand/id6450534064"),
                ("V2Box", "Compatible alternative — free",
                 "https://apps.apple.com/app/v2box-v2ray-client/id6446814690"),
                ("Karing", "Compatible alternative — free",
                 "https://github.com/KaringX/karing/releases"),
                ("Shadowrocket", "Alternative — paid",
                 "https://apps.apple.com/app/shadowrocket/id932747118"),
            ],
            "steps": "➡️ How to connect: copy the wireguard:// link ← open Streisand or V2Box ← tap ➕ ← Import from Clipboard (or scan the QR code) ← connect.",
            "warning": "Do NOT use the official WireGuard app on iOS — it ignores Cloudflare's reserved field and the config will not connect.",
        },
    },
    "windows": {
        "fa": {
            "title": "🪟 کلاینت‌های مناسب ویندوز (به ترتیب پیشنهاد)",
            "clients": [
                ("Hiddify", "پیشنهاد اول — WireGuard کامل + واردکردن لینک",
                 "https://github.com/hiddify/hiddify-app/releases/latest"),
                ("v2rayN", "حرفه‌ای‌تر — WireGuard با reserved کامل",
                 "https://github.com/2dust/v2rayN/releases/latest"),
                ("Karing", "جایگزین سبک با WireGuard",
                 "https://github.com/KaringX/karing/releases"),
            ],
            "steps": "➡️ ۱) کلاینت را نصب کنید ۲) لینک ۱️⃣ را کپی کنید ۳) در اپ: Import from clipboard / Add profile ۴) اتصال. ℹ️ AmneziaWG فقط فایل .conf می‌پذیرد — اگر خواستید بگویید تا فایل بفرستم.",
        },
        "en": {
            "title": "🪟 Recommended Windows clients (in order)",
            "clients": [
                ("Hiddify", "First pick — full WireGuard + link import",
                 "https://github.com/hiddify/hiddify-app/releases/latest"),
                ("v2rayN", "Power users — WireGuard with full reserved support",
                 "https://github.com/2dust/v2rayN/releases/latest"),
                ("Karing", "Lightweight alternative with WireGuard",
                 "https://github.com/KaringX/karing/releases"),
            ],
            "steps": "➡️ 1) Install the client 2) Copy link 1️⃣ 3) In the app: Import from clipboard / Add profile 4) Connect. ℹ️ AmneziaWG only accepts .conf files — ask the bot for a file if needed.",
        },
    },
}


@router.callback_query(F.data.in_({"wg:home", "m:warp"}))
async def cb_wg_home(cb: CallbackQuery, state: FSMContext) -> None:
    """Step 1/3 — device picker. Minimal flow: device -> IP mode -> config."""
    await state.clear()
    await _safe_answer(cb)
    if not await _gate(cb):
        return
    lang = store.get_lang(cb.from_user.id)
    if lang == "fa":
        text = (
            f"🛡️ <b>کانفیگ‌ساز رایگان وایرگارد</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📱 <b>مدل دستگاه خود را انتخاب کنید:</b>\n\n"
            "⚡ بلافاصله بعد از انتخاب، <b>۸ کانفیگ MasterMux</b> از برترین اندپوینت‌های\n"
            "استخر WarpEP (مرتب بر اساس کمترین پینگ) ارسال می‌شود — بدون هیچ سوال اضافه.\n"
            "🇮🇷 اندپوینت‌ها با موتور WarpEP اسکن و هر چند ساعت پینگ‌گیری می‌شوند\n"
            "(مرتب بر اساس کمترین پینگ و بیشترین پایداری)\n"
            "🔒 فقط رنج‌های رسمی کلودفلر • MTU ثابت ۱۲۸۰ • اکانت واقعی WARP با reserved صحیح"
        )
    else:
        text = (
            f"🛡️ <b>Free WireGuard Config Maker</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "📱 <b>Pick your device model:</b>\n\n"
            "⚡ Right after your pick, <b>8 MasterMux configs</b> from the top WarpEP\n"
            "pool endpoints (ping-ranked) arrive instantly — no extra questions.\n"
            "🇮🇷 Endpoints are scanned with the WarpEP engine and health-checked every\n"
            "few hours (ranked by lowest ping and highest stability)\n"
            "🔒 Official Cloudflare ranges only • fixed MTU 1280 • real WARP account with correct reserved"
        )
    markup = kb([
        [btn(_wg_plat_label(lang, "android"), callback_data="wg:plat:android", style="primary"),
         btn(_wg_plat_label(lang, "ios"), callback_data="wg:plat:ios", style="primary")],
        [btn(_wg_plat_label(lang, "windows"), callback_data="wg:plat:windows", style="primary")],
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ])
    await _edit(cb, text, markup)


@router.callback_query(F.data.startswith("wg:plat:"))
async def cb_wg_plat(cb: CallbackQuery, state: FSMContext) -> None:
    """Step 2 (V9.1) — device chosen → EIGHT MasterMux configs, zero questions.

    The IP-family picker is gone: the delivery immediately takes the top
    ping-ranked endpoints from the live WarpEP pools (4×IPv4 + 4×IPv6) and
    sends quoted links plus this platform's install guide."""
    await _safe_answer(cb)
    await state.clear()
    platform = cb.data.split(":")[2]
    if platform not in _WG_PLATFORMS:
        platform = "android"
    lang = store.get_lang(cb.from_user.id)
    try:
        await _deliver_warp_v9(cb.message, lang, platform, "both")
    except Exception:
        logger.exception("V9.1 delivery failed — falling back to V8 delivery")
        await _deliver_wg_v8(cb.message, lang, platform, "auto")


def _wg_ping_lbl(ms: float | None) -> str:
    return f"{int(round(ms))}ms" if ms is not None else "—"


# V9.1 — MasterMux naming: one pretty emoji per config, inside the URI too.
_WG_EMOJIS = ("🚀", "🛰️", "⚡", "🔥", "💎", "🌐", "🎯", "🦅")
_WG_NUM_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _wg_num(n: int, lang: str) -> str:
    return f"{n:02d}".translate(_WG_NUM_FA) if lang == "fa" else f"{n:02d}"


# V9.1 — per-platform install guide: THAT platform's client only, neat
# numbered steps, no download links (client names are store-searchable).
_WG_STEPS: dict[str, dict[str, dict]] = {
    "android": {
        "fa": {
            "title": "آموزش نصب روی اندروید — کلاینت v2rayNG",
            "steps": [
                "اپ <b>v2rayNG</b> را از Google Play یا گیت‌هاب (2dust/v2rayNG) نصب کنید",
                "یکی از لینک‌های MasterMux بالا را لمس و کپی کنید",
                "در v2rayNG دکمه ➕ ← Import config from Clipboard را بزنید",
                "پروفایل MasterMux را انتخاب و دکمه اتصال را روشن کنید",
                "اگر اولین کانفیگ وصل نشد، بقیه را به‌ترتیب امتحان کنید",
            ],
        },
        "en": {
            "title": "Install guide for Android — v2rayNG client",
            "steps": [
                "Install <b>v2rayNG</b> from Google Play or GitHub (2dust/v2rayNG)",
                "Tap and copy one of the MasterMux links above",
                "In v2rayNG tap ➕ ← Import config from Clipboard",
                "Pick the MasterMux profile and toggle the connection",
                "If the first config fails, try the next ones in order",
            ],
        },
    },
    "ios": {
        "fa": {
            "title": "آموزش نصب روی آیفون / آیپد — کلاینت Streisand",
            "steps": [
                "اپ <b>Streisand</b> را از App Store نصب کنید (رایگان)",
                "یکی از لینک‌های MasterMux بالا را لمس و کپی کنید",
                "در Streisand دکمه ➕ ← Import from Clipboard را بزنید",
                "پروفایل MasterMux را انتخاب و اتصال را روشن کنید",
                "اگر اولین کانفیگ وصل نشد، بقیه را به‌ترتیب امتحان کنید",
            ],
            "warning": "از اپ رسمی WireGuard در آیفون استفاده نکنید — فیلد reserved کلودفلر را پشتیبانی نمی‌کند و کانفیگ وصل نمی‌شود.",
        },
        "en": {
            "title": "Install guide for iPhone / iPad — Streisand client",
            "steps": [
                "Install <b>Streisand</b> from the App Store (free)",
                "Tap and copy one of the MasterMux links above",
                "In Streisand tap ➕ ← Import from Clipboard",
                "Pick the MasterMux profile and turn the connection on",
                "If the first config fails, try the next ones in order",
            ],
            "warning": "Do NOT use the official WireGuard app on iOS — it ignores Cloudflare's reserved field and the config will not connect.",
        },
    },
    "windows": {
        "fa": {
            "title": "آموزش نصب روی ویندوز — کلاینت Hiddify",
            "steps": [
                "اپ <b>Hiddify</b> را از سایت رسمی hiddify.app نصب کنید",
                "یکی از لینک‌های MasterMux بالا را کپی کنید",
                "در Hiddify دکمه ➕ (New Profile) ← Paste from clipboard را بزنید",
                "پروفایل MasterMux را انتخاب و Connect بزنید",
                "اگر اولین کانفیگ وصل نشد، بقیه را به‌ترتیب امتحان کنید",
            ],
        },
        "en": {
            "title": "Install guide for Windows — Hiddify client",
            "steps": [
                "Install <b>Hiddify</b> from the official site hiddify.app",
                "Copy one of the MasterMux links above",
                "In Hiddify tap ➕ (New Profile) ← Paste from clipboard",
                "Pick the MasterMux profile and hit Connect",
                "If the first config fails, try the next ones in order",
            ],
        },
    },
}


@router.callback_query(F.data.startswith("wg:fam:"))
async def cb_wg_fam(cb: CallbackQuery) -> None:
    """Step 3 (V9) — family chosen → build configs from the live WarpEP pools."""
    parts = (cb.data or "").split(":")
    platform = parts[2] if len(parts) > 2 and parts[2] in _WG_PLATFORMS else "android"
    fam = parts[3] if len(parts) > 3 else "both"
    if fam not in ("4", "6", "both"):
        fam = "both"
    await _safe_answer(cb, "⏳...")
    try:
        await _deliver_warp_v9(cb.message, store.get_lang(cb.from_user.id), platform, fam)
    except Exception:
        logger.exception("V9 delivery failed — falling back to V8 delivery")
        await _deliver_wg_v8(cb.message, store.get_lang(cb.from_user.id), platform, "auto")


async def _deliver_warp_v9(target: Message, lang: str, platform: str,
                           fam: str = "both") -> None:
    """V9 delivery — standard wireguard:// links built from the live WarpEP
    pools (top ping-ranked endpoints, smart load distribution), real pooled
    WARP account with correct reserved, MTU 1280. V9.1: quoted links only —
    no QR, no filler text; MasterMux emoji naming + platform install guide."""
    uid = target.from_user.id if target.from_user else 0
    if lang not in ("fa", "en"):
        lang = "fa"
    fam_lbl = {"4": "IPv4", "6": "IPv6", "both": "IPv4 + IPv6"}[fam]
    wait = await target.answer(
        f"⏳ <b>در حال ساخت کانفیگ از بهترین اندپوینت‌های استخر ({fam_lbl})...</b>" if lang == "fa"
        else f"⏳ <b>Building configs from the top pool endpoints ({fam_lbl})...</b>",
        parse_mode="HTML",
    )
    brand = _brand_label()
    result = await warp_config.generate_configs(
        family_choice=fam, per_family=4, label_prefix=brand, pool_client=warpx)
    if not result.get("ok"):
        err = str(result.get("error") or "")
        if err:
            await wait.edit_text(f"❌ <code>{html.escape(err)}</code>",
                                 parse_mode="HTML",
                                 reply_markup=back_home_kb("wg:home", lang))
        else:
            await wait.edit_text(
                "⚠️ فعلاً اندپوینت سالمی در دسترس نیست — چند لحظه بعد دوباره امتحان کنید." if lang == "fa"
                else "⚠️ No healthy endpoint right now — please retry shortly.",
                parse_mode="HTML", reply_markup=back_home_kb("wg:home", lang))
        return
    cfgs: list[dict] = result["configs"]
    reg = result["reg"]
    store.increment_stat(uid, "wg_generated")
    store.increment_stat(uid, "warp_generated")
    first_ep = cfgs[0]["endpoint"] if cfgs else ""
    _wg_record_delivery(uid, {"endpoint": first_ep, "ip_mode": f"warpx_{fam}",
                              "op": "auto"}, platform)
    reserved_csv = warp_config.reserved_csv_from_registration(reg)
    try:
        await wait.delete()
    except Exception:
        pass

    # ---- V9.1 output: ONLY the links as quotes (no QR, no filler text).
    # Each entry = pretty MasterMux name (emoji + short spec) + quoted link.
    # The same MasterMux name goes into the URI fragment, so the client app
    # (v2rayNG / Streisand / Hiddify) shows it in its profile list.
    entries: list[str] = []
    for i, c in enumerate(cfgs[:8], 1):
        fam_icon = "🟢 IPv4" if c["family"] == 4 else "🔵 IPv6"
        ping_s = _wg_ping_lbl(c.get("ping_ms"))
        badge_s = " ✅" if c.get("badge") == "VERIFIED" else ""
        em = _WG_EMOJIS[(i - 1) % len(_WG_EMOJIS)]
        idx = _wg_num(i, lang)
        uri = warp_config.build_wireguard_uri(
            reg, c["endpoint"], f"{em} MasterMux {idx} • "
            f"{'IPv4' if c['family'] == 4 else 'IPv6'}", family=c["family"])
        entries.append(
            f"{em} <b>MasterMux {idx}</b> · {fam_icon} · <b>{ping_s}</b>{badge_s}\n"
            f"<blockquote><code>{html.escape(uri)}</code></blockquote>"
        )
    # pack entries into messages that stay under the Telegram 4096-char limit
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for e in entries:
        if cur and cur_len + len(e) > 3500:
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(e)
        cur_len += len(e) + 1
    if cur:
        chunks.append(cur)
    for ch in chunks:
        await target.answer("\n".join(ch), parse_mode="HTML",
                            disable_web_page_preview=True)

    # ---- per-platform install guide (THAT platform's client only)
    steps = _WG_STEPS.get(platform) or _WG_STEPS["android"]
    g = steps.get(lang) or steps["fa"]
    keycaps = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣")
    lines = [f"📲 <b>{g['title']}</b>", "━━━━━━━━━━━━━━━━━━━━"]
    for n, step in enumerate(g["steps"][:8], 1):
        lines.append(f"{keycaps[n - 1]} {step}")
    if g.get("warning"):
        lines.append("")
        lines.append(f"⚠️ {g['warning']}")
    await target.answer("\n".join(lines), parse_mode="HTML",
                        disable_web_page_preview=True)


@router.callback_query(F.data.startswith("wg:isp:"))
async def cb_wg_isp(cb: CallbackQuery) -> None:
    """Step 3/3 (V8.0) — build & deliver the self-scanning package:
    the Xray JSON file (14 noisy WG outbounds, leastPing) + 6 noised links."""
    parts = (cb.data or "").split(":")          # wg:isp:<platform>:<op>
    platform = parts[2] if len(parts) > 2 and parts[2] in _WG_PLATFORMS else "android"
    op = parts[3] if len(parts) > 3 else "auto"
    await _safe_answer(cb, "⏳...")
    await _deliver_wg_v8(cb.message, store.get_lang(cb.from_user.id), platform, op)


async def _deliver_wg_v8(target: Message, lang: str, platform: str,
                         op: str = "auto", exclude: set[str] | None = None,
                         forced_endpoint: str | None = None) -> None:
    """V8.1 delivery — links only (the JSON file is retired, 2026-12-02).

    ONE REAL pooled account (leased from the headless /opt/warpbot pool via
    warp_gate) signs EIGHT noised wireguard:// links (4×IPv4 + 4×IPv6,
    mtu 1280, real reserved, no dns=, wnoise=quic params — MahsaNG / Karing /
    Hiddify wrap the handshakes in QUIC-lookalike noise). Endpoint order:
    admin-pinned relays → the Iran-verified clean pool (25+25, ranked by the
    hourly gate pings) → crowdsourced ✅ for the user's operator → fresh
    official-subnet randoms."""
    uid = target.from_user.id if target.from_user else 0
    if lang not in ("fa", "en"):
        lang = "fa"
    wait = await target.answer(
        "⏳ <b>در حال ساخت ۸ لینک از استخر تمیز ایران (مرتب بر اساس پینگ)...</b>" if lang == "fa"
        else "⏳ <b>Building 8 links from the Iran-verified clean pool (ping-ranked)...</b>",
        parse_mode="HTML",
    )
    reg = await warp_pool.get().acquire()
    if not reg.ok:
        await wait.edit_text(f"❌ <code>{html.escape(reg.error or '')}</code>",
                             parse_mode="HTML",
                             reply_markup=back_home_kb("wg:home", lang))
        return

    scores = store.data.setdefault("warp_ep_scores", {})
    pins_v4 = [x["endpoint"] for x in bg_engine._manual_pool(4) if x.get("endpoint")]
    pins_v6 = [x["endpoint"] for x in bg_engine._manual_pool(6) if x.get("endpoint")]
    # V8.1 — the Iran gate's clean pool leads the set (best ping first)
    clean_v4, clean_v6 = warp_gate.clean_endpoints(await warp_gate.clean_ips())
    manual_v4 = (pins_v4 + clean_v4)[:16]
    manual_v6 = (pins_v6 + clean_v6)[:8]
    exclude = set(exclude or ())
    if forced_endpoint:
        exclude.discard(forced_endpoint)
    eps = wg_pick_set(scores=scores, isp=op, n_v4=10, n_v6=6,
                      exclude=exclude, manual_v4=manual_v4, manual_v6=manual_v6)
    eps_v4, eps_v6 = eps["v4"], eps["v6"]
    if forced_endpoint and wg_is_valid_endpoint(forced_endpoint):
        if forced_endpoint.startswith("["):
            eps_v6 = [forced_endpoint] + [e for e in eps_v6 if e != forced_endpoint]
        else:
            eps_v4 = [forced_endpoint] + [e for e in eps_v4 if e != forced_endpoint]
    if not eps_v4:
        await wait.edit_text(
            "⚠️ فعلاً اندپوینت سالمی در دسترس نیست — چند لحظه بعد دوباره امتحان کنید." if lang == "fa"
            else "⚠️ No healthy endpoint right now — please retry shortly.",
            parse_mode="HTML", reply_markup=back_home_kb("wg:home", lang),
        )
        return

    brand = _brand_label()
    plat_tag = {"ios": "🍏iOS", "android": "🤖Android", "windows": "🪟Win"}[platform]
    link_eps = [(ep, 4) for ep in eps_v4[:4]] + [(ep, 6) for ep in eps_v6[:4]]
    cfgs: list[dict] = []
    for ep, fam in link_eps:
        if not ep or not wg_is_valid_endpoint(ep):
            continue
        cfgs.append({
            "ep": ep, "fam": fam, "mtu": 1280,
            "uri": build_v2rayng_uri(reg, ep,
                                     f"{brand} • WG-IPv{fam} • IranPool • {plat_tag}",
                                     family=fam, mtu=1280),
        })
    if not cfgs:
        await wait.edit_text(
            "⚠️ فعلاً اندپوینت سالمی در دسترس نیست — چند لحظه بعد دوباره امتحان کنید." if lang == "fa"
            else "⚠️ No healthy endpoint right now — please retry shortly.",
            parse_mode="HTML", reply_markup=back_home_kb("wg:home", lang),
        )
        return
    store.increment_stat(uid, "wg_generated")
    store.increment_stat(uid, "warp_generated")
    _wg_record_delivery(uid, {"endpoint": cfgs[0]["ep"], "ip_mode": "iran_pool",
                              "op": op}, platform)
    try:
        await wait.delete()
    except Exception:
        pass
    await _wg_send_v8(target, lang, platform, cfgs, op)


def _wg_record_delivery(uid: int, b: dict, platform: str) -> None:
    """Remember the last delivered endpoint so feedback buttons can act on it."""
    wl = store.data.setdefault("wg_last", {})
    wl[str(uid)] = {
        "endpoint": b.get("endpoint", ""), "ip_mode": b.get("ip_mode", "ipv4"),
        "platform": platform, "op": b.get("op", "auto"),
        "at": datetime.now(timezone.utc).isoformat(),
    }
    if len(wl) > 400:
        for k in sorted(wl.keys(), key=lambda x: wl[x].get("at", ""))[:len(wl) - 300]:
            wl.pop(k, None)
    store.save()


async def _wg_send_v8(out_msg: Message, lang: str, platform: str,
                      cfgs: list[dict], op: str = "auto") -> None:
    """V8.2 — EIGHT noised wireguard:// links (4×IPv4 + 4×IPv6) sent with NO
    inline buttons at all: the user picked their device model and the configs
    arrive directly. The per-platform client guide stays in the message text,
    with download links rendered inline (no button rows)."""
    v4n = sum(1 for c in cfgs if c["fam"] == 4)
    v6n = len(cfgs) - v4n
    if lang == "fa":
        nums = ("۱️⃣", "۲️⃣", "۳️⃣", "۴️⃣", "۵️⃣", "۶️⃣", "۷️⃣", "۸️⃣")
        title = (f"✅ <b>{len(cfgs)} کانفیگ سالم</b> — {v4n}×IPv4 + {v6n}×IPv6 • MTU ۱۲۸۰\n"
                 "🇮🇷 اندپوینت‌های استخر تمیز ایران — مرتب بر اساس پینگ ساعتی\n"
                 "🧩 برای MahsaNG / Karing / Hiddify")
        how = "👇 از بالا به پایین تست کنید؛ نویز QUIC روی همه فعال است."
        dl = "⬇️ دانلود"
    else:
        nums = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣")
        title = (f"✅ <b>{len(cfgs)} healthy configs</b> — {v4n}×IPv4 + {v6n}×IPv6 • MTU 1280\n"
                 "🇮🇷 Iran-verified clean-pool endpoints — ranked by hourly pings\n"
                 "🧩 For MahsaNG / Karing / Hiddify")
        how = "👇 Test top-down; QUIC handshake noise is on everywhere."
        dl = "⬇️ Download"
    parts = [title, "━━━━━━━━━━━━━━━━━━━━"]
    for i, c in enumerate(cfgs[:8]):
        fam_lbl = "🟢 IPv4" if c["fam"] == 4 else "🔵 IPv6"
        parts.append(
            f"{nums[i]} {fam_lbl} • MTU <b>1280</b>\n"
            f"<blockquote><code>{html.escape(c['uri'])}</code></blockquote>"
        )
    parts.append(how)
    guide = WG_CLIENT_GUIDE.get(platform) or WG_CLIENT_GUIDE["android"]
    g = guide.get(lang) or guide["fa"]
    parts.append("━━━━━━━━━━━━━━━━━━━━")
    parts.append(f"📲 <b>{g['title']}</b>")
    for name, why, u in g["clients"]:
        parts.append(f'• <b>{name}</b> — {why} — <a href="{u}">{dl}</a>')
    parts.append(g["steps"])
    txt = "\n".join(parts)
    await out_msg.answer(
        txt, parse_mode="HTML", disable_web_page_preview=True,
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
    bg_engine.record_operator_feedback(ep, rec.get("op", "auto"), ok)
    # V8.0 — crowdsourced per-ISP learning: this endpoint moves up (or down)
    # for the NEXT user of the same operator.
    wg_record_feedback(store.data.setdefault("warp_ep_scores", {}),
                       rec.get("op", "auto"), ep, ok)
    store.save()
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
    if app == "wg":
        # Official WireGuard app cannot import the noised conf — that is an app
        # mismatch, not a dead endpoint. Hand over a stock package right away.
        await _safe_answer(cb)
        await cb.message.answer(
            "📲 اپ رسمی WireGuard فایل نویزدار را قبول نمی‌کند؛ پکیج استاندارد برایتان ساختم:"
            if lang == "fa" else "📲 Official WireGuard can't import the noised file — here is a standard package:",
            parse_mode="HTML",
        )
        await _deliver_wg_v8(cb.message, lang, platform,
                             rec.get("op", "auto") or "auto")
        return
    # Noise-capable app + still failing -> the endpoint is genuinely bad from Iran.
    ep = rec.get("endpoint", "")
    if ep:
        bg_engine.record_operator_feedback(ep, rec.get("op", "auto"), False)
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
    """Replacement package on DIFFERENT endpoints (exclude the failed one)."""
    uid = cb.from_user.id
    rec = (store.data.get("wg_last") or {}).get(str(uid)) or {}
    platform = rec.get("platform", "android")
    failed = rec.get("endpoint", "")
    await _safe_answer(cb, "⏳...")
    await _deliver_wg_v8(cb.message, store.get_lang(uid), platform,
                         rec.get("op", "auto") or "auto",
                         exclude={failed} if failed else None)


@router.callback_query(F.data == "wg:customip")
async def cb_wg_customip(cb: CallbackQuery, state: FSMContext) -> None:
    """V8.0 — user-supplied clean endpoint injection (step 1: prompt)."""
    await _safe_answer(cb)
    await state.set_state(Flow.wg_custom_ip)
    lang = store.get_lang(cb.from_user.id)
    txt = (
        "🎯 <b>تزریق آی‌پی تمیز دلخواه</b>\n\n"
        "اندپوینت را دقیقاً مثل نمونه بفرستید:\n"
        "<code>162.159.192.5:854</code> یا <code>[2606:4700:d0::a29f:c001]:500</code>\n\n"
        "همان لحظه JSON نویزدار + لینک استاندارد با همان اندپوینت می‌سازم."
    ) if lang == "fa" else (
        "🎯 <b>Inject your own clean endpoint</b>\n\n"
        "Send it exactly like:\n<code>162.159.192.5:854</code> or <code>[2606:4700:d0::a29f:c001]:500</code>\n\n"
        "I will instantly build the noised JSON + standard link with it."
    )
    await cb.message.answer(txt, parse_mode="HTML", reply_markup=kb([
        [btn(tr(lang, "btn_home"), callback_data="m:home", style="danger")],
    ]))


@router.message(Flow.wg_custom_ip, F.text)
async def msg_wg_custom_ip(msg: Message, state: FSMContext) -> None:
    """V8.0 — custom clean endpoint injection (step 2: build & deliver)."""
    uid = msg.from_user.id
    lang = store.get_lang(uid)
    await state.clear()
    raw = (msg.text or "").strip()
    raw = raw.replace("（", "(").replace("）", ")").replace("：", ":")
    ep = raw.split()[0] if (raw and " " in raw) else raw
    if not wg_is_valid_endpoint(ep):
        await msg.answer(
            "❌ فرمت نامعتبر است. دقیقاً مثل <code>162.159.192.5:854</code> یا "
            "<code>[2606:4700:d0::1]:500</code> بفرستید." if lang == "fa"
            else "❌ Invalid format. Send exactly like <code>162.159.192.5:854</code>.",
            parse_mode="HTML",
        )
        return
    rec = (store.data.get("wg_last") or {}).get(str(uid)) or {}
    platform = rec.get("platform", "android")
    op = rec.get("op", "auto") or "auto"
    await _deliver_wg_v8(msg, lang, platform, op, forced_endpoint=ep)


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
        [btn("⚡ Warp (کانفیگ‌ساز وایرگارد)", callback_data="adm:warpx", style="success")],
        [btn("🛰 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="success"),
         btn("🏷 نام برند ربات", callback_data="adm:brand", style="primary")],
        [btn("👥 مدیریت کاربران", callback_data="adm:users:0", style="primary"),
         btn("📢 ارسال همگانی", callback_data="adm:broadcast", style="success")],
        [btn("⚙️ تنظیمات", callback_data="adm:settings", style="primary"),
         btn("🔒 قفل تلگرام و یوتیوب", callback_data="adm:locks", style="primary")],
        [btn("🤖 استودیو هوش مصنوعی", callback_data="adm:ai", style="primary")],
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
        [btn("🛰 اسکن جدید IPv4", callback_data="adm:scannow:4", style="success"),
         btn("🛰 اسکن جدید IPv6", callback_data="adm:scannow:6", style="primary")],
        [btn("➕ جایگذاری IP تمیز", callback_data="adm:addep:4", style="success"),
         btn("🏆 برترین‌ها + حذف", callback_data="adm:top", style="primary")],
        [btn("🔎 بررسی پینگ‌ها", callback_data="adm:pingcheck", style="primary"),
         btn("🧹 پاک کردن همه", callback_data="adm:epclear", style="danger")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="primary")],
    ]
    return text, kb(rows)


@router.callback_query(F.data.startswith("adm:scannow:"))
async def cb_adm_scan_now(cb: CallbackQuery) -> None:
    """V6.2 — live family-specific endpoint scan with an animated progress card
    (spinner + progress bar + live stage label, throttled for Telegram limits)."""
    if not _is_admin(cb.from_user.id):
        return
    fam_s = cb.data.split(":")[2]
    if fam_s not in ("4", "6"):
        return
    if bg_engine.is_scanning or bg_engine._scan_lock.locked():
        tel = bg_engine.get_scanner_telemetry()
        await _safe_answer(cb, "⏳")
        await _edit(cb,
                    f"⏳ <b>یک اسکن دیگر در حال اجراست</b> ({int(tel.get('progress_pct') or 0)}٪)\n"
                    "تا تمام شدن آن صبر کنید، بعد اسکن جدید را بزنید.",
                    kb([[btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")]]))
        return
    await _safe_answer(cb, "🛰...")
    fam_i = int(fam_s)
    lang = store.get_lang(cb.from_user.id)
    t0 = time.monotonic()
    st = {"pct": 0, "stage": "", "i": 0, "last": 0.0}
    frames = ["🕛", "🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "🕖", "🕗", "🕘", "🕙", "🕚"]
    back = kb([[btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")]])

    def _bar(pct: int, width: int = 16) -> str:
        w = max(0, min(width, int(round(pct / 100 * width))))
        return "█" * w + "░" * (width - w)

    async def _render() -> None:
        el = int(time.monotonic() - t0)
        fr = frames[st["i"] % len(frames)]
        if lang == "fa":
            txt = (
                f"{fr} <b>اسکن زنده اندپوینت‌های IPv{fam_i}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"<code>[{_bar(st['pct'])}] {int(st['pct'])}٪</code>\n"
                f"⚡ {html.escape(st['stage'] or 'آماده‌سازی موتور اسکن...')}\n"
                f"⏱ زمان سپری‌شده: <b>{el}s</b>"
            )
        else:
            txt = (
                f"{fr} <b>Live IPv{fam_i} endpoint scan</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"<code>[{_bar(st['pct'])}] {int(st['pct'])}%</code>\n"
                f"⚡ {html.escape(st['stage'] or 'Preparing scan engine...')}\n"
                f"⏱ Elapsed: <b>{el}s</b>"
            )
        try:
            await cb.message.edit_text(txt, parse_mode="HTML", reply_markup=back)
        except Exception:
            pass

    async def _progress(pct: int, msg: str) -> None:
        st["pct"], st["stage"] = int(pct), msg
        st["i"] += 1
        now = time.monotonic()
        if now - st["last"] >= 1.2:  # respect Telegram edit rate limits
            st["last"] = now
            await _render()

    task = asyncio.create_task(bg_engine.run_warpscout_scan_cycle(
        trigger="admin_btn", do_v4=(fam_i == 4), do_v6=(fam_i == 6), do_wg=False,
        on_progress=_progress,
    ))
    await _render()
    res = await task
    el = int(time.monotonic() - t0)
    if isinstance(res, dict) and res.get("ok"):
        best = res.get("best_v4") if fam_i == 4 else res.get("best_v6")
        n4 = len(store.data.get("warp_v4_pool", []))
        n6 = len(store.data.get("warp_v6_pool", []))
        best_line = f"<code>{html.escape(str(best))}</code>" if best else "—"
        if lang == "fa":
            txt = (
                f"✅ <b>اسکن IPv{fam_i} تمام شد</b> — ⏱ {el}s\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🏆 بهترین اندپوینت: {best_line}\n"
                f"🛰 استخر: <b>{n4}</b> IPv4 | <b>{n6}</b> IPv6\n"
                "🇮🇷 نتایج روی کانفیگ همه کاربران اعمال شد."
            )
        else:
            txt = (
                f"✅ <b>IPv{fam_i} scan finished</b> — ⏱ {el}s\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🏆 Best endpoint: {best_line}\n"
                f"🛰 Pool: <b>{n4}</b> IPv4 | <b>{n6}</b> IPv6\n"
                "🇮🇷 Results applied to every user's config."
            )
        rows = kb([
            [btn("🏆 برترین‌ها + حذف", callback_data="adm:top", style="success")],
            [btn("🔙 وارپ و اندپوینت‌ها", callback_data="adm:warp", style="primary")],
        ])
        try:
            await cb.message.edit_text(txt, parse_mode="HTML", reply_markup=rows)
        except Exception:
            pass
    else:
        err = str((res or {}).get("error") or (res or {}).get("status") or "error")
        await _edit(cb,
                    f"⚠️ <b>اسکن کامل نشد:</b> <code>{html.escape(err)}</code>\n"
                    "موتور WarpScout در دسترس نیست یا اسکن دیگری در جریان است.",
                    back)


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


# ===========================================================================
# ⚡ WARP — dedicated WireGuard/WARP section (WarpEP engine, V9)
# Dashboard over the live IPv4/IPv6 pools written by the background worker
# (warpep-worker.service) + manual scan / intervals / manual add / clear.
# All heavy work runs in the worker process — the bot only submits jobs and
# renders live progress, so nothing here can stall the event loop.
# ===========================================================================

def _warpx_fmt_time(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return str(iso)[:16].replace("T", " ") + " UTC"
    except Exception:
        return "—"


def _warpx_ping(ms: float | None) -> str:
    return f"{int(round(ms))}ms" if ms is not None else "—"


def _render_warpx_dashboard() -> tuple[str, object]:
    st = warpx.dashboard_stats()
    worker = "🟢 فعال" if st["worker_alive"] else "🔴 خاموش"
    worker_hint = ("" if st["worker_alive"] else
                   "\nℹ️ سرویس ورکر خاموش است — درخواست‌ها ثبت می‌شوند و به‌محض اجرای "
                   "warpep-worker پردازش می‌شوند (systemctl enable --now warpep-worker).")
    hb = warpx.get_state("worker_heartbeat")
    last_scan4 = st.get("last_scan_v4") or {}
    last_scan6 = st.get("last_scan_v6") or {}
    last_h4 = st.get("last_health_v4") or {}
    text = (
        "⚡ <b>Warp — کانفیگ‌ساز وایرگارد (موتور WarpEP)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🖥 ورکر پس‌زمینه: {worker}{worker_hint}"
        + (f" (آخرین ضربان: {_warpx_fmt_time(hb)})\n" if hb else "\n")
        + f"🟢 استخر IPv4: <b>{st['v4_count']}/{st['v4_cap']}</b> • بهترین پینگ: <b>{_warpx_ping(st['best_ping_v4'])}</b>\n"
        f"🔵 استخر IPv6: <b>{st['v6_count']}/{st['v6_cap']}</b> • بهترین پینگ: <b>{_warpx_ping(st['best_ping_v6'])}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🛰 آخرین اسکن IPv4: {_warpx_fmt_time(last_scan4.get('at'))} • پاسخگو: <b>{last_scan4.get('responsive', '—')}</b> • بهترین: <code>{html.escape(str((last_scan4.get('best') or {}).get('host', '—')))}</code>\n"
        f"🛰 آخرین اسکن IPv6: {_warpx_fmt_time(last_scan6.get('at'))} • پاسخگو: <b>{last_scan6.get('responsive', '—')}</b> • بهترین: <code>{html.escape(str((last_scan6.get('best') or {}).get('host', '—')))}</code>\n"
        f"🔎 آخرین پینگ‌گیری IPv4: {_warpx_fmt_time(last_h4.get('at'))} • حذف‌شده: <b>{last_h4.get('removed', 0)}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ اسکن خودکار: هر <b>{st['scan_interval_hours']:g}</b> ساعت • پینگ‌گیری: هر <b>{st['health_interval_hours']:g}</b> ساعت\n"
        "🧠 استخرها مرتب بر اساس کمترین پینگ و بیشترین پایداری هستند و\n"
        "کانفیگ کاربران به‌صورت خودکار از صدر استخر ساخته می‌شود."
    )
    rows = [
        [btn("🔄 اسکن دستی IPv4", callback_data="warpx:scan:4", style="success"),
         btn("🔄 اسکن دستی IPv6", callback_data="warpx:scan:6", style="primary")],
        [btn("📋 استخر IPv4", callback_data="warpx:list:4", style="primary"),
         btn("📋 استخر IPv6", callback_data="warpx:list:6", style="primary")],
        [btn("⏱ بازه اسکن خودکار", callback_data="warpx:set:scan", style="primary"),
         btn("🔎 بازه پینگ‌گیری", callback_data="warpx:set:health", style="primary")],
        [btn("➕ افزودن دستی IPv4", callback_data="warpx:add:4", style="success"),
         btn("➕ افزودن دستی IPv6", callback_data="warpx:add:6", style="success")],
        [btn("🧹 حذف آی‌پی‌ها", callback_data="warpx:clear", style="danger"),
         btn("🔄 نوسازی داشبورد", callback_data="warpx:home", style="primary")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="danger")],
    ]
    return text, kb(rows)


@router.callback_query(F.data == "adm:warpx")
@router.callback_query(F.data == "warpx:home")
async def cb_warpx_home(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await state.clear()
    await _safe_answer(cb)
    t, m = _render_warpx_dashboard()
    await _edit(cb, t, m)


def _warpx_busy_view(kind_prefix: str, back_cb: str = "warpx:home"):
    job = warpx.running_job() if kind_prefix == "any" else None
    if job is None:
        return None
    return (
        f"⏳ <b>یک عملیات دیگر در حال اجراست:</b> {html.escape(str(job.get('kind')))}\n"
        f"<code>[{_progress_bar(int(job.get('progress') or 0))}]</code> {html.escape(str(job.get('stage') or ''))}\n"
        "تا پایان آن صبر کنید."
    ), kb([[btn("🔙 Warp", callback_data=back_cb, style="primary")]])


@router.callback_query(F.data.startswith("warpx:scan:"))
async def cb_warpx_scan(cb: CallbackQuery) -> None:
    """Manual family scan — live animated card driven by the worker's job row."""
    if not _is_admin(cb.from_user.id):
        return
    fam_s = cb.data.split(":")[2]
    if fam_s not in ("4", "6"):
        return
    fam = int(fam_s)
    running = warpx.running_job()
    if running:
        await _safe_answer(cb, "⏳")
        await _edit(cb, *(_warpx_busy_view("any") or ("⚠️", kb([]))))
        return
    await _safe_answer(cb, "🛰...")
    jid = warpx.request_scan(fam)
    if not jid:
        await _edit(cb, "⚠️ ثبت درخواست اسکن ناموفق بود — دیتابیس استخر در دسترس نیست.",
                    kb([[btn("🔙 Warp", callback_data="warpx:home", style="primary")]]))
        return
    lang = store.get_lang(cb.from_user.id)
    worker_off = not warpx.worker_alive()
    t0 = time.monotonic()
    st = {"pct": 0, "stage": "", "i": 0, "last": 0.0}
    frames = ["🕛", "🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "🕖", "🕗", "🕘", "🕙", "🕚"]
    back = kb([[btn("🔙 Warp", callback_data="warpx:home", style="primary")]])

    def _bar(pct: int, width: int = 16) -> str:
        w = max(0, min(width, int(round(pct / 100 * width))))
        return "█" * w + "░" * (width - w)

    async def _render() -> None:
        el = int(time.monotonic() - t0)
        fr = frames[st["i"] % len(frames)]
        if lang == "fa":
            txt = (
                f"{fr} <b>اسکن زنده اندپوینت‌های IPv{fam} — موتور WarpEP</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"<code>[{_bar(st['pct'])}] {int(st['pct'])}٪</code>\n"
                f"⚡ {html.escape(st['stage'] or 'آماده‌سازی موتور اسکن...')}\n"
                f"⏱ زمان سپری‌شده: <b>{el}s</b> • <i>{'ورکر خاموش است — درخواست ثبت شد و پس از شروع warpep-worker اجرا می‌شود' if worker_off else 'اسکن در ورکر پس‌زمینه اجرا می‌شود'}</i>"
            )
        else:
            txt = (
                f"{fr} <b>Live IPv{fam} scan — WarpEP engine</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"<code>[{_bar(st['pct'])}] {int(st['pct'])}%</code>\n"
                f"⚡ {html.escape(st['stage'] or 'Preparing scan engine...')}\n"
                f"⏱ Elapsed: <b>{el}s</b> • <i>{'worker offline — request queued; it runs as soon as warpep-worker starts' if worker_off else 'scan runs in the background worker'}</i>"
            )
        try:
            await cb.message.edit_text(txt, parse_mode="HTML", reply_markup=back)
        except Exception:
            pass

    await _render()
    deadline = time.monotonic() + 420
    finished: dict | None = None
    while time.monotonic() < deadline:
        await asyncio.sleep(1.6)
        j = warpx.job(jid) or {}
        pct = int(j.get("progress") or 0)
        stage = str(j.get("stage") or "")
        if (pct, stage) != (st["pct"], st["stage"]):
            st["pct"], st["stage"], st["i"] = pct, stage, st["i"] + 1
            now = time.monotonic()
            if now - st["last"] >= 1.2:  # respect Telegram edit rate limits
                st["last"] = now
                await _render()
        if j.get("status") in ("done", "failed"):
            finished = j
            break
    if not finished:
        await _edit(cb, "⏱ اسکن هنوز در جریان است — نتیجه به‌صورت خودکار در استخر اعمال می‌شود.",
                    back)
        return
    res = finished.get("result") or {}
    el = int(time.monotonic() - t0)
    if finished.get("status") == "done" and res.get("ok"):
        best = res.get("best") or {}
        best_line = (f"<code>{html.escape(str(best.get('host')))}:{best.get('port')}</code> "
                     f"( {_warpx_ping(best.get('avg_ms') or best.get('best_ms'))} )"
                     ) if best else "—"
        if lang == "fa":
            applied = ("✅ استخر به‌روزرسانی شد" if res.get("applied")
                       else "⚠️ نتایج کافی نبود — استخر قبلی حفظ شد (بدون قطعی)")
            txt = (
                f"✅ <b>اسکن IPv{fam} تمام شد</b> — ⏱ {el}s\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🎯 هدف: <b>{res.get('targets', '—')}</b> • پاسخگو: <b>{res.get('responsive', '—')}</b> • تایید تانل: <b>{res.get('verified', '—')}</b>\n"
                f"🟢 سالم وارد استخر: <b>{res.get('healthy_found', 0)}</b>\n"
                f"🏆 بهترین اندپوینت: {best_line}\n"
                f"📦 استخر IPv{fam}: <b>{res.get('pool_size', '—')}</b> اندپوینت\n"
                f"{applied}"
            )
        else:
            txt = (
                f"✅ <b>IPv{fam} scan finished</b> — ⏱ {el}s\n"
                f"🎯 targets: <b>{res.get('targets', '—')}</b> • responsive: <b>{res.get('responsive', '—')}</b> • tunnel-verified: <b>{res.get('verified', '—')}</b>\n"
                f"🟢 healthy added: <b>{res.get('healthy_found', 0)}</b>\n"
                f"🏆 best: {best_line}\n"
                f"📦 IPv{fam} pool: <b>{res.get('pool_size', '—')}</b>\n"
                f"{'✅ pool updated' if res.get('applied') else '⚠️ not enough results — old pool kept (zero-downtime)'}"
            )
        rows = kb([
            [btn(f"📋 استخر IPv{fam}", callback_data=f"warpx:list:{fam}", style="success")],
            [btn("🔙 Warp", callback_data="warpx:home", style="primary")],
        ])
        try:
            await cb.message.edit_text(txt, parse_mode="HTML", reply_markup=rows)
        except Exception:
            pass
    else:
        err = str(res.get("error") or "error")
        await _edit(cb, f"⚠️ <b>اسکن کامل نشد:</b> <code>{html.escape(err)}</code>", back)


@router.callback_query(F.data.startswith("warpx:list:"))
async def cb_warpx_list(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    fam_s = cb.data.split(":")[2]
    if fam_s not in ("4", "6"):
        return
    fam = int(fam_s)
    await _safe_answer(cb)
    rows = warpx.top_endpoints(fam, 25)
    if not rows:
        await _edit(cb, f"📋 استخر IPv{fam} خالی است — اول یک اسکن اجرا کنید.",
                    kb([[btn("🔄 اسکن دستی", callback_data=f"warpx:scan:{fam}", style="success")],
                        [btn("🔙 Warp", callback_data="warpx:home", style="primary")]]))
        return
    lines = [f"📋 <b>استخر IPv{fam} ({len(rows)} اندپوینت — مرتب بر اساس پینگ)</b>", ""]
    kb_rows: list = []
    for i, r in enumerate(rows, 1):
        ep = f"{r['host']}:{r['port']}" if fam == 4 else f"[{r['host']}]:{r['port']}"
        ping = r.get("avg_ms") or r.get("best_ms")
        badge = "✅" if r.get("verified") else ("🟢" if (r.get("health") or 0) >= 80 else "🟡")
        src = {"scan": "🛰", "manual": "✋", "health": "🔎"}.get(r.get("source"), "🛰")
        lines.append(f"{i:>2}. {badge}{src} <code>{html.escape(ep)}</code> — <b>{_warpx_ping(ping)}</b> • سلامت {r.get('health', '—')}")
        kb_rows.append([btn(f"🗑 {ep}  {_warpx_ping(ping)}", callback_data=f"warpx:del:{fam}:{r['host']}:{r['port']}")])
    kb_rows.append([btn("🔄 نوسازی", callback_data=f"warpx:list:{fam}", style="primary")])
    kb_rows.append([btn("🔙 Warp", callback_data="warpx:home", style="primary")])
    await _edit(cb, "\n".join(lines), kb(kb_rows))


@router.callback_query(F.data.startswith("warpx:del:"))
async def cb_warpx_del(cb: CallbackQuery) -> None:
    """Delete a single endpoint from a family pool (direct DB action)."""
    if not _is_admin(cb.from_user.id):
        return
    parts = cb.data.split(":")
    fam = int(parts[2])
    host = parts[3]
    port = int(parts[4])
    warpx.delete_endpoint(fam, host, port)
    await _safe_answer(cb, "🗑")
    await cb_warpx_list_refresh(cb, fam)


async def cb_warpx_list_refresh(cb: CallbackQuery, fam: int) -> None:
    rows = warpx.top_endpoints(fam, 25)
    lines = [f"📋 <b>استخر IPv{fam} ({len(rows)} اندپوینت — مرتب بر اساس پینگ)</b>", ""]
    kb_rows: list = []
    for i, r in enumerate(rows, 1):
        ep = f"{r['host']}:{r['port']}" if fam == 4 else f"[{r['host']}]:{r['port']}"
        ping = r.get("avg_ms") or r.get("best_ms")
        badge = "✅" if r.get("verified") else ("🟢" if (r.get("health") or 0) >= 80 else "🟡")
        src = {"scan": "🛰", "manual": "✋", "health": "🔎"}.get(r.get("source"), "🛰")
        lines.append(f"{i:>2}. {badge}{src} <code>{html.escape(ep)}</code> — <b>{_warpx_ping(ping)}</b> • سلامت {r.get('health', '—')}")
        kb_rows.append([btn(f"🗑 {ep}  {_warpx_ping(ping)}", callback_data=f"warpx:del:{fam}:{r['host']}:{r['port']}")])
    kb_rows.append([btn("🔄 نوسازی", callback_data=f"warpx:list:{fam}", style="primary")])
    kb_rows.append([btn("🔙 Warp", callback_data="warpx:home", style="primary")])
    await _edit(cb, "\n".join(lines), kb(kb_rows))


@router.callback_query(F.data == "warpx:set:scan")
async def cb_warpx_set_scan(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    cur = warpx.get_cfg("scan_interval_hours", 6)
    await state.set_state(Flow.warpx_scan_iv)
    await _edit(cb, (
        "⏱ <b>تنظیم بازه اسکن خودکار (Scheduler)</b>\n\n"
        f"بازه فعلی: هر <b>{cur:g}</b> ساعت\n\n"
        "عدد جدید را بفرستید (بر حسب ساعت؛ مثلاً <code>4</code> یا <code>0.5</code> برای هر نیم‌ساعت).\n"
        "در هر اسکن، هر دو استخر IPv4 و IPv6 به‌صورت خودکار به‌روزرسانی می‌شوند."
    ), kb([[btn("❌ انصراف", callback_data="warpx:home", style="danger")]]))


@router.callback_query(F.data == "warpx:set:health")
async def cb_warpx_set_health(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    cur = warpx.get_cfg("health_interval_hours", 3)
    await state.set_state(Flow.warpx_health_iv)
    await _edit(cb, (
        "🔎 <b>تنظیم بازه پینگ‌گیری و اولویت‌بندی مجدد استخرها</b>\n\n"
        f"بازه فعلی: هر <b>{cur:g}</b> ساعت\n\n"
        "عدد جدید را بفرستید (بر حسب ساعت؛ مثلاً <code>2</code> یا <code>1</code> برای ساعتی).\n"
        "در هر پینگ‌گیری، همه اندپوینت‌های هر دو استخر تست می‌شوند؛ آی‌پی‌های مرده/تایم‌اوت/پینگ بالا حذف و بقیه بر اساس کمترین پینگ مرتب می‌شوند."
    ), kb([[btn("❌ انصراف", callback_data="warpx:home", style="danger")]]))


async def _warpx_save_interval(message: Message, state: FSMContext, key: str,
                               title: str, back_cb: str = "warpx:home") -> None:
    raw = (message.text or "").strip().replace(",", ".")
    try:
        val = float(raw)
        if not (0.5 <= val <= 168):
            raise ValueError
    except ValueError:
        await message.answer("⚠️ عدد نامعتبر است. یک عدد بین 0.5 و 168 بفرستید (بر حسب ساعت):")
        return
    warpx.set_cfg(key, val)
    # tell the worker immediately (job is picked up within one tick)
    warpx.set_intervals(
        scan_h=val if key == "scan_interval_hours" else None,
        health_h=val if key == "health_interval_hours" else None,
    )
    await state.clear()
    await message.answer(
        f"✅ <b>{title} ذخیره شد:</b> هر <b>{val:g}</b> ساعت\n"
        "زمان‌بند ورکر پس‌زمینه بلافاصله از تنظیم جدید استفاده می‌کند.",
        parse_mode="HTML",
        reply_markup=kb([[btn("🔙 Warp", callback_data=back_cb, style="primary")]]),
    )


@router.message(Flow.warpx_scan_iv)
async def handle_warpx_scan_iv(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    await _warpx_save_interval(message, state, "scan_interval_hours", "بازه اسکن خودکار")


@router.message(Flow.warpx_health_iv)
async def handle_warpx_health_iv(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    await _warpx_save_interval(message, state, "health_interval_hours", "بازه پینگ‌گیری")


def _warpx_validate_lines(raw: str, family: int) -> tuple[list[str], list[str]]:
    """Strict format validation: IP:Port for IPv4, [IPv6]:Port for IPv6."""
    import ipaddress as _ipa

    ok: list[str] = []
    bad: list[str] = []
    for ln in raw.replace(",", "\n").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        try:
            host, port = warp_config.split_endpoint(ln)
            ip = _ipa.ip_address(host)
            if ip.version != family:
                raise ValueError("نوع آدرس با استخر انتخابی هم‌خوان نیست")
            ok.append(f"{host}:{port}" if family == 4 else f"[{host}]:{port}")
        except Exception as exc:
            bad.append(f"{ln} ← {exc}")
    return ok, bad


@router.callback_query(F.data.startswith("warpx:add:"))
async def cb_warpx_add(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    fam_s = cb.data.split(":")[2]
    if fam_s not in ("4", "6"):
        return
    fam = int(fam_s)
    await _safe_answer(cb)
    await state.update_data(warpx_fam=fam)
    await state.set_state(Flow.warpx_add_ep4 if fam == 4 else Flow.warpx_add_ep6)
    fmt = "<code>162.159.192.1:2408</code>" if fam == 4 else "<code>[2606:4700:d0::a29f:c001]:2408</code>"
    await _edit(cb, (
        f"➕ <b>افزودن دستی اندپوینت تمیز (IPv{fam})</b>\n\n"
        "اندپوینت‌ها را بفرستید — <b>تکی یا چندخطی (لیستی)</b>:\n"
        f"فرمت: {fmt}\n\n"
        "هر اندپوینت ابتدا اعتبارسنجی دقیق فرمت می‌شود، سپس <b>پینگ اولیه واقعی (Handshake WireGuard)</b>\n"
        "در ورکر پس‌زمینه گرفته می‌شود و فقط اندپوینت‌های پاسخگو به استخر اضافه می‌شوند."
    ), kb([[btn("❌ انصراف", callback_data="warpx:home", style="danger")]]))


async def _warpx_handle_add(message: Message, state: FSMContext, family: int) -> None:
    raw = (message.text or "").strip()
    if not raw:
        return
    ok_lines, bad_lines = _warpx_validate_lines(raw, family)
    if bad_lines:
        await message.answer(
            "❌ <b>فرمت این خط‌ها نامعتبر است:</b>\n" + "\n".join(
                f"<code>{html.escape(b.split(' ← ')[0])}</code> ← {html.escape(b.split(' ← ')[1])}"
                for b in bad_lines[:8]),
            parse_mode="HTML",
        )
        if not ok_lines:
            return
    await state.clear()
    wait = await message.answer(
        f"🔎 <b>در حال تست پینگ اولیه {len(ok_lines)} اندپوینت در ورکر...</b>",
        parse_mode="HTML",
    )
    jid = warpx.request_add_manual(family, ok_lines)
    if not jid:
        await wait.edit_text("⚠️ ثبت درخواست ناموفق بود — دیتابیس استخر در دسترس نیست.",
                             reply_markup=kb([[btn("🔙 Warp", callback_data="warpx:home", style="primary")]]))
        return
    finished = await warpx.job_wait(jid, timeout_s=180, interval_s=1.5)
    res = (finished or {}).get("result") or {}
    if (finished or {}).get("status") == "done" and res.get("ok"):
        alive = res.get("alive_list") or []
        txt = (
            f"✅ <b>افزودن دستی تمام شد (IPv{family})</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"📥 ارسال‌شده: <b>{res.get('submitted', 0)}</b> • معتبر: <b>{res.get('valid', 0)}</b> • پاسخگو: <b>{res.get('alive', 0)}</b>\n"
            f"📦 اندازه استخر: <b>{res.get('pool_size', '—')}</b>\n"
            + ("\n🟢 پاسخگو:\n" + "\n".join(f"• <code>{html.escape(a)}</code>" for a in alive[:10]) if alive else "\n⚪ هیچ اندپوینتی پاسخ نداد.")
        )
        await wait.edit_text(txt, parse_mode="HTML", reply_markup=kb([
            [btn(f"📋 استخر IPv{family}", callback_data=f"warpx:list:{family}", style="success")],
            [btn("🔙 Warp", callback_data="warpx:home", style="primary")],
        ]))
    else:
        await wait.edit_text(
            f"⚠️ افزودن ناموفق بود: <code>{html.escape(str(res.get('error') or 'timeout'))}</code>",
            parse_mode="HTML",
            reply_markup=kb([[btn("🔙 Warp", callback_data="warpx:home", style="primary")]]),
        )


@router.message(Flow.warpx_add_ep4)
async def handle_warpx_add_ep4(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    await _warpx_handle_add(message, state, 4)


@router.message(Flow.warpx_add_ep6)
async def handle_warpx_add_ep6(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    await _warpx_handle_add(message, state, 6)


@router.callback_query(F.data == "warpx:clear")
async def cb_warpx_clear(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    await _safe_answer(cb)
    v4, v6 = warpx.pool_sizes()
    await _edit(cb, (
        "🧹 <b>حذف آی‌پی‌ها از استخرها</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 استخر IPv4: <b>{v4}</b> اندپوینت\n"
        f"🔵 استخر IPv6: <b>{v6}</b> اندپوینت\n\n"
        "⚠️ نوع حذف را انتخاب کنید. تا اسکن بعدی، کانفیگ‌های کاربر از منابع جایگزین ساخته می‌شوند."
    ), kb([
        [btn("🗑 فقط IPv4", callback_data="warpx:clear:go:4", style="danger"),
         btn("🗑 فقط IPv6", callback_data="warpx:clear:go:6", style="danger")],
        [btn("🗑 کل استخرها (4+6)", callback_data="warpx:clear:go:both", style="danger")],
        [btn("❌ انصراف", callback_data="warpx:home", style="primary")],
    ]))


@router.callback_query(F.data.startswith("warpx:clear:go:"))
async def cb_warpx_clear_go(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    what = cb.data.split(":")[3]
    fams = {"4": [4], "6": [6], "both": [4, 6]}.get(what, [4, 6])
    v4, v6 = warpx.pool_sizes()
    before = {"4": v4, "6": v6}
    ok = True
    for fam in fams:
        ok = ok and warpx.clear_pool(fam) is not False
    await _safe_answer(cb, "🧹")
    cleared_line = " + ".join(f"IPv{f}: <b>{before[str(f)]}</b>" for f in fams)
    await _edit(cb, (
        f"🧹 <b>پاک‌سازی انجام شد</b> ({cleared_line})\n\n"
        "استخر خالی شد. برای پر کردن مجدد، «اسکن دستی» را اجرا کنید؛\n"
        "اسکن خودکار هم طبق بازه تنظیم‌شده استخر را دوباره پر می‌کند."
    ), kb([
        [btn(f"🔄 اسکن دستی IPv{fams[0]}", callback_data=f"warpx:scan:{fams[0]}", style="success")],
        [btn("🔙 Warp", callback_data="warpx:home", style="primary")],
    ]))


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
    dp.include_router(ai_user_router)  # 🤖 AI Studio (user) — callbacks ai:* + AI FSM states
    dp.include_router(ai_admin_router)  # 🤖 AI Studio (admin) — callbacks adm:ai:*

    bg_engine.start()
    await warp_pool.get().start()  # V6.7: pre-registered account pool (instant delivery)
    await ensure_ai_tables()  # V-AI: additive ai_* migration — never alters existing tables
    boot_ai()  # V-AI: video worker + temp-file sweeper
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
        await shutdown_ai()  # 🤖 AI Studio cleanup
        await bg_engine.stop()
        if _webapp_runner is not None:
            await _webapp_runner.cleanup()
        try:
            await bot.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(run_polling())
