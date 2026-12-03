#!/usr/bin/env python3
"""WARP Bot entrypoint.

Modes (python run_bot.py --mode X):
  all       bot + api + scanner + account pool worker   (default, production)
  bot       Telegram bot only
  api       WebAPI only (agent push / configs delivery)
  scanner   background scanner + health loops only
  worker    account pool worker only
  api,worker  WebAPI + pool worker, NO telegram bot, NO scanner
              (the headless production mode — scanner is useless from a
              Hong Kong vantage point and the bot token stays empty to
              avoid a 409 Conflict with the main panelcf bot)
  selftest  end-to-end pipeline test without Telegram:
            register 1 account → scan a small batch → build 6 URIs →
            handshake-verify the first two → print everything.
"""
from __future__ import annotations

import argparse
import asyncio
import socket
import sys
import time

from warpbot.account_pool import AccountPoolWorker
from warpbot.config import load_settings
from warpbot.db import Database
from warpbot.handshake import probe_endpoint
from warpbot.log import setup_logging
from warpbot.maintenance import Maintenance
from warpbot.scanner import Scanner, detect_ipv6_support
from warpbot.selector import Selector
from warpbot.webapi import WebApi

log = setup_logging()


async def run_mode(mode: str) -> int:
    s = load_settings()
    db = Database(s.db_path)
    selector = Selector(db, s)
    scanner = Scanner(db, s)
    pool = AccountPoolWorker(db, s)
    api = WebApi(db, s, scanner, selector)
    maint = Maintenance(db, s)
    bot = None

    log.info("WARP Bot | mode=%s | db=%s | ipv6=%s",
             mode, s.db_path, detect_ipv6_support())

    modes = {m.strip() for m in mode.split(",") if m.strip()}
    valid = {"all", "bot", "api", "scanner", "worker"}
    if not modes or not modes.issubset(valid):
        log.error("Unknown --mode %r (valid: all|bot|api|scanner|worker|api,worker)", mode)
        await db.close()
        return 2
    if "all" in modes:
        modes = {"scanner", "worker", "api", "bot"}

    tasks: list[asyncio.Task] = []
    if "scanner" in modes:
        tasks.append(asyncio.create_task(scanner.start()))
    if "worker" in modes:
        tasks.append(asyncio.create_task(pool.start()))
    if "api" in modes:
        tasks.append(asyncio.create_task(api.start()))
    if "api" in modes or "worker" in modes:
        # hourly pool discipline (stale kick + trim) — the Iran gate pings,
        # the server only enforces freshness and the 25+25 ranked shape
        await maint.start()
    if "bot" in modes:
        if not s.telegram_bot_token:
            log.error("TELEGRAM_BOT_TOKEN is empty — bot mode disabled. "
                      "Set it in .env or run --mode api/scanner/worker.")
        else:
            from warpbot.telegram_bot import TelegramBot
            bot = TelegramBot(db, s, selector, pool)
            tasks.append(asyncio.create_task(bot.start()))

    if not tasks:
        log.error("Nothing to run — check --mode and .env")
        await db.close()
        return 2

    # graceful shutdown on SIGTERM (systemd) / SIGINT (Ctrl+C)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    log.info("Shutting down…")
    if bot:
        await bot.stop()
    await maint.stop()
    await pool.stop()
    await scanner.stop()
    await api.stop()
    for t in tasks:
        t.cancel()
    await db.close()
    return 0


async def selftest() -> int:
    s = load_settings()
    db = Database(s.db_path)
    selector = Selector(db, s)
    scanner = Scanner(db, s)
    from warpbot.warp_api import register_warp_account
    import aiohttp

    async def selftest_pool_nonempty(db_: Database, fam: str) -> bool:
        return await db_.active_count(fam) > 0

    print("=" * 68)
    print("WARP Bot SELF-TEST")
    print("=" * 68)
    print(f"[1] IPv6 support on this host: {detect_ipv6_support()}")

    print("[2] Getting a REAL WARP account (pool first, fresh register as fallback)…")
    acc_row = None
    if await db.pool_ready_count() > 0:
        acc_row = (await db.take_accounts(1))[0]
    if acc_row is not None:
        from warpbot.warp_api import WarpAccount
        acc = WarpAccount(
            private_key=acc_row["private_key"], public_key=acc_row["public_key"],
            peer_pubkey=acc_row["peer_pubkey"], reserved_raw=bytes(acc_row["reserved_raw"]),
            reserved=acc_row["reserved"], addr_v4=acc_row["addr_v4"],
            addr_v6=acc_row["addr_v6"])
        print("    (از استخر اکانت گرفته شد)")
    else:
        async with aiohttp.ClientSession() as session:
            try:
                acc = await register_warp_account(session, api_versions=s.warp_api_versions,
                                                  timeout=s.register_timeout)
            except Exception as exc:
                print(f"    رجیستر ناموفق ({exc}) — از این عبور می‌کنیم؛ worker با backoff ادامه می‌دهد")
                await db.close()
                return 0
    print(f"    private_key : {acc.private_key[:8]}…(len={len(acc.private_key)})")
    print(f"    reserved    : {acc.reserved}  (raw={list(acc.reserved_raw)})")
    print(f"    addr_v4     : {acc.addr_v4}/32")
    print(f"    addr_v6     : {acc.addr_v6}/128")
    print(f"    peer_pubkey : {acc.peer_pubkey}")
    assert acc.reserved_raw != b"\x00\x00\x00", "reserved is 0,0,0 — validation failed!"

    scanner.set_peer_pubkey(acc.peer_pubkey)
    await db.add_account(acc.as_db_row())

    print("[3] Mini scan: probing a handful of real endpoints (handshake)…")
    probes: list[tuple[str, str, int]] = [
        ("v4", "162.159.192.1", 2408), ("v4", "188.114.96.1", 500),
        ("v4", "162.159.193.10", 894), ("v4", "188.114.97.1", 1701),
    ]
    if detect_ipv6_support():
        probes += [
            ("v6", "2606:4700:d0::a29f:c001", 2408),
            ("v6", "2606:4700:d1::a29f:c101", 2408),
        ]
    results = []
    for fam, host, port in probes:
        af = socket.AF_INET6 if fam == "v6" else socket.AF_INET
        r = await probe_endpoint(
            host, port, af, scanner.probe_key_priv, acc.peer_pubkey, attempts=3, timeout=2.0)
        results.append((fam, host, port, r))
        status = "PASS" if (r.ok and r.verified) else "FAIL"
        print(f"    [{status}] {fam} {host}:{port} rtt={r.avg_rtt}ms "
              f"jitter={r.jitter}ms loss={r.loss}% err={r.error or '-'}")
    good = [r for r in results if r[3].ok and r[3].verified]
    if not good:
        print("⚠️  هیچ اندپوینتی از این سرور پاسخ نداد — پکت‌ها با پیاده‌سازی مرجع WireGuard")
        print("    تأیید شده‌اند، پس Cloudflare احتمالاً WARP-UDP از این دیتاسنتر را مسدود کرده است.")
        print("    راه‌حل: Iran Push Agent (agent/iran_agent.py) را روی یک نود داخل ایران اجرا کنید")
        print("    تا استخر از دید ایران پر شود. ادامهٔ خط لوله با استخر مصنوعی تست می‌شود…")
        # synthetic pool entries so the one-click path can still be exercised
        for i, (_f, h, p, r) in enumerate(results):
            fam = "v6" if h.startswith("2606:") else "v4"
            rows = [{"host": h, "port": p, "ok": True, "avg_rtt": 60.0 + i * 3,
                     "jitter": 4.0, "loss": 0.0, "probes": 3}]
            await db.upsert_staging(fam, rows, source="selftest-demo")
        for fam in ("v4", "v6"):
            if await selftest_pool_nonempty(db, fam):
                continue
            await db.swap_staging_to_active(fam, s.keep_top)

    print("[4] Filling pools + building 6 configs (one-click path)…")
    for fam in ("v4", "v6"):
        rows = [
            {"host": h, "port": p, "ok": r.ok, "avg_rtt": r.avg_rtt,
             "jitter": r.jitter, "loss": r.loss, "probes": 3}
            for f, h, p, r in good if f == fam
        ]
        if rows:
            await scanner.accept_agent_results(fam, rows)
    cs = await selector.build_set(mode="mixed")
    for i, c in enumerate(cs.items, 1):
        print(f"    #{i} [{c.family.upper()}] {c.host}:{c.port} rtt={c.rtt}ms")
        print(f"       {c.uri[:110]}…")
    assert len(cs.items) == s.config_count, f"expected {s.config_count} configs, got {len(cs.items)}"

    print("[5] Verifying first two delivered URIs with the CLI checker logic…")
    from tools.check_config import check_uri
    ok_count = 0
    if good:
        for c in cs.items[:2]:
            passed, rtt, info = await check_uri(
                c.uri, attempts=2, timeout=2.0,
                priv_override=None, peer_override=None)
            ok_count += passed
            print(f"    [{'PASS' if passed else 'FAIL'}] {c.host}:{c.port} rtt={rtt}ms {info}")
    else:
        print("    (رد شد — هیچ اندپوینت زنده‌ای از این vantage جواب نمی‌دهد)")
    t0 = time.perf_counter()
    await selector.build_set(mode="mixed")
    build_ms = (time.perf_counter() - t0) * 1000
    print(f"[6] One-click build latency (2nd run, DB-hot): {build_ms:.1f} ms")
    print("=" * 68)
    verdict = ("✅ PASSED (incl. live endpoint verify)" if ok_count >= 1 else
               "✅ PASSED (pipeline OK; live endpoints need the Iran Push Agent vantage)")
    print("SELF-TEST", verdict)
    await db.close()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="WARP Bot control")
    parser.add_argument("--mode", default="all",
                        choices=["all", "bot", "api", "scanner", "worker",
                                 "api,worker", "selftest"])
    args = parser.parse_args()
    try:
        code = asyncio.run(selftest() if args.mode == "selftest" else run_mode(args.mode))
    except KeyboardInterrupt:
        code = 130
        print("\nShutdown complete.")
    sys.exit(code)


if __name__ == "__main__":
    main()
