"""Background account-pool worker.

Never registers on the user path. A single async loop keeps
ACCOUNT_POOL_MIN..ACCOUNT_POOL_TARGET ready accounts in SQLite:

  * registers one device at a time with a random jitter delay between
    registrations (avoids Cloudflare 429 bursts),
  * on failures (429 / 5xx / network) sleeps with exponential backoff + jitter,
  * every account passes the strict validator before entering the pool:
      - reserved exactly 3 bytes and NOT 0,0,0
      - private/public keys exactly 32 bytes
      - v4 + v6 addresses present
"""
from __future__ import annotations

import asyncio
import random

import aiohttp

from . import warp_api
from .config import Settings
from .db import Database
from .log import setup_logging

log = setup_logging()


class AccountPoolWorker:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.s = settings
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="account-pool-worker")
        log.info("AccountPoolWorker started (target=%d min=%d)",
                 self.s.account_pool_target, self.s.account_pool_min)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    @staticmethod
    def _validate(acc: warp_api.WarpAccount) -> bool:
        """Hard validation gate — bad accounts never enter the pool."""
        if len(acc.reserved_raw) != 3 or acc.reserved_raw == b"\x00\x00\x00":
            return False
        if ",".join(str(b) for b in acc.reserved_raw) != acc.reserved:
            return False
        if not acc.private_key or not acc.public_key:
            return False
        if not acc.addr_v4 or not acc.addr_v6:
            return False
        return True

    async def _run(self) -> None:
        backoff_attempt = 0
        jitter = random.uniform
        async with aiohttp.ClientSession() as session:
            while not self._stop.is_set():
                try:
                    ready = await self.db.pool_ready_count()
                    if ready >= self.s.account_pool_target:
                        backoff_attempt = 0
                        await asyncio.sleep(min(30, self.s.scan_interval // 2))
                        continue
                    need = self.s.account_pool_target - ready
                    log.info("Pool at %d/%d — registering up to %d accounts",
                             ready, self.s.account_pool_target, need)
                    for _ in range(min(need, 10)):
                        if self._stop.is_set():
                            break
                        try:
                            acc = await warp_api.register_with_backoff(
                                session,
                                api_versions=self.s.warp_api_versions,
                                timeout=self.s.register_timeout,
                                attempt=backoff_attempt,
                                backoff_base=self.s.register_backoff_base,
                                backoff_max=self.s.register_backoff_max,
                            )
                            if not self._validate(acc):
                                log.warning("Account rejected by validator — skipping")
                                continue
                            await self.db.add_account(acc.as_db_row())
                            backoff_attempt = 0
                            log.info("Pool: +1 account (reserved=%s) ready=%d",
                                     acc.reserved, await self.db.pool_ready_count())
                        except warp_api.RegistrationError as exc:
                            backoff_attempt += 1
                            log.warning("Pool registration failed (%d): %s",
                                        backoff_attempt, exc)
                        await asyncio.sleep(jitter(self.s.register_jitter_min,
                                                   self.s.register_jitter_max))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — worker must survive anything
                    backoff_attempt += 1
                    log.error("AccountPoolWorker loop error: %s", exc)
                    await asyncio.sleep(min(60, 5 * backoff_attempt))
