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
    """V4.1 — clean menu: WG maker, MTProto (was Mini App row), Mini App (was MTProto spot),
    YouTube downloader, apps/guide, support/lang."""
    if lang == "en":
        rows = [
            [btn("🛡️ Free WireGuard Config Maker", callback_data="wg:home", style="success")],
            [btn("✈️ Telegram Proxy (MTProto)", callback_data="m:mtproto", style="danger")],
        ]
        mid_row: list[InlineKeyboardButton] = []
        if webapp_url.startswith("https://"):
            mid_row.append(btn("🌐 Mini App", web_app=WebAppInfo(url=webapp_url), style="primary"))
        mid_row.append(btn("📶 Clean IPs by Operator", callback_data="m:isp", style="primary"))
        rows.append(mid_row)
        rows.extend([
            [btn("🎬 YouTube Downloader", callback_data="yt:open", style="success"),
             btn("📸 Instagram Downloader", callback_data="ig:open", style="success")],
            [btn("📱 Apps", callback_data="m:apps", style="primary"), btn("📖 Guide", callback_data="m:guide", style="primary")],
            [btn("💬 Support", callback_data="m:support", style="primary"), btn("🇮🇷 فارسی", callback_data="m:lang", style="primary")],
        ])
        if is_admin:
            rows.append([btn("🛠️ Admin Panel", callback_data="adm:home", style="danger")])
        return kb(rows)

    rows = [
        [btn("🛡️ کانفیگ‌ساز رایگان وایرگارد", callback_data="wg:home", style="success")],
        [btn("✈️ پروکسی تلگرام (MTProto)", callback_data="m:mtproto", style="danger")],
    ]
    mid_row_fa: list[InlineKeyboardButton] = []
    if webapp_url.startswith("https://"):
        mid_row_fa.append(btn("🌐 مینی‌اپ", web_app=WebAppInfo(url=webapp_url), style="primary"))
    mid_row_fa.append(btn("📶 آی‌پی تمیز اپراتورها", callback_data="m:isp", style="primary"))
    rows.append(mid_row_fa)
    rows.extend([
        [btn("🎬 دانلودر یوتیوب", callback_data="yt:open", style="success"),
         btn("📸 اینستاگرام دانلودر", callback_data="ig:open", style="success")],
        [btn("📱 برنامه‌ها", callback_data="m:apps", style="primary"), btn("📖 آموزش اتصال", callback_data="m:guide", style="primary")],
        [btn("💬 پشتیبانی", callback_data="m:support", style="primary"), btn("🌐 English", callback_data="m:lang", style="primary")],
    ])
    if is_admin:
        rows.append([btn("🛠️ پنل مدیریت", callback_data="adm:home", style="danger")])
    return kb(rows)


def back_home_kb(back_cb: str = "m:home", lang: str = "fa") -> InlineKeyboardMarkup:
    return kb([[btn("🔙 بازگشت" if lang == "fa" else "🔙 Back", callback_data=back_cb, style="primary")]])
