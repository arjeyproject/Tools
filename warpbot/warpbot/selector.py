"""One-click delivery engine — weighted random selection over the top pool.

The whole path is DB reads + string building: no registration, no scanning,
no network calls → well under the 200 ms budget.

Selection:
  * top TOP_POOL_FOR_PICK (20) endpoints of the requested family, sorted by score;
  * Weighted Random Selection without replacement, weight = 1 / (1 + score)
    so the best endpoints get picked most often but users spread across IPs;
  * subnet diversity: never more than 2 configs from the same /24 (v4) or /64 (v6);
  * distinct WARP account per config (atomic consumption from the pool);
  * never-fail: if one family is empty, configs are backfilled from the other.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from .config import Settings
from .db import Database
from .endpoints import v4_subnet_of, v6_subnet_of
from .log import setup_logging
from .uri_builder import build_uri

log = setup_logging()


@dataclass
class ConfigItem:
    uri: str
    family: str
    host: str
    port: int
    rtt: float
    account_id: int


@dataclass
class ConfigSet:
    items: list[ConfigItem] = field(default_factory=list)
    mode: str = "mixed"
    last_scan_v4: float = 0.0
    last_scan_v6: float = 0.0
    pool_v4: int = 0
    pool_v6: int = 0
    avg_rtt_v4: float | None = None
    avg_rtt_v6: float | None = None
    notes: list[str] = field(default_factory=list)


class Selector:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.s = settings

    async def _weights_pick(self, pool: list[dict], n: int, family: str) -> list[dict]:
        """Weighted random without replacement + subnet diversity (max 2/subnet)."""
        if not pool:
            return []
        subnet_key = v6_subnet_of if family == "v6" else v4_subnet_of
        weights = [1.0 / (1.0 + max(0.0, r["score"])) for r in pool]
        chosen: list[dict] = []
        per_subnet: dict[str, int] = {}
        candidates = list(zip(pool, weights))
        rng = random.SystemRandom()
        while candidates and len(chosen) < n:
            total = sum(w for _, w in candidates)
            roll = rng.uniform(0, total)
            acc = 0.0
            for i, (row, w) in enumerate(candidates):
                acc += w
                if acc >= roll:
                    key = subnet_key(row["host"])
                    if per_subnet.get(key, 0) >= 2:
                        candidates.pop(i)          # too concentrated — skip
                        break
                    chosen.append(row)
                    per_subnet[key] = per_subnet.get(key, 0) + 1
                    candidates.pop(i)
                    break
            else:
                break
        return chosen

    async def build_set(self, mode: str = "mixed", user_id: int | None = None) -> ConfigSet:
        s = self.s
        total = s.config_count
        if mode == "v4":
            want_v4, want_v6 = total, 0
        elif mode == "v6":
            want_v4, want_v6 = 0, total
        else:
            want_v4, want_v6 = min(s.v4_count, total), min(s.v6_count, total - min(s.v4_count, total))
        # keep the arithmetic safe
        if want_v4 + want_v6 != total:
            want_v4 = min(s.v4_count, total)
            want_v6 = total - want_v4

        cs = ConfigSet(mode=mode)
        cs.pool_v4 = await self.db.active_count("v4")
        cs.pool_v6 = await self.db.active_count("v6")
        cs.last_scan_v4 = float(await self.db.meta_get("last_scan_v4", "0") or 0)
        cs.last_scan_v6 = float(await self.db.meta_get("last_scan_v6", "0") or 0)
        cs.avg_rtt_v4 = await self.db.active_avg_rtt("v4")
        cs.avg_rtt_v6 = await self.db.active_avg_rtt("v6")

        top_v4 = await self.db.get_top_active("v4", s.top_pool_for_pick)
        top_v6 = await self.db.get_top_active("v6", s.top_pool_for_pick)

        picked_v4 = await self._weights_pick(top_v4, want_v4, "v4") if want_v4 else []
        picked_v6 = await self._weights_pick(top_v6, want_v6, "v6") if want_v6 else []

        # never-fail backfill: empty family -> take the rest from the other one
        shortfall = total - (len(picked_v4) + len(picked_v6))
        if shortfall > 0:
            if not picked_v6 and top_v4:
                extra = await self._weights_pick(
                    [r for r in top_v4 if r not in picked_v4], shortfall, "v4")
                picked_v4.extend(extra)
                cs.notes.append(f"IPv6 pool خالی بود — {len(extra)} کانفیگ از IPv4 تکمیل شد")
            elif not picked_v4 and top_v6:
                extra = await self._weights_pick(
                    [r for r in top_v6 if r not in picked_v6], shortfall, "v6")
                picked_v6.extend(extra)
                cs.notes.append(f"IPv4 pool خالی بود — {len(extra)} کانفیگ از IPv6 تکمیل شد")
            if not picked_v4 and not picked_v6:
                raise RuntimeError("استخر اندپوینت خالی است — اسکنر در حال جبران است")

        need_accounts = len(picked_v4) + len(picked_v6)
        accounts = await self.db.take_accounts(need_accounts)
        if not accounts:
            raise RuntimeError("استخر اکانت WARP خالی است — چند لحظه بعد تلاش کنید")

        idx = 0
        for family, picks in (("v4", picked_v4), ("v6", picked_v6)):
            for ep in picks:
                if idx >= len(accounts):
                    break
                acc = accounts[idx]
                idx += 1
                uri = build_uri(
                    private_key_b64=acc["private_key"],
                    peer_pubkey_b64=acc["peer_pubkey"],
                    reserved=acc["reserved"],
                    host=ep["host"], port=ep["port"],
                    addr_v4=acc["addr_v4"], addr_v6=acc["addr_v6"],
                    family=family,
                    rtt_ms=ep["avg_rtt"],
                    index=idx,
                    brand=s.brand,
                )
                cs.items.append(ConfigItem(uri=uri, family=family, host=ep["host"],
                                           port=ep["port"], rtt=ep["avg_rtt"],
                                           account_id=acc["id"]))
        if user_id is not None:
            await self.db.record_delivery(user_id)
        return cs

    async def stats_line(self) -> str:
        """Human status line: pools + last successful scan time."""
        t4 = await self.db.meta_get("last_scan_v4", "0")
        t6 = await self.db.meta_get("last_scan_v6", "0")
        p4 = await self.db.active_count("v4")
        p6 = await self.db.active_count("v6")
        ready = await self.db.pool_ready_count()
        def _fmt(ts: str) -> str:
            try:
                return time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(ts)))
            except ValueError:
                return "-"
        return (f"IPv4 pool: {p4} | IPv6 pool: {p6} | accounts: {ready}\n"
                f"last scan IPv4: {_fmt(t4)} UTC | IPv6: {_fmt(t6)} UTC")
