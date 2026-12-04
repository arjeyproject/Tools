"""AI Studio package — free-only modular AI gateway for MasterMuxBot."""
from __future__ import annotations

import asyncio
import logging

from app.bot.ai import engines

logger = logging.getLogger("ai")


async def ensure_ai_tables() -> None:
    """Additive migration: create ONLY the new ai_* tables (checkfirst=True).
    Existing tables are never altered or dropped."""
    try:
        from app.database.ai_models import AI_TABLES
        from app.database.models import Base
        from app.database.session import engine

        def _create(sync_conn) -> None:
            Base.metadata.create_all(sync_conn, tables=AI_TABLES, checkfirst=True)

        async with engine.begin() as conn:
            await conn.run_sync(_create)
        logger.info("ai tables ensured (additive migration)")
    except Exception as exc:  # never block the bot on migration issues
        logger.warning("ai tables migration skipped: %s", exc)


async def _tmp_sweeper() -> None:
    while True:
        try:
            await asyncio.sleep(1800)
            removed = await engines.sweep_tmp(max_age_sec=3600)
            if removed:
                logger.info("ai tmp sweeper removed %s files", removed)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("ai sweeper error: %s", exc)


_sweeper_task: asyncio.Task | None = None


def boot_ai() -> None:
    """Start AI background services (called from run_polling)."""
    global _sweeper_task
    engines.ensure_dirs()
    engines.start_video_worker()
    if _sweeper_task is None or _sweeper_task.done():
        _sweeper_task = asyncio.create_task(_tmp_sweeper())


async def shutdown_ai() -> None:
    global _sweeper_task
    await engines.stop_video_worker()
    if _sweeper_task is not None:
        _sweeper_task.cancel()
        try:
            await _sweeper_task
        except asyncio.CancelledError:
            pass
        _sweeper_task = None
    from app.bot.ai.providers import close_http
    await close_http()
