"""V4.8 — Iran Gate: urgent-queue transport over the panel's own probe API.

Why: the Iranian provider blocks EVERY inbound port from the backend server
(Finland -> Iran is fully firewalled; only Iran -> Finland HTTPS 443 works,
which is what the worker already uses to pull queues and post results).
Direct HTTP to the Iranian worker is therefore impossible — the old
http-to-2.188.205.243:8642 transport silently timed out on every call and
manual endpoints never got verified from Iran.

How it works now (same channel the sweeps already use):
  1. verify_endpoints() pushes endpoints into store['ir_urgent'].
  2. The Iranian worker (ir_worker.py >= V2) pulls /api/probe/urgent every
     few seconds, fires REAL AWG-style handshakes from the Iranian ISP and
     posts results back to /api/probe/results (src="urgent").
  3. apply_ir_results() mirrors those results into store['ir_urgent_results']
     and this side picks them up while waiting.

If the worker is offline the call degrades gracefully: cached ir_ok entries
plus server-side handshake probes keep the delivery chain working.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

VerifyResult = dict[str, Any]

_CACHE: dict[str, tuple[float, VerifyResult]] = {}
_CACHE_TTL = 120.0  # seconds a verify answer stays hot

_URGENT_CAP = 80


class IranGate:
    def __init__(self, store):
        self.store = store

    # ---------------------------------------------------------------- config
    def configured(self) -> bool:
        """The gate works whenever the panel has a probe token — the worker
        pulls the urgent queue over HTTPS (the only open path)."""
        return bool(str(self.store.data["settings"].get("probe_token") or "").strip())

    def available(self) -> bool:
        return self.configured()

    def configured_url(self) -> str:
        return "urgent-queue via panel API (ir worker pulls over HTTPS)"

    def worker_last_seen_age(self) -> float | None:
        ls = self.store.data.get("worker_last_seen") or {}
        ts = ls.get("ts")
        try:
            return max(0.0, time.time() - float(ts)) if ts else None
        except Exception:
            return None

    def worker_online(self) -> bool:
        age = self.worker_last_seen_age()
        return age is not None and age < 180.0  # urgent pull every ~7s, sweeps every 20min

    def _disk_urgent_results(self) -> dict[str, Any]:
        """Best-effort disk read of mirrored urgent answers (cross-process)."""
        try:
            with open(self.store.path, "r", encoding="utf-8") as f:
                return json.load(f).get("ir_urgent_results") or {}
        except Exception:
            return {}

    # ---------------------------------------------------------------- calls
    async def health(self, timeout: float = 4.0) -> dict[str, Any]:
        """Worker liveness derived from the store (no direct call possible)."""
        ls = self.store.data.get("worker_last_seen") or {}
        age = self.worker_last_seen_age()
        online = self.worker_online()
        return {
            "ok": online,
            "worker": ls.get("agent") or ("ir-warp" if online else None),
            "last_seen_age_sec": round(age, 1) if age is not None else None,
            "urgent_pending": len(self.store.data.get("ir_urgent") or []),
            "error": None if online else ("worker silent %ss" % int(age) if age is not None else "worker never seen"),
        }

    def enqueue_urgent(self, endpoints: list[str]) -> int:
        """Push endpoints into the urgent verify queue (worker pulls within ~7s)."""
        eps = [str(e).strip() for e in (endpoints or []) if e and str(e).strip()]
        if not eps:
            return 0
        q = list(self.store.data.get("ir_urgent") or [])
        have = set(q)
        added = 0
        for ep in eps:
            if ep not in have:
                q.append(ep)
                have.add(ep)
                added += 1
        self.store.data["ir_urgent"] = q[-_URGENT_CAP:]
        self.store.save()
        return added

    async def verify_endpoints(self, endpoints: list[str], timeout_each: float = 2.6,
                               wait_s: float | None = None,
                               call_timeout: float | None = None) -> dict[str, VerifyResult]:
        """Ask the Iranian worker (via the urgent queue) to probe the given
        endpoints NOW. Returns {endpoint: {"ok": bool, "rtt_ms": float|None}};
        missing keys = no answer in time."""
        eps: list[str] = []
        for e in endpoints or []:
            s = str(e).strip()
            if s and s not in eps:
                eps.append(s)
        if not eps or not self.available():
            return {}
        now = time.monotonic()
        out: dict[str, VerifyResult] = {}
        pending: list[str] = []
        for ep in eps:
            hit = _CACHE.get(ep)
            if hit and now - hit[0] < _CACHE_TTL:
                out[ep] = hit[1]
            else:
                pending.append(ep)
        if not pending:
            return out

        # enqueue and wait for the worker's round trip (pull ~ every 7s)
        self.enqueue_urgent(pending)
        if wait_s is not None and wait_s <= 0:
            return out  # enqueue-only mode (background refresh)
        if wait_s is None:
            wait_s = min(30.0, max(9.0, timeout_each * 4 + 5.0))
        deadline = time.monotonic() + wait_s
        remaining = list(pending)
        poll = 0
        while remaining and time.monotonic() < deadline:
            await asyncio.sleep(0.7)
            poll += 1
            res_map = self.store.data.get("ir_urgent_results") or {}
            if poll % 3 == 0:
                # multi-process safety: also look at answers persisted by another
                # writer (the single bot process normally serves these in-memory)
                res_map = {**self._disk_urgent_results(), **res_map}
            for ep in list(remaining):
                res = res_map.get(ep)
                if not res:
                    continue
                try:
                    if time.time() - float(res.get("ts") or 0) > 120.0:
                        continue  # stale mirror entry
                except Exception:
                    pass
                verdict = {"ok": bool(res.get("ok")), "rtt_ms": res.get("rtt_ms"), "via": "iran"}
                out[ep] = verdict
                _CACHE[ep] = (time.monotonic(), verdict)
                remaining.remove(ep)
        for ep in remaining:
            logger.info("iran gate: no answer for %s within %.1fs", ep, wait_s)
        return out

    async def verify_one(self, endpoint: str, timeout_each: float = 2.6) -> VerifyResult | None:
        res = await self.verify_endpoints([endpoint], timeout_each=timeout_each)
        return res.get(endpoint)
