"""Dual-stack async scanner: continuous background scan + health loop + atomic swap.

Architecture:
  * scan_loop(family)   — every SCAN_INTERVAL seconds: generate SCAN_BATCH random
                          candidates inside the official WARP ranges, probe each
                          with a REAL WireGuard handshake (3 attempts), score,
                          write into `ep_staging`, and if the staging pool is
                          healthy enough perform the ATOMIC swap into `ep_active`.
  * health_loop(family) — every HEALTH_INTERVAL seconds: re-probe only the active
                          pool; endpoints with loss > HEALTH_LOSS_KICK% or total
                          timeouts are deleted immediately; scores updated.
  * source_loop()       — optional fallback: fetch configured online endpoint
                          lists, validate, re-verify by handshake, feed staging.

Concurrency is bounded by a semaphore (no socket storms / PPS limits).
IPv6 support is auto-detected; when the host has no global IPv6 the v6 scanner
is disabled with a clear warning (and v6 endpoints may still arrive via agent
push, which are re-verified only if ENABLE_IPV6=yes).
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
import urllib.request

from .config import Settings
from .db import Database
from .endpoints import (
    SEED_ENDPOINTS_V4,
    SEED_ENDPOINTS_V6,
    is_in_warp_v4,
    is_in_warp_v6,
    is_valid_endpoint,
    random_v4_candidate,
    random_v6_candidate,
)
from .handshake import generate_keypair, probe_endpoint
from .log import setup_logging

log = setup_logging()


def detect_ipv6_support() -> bool:
    """True when the host has a GLOBAL (non fe80/fc00/fd00) IPv6 address."""
    try:
        with open("/proc/net/if_inet6", "r", encoding="ascii") as fh:
            for line in fh:
                addr = line.split()[0]
                ip = ipaddress.IPv6Address(bytes.fromhex(addr))
                if ip.is_link_local or ip.is_private or ip.is_loopback or ip.is_multicast:
                    continue
                return True
        return False
    except OSError:
        try:
            st = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            st.close()
            return True
        except OSError:
            return False


class Scanner:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.s = settings
        self.sem = asyncio.Semaphore(settings.probe_concurrency)
        self.probe_key_priv, self.probe_key_pub = generate_keypair()
        # The scanner probes against the WARP service key; a registered account
        # key is used when available (set via set_peer_pubkey()).
        self.peer_pubkey = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="
        self.ipv6_ok = False
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self._seen_bad: dict[tuple[str, int], float] = {}  # endpoint -> cooldown ts
        self.last_scan: dict[str, float] = {}

    def set_peer_pubkey(self, pubkey: str) -> None:
        if pubkey:
            self.peer_pubkey = pubkey

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        self._stop.clear()
        self.ipv6_ok = detect_ipv6_support()
        if self.s.enable_ipv6 == "no":
            self.ipv6_ok = False
        if not self.ipv6_ok and self.s.enable_ipv6 == "yes":
            log.warning("ENABLE_IPV6=yes but no global IPv6 on this host — v6 scan "
                        "will run but all probes will fail; consider 'auto'.")
            self.ipv6_ok = True  # honor the explicit operator override
        log.info("Scanner starting | IPv6 support: %s | concurrency=%d batch=%d",
                 "YES" if self.ipv6_ok else "NO",
                 self.s.probe_concurrency, self.s.scan_batch)
        await self._bootstrap_seed()
        self._tasks.append(asyncio.create_task(self._scan_loop("v4"), name="scan-v4"))
        if self.ipv6_ok:
            self._tasks.append(asyncio.create_task(self._scan_loop("v6"), name="scan-v6"))
        else:
            log.warning("IPv6 scanning disabled on this host (no global IPv6). "
                        "Use the Iran Push Agent (agent/iran_agent.py) on an IPv6-capable "
                        "node to fill the IPv6 pool.")
        self._tasks.append(asyncio.create_task(self._health_loop("v4"), name="health-v4"))
        if self.ipv6_ok:
            self._tasks.append(asyncio.create_task(self._health_loop("v6"), name="health-v6"))
        if self.s.endpoint_sources:
            self._tasks.append(asyncio.create_task(self._source_loop(), name="sources"))

    async def stop(self) -> None:
        self._stop.set()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks.clear()

    # --------------------------------------------------------------- seeding
    async def _bootstrap_seed(self) -> None:
        """If the active pool is empty, handshake-test the known-good seeds and
        swap them in, so delivery NEVER starts with an empty pool."""
        for family, seeds in (("v4", SEED_ENDPOINTS_V4), ("v6", SEED_ENDPOINTS_V6)):
            if family == "v6" and not self.ipv6_ok:
                continue
            if await self.db.active_count(family) > 0:
                continue
            results = await asyncio.gather(*[
                self._probe_one(family, h, p) for h, p in seeds
            ])
            await self.db.upsert_staging(family, results, source="seed")
            n = await self.db.swap_staging_to_active(family, self.s.keep_top)
            self.last_scan[family] = time.time()
            await self.db.meta_set(f"last_scan_{family}", str(time.time()))
            log.info("Seed swap %s: %d healthy endpoints in active pool", family, n)

    # ------------------------------------------------------------ scan cycle
    async def _probe_one(self, family: str, host: str, port: int) -> dict:
        async with self.sem:
            af = socket.AF_INET6 if family == "v6" else socket.AF_INET
            r = await probe_endpoint(
                host, port, af, self.probe_key_priv, self.peer_pubkey,
                attempts=self.s.probe_attempts, timeout=self.s.probe_timeout,
                full_verify=True,
            )
        return {
            "host": host, "port": port, "ok": r.ok and r.verified,
            "avg_rtt": r.avg_rtt, "jitter": r.jitter, "loss": r.loss,
            "probes": self.s.probe_attempts,
        }

    def _generate_candidates(self, family: str, n: int) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        now = time.time()
        while len(out) < n:
            host, port = (random_v6_candidate() if family == "v6"
                          else random_v4_candidate())
            key = (host, port)
            if key in seen:
                continue
            if self._seen_bad.get(key, 0) > now:   # cooldown for known-bad
                continue
            seen.add(key)
            out.append(key)
        return out

    async def _scan_cycle(self, family: str) -> None:
        candidates = self._generate_candidates(family, self.s.scan_batch)
        log.info("Scan %s: probing %d candidates (peer key ok, concurrency %d)",
                 family, len(candidates), self.s.probe_concurrency)
        results = await asyncio.gather(*[self._probe_one(family, h, p) for h, p in candidates])
        good = [r for r in results if r["ok"] and r["loss"] <= self.s.clean_max_loss]
        bad = [r for r in results if not r["ok"]]
        now = time.time()
        for r in bad:
            self._seen_bad[(r["host"], r["port"])] = now + 6 * 3600
        if len(self._seen_bad) > 50000:
            self._seen_bad = {k: v for k, v in self._seen_bad.items() if v > now}
        log.info("Scan %s done: %d/%d clean (loss<=%.0f%%)",
                 family, len(good), len(candidates), self.s.clean_max_loss)
        if not good:
            await self.db.meta_set(f"last_scan_{family}", str(now))
            return
        await self.db.upsert_staging(family, good, source="local")
        self.last_scan[family] = now
        await self.db.meta_set(f"last_scan_{family}", str(now))
        staging = await self.db.staging_healthy_count(family)
        if staging >= self.s.min_pool_swap:
            swapped = await self.db.swap_staging_to_active(family, self.s.keep_top)
            log.info("Atomic swap %s: staging=%d -> active=%d endpoints",
                     family, staging, swapped)

    async def _scan_loop(self, family: str) -> None:
        while not self._stop.is_set():
            try:
                await self._scan_cycle(family)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("scan_loop %s error: %s", family, exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.s.scan_interval)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------------ health loop
    async def _health_cycle(self, family: str) -> None:
        pool = await self.db.all_active(family)
        if not pool:
            log.warning("Health %s: active pool EMPTY — immediate rescan", family)
            await self._scan_cycle(family)
            return
        results = await asyncio.gather(*[
            self._probe_one(family, r["host"], r["port"]) for r in pool
        ])
        kept = kicked = 0
        for r in results:
            if not r["ok"] or r["loss"] > self.s.health_loss_kick:
                await self.db.health_delete(family, r["host"], r["port"])
                kicked += 1
            else:
                await self.db.health_update_score(family, r["host"], r["port"],
                                                  r["avg_rtt"], r["jitter"], r["loss"])
                kept += 1
        log.info("Health %s: kept=%d kicked=%d (kick threshold loss>%.0f%%)",
                 family, kept, kicked, self.s.health_loss_kick)
        if kept < self.s.min_pool_swap:
            log.warning("Health %s: pool degraded to %d — triggering rescan", family, kept)
            await self._scan_cycle(family)

    async def _health_loop(self, family: str) -> None:
        await asyncio.sleep(self.s.health_interval / 2)
        while not self._stop.is_set():
            try:
                await self._health_cycle(family)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("health_loop %s error: %s", family, exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.s.health_interval)
            except asyncio.TimeoutError:
                pass

    # -------------------------------------------------------- online sources
    async def _source_loop(self) -> None:
        while not self._stop.is_set():
            for url in self.s.endpoint_sources:
                try:
                    await self._fetch_source(url)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.warning("Source %s failed: %s", url, exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.s.source_interval)
            except asyncio.TimeoutError:
                pass

    async def _fetch_source(self, url: str) -> None:
        """Fetch an online endpoint list, validate, re-verify by handshake."""
        def _get() -> str:
            req = urllib.request.Request(url, headers={"User-Agent": "warpbot-scanner/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read().decode(errors="replace")

        loop = asyncio.get_running_loop()
        text = await loop.run_in_executor(None, _get)
        candidates: dict[str, list[tuple[str, int]]] = {"v4": [], "v6": []}
        for line in text.splitlines():
            token = line.strip().split("#")[0].strip()
            if not token or ":" not in token:
                continue
            host, _, port_s = token.rpartition(":")
            host = host.strip("[]")
            try:
                port = int(port_s)
            except ValueError:
                continue
            if not is_valid_endpoint(host, port):
                continue
            if is_in_warp_v4(host):
                candidates["v4"].append((host, port))
            elif is_in_warp_v6(host):
                candidates["v6"].append((host, port))
        for family, items in candidates.items():
            if family == "v6" and not self.ipv6_ok:
                continue
            if not items:
                continue
            results = await asyncio.gather(*[
                self._probe_one(family, h, p) for h, p in items[: self.s.scan_batch]
            ])
            good = [r for r in results if r["ok"] and r["loss"] <= self.s.clean_max_loss]
            if good:
                await self.db.upsert_staging(family, good, source="online")
                log.info("Source %s: +%d verified %s endpoints", url, len(good), family)
                if await self.db.staging_healthy_count(family) >= self.s.min_pool_swap:
                    await self.db.swap_staging_to_active(family, self.s.keep_top)

    # ------------------------------------------------------------ agent push
    async def accept_agent_results(self, family: str, rows: list[dict],
                                   direct: bool = False) -> int:
        """Endpoints measured INSIDE Iran (trusted token-authed gate agent).

        The agent's vantage point is the whole point: reachability from the
        server proves nothing about Iranian ISPs, so results are accepted
        without local re-verification (handshake validity is enforced by the
        agent itself). With direct=True (daily refill pushes) the staging pool
        swaps into active immediately — the agent already handshake-verified
        every row, no minimum-pool threshold applies.
        """
        if family not in ("v4", "v6"):
            return 0
        clean: list[dict] = []
        for r in rows:
            try:
                host = str(r["host"]).strip("[]")
                port = int(r["port"])
                rtt = max(0.0, float(r["avg_rtt"]))
                loss = min(100.0, max(0.0, float(r["loss"])))
                jitter = max(0.0, float(r.get("jitter", 0.0)))
            except (KeyError, ValueError, TypeError):
                continue
            if not is_valid_endpoint(host, port):
                continue
            if family == "v4" and not is_in_warp_v4(host):
                continue
            if family == "v6" and not is_in_warp_v6(host):
                continue
            if loss > self.s.health_loss_kick:
                continue
            # V8.1 FIX: rows MUST carry ok=True — upsert_staging filters on
            # r.get("ok") and silently dropped every agent push before.
            clean.append({"host": host, "port": port, "avg_rtt": rtt,
                          "jitter": jitter, "loss": loss, "ok": True,
                          "probes": int(r.get("probes", 3))})
        n = await self.db.upsert_staging(family, clean, source="agent")
        if clean:
            await self.db.meta_set(f"last_agent_{family}", str(time.time()))
            if direct or await self.db.staging_healthy_count(family) >= self.s.min_pool_swap:
                await self.db.swap_staging_to_active(family, self.s.keep_top)
        return n
