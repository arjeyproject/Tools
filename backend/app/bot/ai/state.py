"""Shared AI state inside the bot's PersistentHubStore (JSON, zero extra deps).

All AI state lives under store.data["ai"] so it persists with the existing
hub_state.json mechanism and never touches other sections.
"""
from __future__ import annotations

from typing import Any

from app.bot.ai.config import get_ai_config


def _default_ai_state() -> dict[str, Any]:
    cfg = get_ai_config()
    return {
        "enabled": True,                      # master switch (admin panel)
        "maintenance": False,
        "engines": {k: True for k in ("text", "image", "audio", "video", "code", "vision")},
        "providers": {},                      # per-provider: enabled / verified / note
        "health": {},                         # per-provider health counters
        "limits": dict(cfg.default_daily_limits),   # admin-configurable quotas
        "usage": {},                          # uid -> "YYYY-MM-DD" -> task -> count
        "history": {},                        # uid -> [entries] (capped)
        "conv": {},                           # uid -> {"messages": [...]} chat context
        "user_models": {},                    # uid -> task -> model id
        "jobs": {},                           # job_id -> job dict (async engines)
        "admin_notes": "",
    }


def get_store():
    """Lazy import: bot.py owns the single PersistentHubStore instance."""
    from app.bot.bot import store  # noqa: circular-safe (lazy)
    return store


def get_ai_state() -> dict[str, Any]:
    st = get_store().data
    ai = st.get("ai")
    if not isinstance(ai, dict):
        ai = _default_ai_state()
        st["ai"] = ai
    # backfill missing keys after upgrades
    for key, val in _default_ai_state().items():
        ai.setdefault(key, val)
    return ai


def save_ai_state() -> None:
    get_store().save()


def get_lang(tg_id: int) -> str:
    try:
        return get_store().get_lang(int(tg_id))
    except Exception:
        return "fa"
