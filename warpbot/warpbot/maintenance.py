"""Hourly server-side pool maintenance.

The real pinging happens INSIDE Iran (the gate agent: agent/iran_gate_agent.py
— daily refill 25+25 + hourly health re-probe of the whole pool). The server
cannot judge reachability for Iranian ISPs, so its hourly job is only
freshness + size discipline:

  * kick endpoints the gate has not re-confirmed within stale_kick_hours
    (default 26h) — no fresh Iran confirmation = dead to Iranian users;
  * trim each family to keep_top (25) best-ping entries — the pool stays a
    ranked top-N list ordered by score (rtt-weighted) at all times.

Started by run_bot in every mode that runs the API or the account worker.
"""
from __future__ import annotations

import asyncio
import time

from .config import Settings
from .db import Database
from .log import setup_logging

log = setup_logging()


class Maintenance:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.s = settings
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="maintenance")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def _loop(self) -> None:
        # first pass right away, then hourly
        while True:
            try:
                await self._cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("maintenance cycle error: %s", exc)
            await asyncio.sleep(3600)

    async def _cycle(self) -> None:
        cutoff = time.time() - self.s.stale_kick_hours * 3600
        for fam in ("v4", "v6"):
            kicked, trimmed = await self.db.kick_stale(fam, cutoff, self.s.keep_top)
            n = await self.db.active_count(fam)
            last_agent = await self.db.meta_get("last_agent_push", 0)
            age_h = (time.time() - float(last_agent or 0)) / 3600.0 if last_agent else -1
            log.info("Maintenance %s: kicked_stale=%d trimmed=%d | pool=%d/%d "
                     "| last gate push: %s", fam, kicked, trimmed, n, self.s.keep_top,
                     f"{age_h:.1f}h ago" if age_h >= 0 else "never")
            if n < self.s.keep_top:
                log.warning("Pool %s below target (%d/%d) — run the Iran gate "
                            "agent daily refill to top it up.", fam, n, self.s.keep_top)
