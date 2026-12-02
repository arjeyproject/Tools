from __future__ import annotations

from typing import Literal

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

ButtonStyle = Literal["primary", "success", "danger"]

CLOUDFLARE_DIRECT_TOKEN_URL = (
    "https://dash.cloudflare.com/profile/api-tokens?"
    "permissionGroupKeys=%5B"
    "%7B%22key%22%3A%22page%22%2C%22type%22%3A%22edit%22%7D%2C"
    "%7B%22key%22%3A%22workers_scripts%22%2C%22type%22%3A%22edit%22%7D%2C"
    "%7B%22key%22%3A%22workers_kv_storage%22%2C%22type%22%3A%22edit%22%7D%2C"
    "%7B%22key%22%3A%22account_settings%22%2C%22type%22%3A%22read%22%7D%2C"
    "%7B%22key%22%3A%22zone%22%2C%22type%22%3A%22read%22%7D%2C"
    "%7B%22key%22%3A%22workers_routes%22%2C%22type%22%3A%22edit%22%7D%2C"
    "%7B%22key%22%3A%22dns%22%2C%22type%22%3A%22edit%22%7D"
    "%5D&accountId=*&zoneId=all&name=AutoVlessV40"
)
CLOUDFLARE_SIGNUP_URL = "https://dash.cloudflare.com/sign-up"

_NATIVE_STYLE = "style" in getattr(InlineKeyboardButton, "model_fields", {})


class StyledButton(InlineKeyboardButton):
    style: str | None = None


def btn(
    text: str, *, callback_data: str | None = None, url: str | None = None, web_app: WebAppInfo | None = None, style: ButtonStyle | None = None,
) -> InlineKeyboardButton:
    kwargs: dict = {"text": text}
    if callback_data is not None: kwargs["callback_data"] = callback_data
    if url is not None: kwargs["url"] = url
    if web_app is not None: kwargs["web_app"] = web_app
    if style is not None: kwargs["style"] = style
    if _NATIVE_STYLE or style is None:
        return InlineKeyboardButton(**kwargs)
    return StyledButton(**kwargs)


def kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu_kb(is_admin: bool = False, has_panel: bool = False, lang: str = "fa", webapp_url: str = "") -> InlineKeyboardMarkup:
    """V7.1 — minimal menu + Mini App launcher.
    WG maker, MTProto, downloaders, toolbox, support/lang; the Mini App opens
    natively via a web_app button whenever the admin has set webapp_url."""
    del has_panel  # signature kept for callers
    _wurl = str(webapp_url or "").strip()
    _mm_row: list[InlineKeyboardButton] = []
    if _wurl.startswith("https://"):
        _mm_row = [btn("🌐 مینی‌اپ (وب‌اپ)" if lang == "fa" else "🌐 Mini App",
                       web_app=WebAppInfo(url=_wurl), style="primary")]
    if lang == "en":
        rows = ([_mm_row] if _mm_row else []) + [
            [btn("🛡️ Free WireGuard Config Maker", callback_data="wg:home", style="success")],
            [btn("✈️ Telegram Proxy (MTProto)", callback_data="m:mtproto", style="danger")],
            [btn("🎬 YouTube Downloader", callback_data="yt:open", style="success"),
             btn("📸 Instagram Downloader", callback_data="ig:open", style="success")],
            [btn("🧰 Toolbox", callback_data="tb:home", style="primary")],
            [btn("💬 Support", callback_data="m:support", style="primary"), btn("🇮🇷 فارسی", callback_data="m:lang", style="primary")],
        ]
        if is_admin:
            rows.append([btn("🛠️ Admin Panel", callback_data="adm:home", style="danger")])
        return kb(rows)

    rows = ([_mm_row] if _mm_row else []) + [
        [btn("🛡️ کانفیگ‌ساز رایگان وایرگارد", callback_data="wg:home", style="success")],
        [btn("✈️ پروکسی تلگرام (MTProto)", callback_data="m:mtproto", style="danger")],
        [btn("🎬 دانلودر یوتیوب", callback_data="yt:open", style="success"),
         btn("📸 اینستاگرام دانلودر", callback_data="ig:open", style="success")],
        [btn("🧰 جعبه ابزار", callback_data="tb:home", style="primary")],
        [btn("💬 پشتیبانی", callback_data="m:support", style="primary"), btn("🌐 English", callback_data="m:lang", style="primary")],
    ]
    if is_admin:
        rows.append([btn("🛠️ پنل مدیریت", callback_data="adm:home", style="danger")])
    return kb(rows)


def back_home_kb(back_cb: str = "m:home", lang: str = "fa") -> InlineKeyboardMarkup:
    return kb([[btn("🔙 بازگشت" if lang == "fa" else "🔙 Back", callback_data=back_cb, style="primary")]])
