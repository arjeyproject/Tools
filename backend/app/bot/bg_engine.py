from __future__ import annotations

import asyncio
import ipaddress
import logging
import random
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from app.bot.operator_scanner import (
    FALLBACK_EDGE_IPS,
    SILENCE_PROVEN_IPS,
    FALLBACK_EDGE_IPV6,
    IRAN_TIER1_DNS,
    IRAN_TIER2_DNS,
    check_vps_ipv6_capable,
    fetch_github_cidr_ranges,
    fetch_live_https_ip_feeds,
    is_restricted_1034_ip,
    resolve_doh_records,
    run_turbo_funnel_scan,
    sample_operator_range_ips,
)
from app.bot.warp_builder import (
    BUILTIN_V4_ENDPOINTS,
    BUILTIN_V6_ENDPOINTS,
    OFFICIAL_WARP_IPV6_ENDPOINTS,
    OFFICIAL_WARP_PEER_PUBKEY,
    OPERATOR_BUILTIN_ENDPOINTS,
    format_endpoint_hostport,
    generate_x25519_keypair,
    operator_candidates,
    register_real_warp_device,
    split_endpoint,
)
from app.bot.wg_handshake import probe_real_warp_handshake
from app.bot import warpscout

logger = logging.getLogger(__name__)

# BUGFIX (RUF006): keep strong references to fire-and-forget tasks so the
# event loop cannot garbage-collect a running scan mid-flight.
_BG_TASKS: set[asyncio.Task] = set()


def _spawn_task(coro, name: str | None = None) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task

WARP_V4_PREFIXES = [
    # warp-scout subnet matrix: Cloudflare WARP anycast ranges (README "Подбор
    # точки входа"). V8.0 — the 8.34.x / 8.39.x families are RETIRED: they
    # answered the HK scanner but are dead for Iranian operators behind DPI.
    "162.159.192", "162.159.193", "162.159.195",
    "8.6.112", "8.35.211", "8.47.69",
    "188.114.96", "188.114.97", "188.114.98", "188.114.99",
]
WARP_UDP_PORTS = [
    # warp-scout documented WARP port list
    500, 854, 859, 864, 878, 880, 890, 891, 894, 903, 908, 928, 934, 939, 942,
    943, 945, 946, 955, 968, 987, 988, 1002, 1010, 1014, 1018, 1070, 1074, 1180,
    1387, 1701, 2408, 2506, 3138, 3476, 3581, 3854, 4177, 4198, 4233, 4500,
    5279, 5956, 7103, 7152, 7156, 7281, 7559, 8319, 8742, 8854, 8886,
]


def generate_warp_v4_candidates(count: int = 120) -> list[tuple[str, int]]:
    """
    WarpScout stratified sampling: every (subnet x port) pair gets its own share of the
    budget so the scan never collapses into one subnet. Octets 1..10 only — behavioral
    difference inside a /24 is nil and the scan is 25x shorter (warp-scout EndpointPool).
    """
    count = max(8, min(count, 4000))
    pairs = [(s, p) for s in WARP_V4_PREFIXES for p in WARP_UDP_PORTS]
    per_pair = count / len(pairs)
    candidates: list[tuple[str, int]] = []
    # stratum 1: guaranteed share per subnet for the top carrier ports
    core_ports = {2408, 854, 908, 500, 4500, 1074}
    for s in WARP_V4_PREFIXES:
        for p in sorted(core_ports)[:4]:
            candidates.append((f"{s}.1", p))
    # stratum 2: spread the rest of the budget evenly across the matrix
    random.shuffle(pairs)
    idx = 0
    while len(candidates) < count:
        subnet, port = pairs[idx % len(pairs)]
        octet = 1 + ((idx // len(pairs)) * (2 if per_pair >= 2 else 1) + random.randint(0, 1)) % 10
        cand = (f"{subnet}.{octet}", port)
        if cand not in candidates:
            candidates.append(cand)
        idx += 1
        if idx > count * 8:
            break
    return candidates[:count]


ProgressCallback = Callable[[int, str], Awaitable[None]]


# V8.0 — banned relay families: HK-scanner-only endpoints that never worked
# for real Iranian users. Banned from every pool, on load and on every merge.
_BANNED_V4_PREFIXES = ("8.34.", "8.39.")


def _ep_banned(endpoint: Any) -> bool:
    ep = str(endpoint or "").strip().strip("[]")
    return ep.startswith(_BANNED_V4_PREFIXES)


def _num_or_inf(v: Any) -> float:
    try:
        f = float(v)
        return f if f > 0 else 9e9
    except Exception:
        return 9e9


def _valid_endpoint(ep: Any) -> bool:
    """V6.0 regex + range validation — a pool entry whose endpoint is not a
    well-formed IP:Port / [v6]:Port can never reach a user config."""
    from app.bot.warp_builder import is_valid_endpoint
    return is_valid_endpoint(str(ep or ""))


def _rank_pooled(x: dict[str, Any]):
    """V6.0 global pool ranking — Iran-verified scanner endpoints first.

    The Iranian worker's contract ("only endpoints that answer from Iran end
    up flagged ir_ok and float to the top of every user config") is restored:

    1. Iran-verified entries (real probe from an Iranian vantage point), by Iran rtt
    2. admin-pinned / manual entries that have NOT failed feedback tests
    3. builtin official endpoints (engage anycast) — now the FALLBACK, not the
       leader: they are never probed from Iran, so they must not outrank
       endpoints that Iran just verified
    4. everything else, by server-side tunnel ping / latency
    """
    enabled = x.get("enabled", True)
    pinned = bool(x.get("pinned")) or bool(x.get("manual"))
    builtin = bool(x.get("builtin"))
    ir_ok = bool(x.get("ir_ok"))
    ir_rtt = _num_or_inf(x.get("ir_rtt"))
    if x.get("source") == "warpscout":
        ping = _num_or_inf(x.get("tun_ping_ms"))
    else:
        ping = _num_or_inf(x.get("latency_ms"))
    fails = int(x.get("ir_fails") or 0)
    trust = bool(x.get("tunnel"))  # verified with a full warpscout tunnel from Iran
    # V4.9.1: in-tunnel packet loss dominates latency — a 20ms endpoint with
    # 40% loss is far worse than an 80ms one with 0% loss (Iran bench data).
    loss = float(x.get("loss_pct") or 0)
    if not enabled:
        tier = 4
    elif ir_ok and ir_rtt < 9e8:
        tier = 0   # V6.0: scanner/Iran-verified endpoints lead delivery
    elif pinned and fails < 2:
        tier = 1
    elif builtin:
        tier = 2   # V6.0: official engage anycast = safe fallback
    else:
        tier = 3
    # an Iran-verified rtt is as real a latency signal as the server-side ping
    ping_eff = min(ping, ir_rtt) + (loss * 1000.0 if loss > 0 else 0.0)
    return (tier, 0 if trust else 1, ir_rtt if tier == 0 else 0, ping_eff, fails)


def _op_votes(entry: dict[str, Any], op: str) -> tuple[int, int]:
    """Per-network feedback tallies stored on a pool entry (V6.3)."""
    v = (entry.get("op_votes") or {}).get(op) or {}
    try:
        ok_n = int(v.get("ok") or 0)
    except Exception:
        ok_n = 0
    try:
        bad_n = int(v.get("bad") or 0)
    except Exception:
        bad_n = 0
    return ok_n, bad_n


# V6.3 cold-start affinity: the engage anycast family (162.159.192.0/22) is
# field-degraded on these networks. Until that operator's users vote an
# engage relay OK, scanned engage entries sink BELOW the operator's proven
# built-in relays (188.114.x family) in pick_operator_endpoint.
_COLD_DEGRADED_PREFIXES: dict[str, tuple[str, ...]] = {
    "mtn": ("162.159.192.", "162.159.193.", "162.159.194.", "162.159.195."),
}


async def _handshake_probe_multi(host: str, port: int, priv: str, peer: str, reserved: list[int] | None, attempts: int = 2) -> tuple[bool, float | None]:
    """WarpScout probe discipline: the first datagram on lossy paths is regularly lost,
    so each endpoint gets `attempts` handshake initiations before being marked dead.

    V4.6 fix (verified live): Cloudflare WARP silently DROPS initiations that carry the
    client_id in the reserved header bytes but answers reserved=[0,0,0] with a proper
    type-2 response — so probes always use zeros regardless of the device keys."""
    reserved = [0, 0, 0]
    ok, rtt = await probe_real_warp_handshake(host, port, priv, peer, reserved=reserved, timeout_sec=1.4)
    if ok:
        return ok, rtt
    for _ in range(max(0, attempts - 1)):
        await asyncio.sleep(0.45)
        ok, rtt = await probe_real_warp_handshake(host, port, priv, peer, reserved=reserved, timeout_sec=1.4)
        if ok:
            return ok, rtt
    return False, None


async def _fallback_tcp_rtt(host: str, timeout_sec: float = 1.6) -> tuple[bool, float | None]:
    writer = None
    try:
        t0 = time.perf_counter()
        _, writer = await asyncio.wait_for(asyncio.open_connection(host.strip("[]"), 443), timeout=timeout_sec)
        return True, round((time.perf_counter() - t0) * 1000.0, 1)
    except Exception:
        return False, None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


class BackgroundScannerEngine:
    def __init__(self, store):
        self.store = store
        self._loop_task: asyncio.Task | None = None
        self._scan_lock = asyncio.Lock()
        self.is_scanning: bool = False
        self.current_stage: str = "idle"
        self.stage_label: str = "آماده"
        self.progress_pct: int = 0
        self.last_scan_at: str | None = None
        self.scan_started_ts: float = 0.0
        self.live_stats: dict[str, Any] = {
            "probed": 0, "found_v4": 0, "found_v6": 0,
            "best_ping_ms": 0, "peak_dl_mbps": 0, "peak_ul_mbps": 0,
            "elapsed_sec": 0,
            "steps": {
                "github": "pending", "mci": "pending", "mtn": "pending",
                "mkh": "pending", "warp": "pending",
            },
        }
        self._purge_restricted_ips()
        # V8.0 one-time purge: retire the dead 8.34/8.39 scanner relays from
        # every pool (the scan data behind the "8.34.x.x on 2408" bug report).
        self._purge_banned_endpoints()
        # V6.1 one-time repair: the old pipeline probed IPv6 endpoints from
        # IPv4-only hosts, quarantining every v6 entry (ir_fails 3-4). Undo it.
        if not self.store.data["settings"].get("v61_v6_unquarantine_done"):
            fixed = 0
            for key in ("manual_warp_v6_pool", "warp_v6_pool"):
                for e in self.store.data.get(key, []):
                    if int(e.get("ir_fails") or 0) >= 3:
                        e["ir_fails"] = 0
                        e["ir_ok"] = None
                        e["enabled"] = True
                        fixed += 1
            self.store.data["settings"]["v61_v6_unquarantine_done"] = True
            if fixed:
                self.store.save()
            logger.info("V6.1 v6 unquarantine: %d endpoints restored", fixed)
        # V6.1: keep the v6 pool non-empty — official engage AAAA relays as the
        # alternative-path baseline (no scan host has v6 egress; the phone is
        # the judge via the ❌ feedback button, and virtual builtin entries back
        # delivery even if this pool is emptied again).
        if not self.store.data.get("warp_v6_pool"):
            now = datetime.now(timezone.utc)
            self.store.data["warp_v6_pool"] = [
                {"endpoint": ep, "ip_version": 6, "enabled": True,
                 "source": "official", "tested_at": now.isoformat()}
                for ep in BUILTIN_V6_ENDPOINTS
            ]
            self.store.save()
            logger.info("V6.1 seeded %d official IPv6 endpoints", len(BUILTIN_V6_ENDPOINTS))

    async def kick_admin_scan(self, trigger: str = "admin_btn") -> dict[str, Any]:
        """Fire-and-forget scan kickoff for the admin panel button."""
        if self.is_scanning or self._scan_lock.locked():
            return {"ok": False, "status": "already_running", "telemetry": self.get_scanner_telemetry()}

        async def _run() -> None:
            try:
                await self.run_warpscout_scan_cycle(trigger=trigger)
            except Exception:
                logger.exception("admin-kick scan error")

        _spawn_task(_run(), name="admin_scan_kick")
        return {"ok": True, "status": "started", "telemetry": self.get_scanner_telemetry()}

    def _purge_banned_endpoints(self) -> int:
        """V8.0 — drop every 8.34.x.x / 8.39.x.x relay from all WARP pools."""
        removed = 0
        for key in ("warp_v4_pool", "warp_v6_pool", "warp_wg_pool",
                    "manual_warp_v4_pool", "manual_warp_v6_pool"):
            pool = self.store.data.get(key, [])
            keep = [e for e in pool if not _ep_banned(e.get("endpoint"))]
            if len(keep) != len(pool):
                removed += len(pool) - len(keep)
                self.store.data[key] = keep
        if removed:
            self.store.save()
            logger.info("V8.0 purge: %d banned 8.34/8.39 endpoints removed", removed)
        return removed

    def _purge_restricted_ips(self) -> None:
        changed = False
        self.store.data.setdefault("operator_v6_pools", {"mci": [], "mtn": [], "mkh": []})
        for op in ("mci", "mtn", "mkh"):
            self.store.data["operator_v6_pools"].setdefault(op, [])
            old = self.store.data.get("operator_pools", {}).get(op, [])
            cleaned = [x for x in old if not is_restricted_1034_ip(x.get("ip", "")) and x.get("source") not in ("cidr_scan", "ircf_range", "vfarid_api")]
            if len(cleaned) != len(old):
                self.store.data["operator_pools"][op] = cleaned
                changed = True
        for panel in self.store.data.get("panels", {}).values():
            if is_restricted_1034_ip(panel.get("clean_ip", "")):
                op = panel.get("operator", "mci")
                panel["clean_ip"] = FALLBACK_EDGE_IPS.get(op, ["104.16.132.229"])[0]
                changed = True
        if changed:
            self.store.save()

    def start(self) -> None:
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._scheduler_loop(), name="autovless_bg_v36")

    async def stop(self) -> None:
        for t in (self._loop_task,):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass

    def get_scanner_telemetry(self) -> dict[str, Any]:
        elapsed = round(time.time() - self.scan_started_ts, 1) if (self.is_scanning and self.scan_started_ts) else self.live_stats.get("elapsed_sec", 0)
        return {
            "is_scanning": self.is_scanning,
            "stage": self.current_stage,
            "stage_label": self.stage_label,
            "progress_pct": self.progress_pct,
            "last_scan_at": self.last_scan_at,
            "elapsed_sec": elapsed,
            **self.live_stats,
        }

    async def _ensure_probe_device(self) -> dict:
        dev = self.store.data.get("warp_probe_device")
        if dev and dev.get("private_key"):
            return dev
        reg = await register_real_warp_device(timeout_sec=8.0)
        if reg.ok:
            dev = {
                "private_key": reg.private_key,
                "peer_public_key": reg.peer_public_key or OFFICIAL_WARP_PEER_PUBKEY,
                "reserved": reg.reserved or [0, 0, 0],
            }
            self.store.data["warp_probe_device"] = dev
            self.store.save()
            return dev
        priv, _ = generate_x25519_keypair()
        return {"private_key": priv, "peer_public_key": OFFICIAL_WARP_PEER_PUBKEY, "reserved": [0, 0, 0]}

    async def _scheduler_loop(self) -> None:
        await asyncio.sleep(2)
        # First run: if the WARP pool is stale/empty and warpscout is available, do a real scan right away.
        try:
            if (
                self.store.data["settings"].get("warpscout_enabled", True)
                and warpscout.available()
                and not self.store.data.get("warp_v4_pool")
                and not self.is_scanning
            ):
                await self.run_warpscout_scan_cycle(trigger="startup")
        except Exception as exc:
            logger.exception("warpscout startup scan error: %s", exc)
        while True:
            try:
                if self.store.data["settings"].get("auto_scan_enabled", True) and not self.is_scanning:
                    await self.run_full_cycle(trigger="auto")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("V3.6 background scan error: %s", exc)
            hours = max(1, int(self.store.data["settings"].get("auto_scan_interval_hours", 12)))
            await asyncio.sleep(hours * 3600)

    async def run_warp_only_scan(self, on_progress: ProgressCallback | None = None) -> dict[str, Any]:
        if self._scan_lock.locked():
            return {"status": "already_running"}
        # V4.4: prefer the real WarpScout engine (multi-protocol, tunnel-verified).
        if warpscout.available() and self.store.data["settings"].get("warpscout_enabled", True):
            return await self.run_warpscout_scan_cycle(
                trigger="admin_live", do_v4=True, do_v6=True, do_wg=False, on_progress=on_progress,
            )

        async def _rep(pct: int, msg: str) -> None:
            self.progress_pct = pct
            self.stage_label = msg
            if on_progress:
                try:
                    await on_progress(pct, msg)
                except Exception:
                    pass

        async with self._scan_lock:
            self.is_scanning = True
            self.scan_started_ts = time.time()
            self.current_stage = "warp_udp"
            try:
                await _rep(15, "آماده‌سازی کلید تست WireGuard / WARP...")
                probe_dev = await self._ensure_probe_device()
                has_v6 = await check_vps_ipv6_capable()
                now = datetime.now(timezone.utc)
                sem = asyncio.Semaphore(48)
                scan_count = int(self.store.data["settings"].get("wg_scan_count", 120))
                v4_cands = generate_warp_v4_candidates(scan_count)

                async def _test_pair(host: str, port: int, version: int):
                    async with sem:
                        ok, rtt = await _handshake_probe_multi(
                            host, port, probe_dev["private_key"], probe_dev["peer_public_key"],
                            probe_dev["reserved"], attempts=2,
                        )
                        if not ok or rtt is None:
                            return None
                        return {
                            "endpoint": f"[{host}]:{port}" if version == 6 else f"{host}:{port}",
                            "ip_version": version, "latency_ms": rtt, "tested_at": now.isoformat(),
                        }

                await _rep(45, f"اسکن Handshake واقعی روی {len(v4_cands)} رله IPv4 کلودفلر WARP...")
                v4_res = await asyncio.gather(*(_test_pair(h, p, 4) for h, p in v4_cands))
                v4_ok = sorted([x for x in v4_res if x], key=lambda x: x["latency_ms"])[:12]
                if v4_ok:
                    self.store.data["warp_v4_pool"] = v4_ok

                if has_v6:
                    await _rep(78, "در حال اسکن رله‌های IPv6 کلودفلر WARP...")
                    v6_res = await asyncio.gather(*(_test_pair(*split_endpoint(ep), 6) for ep in OFFICIAL_WARP_IPV6_ENDPOINTS))
                    v6_ok = sorted([x for x in v6_res if x], key=lambda x: x["latency_ms"])[:10]
                    if v6_ok:
                        self.store.data["warp_v6_pool"] = v6_ok
                else:
                    self.store.data["warp_v6_pool"] = [
                        {"endpoint": ep, "ip_version": 6, "latency_ms": None, "tested_at": now.isoformat()}
                        for ep in OFFICIAL_WARP_IPV6_ENDPOINTS
                    ]

                self.last_scan_at = now.isoformat()
                self.live_stats["elapsed_sec"] = round(time.time() - self.scan_started_ts, 1)
                self.store.save()
                await _rep(100, "✅ اسکن اندپوینت‌های WARP تکمیل شد!")
                return {
                    "warp_v4": len(self.store.data.get("warp_v4_pool", [])),
                    "warp_v6": len(self.store.data.get("warp_v6_pool", [])),
                }
            finally:
                self.is_scanning = False
                self.current_stage = "idle"

    async def run_full_cycle(
        self,
        trigger: str = "manual",
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        if self._scan_lock.locked():
            return {"status": "already_running"}

        async def _report(pct: int, msg: str) -> None:
            self.progress_pct = pct
            self.stage_label = msg
            self.live_stats["elapsed_sec"] = round(time.time() - self.scan_started_ts, 1)
            if on_progress:
                try:
                    await on_progress(pct, msg)
                except Exception:
                    pass

        async with self._scan_lock:
            self.is_scanning = True
            self.scan_started_ts = time.time()
            self.live_stats = {
                "probed": 0, "found_v4": 0, "found_v6": 0,
                "best_ping_ms": 0, "peak_dl_mbps": 0, "peak_ul_mbps": 0,
                "elapsed_sec": 0,
                "steps": {
                    "github": "active", "mci": "pending", "mtn": "pending",
                    "mkh": "pending", "warp": "pending",
                },
            }
            try:
                self.current_stage = "github_sync"
                await _report(8, "دریافت رنج‌های زنده IPv4 و IPv6 کلودفلر از گیت‌هاب...")
                (gh_v4, gh_v6), has_v6 = await asyncio.gather(
                    fetch_github_cidr_ranges(),
                    check_vps_ipv6_capable(),
                )
                self.live_stats["steps"]["github"] = "done"

                manual = self.store.data.get("manual_operator_ips", {})
                op_steps = [
                    ("mci", "🔵 همراه اول", 18, 38),
                    ("mtn", "🟡 ایرانسل", 42, 60),
                    ("mkh", "🟢 مخابرات", 64, 78),
                ]

                best_ping = 9999.0
                peak_dl = 0.0
                peak_ul = 0.0

                for op, op_fa, p_start, p_end in op_steps:
                    self.current_stage = f"scan_{op}"
                    self.live_stats["steps"][op] = "active"
                    await _report(p_start, f"اسکن قیف سه‌مرحله‌ای IPv4 + IPv6 برای {op_fa}...")

                    cand_v4: dict[str, str] = {}
                    cand_v6: dict[str, str] = {}
                    for mip in manual.get(op, []):
                        if not is_restricted_1034_ip(mip):
                            if ":" in mip:
                                cand_v6[mip.strip()] = "admin_manual"
                            else:
                                cand_v4[mip.strip()] = "admin_manual"

                    t1 = IRAN_TIER1_DNS.get(op, [])
                    t2 = IRAN_TIER2_DNS.get(op, [])
                    all_dom = t1 + t2
                    res_v4, res_v6, live_feeds = await asyncio.gather(
                        asyncio.gather(*(resolve_doh_records(d, "A") for d in all_dom)),
                        asyncio.gather(*(resolve_doh_records(d, "AAAA") for d in all_dom[:5])),
                        fetch_live_https_ip_feeds(op),
                    )
                    for dom, ips in zip(all_dom, res_v4):
                        for ip in ips:
                            cand_v4.setdefault(ip, dom)
                    for dom, ips6 in zip(all_dom[:5], res_v6):
                        for ip6 in ips6:
                            cand_v6.setdefault(ip6, dom)
                    for ip, src in live_feeds:
                        cand_v4.setdefault(ip, src)

                    # Sample 72 diverse /24 IPv4 + 24 IPv6 from Iran operator & GitHub ranges!
                    for r_ip, r_src, ver in sample_operator_range_ips(op, count_v4=72, count_v6=24, extra_v4_cidrs=gh_v4, extra_v6_cidrs=gh_v6):
                        if ver == 4:
                            cand_v4.setdefault(r_ip, r_src)
                        else:
                            cand_v6.setdefault(r_ip, r_src)

                    for sp in SILENCE_PROVEN_IPS:
                        cand_v4.setdefault(sp, "autovless_proven")
                    for fb in FALLBACK_EDGE_IPS.get(op, []):
                        cand_v4.setdefault(fb, "cf_edge_clean")

                    valid_v4, probed_v4 = await run_turbo_funnel_scan(cand_v4, max_trace=24, max_speed=8)
                    self.live_stats["probed"] += probed_v4
                    if valid_v4:
                        self.store.data["operator_pools"][op] = valid_v4
                        self.live_stats["found_v4"] += len(valid_v4)
                        for x in valid_v4:
                            if x.get("latency_ms") and x["latency_ms"] < best_ping:
                                best_ping = x["latency_ms"]
                            if x.get("speed_mbps", 0) > peak_dl:
                                peak_dl = x["speed_mbps"]
                            if x.get("upload_mbps", 0) > peak_ul:
                                peak_ul = x["upload_mbps"]

                    if has_v6 and cand_v6:
                        valid_v6, probed_v6 = await run_turbo_funnel_scan(cand_v6, max_trace=12, max_speed=4)
                        self.live_stats["probed"] += probed_v6
                        if valid_v6:
                            self.store.data["operator_v6_pools"][op] = valid_v6
                            self.live_stats["found_v6"] += len(valid_v6)
                    else:
                        # VPS lacks IPv6 routing -> keep DoH AAAA + curated IPv6 clean pool for Iran IPv6 users!
                        v6_items = [
                            {"ip": ip6, "port": 443, "ip_version": 6, "latency_ms": None, "colo": "CF", "source": src, "score": 65.0}
                            for ip6, src in list(cand_v6.items())[:8]
                        ]
                        if not v6_items:
                            v6_items = [
                                {"ip": ip6, "port": 443, "ip_version": 6, "latency_ms": None, "colo": "CF", "source": "cf_v6", "score": 60.0}
                                for ip6 in FALLBACK_EDGE_IPV6.get(op, [])
                            ]
                        self.store.data["operator_v6_pools"][op] = v6_items
                        self.live_stats["found_v6"] += len(v6_items)

                    self.live_stats["best_ping_ms"] = round(best_ping, 1) if best_ping < 9999 else 0
                    self.live_stats["peak_dl_mbps"] = round(peak_dl, 1)
                    self.live_stats["peak_ul_mbps"] = round(peak_ul, 1)
                    self.live_stats["steps"][op] = "done"
                    await _report(p_end, f"{op_fa} تکمیل شد ({len(valid_v4)} IPv4 سالم • اوج {round(peak_dl,1)} Mbps)")

                # WARP sweep — V4.4: delegate to the WarpScout engine when present.
                self.current_stage = "warp_udp"
                self.live_stats["steps"]["warp"] = "active"
                now = datetime.now(timezone.utc)
                if warpscout.available() and self.store.data["settings"].get("warpscout_enabled", True):
                    await _report(84, "اسکن رله‌های WARP با موتور WarpScout (پروتکل AWG، تونل واقعی)...")
                    ws_summ: dict[str, Any] = {}
                    try:
                        r4 = await warpscout.scan(
                            protocol="awg", ipv6=False, tun_ping=True, sample=2,
                            on_progress=lambda p, m: _report(min(93, 84 + int(p * 0.09)), m),
                        )
                        ws_summ["awg_v4"] = warpscout.summarize(r4)
                        if r4.get("entries"):
                            self._merge_warpscout_pool(4, r4["entries"])
                        self.live_stats["warp_v4_found"] = len(r4.get("entries") or [])
                        if has_v6:
                            r6 = await warpscout.scan(
                                protocol="awg", ipv6=True, tun_ping=False, sample=2,
                                on_progress=lambda p, m: _report(min(95, 93 + int(p * 0.02)), m),
                            )
                            ws_summ["awg_v6"] = warpscout.summarize(r6)
                            if r6.get("entries"):
                                self._merge_warpscout_pool(6, r6["entries"])
                        self.live_stats["steps"]["warp"] = "done"
                    except Exception as exc:
                        logger.exception("warpscout sweep inside full cycle failed: %s", exc)
                        self.live_stats["steps"]["warp"] = "failed"
                    # Record the WarpScout engine status for admin panels/home.
                    self.store.data["warpscout_last"] = {
                        "at": now.isoformat(), "trigger": trigger,
                        "summaries": ws_summ,
                        "best_v4": (self.store.data.get("warp_v4_pool") or [{}])[0].get("endpoint"),
                        "best_v6": (self.store.data.get("warp_v6_pool") or [{}])[0].get("endpoint"),
                        "v4_count": len(self.store.data.get("warp_v4_pool", [])),
                        "v6_count": len(self.store.data.get("warp_v6_pool", [])),
                        "engine": f"warpscout {warpscout.version() or '?'}",
                    }
                else:
                    await _report(84, "اسکن رله‌های WARP (IPv4/IPv6) با Handshake واقعی...")
                    probe_dev = await self._ensure_probe_device()
                    wsem = asyncio.Semaphore(16)

                    async def _test_pair(host: str, port: int, version: int):
                        async with wsem:
                            ok, rtt = await probe_real_warp_handshake(
                                host, port, probe_dev["private_key"], probe_dev["peer_public_key"],
                                reserved=probe_dev["reserved"], timeout_sec=1.5,
                            )
                            if not ok or rtt is None:
                                ok, rtt = await _fallback_tcp_rtt(host, timeout_sec=1.5)
                            if not ok or rtt is None:
                                return None
                            return {
                                "endpoint": f"[{host}]:{port}" if version == 6 else f"{host}:{port}",
                                "ip_version": version, "latency_ms": rtt, "tested_at": now.isoformat(),
                            }

                    w_tasks = [asyncio.gather(*(_test_pair(h, p, 4) for h, p in generate_warp_v4_candidates(30)))]
                    if has_v6:
                        w_tasks.append(asyncio.gather(*(_test_pair(*split_endpoint(ep), 6) for ep in OFFICIAL_WARP_IPV6_ENDPOINTS)))
                    w_out = await asyncio.gather(*w_tasks)
                    v4_ok = sorted([x for x in w_out[0] if x], key=lambda x: x["latency_ms"])[:18]
                    if v4_ok:
                        self.store.data["warp_v4_pool"] = v4_ok
                    if has_v6 and len(w_out) > 1:
                        v6_ok = sorted([x for x in w_out[1] if x], key=lambda x: x["latency_ms"])[:10]
                        if v6_ok:
                            self.store.data["warp_v6_pool"] = v6_ok
                    elif not self.store.data.get("warp_v6_pool"):
                        self.store.data["warp_v6_pool"] = [
                            {"endpoint": ep, "ip_version": 6, "latency_ms": None, "tested_at": now.isoformat()}
                            for ep in OFFICIAL_WARP_IPV6_ENDPOINTS
                        ]
                    self.live_stats["steps"]["warp"] = "done"

                self.last_scan_at = now.isoformat()
                self.live_stats["elapsed_sec"] = round(time.time() - self.scan_started_ts, 1)
                self.store.save()
                await _report(100, f"✅ اسکن در {self.live_stats['elapsed_sec']} ثانیه کامل شد!")
                return {
                    "mci": len(self.store.data["operator_pools"].get("mci", [])),
                    "mtn": len(self.store.data["operator_pools"].get("mtn", [])),
                    "mkh": len(self.store.data["operator_pools"].get("mkh", [])),
                    "v6_total": self.live_stats["found_v6"],
                    "warp_v4": len(self.store.data.get("warp_v4_pool", [])),
                    "warp_v6": len(self.store.data.get("warp_v6_pool", [])),
                    "elapsed_sec": self.live_stats["elapsed_sec"],
                }
            finally:
                self.is_scanning = False
                self.current_stage = "idle"

    # ------------------------------------------------------------------ #
    #  V4.4 — WarpScout engine: real multi-protocol WARP endpoint scans   #
    # ------------------------------------------------------------------ #
    async def run_warpscout_scan_cycle(
        self,
        trigger: str = "manual",
        do_v4: bool = True,
        do_v6: bool = True,
        do_wg: bool = True,
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """Full WarpScout cycle:
          1. AmneziaWG (obfuscated) IPv4 pool   <- the mode that works under Iranian DPI
          2. AmneziaWG IPv6 pool
          3. stock WireGuard IPv4 quick sweep   <- telemetry: what plain WG can reach
        Results replace the scanned WARP pools (admin manual endpoints stay on top),
        and a compact summary is persisted to store['warpscout_last'].
        """
        if self._scan_lock.locked():
            return {"status": "already_running"}

        async def _rep(pct: int, msg: str) -> None:
            self.progress_pct = pct
            self.stage_label = msg
            if on_progress:
                try:
                    await on_progress(pct, msg)
                except Exception:
                    pass

        if not warpscout.available():
            return {"ok": False, "error": "warpscout binary not available"}
        if not self.store.data["settings"].get("warpscout_enabled", True):
            return {"ok": False, "error": "warpscout disabled in settings"}

        async with self._scan_lock:
            self.is_scanning = True
            self.scan_started_ts = time.time()
            self.current_stage = "warpscout"
            started = datetime.now(timezone.utc)
            summaries: dict[str, Any] = {}
            try:
                has_v6 = await check_vps_ipv6_capable()
                sample = int(self.store.data["settings"].get("warpscout_sample", 3))
                if do_v4:
                    self.current_stage = "warpscout_awg_v4"
                    await _rep(6, "🛰 WarpScout: اسکن AWG رله‌های IPv4 (تونل واقعی)...")
                    r4 = await warpscout.scan(
                        protocol="awg", ipv6=False, tun_ping=True, sample=sample,
                        on_progress=lambda p, m: _rep(int(p * 0.45), m),
                    )
                    summaries["awg_v4"] = warpscout.summarize(r4)
                    if r4.get("entries"):
                        self._merge_warpscout_pool(4, r4["entries"])
                if do_v6:
                    self.current_stage = "warpscout_awg_v6"
                    if has_v6:
                        await _rep(50, "🛰 WarpScout: اسکن AWG رله‌های IPv6...")
                        r6 = await warpscout.scan(
                            protocol="awg", ipv6=True, tun_ping=True, sample=max(2, sample - 1),
                            on_progress=lambda p, m: _rep(50 + int(p * 0.22), m),
                        )
                        summaries["awg_v6"] = warpscout.summarize(r6)
                        if r6.get("entries"):
                            self._merge_warpscout_pool(6, r6["entries"])
                    else:
                        summaries["awg_v6"] = {"ok": False, "error": "VPS has no IPv6 routing"}
                        if not self.store.data.get("warp_v6_pool"):
                            now = datetime.now(timezone.utc)
                            self.store.data["warp_v6_pool"] = [
                                {"endpoint": ep, "ip_version": 6, "latency_ms": None,
                                 "tested_at": now.isoformat(), "source": "official"}
                                for ep in OFFICIAL_WARP_IPV6_ENDPOINTS
                            ]
                if do_wg:
                    self.current_stage = "warpscout_wg_v4"
                    await _rep(76, "🛰 WarpScout: اسکن WireGuard استوک (IPv4)...")
                    rw = await warpscout.scan(
                        protocol="wg", ipv6=False, tun_ping=False, sample=1,
                        on_progress=lambda p, m: _rep(76 + int(p * 0.18), m),
                    )
                    summaries["wg_v4"] = warpscout.summarize(rw)
                    if rw.get("entries"):
                        self.store.data["warp_wg_pool"] = rw["entries"][:12]

                best4, best6, ping = self.get_best_warp_endpoints()
                elapsed = round(time.time() - self.scan_started_ts, 1)
                last_doc = {
                    "at": started.isoformat(), "trigger": trigger,
                    "elapsed_sec": elapsed, "summaries": summaries,
                    "best_v4": best4, "best_v6": best6,
                    "v4_count": len(self.store.data.get("warp_v4_pool", [])),
                    "v6_count": len(self.store.data.get("warp_v6_pool", [])),
                    "engine": f"warpscout {warpscout.version() or '?'}",
                }
                self.store.data["warpscout_last"] = last_doc
                self.store.data["last_warp_scan_at"] = started.isoformat()
                self.last_scan_at = started.isoformat()
                self.store.save()
                await _rep(100, f"✅ اسکن WarpScout کامل شد ({elapsed}s)")
                return {"ok": True, "elapsed_sec": elapsed, "summaries": summaries,
                        "best_v4": best4, "best_v6": best6,
                        "warp_v4": len(self.store.data.get("warp_v4_pool", [])),
                        "warp_v6": len(self.store.data.get("warp_v6_pool", []))}
            finally:
                self.is_scanning = False
                self.current_stage = "idle"

    def _merge_warpscout_pool(self, family: int, entries: list[dict[str, Any]]) -> None:
        """Merge warpscout entries into the scanned WARP pool (Iran-verified/pinned stay first).
        V6.0: only regex-valid endpoints merge — scanner output can never put a
        broken/empty endpoint into a pool."""
        key = f"warp_v{family}_pool"
        existing = self.store.data.get(key, [])
        seen = set()
        merged: list[dict[str, Any]] = []
        for e in entries + existing:
            ep = e.get("endpoint")
            if not ep or ep in seen or not _valid_endpoint(ep) or _ep_banned(ep):
                continue
            seen.add(ep)
            e.setdefault("enabled", True)
            merged.append(e)
        merged.sort(key=_rank_pooled)
        self.store.data[key] = merged[:24]

    def get_warpscout_status(self) -> dict[str, Any]:
        last = self.store.data.get("warpscout_last") or {}
        wg = self.store.data.get("warp_wg_pool", [])
        return {
            "available": warpscout.available(),
            "account": warpscout.has_account(),
            "version": warpscout.version(),
            "enabled": bool(self.store.data["settings"].get("warpscout_enabled", True)),
            "interval_hours": int(self.store.data["settings"].get("auto_scan_interval_hours", 12)),
            "last_scan_at": last.get("at"),
            "last_trigger": last.get("trigger"),
            "last_elapsed_sec": last.get("elapsed_sec"),
            "engine": last.get("engine"),
            "best_v4": last.get("best_v4"),
            "best_v6": last.get("best_v6"),
            "v4_count": len(self.store.data.get("warp_v4_pool", [])),
            "v6_count": len(self.store.data.get("warp_v6_pool", [])),
            "wg_count": len(wg),
            "summaries": last.get("summaries", {}),
            "is_scanning": self.is_scanning,
            "progress_pct": self.progress_pct,
            "stage": self.stage_label,
        }

    async def v6_capability_fresh(self) -> bool:
        """Force-refresh the (1h-cached) IPv6 egress check — admin 'IPv6 now' uses this."""
        try:
            from app.bot import operator_scanner as _ops
            _ops._VPS_IPV6_CAP["ok"] = None
            _ops._VPS_IPV6_CAP["ts"] = 0.0
        except Exception:
            pass
        return bool(await check_vps_ipv6_capable())

    def get_best_operator_ips(self, op: str = "mci", count: int = 8) -> list[dict[str, Any]]:
        raw = [x for x in self.store.data.get("operator_pools", {}).get(op, []) if not is_restricted_1034_ip(x.get("ip", ""))]
        if not raw:
            raw = [{"ip": ip, "ip_version": 4, "latency_ms": None, "colo": "CF"} for ip in FALLBACK_EDGE_IPS.get(op, ["104.16.132.229"])]
        items = list(raw)[:count]
        for it in items:
            it["operator"] = op
        return items

    def get_best_operator_ipv6(self, op: str = "mci", count: int = 4) -> list[dict[str, Any]]:
        raw = list(self.store.data.get("operator_v6_pools", {}).get(op, []))
        if not raw:
            raw = [{"ip": ip6, "ip_version": 6, "latency_ms": None, "colo": "CF"} for ip6 in FALLBACK_EDGE_IPV6.get(op, [])]
        return raw[:count]

    def _manual_pool(self, family: int) -> list[dict[str, Any]]:
        # V4.6: keep manual entries even when the server-side probe could not
        # reach them — the admin added them from a vantage point we do not share.
        return [x for x in self.store.data.get(f"manual_warp_v{family}_pool", []) if x.get("enabled", True)]

    def _family_candidates(self, family: int) -> list[dict[str, Any]]:
        """Merged, globally ranked candidates for a family.

        V6.1: family 6 is BACK as the alternative path (explicit user tap).
        The scan hosts have no IPv6 egress, so v6 candidates cannot be
        tunnel-verified server-side — official engage AAAA endpoints are seeded
        as virtual entries (ranked LAST) behind anything the admin pinned or a
        scan merged. The phone itself is the judge (feedback demotes).
        Every candidate must pass regex endpoint validation."""
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for ep in (BUILTIN_V4_ENDPOINTS if family == 4 else BUILTIN_V6_ENDPOINTS):
            if ep not in seen and _valid_endpoint(ep):
                merged.append({
                    "endpoint": ep, "ip_version": family, "builtin": True,
                    "source": "official", "enabled": True, "alive": True,
                    "latency_ms": None, "manual": False, "pinned": False,
                })
                seen.add(ep)
        for src in (self.store.data.get(f"manual_warp_v{family}_pool", []), self.store.data.get(f"warp_v{family}_pool", [])):
            for e in src:
                ep = e.get("endpoint")
                if not ep or ep in seen or not _valid_endpoint(ep):
                    continue
                seen.add(ep)
                e.setdefault("enabled", True)
                merged.append(e)
        merged.sort(key=_rank_pooled)
        return merged

    def get_best_warp_endpoints(self) -> tuple[str, str | None, float | None]:
        """Ranked first choice per family (Iran-verified -> pinned -> builtin)."""
        c4 = self._family_candidates(4)
        ep4 = c4[0]["endpoint"] if c4 else "162.159.192.1:500"
        ping = c4[0].get("latency_ms") or c4[0].get("ir_rtt") if c4 else None
        c6 = self._family_candidates(6)
        ep6 = c6[0]["endpoint"] if c6 else None
        return ep4, ep6, ping

    async def _v6_route_ok(self) -> bool:
        try:
            return bool(await check_vps_ipv6_capable())
        except Exception:
            return False

    async def pick_live_endpoint(self, family: int, exclude: set[str] | None = None) -> dict[str, Any]:
        """V6.1 — instant delivery from the ranked pool.

          0. Iran-verified scanner endpoints (ir_ok, ranked by Iran rtt)
          1. admin manual/pinned entries
          2. builtin official endpoints (engage anycast) as the FALLBACK
          3. scanned entries by server-measured ping
        family=6 serves the alternative path from the v6 pool (official AAAA
        seeded last — the phone is the only v6 vantage point, feedback demotes).
        A fire-and-forget handshake refresh from the bot's OWN server runs for
        telemetry and can never delay delivery."""
        exclude = exclude or set()
        cands = [c for c in self._family_candidates(family)
                 if c.get("enabled", True) and c.get("endpoint") and c.get("endpoint") not in exclude
                 and (family == 6 or int(c.get("ir_fails") or 0) < 3)]
        if cands:
            best = cands[0]
            self._background_probe_async([c for c in cands if not c.get("builtin")][:3])
            return {"endpoint": best["endpoint"],
                    "rtt": best.get("latency_ms") or best.get("tun_ping_ms") or best.get("ir_rtt"),
                    "ir_ok": bool(best.get("ir_ok")), "live": False, "via": "ranked"}
        # Fallback: a ALWAYS-valid builtin endpoint — never an empty endpoint.
        builtin_list = BUILTIN_V4_ENDPOINTS if family == 4 else BUILTIN_V6_ENDPOINTS
        fb = next((e for e in builtin_list if e not in exclude and _valid_endpoint(e)),
                  (BUILTIN_V4_ENDPOINTS or ["162.159.192.1:500"])[0])
        return {"endpoint": fb, "rtt": None, "ir_ok": False, "live": False, "via": "official"}

    async def pick_operator_endpoint(self, family: int, op_key: str,
                                     exclude: set[str] | None = None,
                                     want_backups: int = 3) -> dict[str, Any]:
        """V6.3 — operator-aware ranked pick for the user's network family.

        WARP UDP reachability is per-ISP (Irancell throttles the engage
        162.159.192.0/22 family; fixed-line PPPoE modems behave differently
        again), so a single global ranking cannot serve every network. This
        pick layers PER-OPERATOR feedback memory (op_votes) on top of the
        global ranking:

          1. globally-ranked candidates the operator's users voted OK
          2. globally-ranked neutral candidates (no operator-specific signal)
          3. the operator's built-in empirical relays (proven family — e.g.
             188.114.x on Irancell where engage anycast is degraded)
          4. scanned relays of the operator's degraded family (engage anycast
             on MTN), unproven per-operator — AFTER the builtins
          5. candidates the operator's users voted BAD >= 2 (demoted to tail)

        Returns the primary endpoint plus `backups` — alternative relays the
        UI ships as same-key tap-to-import links. v6 stays on the plain
        global path (no per-operator v6 data exists)."""
        exclude = exclude or set()
        if family != 4:
            picked = await self.pick_live_endpoint(family, exclude=exclude)
            picked["backups"] = []
            return picked
        op = op_key if op_key in OPERATOR_BUILTIN_ENDPOINTS else None
        cands = [c for c in self._family_candidates(4)
                 if c.get("enabled", True) and c.get("endpoint")
                 and c.get("endpoint") not in exclude
                 and int(c.get("ir_fails") or 0) < 3]
        if not op:
            picked = await self.pick_live_endpoint(4, exclude=exclude)
            picked["backups"] = [c["endpoint"] for c in cands[1:1 + want_backups]
                                 if c.get("endpoint")]
            return picked

        def _votes(c: dict[str, Any]) -> dict[str, Any]:
            """Pooled entry first; built-in-only relays read the dedicated
            store map (V6.3 — feedback on e.g. engage anycast used to be
            silently dropped because builtins have no pool entry)."""
            _key, _idx, entry = self.find_pool_entry(c.get("endpoint", ""))
            if entry is not None and entry.get("op_votes"):
                return entry["op_votes"]
            return self.store.data.get("warp_builtin_op_votes", {}).get(c.get("endpoint", ""), {})

        promoted, neutral, degraded, demoted = [], [], [], []
        pref = _COLD_DEGRADED_PREFIXES.get(op, ())
        for c in cands:
            v = _votes(c).get(op, {})
            ok_n, bad_n = int(v.get("ok") or 0), int(v.get("bad") or 0)
            ep_s = c.get("endpoint", "")
            if bad_n >= 2:
                demoted.append(c)
            elif ok_n >= 1:
                promoted.append(c)
            elif pref and ep_s.split(":")[0].startswith(pref):
                degraded.append(c)   # engage family, unproven on this network
            else:
                neutral.append(c)
        ordered = promoted + neutral
        seen = {c.get("endpoint") for c in ordered}
        ordered += [{"endpoint": ep, "builtin": True, "source": "operator",
                     "enabled": True, "alive": True, "latency_ms": None}
                    for ep in operator_candidates(op) if ep not in seen]
        seen |= {c.get("endpoint") for c in ordered}
        ordered += [c for c in degraded if c.get("endpoint") not in seen]
        ordered += demoted
        if not ordered:
            fb = (BUILTIN_V4_ENDPOINTS or ["162.159.192.1:500"])[0]
            return {"endpoint": fb, "rtt": None, "ir_ok": False, "live": False,
                    "via": f"op:{op}", "backups": []}
        best = ordered[0]
        self._background_probe_async([c for c in ordered[1:4] if not c.get("builtin")])
        return {"endpoint": best["endpoint"],
                "rtt": best.get("latency_ms") or best.get("tun_ping_ms") or best.get("ir_rtt"),
                "ir_ok": bool(best.get("ir_ok")), "live": False,
                "via": f"op:{op}",
                "backups": [c["endpoint"] for c in ordered[1:1 + want_backups]
                            if c.get("endpoint")]}

    def record_operator_feedback(self, endpoint: str, op_key: str, ok: bool) -> dict[str, Any]:
        """V6.3 — user feedback tagged with their network family.

        A relay that dies on Irancell must NOT drag the MCI ranking down (and
        vice versa) — that per-ISP mismatch is exactly the bug this release
        fixes. Therefore:
          * unknown/auto tag  → legacy global path (record_user_feedback)
          * ok                → global promotion + per-network tally
          * bad               → per-network tally only; escalates to the
            GLOBAL demotion (ir_fails) once the relay proves dead on >= 2
            distinct networks (multi-network consensus = genuinely dead)."""
        op = op_key if op_key in OPERATOR_BUILTIN_ENDPOINTS else None
        if op is None:
            return self.record_user_feedback(endpoint, ok)
        slot = "ok" if ok else "bad"
        _key, _idx, entry = self.find_pool_entry(endpoint)
        if entry is not None:
            votes = entry.setdefault("op_votes", {}).setdefault(op, {"ok": 0, "bad": 0})
            votes[slot] = int(votes.get(slot) or 0) + 1
            if ok:
                res = self.record_user_feedback(endpoint, True)
            else:
                distinct_bad = sum(1 for v in entry.get("op_votes", {}).values()
                                   if int(v.get("bad") or 0) >= 1)
                if distinct_bad >= 2:
                    self._ir_touch(entry, False, None, "user")
                for fam in (4, 6):
                    for k in (f"manual_warp_v{fam}_pool", f"warp_v{fam}_pool"):
                        self.store.data.get(k, []).sort(key=_rank_pooled)
                res = {"ok": True, "tracked": True}
        else:
            # Built-in-only relay (no pool entry): persist votes in the
            # dedicated store map — never silently dropped (V6.3 fix).
            bmap = self.store.data.setdefault("warp_builtin_op_votes", {})
            votes = bmap.setdefault(endpoint, {}).setdefault(op, {"ok": 0, "bad": 0})
            votes[slot] = int(votes.get(slot) or 0) + 1
            res = {"ok": True, "tracked": True}
        res["op_votes"] = dict(votes)
        self.store.save()
        return res

    def _background_probe_async(self, cands: list[dict[str, Any]]) -> None:
        """Fire-and-forget latency refresh via the bot's own server (telemetry
        only — results never gate delivery, manual entries are never penalized
        by a probe their vantage point cannot judge)."""

        async def _job() -> None:
            try:
                dev = await self._ensure_probe_device()
                for c in cands:
                    ep = str(c.get("endpoint") or "")
                    if not ep:
                        continue
                    host, port = split_endpoint(ep)
                    ok, rtt = await _handshake_probe_multi(host, port, dev["private_key"],
                                                           dev["peer_public_key"], dev["reserved"], attempts=1)
                    if ok and rtt:
                        _k, _i, entry = self.find_pool_entry(ep)
                        if entry is not None and not (entry.get("manual") or entry.get("pinned")):
                            entry["latency_ms"] = rtt
                            entry["alive"] = True
                            self.store.save()
            except Exception:
                pass

        try:
            asyncio.get_running_loop().create_task(_job())
        except Exception:
            pass

    async def add_manual_warp_endpoint(self, family: int, endpoint: str) -> dict[str, Any]:
        """Validate + real-handshake-test + persist an admin-provided clean endpoint.
        V4.6: server-side probe result is informational only — an admin-added
        endpoint is always kept (it may be alive from the admin's ISP, not ours)."""
        endpoint = (endpoint or "").strip().replace("（", "(").replace("）", ")")
        if ":" not in endpoint:
            endpoint = f"{endpoint}:2408"
        try:
            host, port = split_endpoint(endpoint)
            ip = ipaddress.ip_address(host.strip("[]"))
            port = int(port)
            if not (1 <= port <= 65535):
                raise ValueError
        except Exception:
            return {"ok": False, "error": "فرمت نامعتبر — مثل 162.159.192.1:2408 یا [2606:4700:d0::1]:2408 بفرستید."}
        dev = await self._ensure_probe_device()
        ok, rtt = await _handshake_probe_multi(host, port, dev["private_key"], dev["peer_public_key"], dev["reserved"], attempts=2)
        ep_str = format_endpoint_hostport(host, port)
        # V4.9: ZERO Iran dependency — the server-side probe is informational
        # only (an Iran-only clean IP may legitimately not answer from the
        # bot's vantage point); the entry is ALWAYS kept and served first.
        key = f"manual_warp_v{family}_pool"
        pool = [x for x in self.store.data.get(key, []) if x.get("endpoint") != ep_str]
        pool.insert(0, {
            "endpoint": ep_str, "ip_version": family, "latency_ms": rtt,
            "tested_at": datetime.now(timezone.utc).isoformat(), "manual": True, "alive": bool(ok),
            "enabled": True, "pinned": True,
            "ir_fails": 0,  # explicit admin re-add = fresh trust (never inherits quarantine)
        })
        self.store.data[key] = pool[:24]
        self.store.save()
        return {"ok": True, "alive": bool(ok), "rtt": rtt, "endpoint": ep_str}

    async def test_manual_warp_endpoints(self) -> dict[str, Any]:
        """Re-handshake every manual endpoint; keep them ranked by fresh latency."""
        dev = await self._ensure_probe_device()
        summary = {"v4": 0, "v6": 0, "alive": 0, "dead": 0}
        for family in (4, 6):
            key = f"manual_warp_v{family}_pool"
            pool = self.store.data.get(key, [])
            if not pool:
                continue
            sem = asyncio.Semaphore(8)

            async def _one(entry: dict) -> None:
                async with sem:
                    host, port = split_endpoint(entry["endpoint"])
                    ok, rtt = await _handshake_probe_multi(
                        host, port, dev["private_key"], dev["peer_public_key"], dev["reserved"], attempts=2,
                    )
                    entry["alive"] = bool(ok)
                    entry["latency_ms"] = rtt
                    entry["tested_at"] = datetime.now(timezone.utc).isoformat()
                    summary["v4" if family == 4 else "v6"] += 1
                    summary["alive" if ok else "dead"] += 1

            await asyncio.gather(*(_one(e) for e in pool))
            alive = [e for e in pool if e.get("alive")]
            dead = [e for e in pool if not e.get("alive")]
            alive.sort(key=lambda x: x.get("latency_ms") or 9999)
            self.store.data[key] = alive + dead
        self.store.save()
        return summary

    def remove_manual_warp_endpoint(self, family: int, index: int) -> dict[str, Any]:
        key = f"manual_warp_v{family}_pool"
        pool = self.store.data.get(key, [])
        if not (0 <= index < len(pool)):
            return {"ok": False, "error": "اندپوینت پیدا نشد."}
        removed = pool.pop(index)
        self.store.data[key] = pool
        self.store.save()
        return {"ok": True, "removed": removed["endpoint"]}

    def get_manual_warp_overview(self) -> dict[str, Any]:
        return {
            "v4": self.store.data.get("manual_warp_v4_pool", []),
            "v6": self.store.data.get("manual_warp_v6_pool", []),
        }

    # ==================== V4.6 endpoint manager + Iran-verified pool ====================

    def clear_all_warp_pools(self) -> dict[str, int]:
        """Wipe every WARP endpoint pool (scanned, manual, WG) — admin 'clear all'."""
        counts = {}
        for key in ("warp_v4_pool", "warp_v6_pool", "warp_wg_pool", "manual_warp_v4_pool", "manual_warp_v6_pool"):
            counts[key] = len(self.store.data.get(key, []))
            self.store.data[key] = []
        self.store.data["warpscout_last"] = None
        self.store.save()
        return counts

    def find_pool_entry(self, endpoint: str) -> tuple[str, int, dict[str, Any]] | tuple[None, None, None]:
        for key in ("manual_warp_v4_pool", "manual_warp_v6_pool", "warp_v4_pool", "warp_v6_pool"):
            pool = self.store.data.get(key, [])
            for idx, e in enumerate(pool):
                if e.get("endpoint") == endpoint:
                    return key, idx, e
        return None, None, None

    def endpoint_action(self, family: int, pool_kind: str, index: int, action: str) -> dict[str, Any]:
        """pin/unpin/enable/disable/delete on a listed endpoint (pool_kind: manual|scan)."""
        key = f"manual_warp_v{family}_pool" if pool_kind == "manual" else f"warp_v{family}_pool"
        pool = self.store.data.get(key, [])
        if 0 <= index < len(pool):
            e = pool[index]
            if action == "delete":
                pool.pop(index)
            elif action == "pin":
                e["pinned"] = True
                e["enabled"] = True
            elif action == "unpin":
                e["pinned"] = False
            elif action == "enable":
                e["enabled"] = True
                e["ir_fails"] = 0
            elif action == "disable":
                e["enabled"] = False
            elif action == "clear_ir":
                for f in ("ir_ok", "ir_rtt", "ir_fails", "ir_votes_ok", "ir_votes_bad", "ir_last_at", "ir_src"):
                    e.pop(f, None)
            else:
                return {"ok": False, "error": "unknown action"}
            pool.sort(key=_rank_pooled)
            self.store.save()
            return {"ok": True, "endpoint": e.get("endpoint"), "action": action}
        return {"ok": False, "error": "اندپوینت پیدا نشد."}

    def remove_dead_endpoints(self) -> int:
        """Drop scanned entries that repeatedly failed Iran tests or server probes."""
        removed = 0
        for key in ("warp_v4_pool", "warp_v6_pool"):
            pool = self.store.data.get(key, [])
            keep = []
            for e in pool:
                dead_server = e.get("source") == "warpscout" and e.get("tun_ping_ms") is None and not e.get("ir_ok")
                ir_dead = int(e.get("ir_fails") or 0) >= 3
                if dead_server or ir_dead:
                    removed += 1
                else:
                    keep.append(e)
            self.store.data[key] = keep
        self.store.save()
        return removed

    async def test_all_pings(self) -> dict[str, Any]:
        """V4.9 one-tap ping audit: REAL handshakes from the bot's OWN server.
        Zero Iran dependency — the Iran test server was research-only and is
        never contacted at runtime. Repeatedly-dead scanned entries auto-drop."""
        eps: list[str] = []
        for key in ("manual_warp_v4_pool", "warp_v4_pool", "manual_warp_v6_pool", "warp_v6_pool"):
            for e in self.store.data.get(key, []):
                if e.get("enabled", True) and e.get("endpoint"):
                    eps.append(e["endpoint"])
        eps = list(dict.fromkeys(eps))[:80]
        summary = {"total": len(eps), "ir_ok": 0, "ir_fail": 0, "gate": False, "via": "server"}
        if not eps:
            return summary
        dev = await self._ensure_probe_device()
        sem = asyncio.Semaphore(10)

        async def _probe(ep: str):
            async with sem:
                try:
                    h, p = split_endpoint(ep)
                except Exception:
                    return ep, False, None
                ok, rtt = await _handshake_probe_multi(h, p, dev["private_key"], dev["peer_public_key"], dev["reserved"], attempts=1)
                return ep, ok, rtt

        outs = await asyncio.gather(*(_probe(e) for e in eps))
        results = {ep: {"ok": ok, "rtt_ms": rtt} for ep, ok, rtt in outs}
        ir_rows: list[dict[str, Any]] = []
        for ep, res in results.items():
            ir_rows.append({"endpoint": ep, "ok": bool(res.get("ok")), "rtt_ms": res.get("rtt_ms")})
        if ir_rows:
            applied = self.apply_ir_results(ir_rows, src="server")
            summary["ir_ok"] = applied.get("ok_count", 0)
            summary["ir_fail"] = applied.get("fail_count", 0)
        removed = self.remove_dead_endpoints()
        summary["removed_dead"] = removed
        return summary

    def gate_status(self) -> dict[str, Any]:
        """V4.9: the bot is fully STANDALONE. The Iranian server was a
        research-only lab (MTU/noise/config architecture, baked into
        warp_builder) and is NEVER contacted at runtime."""
        return {
            "configured": False, "ok": True, "independent": True,
            "mode": "standalone", "worker": None, "error": None,
            "url": "none — delivery runs entirely from the bot server",
        }

    def ir_stats(self) -> dict[str, Any]:
        stats = {"ir_ok": 0, "ir_fail": 0, "untested": 0, "total": 0, "votes_ok": 0, "votes_bad": 0}
        last = (self.store.data.get("ir_log") or [{}])[-1] if self.store.data.get("ir_log") else {}
        for key in ("manual_warp_v4_pool", "manual_warp_v6_pool", "warp_v4_pool", "warp_v6_pool"):
            for e in self.store.data.get(key, []):
                stats["total"] += 1
                if e.get("ir_ok"):
                    stats["ir_ok"] += 1
                elif int(e.get("ir_fails") or 0) > 0:
                    stats["ir_fail"] += 1
                else:
                    stats["untested"] += 1
                stats["votes_ok"] += int(e.get("ir_votes_ok") or 0)
                stats["votes_bad"] += int(e.get("ir_votes_bad") or 0)
        stats["last_event"] = last
        return stats

    def _ir_touch(self, entry: dict[str, Any], ok: bool, rtt: float | None, src: str) -> str:
        now = datetime.now(timezone.utc).isoformat()
        entry["ir_last_at"] = now
        entry.setdefault("ir_src", src)
        if ok:
            entry["ir_ok"] = True
            entry["ir_fails"] = 0
            entry["ir_votes_ok"] = int(entry.get("ir_votes_ok") or 0) + 1
            if rtt and (not entry.get("ir_rtt") or rtt < float(entry["ir_rtt"])):
                entry["ir_rtt"] = round(float(rtt), 1)
            if entry.get("enabled") is False:
                entry["enabled"] = True
        else:
            entry["ir_votes_bad"] = int(entry.get("ir_votes_bad") or 0) + 1
            entry["ir_fails"] = int(entry.get("ir_fails") or 0) + 1
            fails = entry["ir_fails"]
            manual_or_pinned = bool(entry.get("manual") or entry.get("pinned"))
            threshold = 4 if manual_or_pinned else 2
            if fails >= threshold:
                entry["ir_ok"] = False
            if fails >= threshold + 1 and not manual_or_pinned:
                entry["enabled"] = False  # auto-quarantine repeatedly failing endpoints
        return now

    def apply_ir_results(self, results: list[dict[str, Any]], src: str = "probe") -> dict[str, Any]:
        """Ingest Iran-side probe results: {endpoint, ok, rtt_ms, family}."""
        n_ok = n_fail = 0
        seen: set[str] = set()
        mirror = src in ("urgent", "gate")
        for r in results or []:
            ep = str(r.get("endpoint") or "").strip()
            if not ep or ep in seen:
                continue
            seen.add(ep)
            key, _idx, entry = self.find_pool_entry(ep)
            if entry is None:
                # unknown endpoint from an Iran probe/tunnel scan — keep it if it WORKS
                if not r.get("ok"):
                    continue
                if not _valid_endpoint(ep):
                    continue
                try:
                    ip = ipaddress.ip_address(ep.rsplit(":", 1)[0].strip("[]"))
                except Exception:
                    continue
                fam = ip.version
                key = f"warp_v{fam}_pool"
                entry = {
                    "endpoint": ep, "ip_version": fam, "enabled": True,
                    "source": "ir_scan", "tested_at": datetime.now(timezone.utc).isoformat(),
                }
                if r.get("tunnel"):
                    entry["tunnel"] = True
                    if r.get("loss_pct") is not None:
                        entry["loss_pct"] = r.get("loss_pct")
                self.store.data.setdefault(key, []).append(entry)
                self.store.data[key] = self.store.data[key][-40:]
            ok = bool(r.get("ok"))
            if not ok and src == "server" and (entry.get("manual") or entry.get("pinned")):
                # V4.9: a probe from the bot's own vantage point cannot judge an
                # Iran-only manual clean IP — never penalize manual entries.
                continue
            try:
                _fam = ipaddress.ip_address(ep.rsplit(":", 1)[0].strip("[]")).version
            except Exception:
                _fam = 4
            if not ok and _fam == 6 and src in ("probe", "server"):
                # V6.1: no scan/probe host has IPv6 egress — a v6 fail from them
                # is a property of the TESTER, not the endpoint. Ignore it.
                continue
            self._ir_touch(entry, ok, r.get("rtt_ms"), src)
            if mirror:
                # V4.8: mirror urgent answers so waiting gate callers pick them up
                self.store.data["ir_urgent_results"] = {
                    **(self.store.data.get("ir_urgent_results") or {}),
                    ep: {"ok": ok, "rtt_ms": r.get("rtt_ms"), "ts": time.time()},
                }
                if ep in (self.store.data.get("ir_urgent") or []):
                    self.store.data["ir_urgent"] = [x for x in self.store.data["ir_urgent"] if x != ep]
            if ok:
                n_ok += 1
            else:
                n_fail += 1
        for fam in (4, 6):
            for key in (f"manual_warp_v{fam}_pool", f"warp_v{fam}_pool"):
                self.store.data.get(key, []).sort(key=_rank_pooled)
        if mirror:
            # keep the urgent mirror bounded (most recent answers only)
            ur = self.store.data.get("ir_urgent_results") or {}
            if len(ur) > 150:
                keep = sorted(ur.items(), key=lambda kv: kv[1].get("ts") or 0)[-120:]
                self.store.data["ir_urgent_results"] = dict(keep)
        if results:
            log = self.store.data.setdefault("ir_log", [])
            log.append({"at": datetime.now(timezone.utc).isoformat(), "src": src, "ok": n_ok, "fail": n_fail})
            self.store.data["ir_log"] = log[-100:]
        self.store.save()
        return {"ok_count": n_ok, "fail_count": n_fail}

    def record_user_feedback(self, endpoint: str, ok: bool) -> dict[str, Any]:
        """Iranian user just told us the delivered config worked or not."""
        key, _idx, entry = self.find_pool_entry(endpoint)
        if entry is None:
            return {"ok": True, "tracked": False}
        self._ir_touch(entry, ok, None, "user")
        for fam in (4, 6):
            for k in (f"manual_warp_v{fam}_pool", f"warp_v{fam}_pool"):
                self.store.data.get(k, []).sort(key=_rank_pooled)
        self.store.save()
        return {"ok": True, "tracked": True, "enabled": entry.get("enabled", True), "fails": entry.get("ir_fails", 0)}

    def probe_device_public(self) -> dict[str, Any]:
        dev = self.store.data.get("warp_probe_device") or {}
        if not dev.get("private_key"):
            return {}
        return {
            "private_key": dev["private_key"],
            "peer_public_key": dev.get("peer_public_key") or OFFICIAL_WARP_PEER_PUBKEY,
            "reserved": dev.get("reserved") or [0, 0, 0],
        }

    def get_probe_candidates(self, limit: int = 40, family: int | None = None) -> list[dict[str, Any]]:
        """Endpoint test-queue for the Iran probe agent: untested first, then stale.
        V6.1: IPv6 entries are NEVER queued — both the Iran VPS and the scan
        host are IPv4-only, so a v6 probe would fail by construction and
        quarantine perfectly good v6 endpoints (the 2026-12-01 bug)."""
        now = time.time()
        items: list[dict[str, Any]] = []
        for key in ("manual_warp_v4_pool", "warp_v4_pool"):
            for e in self.store.data.get(key, []):
                if not e.get("enabled", True):
                    continue
                ep = e.get("endpoint")
                if not ep:
                    continue
                try:
                    fam = ipaddress.ip_address(ep.rsplit(":", 1)[0].strip("[]")).version
                except Exception:
                    continue
                if family and fam != family:
                    continue
                ir_at = e.get("ir_last_at")
                age_h = 1e9
                if ir_at:
                    try:
                        age_h = (now - datetime.fromisoformat(ir_at).timestamp()) / 3600.0
                    except Exception:
                        pass
                score = (0 if not e.get("ir_last_at") else 1, min(age_h, 9999), _num_or_inf(e.get("ir_rtt")))
                items.append((score, {"endpoint": ep, "family": fam}))
        items.sort(key=lambda x: x[0])
        return [x[1] for x in items[:max(1, min(int(limit), 120))]]

    def get_warp_shortlist(self, count: int = 10) -> list[dict[str, Any]]:
        """Top endpoints across both families: admin-added first, then scanned, ranked by rtt."""
        items: list[dict[str, Any]] = []
        for x in self._manual_pool(4):
            items.append({"endpoint": x["endpoint"], "ip_version": 4, "latency_ms": x.get("latency_ms"), "manual": True})
        for x in self._manual_pool(6):
            items.append({"endpoint": x["endpoint"], "ip_version": 6, "latency_ms": x.get("latency_ms"), "manual": True})
        for x in self.store.data.get("warp_v4_pool", []):
            items.append({"endpoint": x["endpoint"], "ip_version": x.get("ip_version", 4), "latency_ms": x.get("latency_ms")})
        for x in self.store.data.get("warp_v6_pool", []):
            items.append({"endpoint": x["endpoint"], "ip_version": x.get("ip_version", 6), "latency_ms": x.get("latency_ms")})
        ranked = sorted([x for x in items if x.get("latency_ms")], key=lambda x: x["latency_ms"])
        unranked = [x for x in items if not x.get("latency_ms")]
        manual = [x for x in items if x.get("manual")]
        rest = [x for x in ranked + unranked if not x.get("manual")]
        return (manual + rest)[:count]
