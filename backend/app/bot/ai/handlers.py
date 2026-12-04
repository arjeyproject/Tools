"""AI Studio user-facing handlers (callback prefix: ai:).

Conventions follow the existing bot: same middleware semantics (banned /
maintenance / force-join locks) applied on this router, same edit style, and
Persian/English chosen from the user's stored language.
"""
from __future__ import annotations

import asyncio
import html
import logging
from pathlib import Path

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InputMediaPhoto, Message

from app.bot.ai import engines
from app.bot.ai import gateway
from app.bot.ai import keyboards as kbai
from app.bot.ai.state import get_ai_state, get_lang, save_ai_state
from app.bot.ui import btn, kb

logger = logging.getLogger("ai.handlers")

router = Router(name="ai")

CHAT_CHUNK = 3800  # safe under Telegram's 4096 limit


class AiFlow(StatesGroup):
    chat = State()
    img_prompt = State()
    img_size = State()
    tts_text = State()
    stt_voice = State()
    code_prompt = State()
    vision_photo = State()


# ------------------------------------------------------------ middleware
class AiAccessMiddleware(BaseMiddleware):
    """Same semantics as the bot's AccessControlMiddleware + AI master switch."""

    async def __call__(self, handler, event, data):
        from app.bot.bot import _check_access_locks, _is_admin, store  # lazy, avoids import cycle

        user = getattr(event, "from_user", None)
        if user and not _is_admin(user.id):
            lang = store.get_lang(user.id)
            if store.is_banned(user.id):
                msg = "⛔ شما از استفاده از این ربات محروم شده‌اید." if lang == "fa" else "⛔ You are banned from this bot."
                if isinstance(event, CallbackQuery):
                    try:
                        await event.answer(msg, show_alert=True)
                    except Exception:
                        pass
                elif isinstance(event, Message):
                    await event.answer(msg)
                return None
            ai = get_ai_state()
            if not ai.get("enabled", True):
                if isinstance(event, CallbackQuery):
                    try:
                        await event.answer("🤖 AI Studio is currently disabled.", show_alert=True)
                    except Exception:
                        pass
                return None
            cb_data = getattr(event, "data", "") or ""
            is_start = isinstance(event, Message) and (event.text or "").startswith("/start")
            if not is_start:
                bot_inst = data.get("bot") or getattr(event, "bot", None)
                if bot_inst is not None:
                    ok_lock, lock_txt, lock_kb = await _check_access_locks(bot_inst, user.id)
                    if not ok_lock:
                        if isinstance(event, CallbackQuery):
                            try:
                                await event.answer()
                            except Exception:
                                pass
                            await _ai_edit(event, lock_txt, lock_kb)
                        elif isinstance(event, Message):
                            await event.answer(lock_txt, reply_markup=lock_kb, parse_mode="HTML")
                        return None
        return await handler(event, data)


router.callback_query.middleware(AiAccessMiddleware())
router.message.middleware(AiAccessMiddleware())


# ------------------------------------------------------------ helpers
async def _ai_edit(cb: CallbackQuery, text: str, markup) -> None:
    from aiogram.exceptions import TelegramBadRequest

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


async def _answer_chunks(message: Message, text: str, markup=None) -> None:
    """Send long answers in safe chunks (Telegram 4096-char limit)."""
    plain = text
    for i in range(0, max(1, len(plain)), CHAT_CHUNK):
        part = plain[i:i + CHAT_CHUNK]
        try:
            await message.answer(part, reply_markup=markup if i + CHAT_CHUNK >= len(plain) else None)
        except Exception:
            await message.answer(part[:4000])
        await asyncio.sleep(0.15)


def _quota_line(uid: int, task: str, lang: str) -> str:
    fa = lang == "fa"
    used = gateway.usage_today(uid, task)
    lim = gateway.daily_limit(uid, task)
    return (f"🎟 سهمیه امروز: {used}/{lim}" if fa else f"🎟 Today: {used}/{lim}")


def _ai_disabled_text(lang: str) -> str:
    fa = lang == "fa"
    return ("🤖 استودیو هوش مصنوعی موقتاً غیرفعال است." if fa else "🤖 AI Studio is temporarily disabled.")


def _home_text(uid: int) -> str:
    lang = get_lang(uid)
    fa = lang == "fa"
    ai = get_ai_state()
    live = [p for p in ("pollinations", "openrouter", "gemini", "groq", "huggingface") if gateway.cost_guard_ok(p)]
    name = "🤖 <b>AI STUDIO</b> — پلتفرم هوش مصنوعی رایگان" if fa else "🤖 <b>AI STUDIO</b> — Free AI Platform"
    lines = [
        name,
        "━━━━━━━━━━━━━━━━━━━━",
        ("💬 چت هوشمند — گفتگوی چندزبانه با حافظه" if fa else "💬 Chat — multilingual, context-aware"),
        ("🎨 تصویرسازی — تبدیل متن به تصویر" if fa else "🎨 Image — text-to-image"),
        ("🎙 صوت — تبدیل گفتار/متن" if fa else "🎙 Audio — speech & voice"),
        ("💻 کد — تولید، دیباگ و توضیح کد" if fa else "💻 Code — generate, debug, explain"),
        ("👁 بینایی — تحلیل تصویر و متن داخل آن" if fa else "👁 Vision — image understanding & OCR"),
        "━━━━━━━━━━━━━━━━━━━━",
        (f"🟢 ارائه‌دهندگان فعال (رایگان/تأییدشده): {len(live)}" if fa else f"🟢 Verified free providers online: {len(live)}"),
        _quota_line(uid, "text", lang),
        ("🔒 همه سرویس‌ها با سیاست «فقط رایگان» و بدون هزینه اجرا می‌شوند." if fa else "🔒 Strict FREE-ONLY policy — zero cost."),
    ]
    return "\n".join(lines)


# ------------------------------------------------------------ main entries
@router.callback_query(F.data == "ai:home")
async def cb_ai_home(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    await state.clear()
    try:
        await cb.answer()
    except Exception:
        pass
    if not get_ai_state().get("enabled", True):
        await _ai_edit(cb, _ai_disabled_text(lang), kbai.ai_back_kb(lang))
        return
    await _ai_edit(cb, _home_text(uid), kbai.ai_home_kb(lang))


@router.callback_query(F.data == "ai:cancel")
async def cb_ai_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    uid = cb.from_user.id
    lang = get_lang(uid)
    try:
        await cb.answer()
    except Exception:
        pass
    await _ai_edit(cb, _home_text(uid), kbai.ai_home_kb(lang))


# ------------------------------------------------------------ chat
@router.callback_query(F.data == "ai:chat")
async def cb_ai_chat(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.chat)
    try:
        await cb.answer()
    except Exception:
        pass
    txt = (
        "💬 <b>چت هوشمند</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "پیامت را بفرست — فارسی یا انگلیسی. سوال‌های پیاپی با حافظه پاسخ داده می‌شوند.\n"
        f"{_quota_line(uid, 'text', lang)}\n"
        "🧹 «گفتگوی جدید» حافظه را پاک می‌کند؛ ⛔ گفتگو را تمام می‌کند."
        if fa else
        "💬 <b>AI Chat</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Send your message — Persian or English. Follow-ups keep context.\n"
        f"{_quota_line(uid, 'text', lang)}\n"
        "🧹 New conversation clears memory; ⛔ ends the chat."
    )
    await _ai_edit(cb, txt, kbai.ai_chat_kb(lang))


@router.callback_query(F.data == "ai:chat:new")
async def cb_ai_chat_new(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    engines.reset_conv(uid)
    await state.set_state(AiFlow.chat)
    try:
        await cb.answer(("🧹 گفتگوی جدید شروع شد" if lang == "fa" else "🧹 New conversation started"), show_alert=False)
    except Exception:
        pass
    await _ai_edit(cb, "💬 " + ("حافظه پاک شد؛ پیام جدیدت را بفرست." if lang == "fa" else "Memory cleared; send your next message."), kbai.ai_chat_kb(lang))


@router.callback_query(F.data == "ai:chat:end")
async def cb_ai_chat_end(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    uid = cb.from_user.id
    lang = get_lang(uid)
    try:
        await cb.answer()
    except Exception:
        pass
    await _ai_edit(cb, _home_text(uid), kbai.ai_home_kb(lang))


@router.message(StateFilter(AiFlow.chat), F.text & ~F.text.startswith("/"))
async def msg_ai_chat(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    text = (message.text or "").strip()
    if not text:
        return
    if gateway.usage_today(uid, "text") >= gateway.daily_limit(uid, "text"):
        await message.answer("🎟 " + ("سهمیه گفتگوی امروز پر شده است (۲۰ پیام در روز). فردا دوباره تلاش کن." if fa else "Daily chat quota reached (20/day). Try again tomorrow."))
        return
    wait = await message.answer("⏳ " + ("در حال فکر کردن…" if fa else "Thinking…"))
    try:
        res = await engines.chat(uid, text, mode="auto", lang=lang)
    except gateway.AiDisabled:
        await wait.edit_text(_ai_disabled_text(lang))
        return
    except gateway.QuotaExceeded:
        await wait.edit_text("🎟 " + ("سهمیه امروز پر شده است." if fa else "Daily quota reached."))
        return
    except gateway.NoProviderAvailable:
        await wait.edit_text(gateway.error_text_fa("no_provider") if fa else "🚫 No verified free provider is available right now. Please retry later.")
        return
    if res.get("ok"):
        answer = res["text"]
        footer = f"\n\n<i>{'مدل' if fa else 'model'}: {html.escape(str(res.get('model', '')))}</i>"
        await wait.delete()
        await _answer_chunks(message, answer + footer, kbai.ai_chat_kb(lang))
    else:
        try:
            await wait.edit_text(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))
        except Exception:
            await message.answer(res.get("text") or "")


# ------------------------------------------------------------ image
@router.callback_query(F.data == "ai:img")
async def cb_ai_img(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.img_prompt)
    try:
        await cb.answer()
    except Exception:
        pass
    txt = (
        "🎨 <b>تصویرسازی با هوش مصنوعی</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "توصیه تصویر مورد نظرت را بنویس (فارسی یا انگلیسی).\n"
        "مثال: «گربه فضانورد روی ماه، سینماتیک»\n"
        f"{_quota_line(uid, 'image', lang)}"
        if fa else
        "🎨 <b>AI Image Generation</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Describe the image you want (any language).\n"
        "Example: an astronaut cat on the moon, cinematic\n"
        f"{_quota_line(uid, 'image', lang)}"
    )
    await _ai_edit(cb, txt, kbai.ai_cancel_kb(lang))


@router.message(StateFilter(AiFlow.img_prompt), F.text & ~F.text.startswith("/"))
async def msg_ai_img_prompt(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    prompt = (message.text or "").strip()[:1000]
    if not prompt:
        return
    await state.update_data(img_prompt=prompt)
    await state.set_state(AiFlow.img_size)
    await message.answer(
        "📐 " + ("سایز تصویر را انتخاب کن:" if fa else "Pick the image size:"),
        reply_markup=kbai.ai_image_sizes_kb(lang),
    )


@router.callback_query(F.data.startswith("ai:img:go:"), StateFilter(AiFlow.img_size))
async def cb_ai_img_go(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    size = cb.data.rsplit(":", 1)[-1]
    data = await state.get_data()
    prompt = str(data.get("img_prompt", "")).strip()
    if not prompt:
        await state.set_state(AiFlow.img_prompt)
        try:
            await cb.answer()
        except Exception:
            pass
        await _ai_edit(cb, "🎨 " + ("اول توصیه تصویر را بفرست." if fa else "Send the image description first."), kbai.ai_cancel_kb(lang))
        return
    try:
        await cb.answer()
    except Exception:
        pass
    if gateway.usage_today(uid, "image") >= gateway.daily_limit(uid, "image"):
        await _ai_edit(cb, "🎟 " + ("سهمیه تصویرسازی امروز پر شده است (۲ تصویر در روز)." if fa else "Daily image quota reached (2/day)."), kbai.ai_back_kb(lang))
        await state.clear()
        return
    wait = await cb.message.answer("🎨 " + ("در حال ساختن تصویر… (تا ۲ دقیقه)" if fa else "Generating image… (up to 2 min)"))
    res = await engines.generate_image(uid, prompt, size=size, lang=lang)
    if res.get("ok"):
        path = Path(res["path"])
        try:
            from PIL import Image  # available in the bot image
            im = Image.open(path)
            im.verify()
        except Exception:
            pass
        try:
            photo = BufferedInputFile(path.read_bytes(), filename="ai_image.jpg")
            await wait.delete()
            await cb.message.answer_photo(
                photo,
                caption=(f"🎨 <code>{html.escape(prompt[:200])}</code>\n🧠 {html.escape(str(res.get('model', '')))}"),
                parse_mode="HTML",
                reply_markup=kbai.ai_back_kb(lang),
            )
        except Exception:
            try:
                await wait.delete()
            except Exception:
                pass
            await cb.message.answer_document(BufferedInputFile(path.read_bytes(), filename="ai_image.jpg"),
                                             reply_markup=kbai.ai_back_kb(lang))
        finally:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
        await state.clear()
    else:
        try:
            await wait.edit_text(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))
        except Exception:
            pass
        await state.clear()


# ------------------------------------------------------------ audio hub
@router.callback_query(F.data == "ai:audio")
async def cb_ai_audio(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.clear()
    try:
        await cb.answer()
    except Exception:
        pass
    txt = (
        "🎙 <b>صوت و گفتار</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "🎙 گفتار به متن: ویس یا فایل صوتی را بفرست تا متنش را بگیری (فارسی/انگلیسی).\n"
        "🔊 متن به گفتار: متن را بفرست تا با صدای دلخواه به فایل صوتی تبدیل شود.\n"
        f"{_quota_line(uid, 'stt', lang)}"
        if fa else
        "🎙 <b>Audio AI</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "🎙 STT: send a voice note or audio file to get the transcript (fa/en).\n"
        "🔊 TTS: send text to convert to speech audio.\n"
        f"{_quota_line(uid, 'stt', lang)}"
    )
    await _ai_edit(cb, txt, kbai.ai_audio_kb(lang))


@router.callback_query(F.data == "ai:stt")
async def cb_ai_stt(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.stt_voice)
    try:
        await cb.answer()
    except Exception:
        pass
    await _ai_edit(cb,
                   "🎙 " + ("ویس یا فایل صوتی را بفرست (حداکثر ۲۰MB و ۱۰ دقیقه)." if fa else "Send a voice note or audio file (max 20MB / 10 min)."),
                   kbai.ai_cancel_kb(lang))


@router.message(StateFilter(AiFlow.stt_voice), F.voice | F.audio | F.video_note)
async def msg_ai_stt(message: Message, state: FSMContext, bot: Bot) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    media = message.voice or message.audio or message.video_note
    duration = int(getattr(media, "duration", 0) or 0)
    size = int(getattr(media, "file_size", 0) or 0)
    if duration > 600:
        await message.answer("⚠️ " + ("طول صدا بیش از ۱۰ دقیقه است." if fa else "Audio longer than 10 minutes."))
        return
    if size > 20 * 1024 * 1024:
        await message.answer("⚠️ " + ("حجم فایل بیش از ۲۰ مگابایت است." if fa else "File larger than 20MB."))
        return
    if gateway.usage_today(uid, "stt") >= gateway.daily_limit(uid, "stt"):
        await message.answer("🎟 " + ("سهمیه تبدیل گفتار امروز پر شده است." if fa else "Daily STT quota reached."))
        await state.clear()
        return
    wait = await message.answer("🎙 " + ("در حال تبدیل گفتار به متن…" if fa else "Transcribing…"))
    try:
        tg_file = await bot.get_file(media.file_id)
        import io
        buf = io.BytesIO()
        await bot.download_file(tg_file.file_path, buf)
        audio_bytes = buf.getvalue()
        mime = getattr(media, "mime_type", "") or "audio/ogg"
        fname = f"audio{'.ogg' if message.voice or message.video_note else ('.' + (getattr(media, 'file_name', 'audio.mp3') or 'audio.mp3').rsplit('.', 1)[-1][:5])}"
        res = await engines.stt(uid, audio_bytes, fname, mime, lang=lang)
    except Exception as exc:
        logger.exception("stt download failed")
        await wait.edit_text("⚠️ " + ("دریافت فایل صوتی ناموفق بود." if fa else "Failed to download the audio.") + f" ({html.escape(str(exc)[:80])})")
        return
    if res.get("ok"):
        transcript = res["text"]
        await wait.delete()
        await _answer_chunks(message,
                             "📝 <b>" + ("متن پیام صوتی:" if fa else "Transcript:") + "</b>\n\n" + transcript,
                             kbai.ai_back_kb(lang))
    else:
        try:
            await wait.edit_text(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))
        except Exception:
            pass
    await state.clear()


@router.callback_query(F.data == "ai:tts")
async def cb_ai_tts(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.tts_text)
    try:
        await cb.answer()
    except Exception:
        pass
    await _ai_edit(cb,
                   "🔊 " + ("متنی را که می‌خواهی به گفتار تبدیل شود بفرست (حداکثر ۱۰۰۰ کاراکتر)." if fa else "Send the text to convert to speech (max 1000 chars)."),
                   kbai.ai_cancel_kb(lang))


@router.message(StateFilter(AiFlow.tts_text), F.text & ~F.text.startswith("/"))
async def msg_ai_tts_text(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    text = (message.text or "").strip()[:1000]
    if not text:
        return
    await state.update_data(tts_text=text)
    await message.answer("🗣 " + ("صدای مورد نظر را انتخاب کن:" if fa else "Pick a voice:"), reply_markup=kbai.ai_tts_voices_kb(lang))


@router.callback_query(F.data.startswith("ai:tts:go:"), StateFilter(AiFlow.tts_text))
async def cb_ai_tts_go(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    voice = cb.data.rsplit(":", 1)[-1]
    data = await state.get_data()
    text = str(data.get("tts_text", "")).strip()
    try:
        await cb.answer()
    except Exception:
        pass
    if not text:
        await state.set_state(AiFlow.tts_text)
        await _ai_edit(cb, "🔊 " + ("اول متن را بفرست." if fa else "Send the text first."), kbai.ai_cancel_kb(lang))
        return
    if gateway.usage_today(uid, "tts") >= gateway.daily_limit(uid, "tts"):
        await _ai_edit(cb, "🎟 " + ("سهمیه تبدیل متن به گفتار امروز پر شده است." if fa else "Daily TTS quota reached."), kbai.ai_back_kb(lang))
        await state.clear()
        return
    await cb.message.answer("🔊 " + ("در حال ساختن فایل صوتی…" if fa else "Synthesizing audio…"))
    res = await engines.tts(uid, text, voice=voice, lang=lang)
    await state.clear()
    if res.get("ok"):
        path = Path(res["path"])
        try:
            await cb.message.answer_voice(BufferedInputFile(path.read_bytes(), filename="ai_voice.mp3"),
                                          caption=f"🗣 <code>{html.escape(text[:120])}</code>",
                                          parse_mode="HTML", reply_markup=kbai.ai_back_kb(lang))
        except Exception:
            await cb.message.answer_document(BufferedInputFile(path.read_bytes(), filename="ai_voice.mp3"),
                                             reply_markup=kbai.ai_back_kb(lang))
        finally:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
    else:
        await cb.message.answer(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))


# ------------------------------------------------------------ code
@router.callback_query(F.data == "ai:code")
async def cb_ai_code(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.code_prompt)
    try:
        await cb.answer()
    except Exception:
        pass
    txt = (
        "💻 <b>دستیار کدنویسی</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "سوال یا کدت را بفرست: تولید، دیباگ، بهینه‌سازی یا توضیح کد.\n"
        "پایتون، جاوااسکریپت، TypeScript، HTML/CSS، Bash، SQL و…\n"
        f"{_quota_line(uid, 'code', lang)}\n"
        "🔐 کد تو اجرا نمی‌شود؛ فقط تحلیل و تولید می‌شود."
        if fa else
        "💻 <b>Code AI</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "Send a question or code: generate, debug, optimize, explain.\n"
        "Python, JavaScript, TypeScript, HTML/CSS, Bash, SQL and more.\n"
        f"{_quota_line(uid, 'code', lang)}\n"
        "🔐 Your code is never executed; it is only analyzed/generated."
    )
    await _ai_edit(cb, txt, kbai.ai_cancel_kb(lang))


@router.message(StateFilter(AiFlow.code_prompt), F.text & ~F.text.startswith("/"))
async def msg_ai_code(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    text = (message.text or "").strip()
    if not text:
        return
    if gateway.usage_today(uid, "code") >= gateway.daily_limit(uid, "code"):
        await message.answer("🎟 " + ("سهمیه دستیار کد امروز پر شده است (۵ درخواست در روز)." if fa else "Daily code quota reached (5/day)."))
        await state.clear()
        return
    wait = await message.answer("💻 " + ("در حال تحلیل کد…" if fa else "Analyzing…"))
    res = await engines.chat(uid, text, mode="coding", lang=lang)
    if res.get("ok"):
        await wait.delete()
        await _answer_chunks(message, res["text"], kbai.ai_back_kb(lang))
    else:
        try:
            await wait.edit_text(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))
        except Exception:
            pass
    await state.clear()


# ------------------------------------------------------------ vision
@router.callback_query(F.data == "ai:vision")
async def cb_ai_vision(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await state.set_state(AiFlow.vision_photo)
    try:
        await cb.answer()
    except Exception:
        pass
    txt = (
        "👁 <b>بینایی ماشین</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "یک عکس بفرست (می‌توانی همراهش سوال بنویسی).\n"
        "توضیح تصویر، خواندن متن عکس (OCR)، تحلیل اسکرین‌شات و…\n"
        f"{_quota_line(uid, 'vision', lang)}"
        if fa else
        "👁 <b>Vision AI</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "Send a photo (optionally with your question as caption).\n"
        "Describe, OCR, screenshot analysis…\n"
        f"{_quota_line(uid, 'vision', lang)}"
    )
    await _ai_edit(cb, txt, kbai.ai_cancel_kb(lang))


@router.message(StateFilter(AiFlow.vision_photo), F.photo)
async def msg_ai_vision(message: Message, state: FSMContext, bot: Bot) -> None:
    uid = message.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    photo = message.photo[-1]
    if int(photo.file_size or 0) > 20 * 1024 * 1024:
        await message.answer("⚠️ " + ("تصویر بیش از حد بزرگ است." if fa else "Image too large."))
        return
    if gateway.usage_today(uid, "vision") >= gateway.daily_limit(uid, "vision"):
        await message.answer("🎟 " + ("سهمیه بینایی ماشین امروز پر شده است." if fa else "Daily vision quota reached."))
        await state.clear()
        return
    question = (message.caption or "").strip()
    wait = await message.answer("👁 " + ("در حال تحلیل تصویر…" if fa else "Analyzing image…"))
    try:
        tg_file = await bot.get_file(photo.file_id)
        import io
        buf = io.BytesIO()
        await bot.download_file(tg_file.file_path, buf)
        image_bytes = buf.getvalue()
        res = await engines.vision(uid, image_bytes, "image/jpeg", question, lang=lang)
    except Exception as exc:
        logger.exception("vision download failed")
        await wait.edit_text("⚠️ " + ("دریافت تصویر ناموفق بود." if fa else "Failed to download the image."))
        return
    if res.get("ok"):
        await wait.delete()
        await _answer_chunks(message,
                             "👁 <b>" + ("تحلیل تصویر:" if fa else "Image analysis:") + "</b>\n\n" + res["text"],
                             kbai.ai_back_kb(lang))
    else:
        try:
            await wait.edit_text(res.get("text") or gateway.error_text_fa(res.get("error_kind", "")))
        except Exception:
            pass
    await state.clear()


# ------------------------------------------------------------ video
@router.callback_query(F.data == "ai:video")
async def cb_ai_video(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    try:
        await cb.answer()
    except Exception:
        pass
    await state.clear()
    await _ai_edit(cb, engines.video_status_text(uid, lang), kbai.ai_back_kb(lang))


# ------------------------------------------------------------ model select
_TASK_LABEL = {
    "text": ("💬 گفتگو", "💬 Chat"), "code": ("💻 کدنویسی", "💻 Code"),
    "image": ("🎨 تصویر", "🎨 Image"), "vision": ("👁 بینایی", "👁 Vision"),
    "audio": ("🎙 صوت (TTS/STT)", "🎙 Audio (TTS/STT)"),
}


def _audio_models_rows() -> list[dict]:
    rows = []
    for t in ("tts", "stt"):
        for m in engines.available_models(t):
            rows.append({"id": m["id"], "provider": m["provider"], "label": f"{m['id']} — {t.upper()}", "task": t})
    return rows


@router.callback_query(F.data == "ai:model")
async def cb_ai_model(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    try:
        await cb.answer()
    except Exception:
        pass
    live = [p for p in ("pollinations", "openrouter", "gemini", "groq", "huggingface") if gateway.cost_guard_ok(p)]
    txt = ("🧠 <b>انتخاب مدل</b>\n━━━━━━━━━━━━━━━━━━━━\n"
           "فقط مدل‌هایی که «رایگانِ تأییدشده» و در دسترس‌اند نمایش داده می‌شوند.\n"
           f"🟢 ارائه‌دهندگان فعال: {', '.join(live) if live else '—'}"
           if fa else
           "🧠 <b>Model Selection</b>\n━━━━━━━━━━━━━━━━━━━━\n"
           "Only verified, currently-available free models are listed.\n"
           f"🟢 Active providers: {', '.join(live) if live else '—'}")
    await _ai_edit(cb, txt, kbai.ai_model_task_kb(lang))


def _model_menu(task: str, lang: str):
    fa = lang == "fa"
    if task == "audio":
        models = _audio_models_rows()
    else:
        models = [dict(m, task=task) for m in engines.available_models(task)]
    rows = []
    for i, m in enumerate(models):
        state_mark = "🟢"
        rows.append([btn(f"{state_mark} {m['id'][:32]}", callback_data=f"ai:mdl:{task}:{i}")])
    rows.append([btn("🔙 " + ("انتخاب مدل" if fa else "Model select"), callback_data="ai:model", style="danger")])
    return kb(rows), models


@router.callback_query(F.data.startswith("ai:model:"))
async def cb_ai_model_task(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    task = cb.data.split(":", 2)[-1]
    try:
        await cb.answer()
    except Exception:
        pass
    markup, models = _model_menu(task, lang)
    if not models:
        await _ai_edit(cb,
                       "🚫 " + ("در حال حاضر مدل تأییدشده رایگانی برای این سرویس در دسترس نیست." if fa else "No verified free model is currently available for this task."),
                       kbai.ai_model_task_kb(lang))
        return
    cur = engines.get_user_model(uid, task)
    txt = (f"🧠 مدل‌های در دسترس ({_TASK_LABEL.get(task, (task, task))[0]}):\n"
           f"اکنون: <code>{html.escape(cur)}</code>\n\nیکی را انتخاب کن:"
           if fa else
           f"🧠 Available models ({_TASK_LABEL.get(task, (task, task))[1]}):\n"
           f"current: <code>{html.escape(cur)}</code>\n\nPick one:")
    await _ai_edit(cb, txt, markup)


@router.callback_query(F.data.startswith("ai:mdl:"))
async def cb_ai_mdl_pick(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    try:
        _, task, idx = cb.data.split(":")
        idx = int(idx)
    except ValueError:
        await _safe_ans(cb)
        return
    if task == "audio":
        models = _audio_models_rows()
    else:
        models = [dict(m, task=task) for m in engines.available_models(task)]
    if 0 <= idx < len(models):
        m = models[idx]
        engines.set_user_model(uid, m["task"], m["id"])
        try:
            await cb.answer(("✅ مدل انتخاب شد" if fa else "✅ Model selected") + f": {m['id'][:40]}", show_alert=False)
        except Exception:
            pass
    else:
        await _safe_ans(cb)
    markup, _models = _model_menu(task if task != "audio" else "audio", lang)
    await _ai_edit(cb,
                   "🧠 " + ("مدل انتخابی ذخیره شد." if fa else "Model saved.") + "\n" + ("مدل‌های در دسترس:" if fa else "Available models:"),
                   markup)


async def _safe_ans(cb: CallbackQuery) -> None:
    try:
        await cb.answer()
    except Exception:
        pass


# ------------------------------------------------------------ usage & history
@router.callback_query(F.data == "ai:usage")
async def cb_ai_usage(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await _safe_ans(cb)
    await state.clear()
    txt = ("📊 <b>مصرف من (امروز)</b>\n━━━━━━━━━━━━━━━━━━━━\n<code>" + engines.usage_table_text(uid, lang) + "</code>"
           if fa else "📊 <b>My Usage (today)</b>\n━━━━━━━━━━━━━━━━━━━━\n<code>" + engines.usage_table_text(uid, lang) + "</code>")
    await _ai_edit(cb, txt, kbai.ai_back_kb(lang))


_HIST_ICON = {"text": "💬", "code": "💻", "image": "🎨", "stt": "🎙", "tts": "🔊", "vision": "👁", "video": "🎬"}


@router.callback_query(F.data == "ai:history")
async def cb_ai_history(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    fa = lang == "fa"
    await _safe_ans(cb)
    await state.clear()
    items = engines.get_history(uid, 15)
    if not items:
        await _ai_edit(cb, "🕘 " + ("تاریخچه‌ای موجود نیست." if fa else "No history yet."), kbai.ai_history_kb(lang))
        return
    lines = ["🕘 <b>" + ("تاریخچه من" if fa else "My History") + "</b>", "━━━━━━━━━━━━━━━━━━━━"]
    for it in items:
        icon = _HIST_ICON.get(it.get("task", ""), "•")
        lines.append(f"{icon} <code>{html.escape(str(it.get('ts', '')))}</code> — {html.escape(str(it.get('title', ''))[:70])}")
    await _ai_edit(cb, "\n".join(lines), kbai.ai_history_kb(lang))


@router.callback_query(F.data == "ai:history:clear")
async def cb_ai_history_clear(cb: CallbackQuery, state: FSMContext) -> None:
    uid = cb.from_user.id
    lang = get_lang(uid)
    engines.clear_history(uid)
    await _safe_ans(cb, "🧹" if lang == "fa" else "🧹 cleared")
    await _ai_edit(cb, "🧹 " + ("تاریخچه پاک شد." if lang == "fa" else "History cleared."), kbai.ai_back_kb(lang))
