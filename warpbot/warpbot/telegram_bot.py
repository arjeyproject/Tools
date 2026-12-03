"""Telegram bot (aiogram 3) — one-click delivery, sub-200 ms on the hot path."""
from __future__ import annotations

import asyncio
import html
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .account_pool import AccountPoolWorker
from .config import Settings
from .db import Database
from .log import setup_logging
from .selector import Selector
from .warp_api import register_warp_account_sync

log = setup_logging()

MODE_LABELS = {
    "mixed": "🔀 ترکیبی IPv4 + IPv6",
    "v4": "🌐 فقط IPv4",
    "v6": "🛰 فقط IPv6",
}


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚡ دریافت ۶ کانفیگ هوشمند", callback_data="cfg:auto")],
        [
            InlineKeyboardButton(text="🔀 ترکیبی", callback_data="cfg:mixed"),
            InlineKeyboardButton(text="🌐 IPv4", callback_data="cfg:v4"),
            InlineKeyboardButton(text="🛰 IPv6", callback_data="cfg:v6"),
        ],
        [InlineKeyboardButton(text="📊 وضعیت سرویس", callback_data="cfg:status")],
    ])


class TelegramBot:
    def __init__(self, db: Database, settings: Settings, selector: Selector,
                 pool_worker: AccountPoolWorker) -> None:
        self.db = db
        self.s = settings
        self.selector = selector
        self.pool = pool_worker
        self.bot = Bot(settings.telegram_bot_token,
                       default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        self.dp = Dispatcher()

        self.dp.message.register(self.cmd_start, Command("start"))
        self.dp.message.register(self.cmd_status, Command("ping"))
        self.dp.callback_query.register(self.on_config, F.data.startswith("cfg:"))

    async def start(self) -> None:
        await self.bot.delete_webhook(drop_pending_updates=True)
        log.info("Telegram bot starting (polling)…")
        await self.dp.start_polling(self.bot, handle_signals=False)

    async def stop(self) -> None:
        await self.bot.session.close()

    # ------------------------------------------------------------- handlers
    async def cmd_start(self, message: Message) -> None:
        await message.answer(
            "👋 <b>ربات WARP هوشمند</b>\n\n"
            "با یک کلیک، <b>۶ کانفیگ WireGuard تست‌شده</b> برای "
            "<b>v2rayNG</b> می‌گیرید:\n"
            "• هر کانفیگ اکانت اختصاصی خودش را دارد (reserved واقعی)\n"
            "• اندپوینت‌ها با Handshake واقعی اسکن شده‌اند (RTT/Jitter/Loss)\n"
            "• MTU=1280 + پارامترهای ضد-DPI (wnoise) برای عبور از فیلترینگ\n\n"
            "📥 نحوه ایمپورت: v2rayNG → ➕ → <b>Import config(s) from Clipboard</b>\n\n"
            "⚠️ حداقل نسخه v2rayNG: نسخه‌ای که WireGuard را پشتیبانی کند "
            "(۱٫۹ به بعد؛ پارامترهای نویز در نسخه‌های جدیدتر اعمال می‌شوند و "
            "در نسخه‌های قدیمی‌تر نادیده گرفته می‌شوند).",
            reply_markup=main_keyboard(),
        )

    async def cmd_status(self, message: Message) -> None:
        await message.answer("📊 <b>وضعیت سرویس</b>\n" + await self.selector.stats_line())

    # ------------------------------------------------------------ delivery
    async def on_config(self, cb: CallbackQuery) -> None:
        data = cb.data or ""
        await cb.answer()  # instant ack — spinner never hangs
        if not cb.message:
            return
        if data == "cfg:status":
            await cb.message.answer("📊 <b>وضعیت سرویس</b>\n" + await self.selector.stats_line())
            return
        mode = data.removeprefix("cfg:")
        if mode == "auto":
            mode = "mixed"
        if mode not in MODE_LABELS:
            await cb.message.answer("❌ حالت نامعتبر است.")
            return
        await self._deliver(cb, mode)

    async def _deliver(self, cb: CallbackQuery, mode: str) -> None:
        uid = cb.from_user.id
        # rate limit
        used = await self.db.deliveries_in_last_hour(uid)
        if used >= self.s.user_hourly_limit:
            await cb.message.answer(
                f"⏳ سقف {self.s.user_hourly_limit} درخواست در ساعت پر شده — کمی بعد دوباره تلاش کنید.")
            return

        t0 = time.perf_counter()
        try:
            cs = await self.selector.build_set(mode=mode, user_id=uid)
        except RuntimeError as exc:
            msg = str(exc)
            if "اکانت" in msg and self.s.allow_sync_fallback:
                ok = await self._sync_fallback_account()
                if ok:
                    try:
                        cs = await self.selector.build_set(mode=mode, user_id=uid)
                    except RuntimeError as exc2:
                        await cb.message.answer(f"❌ {html.escape(str(exc2))}")
                        return
                else:
                    await cb.message.answer(f"❌ {html.escape(msg)}")
                    return
            else:
                await cb.message.answer(f"❌ {html.escape(msg)}")
                return
        elapsed_ms = (time.perf_counter() - t0) * 1000

        await self._send_configs(cb, cs, mode, elapsed_ms)

    async def _sync_fallback_account(self) -> bool:
        """Emergency path: pool empty → one blocking registration (≤8s).

        The pool worker makes this almost never happen; it exists so delivery
        never dead-ends in front of a user."""
        log.warning("Pool empty — attempting synchronous fallback registration")
        loop = asyncio.get_running_loop()
        try:
            acc = await loop.run_in_executor(
                None, register_warp_account_sync, self.s.warp_api_versions, 8.0)
        except Exception as exc:  # noqa: BLE001
            log.error("Sync fallback failed: %s", exc)
            return False
        from .account_pool import AccountPoolWorker
        if not AccountPoolWorker._validate(acc):
            return False
        await self.db.add_account(acc.as_db_row())
        return True

    async def _send_configs(self, cb: CallbackQuery, cs, mode: str, elapsed_ms: float) -> None:
        import time as _time

        lines = [c.uri for c in cs.items]
        block = "\n".join(lines)
        fam_v4 = sum(1 for c in cs.items if c.family == "v4")
        fam_v6 = len(cs.items) - fam_v4
        last_scan = max(cs.last_scan_v4, cs.last_scan_v6)
        scan_str = _time.strftime("%Y-%m-%d %H:%M", _time.gmtime(last_scan)) if last_scan else "-"
        rtts = [c.rtt for c in cs.items if c.rtt > 0]
        avg_rtt = f"{sum(rtts) / len(rtts):.0f}" if rtts else "-"

        text = (
            f"✅ <b>{len(cs.items)} کانفیگ آماده</b> — حالت: {MODE_LABELS[mode]}\n"
            f"🛰 ترکیب: {fam_v4}×IPv4 + {fam_v6}×IPv6 | ⏱ میانگین RTT: <b>{avg_rtt}ms</b>\n"
            f"🕐 آخرین اسکن موفق: {scan_str} UTC | پردازش: {elapsed_ms:.0f}ms\n"
        )
        for note in cs.notes:
            text += f"ℹ️ {html.escape(note)}\n"
        text += (
            f"\n<code>{html.escape(block, quote=False)}</code>\n\n"
            "📥 <b>ایمپورت یک‌لمسی:</b> کپی دکمه بالا (کلیک روی بلاک) → v2rayNG → "
            "➕ → <b>Import config(s) from Clipboard</b> → OK → یکی را انتخاب و وصل شوید.\n"
            "💡 اگر یکی وصل نشد، کانفیگ بعدی را امتحان کنید — هر ۶ کانفیگ "
            "اندپوینت/پورت/اکانت/الگوی نویز متفاوت دارند."
        )
        if len(text) > 4096:
            text = text[:4000] + "\n\n⚠️ (پیام کوتاه شد — لینک‌ها را از بلاک کپی کنید)"
        await cb.message.answer(text, reply_markup=main_keyboard())
