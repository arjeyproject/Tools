"""aiohttp API surface:

  POST /api/v1/agent/push   — Iran Push Agent writes scanned endpoints
                              (X-Agent-Token header, constant-time compare)
  GET  /api/v1/status       — pools / last scan (no secrets)
  GET  /api/v1/configs      — one-click HTTP delivery (same engine as Telegram)
                              ?mode=mixed|v4|v6&count=6 with X-API-Token header
"""
from __future__ import annotations

import hmac
import json
import time

from aiohttp import web

from .config import Settings
from .db import Database
from .log import setup_logging
from .scanner import Scanner
from .selector import Selector

log = setup_logging()


def _json_error(status: int, message: str) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


class WebApi:
    def __init__(self, db: Database, settings: Settings, scanner: Scanner,
                 selector: Selector) -> None:
        self.db = db
        self.s = settings
        self.scanner = scanner
        self.selector = selector
        self.runner: web.AppRunner | None = None

    def _build_app(self) -> web.Application:
        app = web.Application(client_max_size=2 * 1024 * 1024)
        app.router.add_post("/api/v1/agent/push", self.handle_agent_push)
        app.router.add_get("/api/v1/status", self.handle_status)
        app.router.add_get("/api/v1/configs", self.handle_configs)
        app.router.add_get("/api/v1/accounts", self.handle_accounts)
        app.router.add_get("/api/v1/cleanips", self.handle_cleanips)
        app.router.add_post("/api/v1/agent/gatepush", self.handle_gate_push)
        app.router.add_get("/healthz", self.handle_healthz)
        return app

    async def start(self) -> None:
        app = self._build_app()
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, self.s.api_host, self.s.api_port)
        await site.start()
        log.info("WebAPI listening on %s:%d", self.s.api_host, self.s.api_port)

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

    # ---------------------------------------------------------------- guards
    def _check_agent_token(self, request: web.Request) -> bool:
        expected = self.s.api_agent_token
        got = request.headers.get("X-Agent-Token", "")
        if not expected or not got:
            return False
        return hmac.compare_digest(expected.encode(), got.encode())

    def _check_user_token(self, request: web.Request) -> bool:
        expected = self.s.api_user_token
        if not expected:
            return True  # user API opt-in; empty token = open (bind localhost!)
        got = request.headers.get("X-API-Token", "")
        return hmac.compare_digest(expected.encode(), got.encode())

    # --------------------------------------------------------------- handlers
    async def handle_agent_push(self, request: web.Request) -> web.Response:
        if not self._check_agent_token(request):
            return _json_error(401, "invalid agent token")
        try:
            payload = await request.json()
        except (json.JSONDecodeError, Exception):  # noqa: BLE001
            return _json_error(400, "invalid json")
        family = str(payload.get("family", ""))
        rows = payload.get("results") or []
        if family not in ("v4", "v6") or not isinstance(rows, list):
            return _json_error(400, "family must be v4|v6 and results must be a list")
        if len(rows) > 2000:
            return _json_error(413, "too many results in one push")
        accepted = await self.scanner.accept_agent_results(family, rows)
        pool = await self.db.active_count(family)
        log.info("Agent push %s: accepted=%d/%d active_pool=%d",
                 family, accepted, len(rows), pool)
        return web.json_response({"ok": True, "accepted": accepted, "pool": pool})

    async def handle_status(self, request: web.Request) -> web.Response:
        p4 = await self.db.active_count("v4")
        p6 = await self.db.active_count("v6")
        ready = await self.db.pool_ready_count()
        now = time.time()
        async def last(key: str) -> float:
            try:
                return now - float(await self.db.meta_get(key, "0") or 0)
            except ValueError:
                return -1.0
        return web.json_response({
            "ok": True,
            "pool_v4": p4,
            "pool_v6": p6,
            "accounts_ready": ready,
            "ipv6_support": self.scanner.ipv6_ok,
            "seconds_since_scan_v4": round(await last("last_scan_v4")),
            "seconds_since_scan_v6": round(await last("last_scan_v6")),
            "seconds_since_agent_v4": round(await last("last_agent_v4")),
            "seconds_since_agent_v6": round(await last("last_agent_v6")),
            "avg_rtt_v4": await self.db.active_avg_rtt("v4"),
            "avg_rtt_v6": await self.db.active_avg_rtt("v6"),
        })

    async def handle_configs(self, request: web.Request) -> web.Response:
        if not self._check_user_token(request):
            return _json_error(401, "invalid api token")
        mode = request.query.get("mode", "mixed")
        if mode not in ("mixed", "v4", "v6"):
            return _json_error(400, "mode must be mixed|v4|v6")
        t0 = time.perf_counter()
        try:
            cs = await self.selector.build_set(mode=mode)
        except RuntimeError as exc:
            return _json_error(503, str(exc))
        elapsed_ms = (time.perf_counter() - t0) * 1000
        return web.json_response({
            "ok": True,
            "mode": cs.mode,
            "build_ms": round(elapsed_ms, 1),
            "configs": [
                {"uri": c.uri, "family": c.family, "endpoint": f"{c.host}:{c.port}",
                 "rtt_ms": c.rtt} for c in cs.items
            ],
            "meta": {
                "pool_v4": cs.pool_v4, "pool_v6": cs.pool_v6,
                "last_scan_v4": cs.last_scan_v4, "last_scan_v6": cs.last_scan_v6,
                "avg_rtt_v4": cs.avg_rtt_v4, "avg_rtt_v6": cs.avg_rtt_v6,
                "notes": cs.notes,
            },
        })

    async def handle_accounts(self, request: web.Request) -> web.Response:
        """Lease REAL registered WARP accounts to a trusted consumer (the
        panelcf bot). Accounts are atomically consumed FIFO from the pool —
        the same contract as the selftest path — and the pool worker refills
        automatically. Requires X-Agent-Token; served on the internal bridge
        address only."""
        if not self._check_agent_token(request):
            return _json_error(401, "invalid agent token")
        try:
            count = int(request.query.get("count", "1"))
        except ValueError:
            return _json_error(400, "count must be an integer")
        count = max(1, min(count, 10))
        ready = await self.db.pool_ready_count()
        if ready < 1:
            return _json_error(503, "account pool empty — worker refilling, retry shortly")
        accounts = await self.db.take_accounts(min(count, ready))
        out = []
        for a in accounts:
            try:
                reserved = [int(x) for x in str(a["reserved"]).split(",") if x.strip()]
            except ValueError:
                reserved = list(a["reserved_raw"]) or [0, 0, 0]
            out.append({
                "private_key": a["private_key"],
                "public_key": a["public_key"],
                "peer_pubkey": a["peer_pubkey"],
                "reserved": reserved,
                "reserved_raw": a["reserved_raw"],
                "addr_v4": a["addr_v4"],
                "addr_v6": a["addr_v6"],
            })
        left = await self.db.pool_ready_count()
        log.info("Account lease: %d handed out, %d ready left", len(out), left)
        return web.json_response({
            "ok": True, "count": len(out), "ready_left": left, "accounts": out,
        })

    async def handle_cleanips(self, request: web.Request) -> web.Response:
        """Ranked clean-IP pool (best ping first) for trusted consumers:
        the panelcf delivery engine and the gate agent's hourly health pass.
        X-Agent-Token guarded; internal bridge only."""
        if not self._check_agent_token(request):
            return _json_error(401, "invalid agent token")
        try:
            n = max(1, min(int(request.query.get("count", "25")), 100))
        except ValueError:
            return _json_error(400, "count must be an integer")
        now = time.time()
        out = {}
        for fam in ("v4", "v6"):
            rows = await self.db.get_top_active(fam, n)
            out[fam] = [{
                "host": r["host"], "port": r["port"],
                "avg_rtt": r["avg_rtt"], "jitter": r["jitter"], "loss": r["loss"],
                "score": round(r["score"], 1),
                "age_h": round((now - r["seen_at"]) / 3600.0, 1),
                "source": r["source"],
            } for r in rows]
        return web.json_response({
            "ok": True, "v4": out["v4"], "v6": out["v6"],
            "counts": {"v4": len(out["v4"]), "v6": len(out["v6"])},
            "keep_top": self.s.keep_top,
            "last_agent_push": await self.db.meta_get("last_agent_push", 0),
        })

    async def handle_gate_push(self, request: web.Request) -> web.Response:
        """Iran gate agent results (via the panelcf /gate HMAC proxy):
          mode=health — full pool re-probe from Iran: dead endpoints are
                        deleted, healthy ones re-scored (seen_at refreshed);
          mode=daily  — fresh handshake-verified clean IPs: upsert + immediate
                        atomic swap into the ranked pool (top keep_top).
        Payload: {"mode": "health"|"daily",
                  "families": {"v4": [rows], "v6": [rows]}}
        health rows carry ok=true|false; daily rows are all clean."""
        if not self._check_agent_token(request):
            return _json_error(401, "invalid agent token")
        try:
            payload = await request.json()
        except (json.JSONDecodeError, Exception):  # noqa: BLE001
            return _json_error(400, "invalid json")
        mode = str(payload.get("mode", "daily"))
        if mode not in ("health", "daily"):
            return _json_error(400, "mode must be health|daily")
        fams = payload.get("families") or {}
        if not isinstance(fams, dict):
            return _json_error(400, "families must be an object")
        out: dict = {"ok": True, "mode": mode}
        for fam in ("v4", "v6"):
            rows = fams.get(fam) or []
            if not isinstance(rows, list) or not rows:
                continue
            if len(rows) > 2000:
                return _json_error(413, "too many rows in one push")
            if mode == "health":
                kept, kicked = await self.db.health_apply(fam, rows)
                out[fam] = {"kept": kept, "kicked": kicked,
                            "pool": await self.db.active_count(fam)}
                log.info("Gate health %s: kept=%d kicked=%d pool=%d",
                         fam, kept, kicked, out[fam]["pool"])
            else:
                n = await self.scanner.accept_agent_results(fam, rows, direct=True)
                out[fam] = {"accepted": n, "pool": await self.db.active_count(fam)}
                log.info("Gate daily %s: accepted=%d pool=%d",
                         fam, n, out[fam]["pool"])
        await self.db.meta_set("last_agent_push", str(time.time()))
        return web.json_response(out)

    async def handle_healthz(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True})
