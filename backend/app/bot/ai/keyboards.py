"""AI Studio keyboards — matches the requested layout, existing UI style."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from app.bot.ui import btn, kb


def ai_home_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    rows = [
        [btn("💬 " + ("چت هوشمند" if fa else "AI Chat"), callback_data="ai:chat", style="success"),
         btn("🎨 " + ("تصویرسازی" if fa else "Image AI"), callback_data="ai:img", style="success")],
        [btn("🎬 " + ("ویدیوساز" if fa else "Video AI"), callback_data="ai:video", style="primary"),
         btn("🎙 " + ("صوت و گفتار" if fa else "Audio AI"), callback_data="ai:audio", style="primary")],
        [btn("💻 " + ("دستیار کدنویسی" if fa else "Code AI"), callback_data="ai:code", style="primary"),
         btn("👁 " + ("بینایی ماشین" if fa else "Vision AI"), callback_data="ai:vision", style="primary")],
        [btn("🧠 " + ("انتخاب مدل" if fa else "Select Model"), callback_data="ai:model")],
        [btn("📊 " + ("مصرف من" if fa else "My Usage"), callback_data="ai:usage"),
         btn("🕘 " + ("تاریخچه من" if fa else "My History"), callback_data="ai:history")],
        [btn("🔙 " + ("بازگشت به منوی اصلی" if fa else "Back to Main Menu"), callback_data="m:home", style="danger")],
    ]
    return kb(rows)


def ai_audio_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("🎙 " + ("گفتار به متن" if fa else "Speech-to-Text"), callback_data="ai:stt", style="primary"),
         btn("🔊 " + ("متن به گفتار" if fa else "Text-to-Speech"), callback_data="ai:tts", style="primary")],
        [btn("🔙 " + ("بازگشت به استودیو" if fa else "Back to Studio"), callback_data="ai:home", style="danger")],
    ])


def ai_tts_voices_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("👩 " + ("زنانه فارسی" if fa else "Female (FA)"), callback_data="ai:tts:go:nova"),
         btn("👨 " + ("مردانه فارسی" if fa else "Male (FA)"), callback_data="ai:tts:go:onyx")],
        [btn("👩 EN Female", callback_data="ai:tts:go:alloy"),
         btn("👨 EN Male", callback_data="ai:tts:go:echo")],
        [btn("🔙 " + ("صوت و گفتار" if fa else "Audio AI"), callback_data="ai:audio", style="danger")],
    ])


def ai_image_sizes_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("◻️ 768×768", callback_data="ai:img:go:768x768"),
         btn("▭ 1024×576", callback_data="ai:img:go:1024x576"),
         btn("▯ 576×1024", callback_data="ai:img:go:576x1024")],
        [btn("🔙 " + ("استودیو" if fa else "Studio"), callback_data="ai:home", style="danger")],
    ])


def ai_chat_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("🧹 " + ("گفتگوی جدید" if fa else "New conversation"), callback_data="ai:chat:new"),
         btn("⛔ " + ("پایان گفتگو" if fa else "End chat"), callback_data="ai:chat:end", style="danger")],
        [btn("🔙 " + ("استودیو" if fa else "Studio"), callback_data="ai:home", style="danger")],
    ])


def ai_cancel_kb(lang: str = "fa", back: str = "ai:home") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([[btn("✖️ " + ("لغو" if fa else "Cancel"), callback_data="ai:cancel", style="danger"),
                btn("🔙 " + ("استودیو" if fa else "Studio"), callback_data=back, style="primary")]])


def ai_model_task_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("💬 " + ("مدل گفتگو" if fa else "Chat model"), callback_data="ai:model:text"),
         btn("💻 " + ("مدل کدنویسی" if fa else "Coding model"), callback_data="ai:model:code")],
        [btn("🎨 " + ("مدل تصویر" if fa else "Image model"), callback_data="ai:model:image"),
         btn("👁 " + ("مدل بینایی" if fa else "Vision model"), callback_data="ai:model:vision")],
        [btn("🎙 " + ("مدل صوت" if fa else "Audio model"), callback_data="ai:model:audio")],
        [btn("🔙 " + ("استودیو" if fa else "Studio"), callback_data="ai:home", style="danger")],
    ])


def ai_history_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([
        [btn("🧹 " + ("پاک‌سازی تاریخچه" if fa else "Clear history"), callback_data="ai:history:clear", style="danger")],
        [btn("🔙 " + ("استودیو" if fa else "Studio"), callback_data="ai:home", style="danger")],
    ])


def ai_back_kb(lang: str = "fa") -> InlineKeyboardMarkup:
    fa = lang == "fa"
    return kb([[btn("🔙 " + ("استودیو هوش مصنوعی" if fa else "AI Studio"), callback_data="ai:home", style="danger")]])
