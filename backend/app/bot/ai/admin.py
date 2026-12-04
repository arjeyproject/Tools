"""AI admin panel — attaches to the existing admin panel via adm:ai callbacks.

Admin-only (same _is_admin as the bot). Displays the ZERO-COST status
prominently, lets the admin toggle engines/providers, probe providers,
adjust quotas, view queues/jobs/health and enable maintenance.
Never reveals API credentials.
"""
from __future__ import annotations

import html
import logging
import time

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot.ai import engines
from app.bot.ai import gateway
from app.bot.ai import providers as P
from app.bot.ai import keyboards as kbai
from app.bot.ai.config import get_ai_config, reload_ai_config
from app.bot.ai.state import get_ai_state, get_lang, save_ai_state
from app.bot.ui import btn, kb

logger = logging.getLogger("ai.admin")

router = Router(name="ai_admin")


class AiAdminFlow(StatesGroup):
    limit_value = State()


def _is_admin(tg_id: int) -> bool:
    from app.bot.bot import _is_admin as bot_is_admin
    return bot_is_admin(tg_id)


def _build_ai_admin() -> tuple[str, object]:
    ai = get_ai_state()
    cfg = get_ai_config()
    engines_on = ai.get("engines", {})
    zero_cost = "🟢 ZERO-COST" if (cfg.free_only and not cfg.paid_mode) else "🔴 POLICY CHANGED"
    live = [p for p in P.PROVIDERS if gateway.cost_guard_ok(p)]
    jobs = ai.get("jobs", {})
    active = [j for j in jobs.values() if j.get("status") in ("queued", "running")]
    maint = "🟠 فعال" if ai.get("maintenance") else "🟢 خاموش"
    master = "🟢 فعال" if ai.get("enabled", True) else "🔴 خاموش"

    text = (
        "🤖 <b>پنل مدیریت AI Studio</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 وضعیت هزینه: <b>{zero_cost}</b>\n"
        f"    AI_PAID_MODE={cfg.paid_mode} | AI_FREE_ONLY={cfg.free_only} | UNVERIFIED={cfg.allow_unverified}\n"
        f"🔋 استودیو: <b>{master}</b> | نگهداری: <b>{maint}</b>\n"
        f"🟢 ارائه‌دهندگان فعال: <b>{', '.join(live) if live else 'هیچ'}</b>\n"
        f"⚙️ موتورها: {' '.join(('✅' if engines_on.get(e) else '⛔') + e for e in ('text', 'image', 'audio', 'video', 'code', 'vision'))}\n"
        f"📦 کارهای فعال: <b>{len(active)}</b> | کل ذخیره‌شده: <b>{len(jobs)}</b>\n"
        f"💻 سهمیه‌ها: " + " • ".join(f"{t}={ai.get('limits', {}).get(t, 0)}" for t in ("text", "code", "vision", "image", "stt", "tts"))
    )
    markup = kb([
        [btn("🔋 روشن/خاموش استودیو", callback_data="adm:ai:master"),
         btn("🟠 حالت نگهداری", callback_data="adm:ai:maint")],
        [btn("🔌 ارائه‌دهندگان", callback_data="adm:ai:providers"),
         btn("🧪 تست اتصال (probe)", callback_data="adm:ai:probe")],
        [btn("⚙️ موتورها", callback_data="adm:ai:engines"),
         btn("🎟 سهمیه‌ها", callback_data="adm:ai:limits")],
        [btn("📦 صف و کارها", callback_data="adm:ai:jobs"),
         btn("🩺 سلامت و منابع", callback_data="adm:ai:health")],
        [btn("🔙 پنل مدیریت", callback_data="adm:home", style="danger")],
    ])
    return text, markup


@router.callback_query(F.data == "adm:ai")
async def cb_adm_ai(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        try:
            await cb.answer()
        except Exception:
            pass
        return
    await state.clear()
    try:
        await cb.answer()
    except Exception:
        pass
    t, m = _build_ai_admin()
    try:
        await cb.message.edit_text(t, reply_markup=m, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        await cb.message.answer(t, reply_markup=m, parse_mode="HTML", disable_web_page_preview=True)


@router.callback_query(F.data == "adm:ai:master")
async def cb_adm_ai_master(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    ai["enabled"] = not ai.get("enabled", True)
    save_ai_state()
    try:
        await cb.answer("🔋 " + ("فعال شد" if ai["enabled"] else "خاموش شد"), show_alert=False)
    except Exception:
        pass
    t, m = _build_ai_admin()
    try:
        await cb.message.edit_text(t, reply_markup=m, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        pass


@router.callback_query(F.data == "adm:ai:maint")
async def cb_adm_ai_maint(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    ai["maintenance"] = not ai.get("maintenance", False)
    save_ai_state()
    try:
        await cb.answer("🟠 " + ("حالت نگهداری" if ai["maintenance"] else "عادی"), show_alert=False)
    except Exception:
        pass
    t, m = _build_ai_admin()
    try:
        await cb.message.edit_text(t, reply_markup=m, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        pass


@router.callback_query(F.data == "adm:ai:engines")
async def cb_adm_ai_engines(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    rows = []
    label = {"text": "💬 Text", "image": "🎨 Image", "audio": "🎙 Audio", "video": "🎬 Video", "code": "💻 Code", "vision": "👁 Vision"}
    for e in ("text", "image", "audio", "video", "code", "vision"):
        mark = "✅" if ai.get("engines", {}).get(e, False) else "⛔"
        rows.append([btn(f"{mark} {label[e]}", callback_data=f"adm:ai:eng:{e}")])
    rows.append([btn("🔙 پنل AI", callback_data="adm:ai", style="danger")])
    try:
        await cb.answer()
    except Exception:
        pass
    try:
        await cb.message.edit_text("⚙️ <b>موتورهای AI</b>\nبرای تغییر وضعیت روی هرکدام بزن:", reply_markup=kb(rows), parse_mode="HTML")
    except Exception:
        await cb.message.answer("⚙️ موتورهای AI", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("adm:ai:eng:"))
async def cb_adm_ai_eng_toggle(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    eng = cb.data.rsplit(":", 1)[-1]
    ai = get_ai_state()
    cur = ai.get("engines", {}).get(eng, False)
    ai.setdefault("engines", {})[eng] = not cur
    save_ai_state()
    try:
        await cb.answer(("✅ فعال" if ai["engines"][eng] else "⛔ خاموش"), show_alert=False)
    except Exception:
        pass
    try:
        await cb.message.delete()
    except Exception:
        pass


@router.callback_query(F.data == "adm:ai:providers")
async def cb_adm_ai_providers(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    cfg = get_ai_config()
    rows, lines = [], ["🔌 <b>ارائه‌دهندگان</b> (هیچ کلیدی در پیام‌ها نمایش داده نمی‌شود)"]
    for pid, prov in P.PROVIDERS.items():
        enabled = prov.enabled()
        verified = gateway.is_free_access_verified(pid)
        key_state = "🔑 کلید: تنظیم‌شده" if (not prov.requires_key or prov.key()) else "🔑 کلید: خالی"
        lines.append(f"• <b>{prov.label}</b> — {'🟢 فعال' if enabled else '🔴 غیرفعال'} | {'🧪 تأیید' if verified else '⚠️ تأیید نشده'} | {key_state}")
        rows.append([btn(("🔴 خاموش‌سازی " if enabled else "🟢 فعال‌سازی ") + pid, callback_data=f"adm:ai:prov:{pid}")])
    rows.append([btn("🔙 پنل AI", callback_data="adm:ai", style="danger")])
    try:
        await cb.answer()
    except Exception:
        pass
    try:
        await cb.message.edit_text("\n".join(lines), reply_markup=kb(rows), parse_mode="HTML")
    except Exception:
        await cb.message.answer("\n".join(lines), reply_markup=kb(rows), parse_mode="HTML")


@router.callback_query(F.data.startswith("adm:ai:prov:"))
async def cb_adm_ai_prov_toggle(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    pid = cb.data.rsplit(":", 1)[-1]
    ai = get_ai_state()
    st = ai.setdefault("providers", {}).setdefault(pid, {})
    st["enabled"] = not st.get("enabled", True)
    save_ai_state()
    try:
        await cb.answer(("🟢" if st["enabled"] else "🔴") + pid, show_alert=False)
    except Exception:
        pass


@router.callback_query(F.data == "adm:ai:probe")
async def cb_adm_ai_probe(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    cfg = get_ai_config()
    reload_ai_config()  # pick up fresh env
    results = []
    for pid, prov in P.PROVIDERS.items():
        if not prov.key_ok():
            results.append(f"⚪ {pid}: نیاز به کلید — probe رد شد (zero-cost، بدون درخواست)")
            continue
        ok, note = await P.probe_provider(pid)
        st = get_ai_state().setdefault("providers", {}).setdefault(pid, {})
        st["verified"] = bool(ok)
        st["note"] = note[:120]
        results.append(f"{'🟢' if ok else '🔴'} {pid}: {html.escape(note[:80])}")
    save_ai_state()
    try:
        await cb.answer("🧪 probe انجام شد", show_alert=False)
    except Exception:
        pass
    try:
        await cb.message.edit_text("🧪 <b>نتیجه تست اتصال واقعی (رایگان):</b>\n" + "\n".join(results) +
                                   "\n\n<i>فقط ارائه‌دهندگان «تأییدشده» توسط gateway استفاده می‌شوند.</i>",
                                   reply_markup=kb([[btn("🔙 پنل AI", callback_data="adm:ai", style="danger")]]), parse_mode="HTML")
    except Exception:
        await cb.message.answer("\n".join(results))


@router.callback_query(F.data == "adm:ai:limits")
async def cb_adm_ai_limits(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    rows = []
    for t in ("text", "code", "vision", "image", "stt", "tts", "video"):
        rows.append([btn(f"{t}: {ai.get('limits', {}).get(t, 0)}", callback_data=f"adm:ai:limit:{t}")])
    rows.append([btn("🔙 پنل AI", callback_data="adm:ai", style="danger")])
    try:
        await cb.answer()
    except Exception:
        pass
    try:
        await cb.message.edit_text("🎟 <b>سهمیه روزانه (برای همه کاربران)</b>\nبرای تغییر، روی هر مورد بزن:", reply_markup=kb(rows), parse_mode="HTML")
    except Exception:
        await cb.message.answer("🎟 سهمیه‌ها", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("adm:ai:limit:"))
async def cb_adm_ai_limit_pick(cb: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(cb.from_user.id):
        return
    task = cb.data.rsplit(":", 1)[-1]
    await state.set_state(AiAdminFlow.limit_value)
    await state.update_data(limit_task=task)
    try:
        await cb.answer()
    except Exception:
        pass
    await cb.message.answer(f"🎟 عدد سهمیه جدید برای «{task}» را بفرست (0 = غیرفعال):")


@router.message(AiAdminFlow.limit_value)
async def msg_adm_ai_limit(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        return
    data = await state.get_data()
    task = str(data.get("limit_task", ""))
    try:
        val = max(0, min(10000, int((message.text or "0").strip())))
    except ValueError:
        await message.answer("⚠️ عدد نامعتبر است.")
        return
    ai = get_ai_state()
    ai.setdefault("limits", {})[task] = val
    save_ai_state()
    await state.clear()
    await message.answer(f"✅ سهمیه {task} = {val}", reply_markup=kbai.ai_back_kb("fa"))


@router.callback_query(F.data == "adm:ai:jobs")
async def cb_adm_ai_jobs(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    jobs = sorted(ai.get("jobs", {}).values(), key=lambda j: -j.get("created", 0))[:12]
    lines = ["📦 <b>کارهای اخیر</b>"]
    if not jobs:
        lines.append("— خالی —")
    for j in jobs:
        mark = {"queued": "⏳", "running": "🔄", "done": "✅", "error": "❌", "canceled": "🚫"}.get(j.get("status"), "•")
        lines.append(f"{mark} <code>{j.get('id')}</code> {j.get('task')} — {html.escape(str(j.get('prompt', ''))[:40])}")
    rows = [[btn("🚫 لغو کارهای گیرکرده", callback_data="adm:ai:jobs:stuck", style="danger")],
            [btn("🔙 پنل AI", callback_data="adm:ai", style="danger")]]
    try:
        await cb.answer()
    except Exception:
        pass
    try:
        await cb.message.edit_text("\n".join(lines), reply_markup=kb(rows), parse_mode="HTML")
    except Exception:
        await cb.message.answer("\n".join(lines), reply_markup=kb(rows), parse_mode="HTML")


@router.callback_query(F.data == "adm:ai:jobs:stuck")
async def cb_adm_ai_jobs_stuck(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    n = 0
    for j in ai.get("jobs", {}).values():
        if j.get("status") in ("queued", "running") and time.time() - j.get("created", 0) > 900:
            gateway.update_job(j["id"], "canceled", "stuck — canceled by admin")
            n += 1
    try:
        await cb.answer(f"🚫 {n} کار لغو شد", show_alert=False)
    except Exception:
        pass


@router.callback_query(F.data == "adm:ai:health")
async def cb_adm_ai_health(cb: CallbackQuery) -> None:
    if not _is_admin(cb.from_user.id):
        return
    ai = get_ai_state()
    health = ai.get("health", {})
    lines = ["🩺 <b>سلامت ارائه‌دهندگان (زمان واقعی)</b>"]
    if not health:
        lines.append("— هنوز درخواستی ثبت نشده —")
    for pid, h in health.items():
        lines.append(f"• <b>{pid}</b>: ✅{h.get('ok', 0)} / ❌{h.get('fail', 0)} — آخرین خطا: {html.escape(str(h.get('last_error', ''))[:60]) or '—'} ({h.get('ts', '')})")
    try:
        import psutil  # available in the bot image
        vm = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.2)
        lines.append("")
        lines.append(f"💻 CPU {cpu:.0f}% | RAM {vm.percent:.0f}% ({vm.available // (1024 * 1024)}MB آزاد)")
    except Exception:
        pass
    try:
        await cb.answer()
    except Exception:
        pass
    try:
        await cb.message.edit_text("\n".join(lines), reply_markup=kb([[btn("🔙 پنل AI", callback_data="adm:ai", style="danger")]]), parse_mode="HTML")
    except Exception:
        await cb.message.answer("\n".join(lines))
