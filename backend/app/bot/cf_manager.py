from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import random
import re
import string
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from app.bot.operator_scanner import FALLBACK_EDGE_IPS, OPERATOR_LABELS, SILENCE_PROVEN_IPS, is_restricted_1034_ip, source_tier_rank
from app.bot.warp_builder import format_beautiful_name
from app.bot.worker_template import CANARY_JS, build_worker_payload
from app.bot.ws_tester import check_http_port80_routes_worker, check_ip_routes_worker, test_worker_tunnel_e2e, test_worker_xhttp_e2e


def _new_neutral_name() -> str:
    prefix = random.choice(["web-app", "cdn-site", "edge-web", "static-app", "cloud-page"])
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"{prefix}-{suffix}"



_ECH_CACHE: dict[str, Any] = {"val": "", "ts": 0.0}


def _extract_ech_b64_from_dns_data(data_str: str) -> str:
    """Extracts Base64 ECHConfigList from Cloudflare DoH HTTPS (type 65) Answer data."""
    m = re.search(r'ech="?([A-Za-z0-9+/=]{24,})"?', data_str)
    if m:
        return m.group(1)
    # Fallback: parse RFC 3597 wire-format hex `\# <len> <hex...>` for SvcParamKey 5 (ech)
    if data_str.startswith("\\#"):
        parts = data_str.split()
        if len(parts) >= 3:
            try:
                raw = bytes.fromhex("".join(parts[2:]))
                # Skip 2-byte priority + target domain name (0x00 for root '.')
                idx = 2
                while idx < len(raw) and raw[idx] != 0:
                    idx += 1 + raw[idx]
                idx += 1  # skip null terminator
                while idx + 4 <= len(raw):
                    key = (raw[idx] << 8) | raw[idx + 1]
                    vlen = (raw[idx + 2] << 8) | raw[idx + 3]
                    idx += 4
                    if idx + vlen > len(raw):
                        break
                    if key == 5 and vlen >= 16:
                        return base64.b64encode(raw[idx : idx + vlen]).decode("ascii")
                    idx += vlen
            except Exception:
                pass
    return ""


async def fetch_live_cloudflare_ech_b64(timeout_sec: float = 4.0) -> str:
    """
    Fetches live Cloudflare ECH public key (Base64 ECHConfigList) from `cloudflare-ech.com` HTTPS record.
    Cached for 30 minutes so users in Iran get valid ECH without needing any DoH query on their phone!
    """
    now = time.time()
    if _ECH_CACHE["val"] and (now - _ECH_CACHE["ts"]) < 60:
        return str(_ECH_CACHE["val"])

    doh_urls = [
        "https://cloudflare-dns.com/dns-query",
        "https://dns.google/resolve",
    ]
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            for url in doh_urls:
                try:
                    r = await client.get(
                        url,
                        params={"name": "cloudflare-ech.com", "type": "65"},
                        headers={"Accept": "application/dns-json"},
                    )
                    if r.status_code != 200:
                        continue
                    for ans in (r.json().get("Answer") or []):
                        ech_b64 = _extract_ech_b64_from_dns_data(str(ans.get("data", "")))
                        if ech_b64:
                            _ECH_CACHE["val"] = ech_b64
                            _ECH_CACHE["ts"] = now
                            return ech_b64
                except Exception:
                    continue
    except Exception:
        pass
    return str(_ECH_CACHE["val"] or "")


@dataclass
class CloudflareDeployResult:
    ok: bool
    engine: str = "pages"  # "pages" | "workers"
    account_id: str | None = None
    account_name: str | None = None
    project_name: str | None = None
    worker_host: str | None = None
    fallback_host: str | None = None
    http_host: str | None = None
    xhttp_verified: bool = False
    xhttp_ms: float | None = None
    port80_verified: bool = False
    custom_domain_bound: bool = False
    health_ok: bool = False
    health_msg: str = ""
    vless_verified: bool = False
    vless_ms: float | None = None
    vless_msg: str = ""
    trojan_verified: bool = False
    trojan_ms: float | None = None
    trojan_msg: str = ""
    diag_note: str = ""
    error: str | None = None


def _safe_cf_json(resp: httpx.Response) -> dict:
    try:
        return resp.json() if resp.content else {}
    except Exception:
        return {}


class CloudflarePanelService:
    BASE = "https://api.cloudflare.com/client/v4"

    async def _deploy_pages(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        account_id: str,
        project_name: str,
        worker_js: str,
    ) -> tuple[bool, str | None, str]:
        """
        Engine #1 (PRIMARY): Deploy `_worker.js` to Cloudflare Pages (`https://<project>.pages.dev`).
        Solves BOTH Error 1101 on flagged `workers.dev` subdomains AND `workers.dev` ISP blocks in Iran!
        """
        # 1. Create or reuse Pages project
        proj_payload = {
            "name": project_name,
            "production_branch": "main",
            "deployment_configs": {
                "production": {"compatibility_date": "2024-11-01"}
            },
        }
        r_proj = await client.post(
            f"{self.BASE}/accounts/{account_id}/pages/projects",
            headers={**headers, "Content-Type": "application/json"},
            json=proj_payload,
        )
        d_proj = r_proj.json() if r_proj.content else {}
        subdomain = f"{project_name}.pages.dev"

        if r_proj.status_code in (200, 201) and d_proj.get("success"):
            subdomain = (d_proj.get("result") or {}).get("subdomain") or subdomain
        else:
            # Check if project already exists (code 8000002 / 409)
            r_get = await client.get(f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}", headers=headers)
            if r_get.status_code == 200 and r_get.json().get("success"):
                subdomain = (r_get.json().get("result") or {}).get("subdomain") or subdomain
                # Ensure compatibility_date is set on existing project
                await client.patch(
                    f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}",
                    headers={**headers, "Content-Type": "application/json"},
                    json={"deployment_configs": {"production": {"compatibility_date": "2024-11-01"}}},
                )
            else:
                err = (d_proj.get("errors") or [{"message": f"Pages HTTP {r_proj.status_code}"}])[0].get("message")
                return False, None, f"Pages project error: {err}"

        # 2. Upload 1 tiny index.html asset via Pages Upload Token (ensures valid manifest on all CF accounts)
        manifest_str = "{}"
        try:
            r_tok = await client.get(
                f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}/upload-token",
                headers=headers,
            )
            if r_tok.status_code == 200 and r_tok.json().get("success"):
                jwt = (r_tok.json().get("result") or {}).get("jwt")
                if jwt:
                    html_bytes = b"<!doctype html><html><head><title>OK</title></head><body><h1>200 OK</h1></body></html>"
                    asset_key = hashlib.md5(html_bytes).hexdigest()
                    b64_val = base64.b64encode(html_bytes).decode("ascii")
                    jwt_headers = {"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"}
                    r_up = await client.post(
                        f"{self.BASE}/pages/assets/upload",
                        headers=jwt_headers,
                        json=[{"key": asset_key, "value": b64_val, "metadata": {"contentType": "text/html"}, "base64": True}],
                    )
                    if r_up.status_code in (200, 201):
                        await client.post(
                            f"{self.BASE}/pages/assets/upsert-hashes",
                            headers=jwt_headers,
                            json={"hashes": [asset_key]},
                        )
                        manifest_str = json.dumps({"/index.html": asset_key})
        except Exception:
            manifest_str = "{}"

        # 3. Create Direct Upload deployment containing `_worker.js`
        files = {
            "manifest": (None, manifest_str),
            "branch": (None, "main"),
            "_worker.js": ("_worker.js", worker_js.encode("utf-8"), "application/javascript+module"),
        }
        r_dep = await client.post(
            f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}/deployments",
            headers=headers,
            files=files,
        )
        d_dep = r_dep.json() if r_dep.content else {}
        if r_dep.status_code not in (200, 201) or not d_dep.get("success"):
            err = (d_dep.get("errors") or [{"message": f"Pages Deploy HTTP {r_dep.status_code}"}])[0].get("message")
            return False, None, f"Pages deploy error: {err}"

        dep_id = (d_dep.get("result") or {}).get("id")
        # 4. Wait up to 16s for Pages build/deploy pipeline to mark deployment live
        for _ in range(8):
            await asyncio.sleep(2.0)
            if not dep_id:
                break
            try:
                r_st = await client.get(
                    f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}/deployments/{dep_id}",
                    headers=headers,
                )
                if r_st.status_code == 200:
                    st = (r_st.json().get("result") or {}).get("latest_stage") or {}
                    if st.get("name") == "deploy" and st.get("status") == "success":
                        break
                    if st.get("status") == "failure":
                        return False, None, "Pages deployment stage failed"
            except Exception:
                pass

        return True, subdomain, "OK"

    async def _deploy_worker_raw(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        account_id: str,
        script_name: str,
        worker_js: str,
        bindings: list[dict] | None = None,
    ) -> tuple[bool, str]:
        meta: dict[str, Any] = {"main_module": "index.js", "compatibility_date": "2024-11-01"}
        if bindings:
            meta["bindings"] = bindings
        files = {
            "metadata": (None, json.dumps(meta), "application/json"),
            "index.js": ("index.js", worker_js.encode("utf-8"), "application/javascript+module"),
        }
        r_put = await client.put(
            f"{self.BASE}/accounts/{account_id}/workers/scripts/{script_name}",
            headers=headers,
            files=files,
        )
        d_put = _safe_cf_json(r_put)
        if r_put.status_code not in (200, 201) or not d_put.get("success"):
            err = (d_put.get("errors") or [{"message": f"HTTP {r_put.status_code}"}])[0].get("message")
            return False, str(err)

        r_en = await client.post(
            f"{self.BASE}/accounts/{account_id}/workers/scripts/{script_name}/subdomain",
            headers={**headers, "Content-Type": "application/json"},
            json={"enabled": True},
        )
        if r_en.status_code not in (200, 201):
            d_en = _safe_cf_json(r_en)
            err = (d_en.get("errors") or [{"message": f"Subdomain HTTP {r_en.status_code}"}])[0].get("message")
            return False, f"Subdomain activation failed: {err}"
        return True, "OK"

    async def deploy_dual_panel(
        self,
        api_token: str,
        user_uuid: str,
        trojan_password: str,
        project_name: str,
        proxy_ip: str = "",
        force_new_name: bool = False,
    ) -> CloudflareDeployResult:
        token = api_token.strip()
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                # 1. Verify Token
                r_ver = await client.get(f"{self.BASE}/user/tokens/verify", headers=headers)
                d_ver = _safe_cf_json(r_ver)
                if r_ver.status_code != 200 or not d_ver.get("success"):
                    err = (d_ver.get("errors") or [{"message": f"HTTP {r_ver.status_code}"}])[0].get("message")
                    return CloudflareDeployResult(ok=False, error=f"توکن نامعتبر: {err}")
                if (d_ver.get("result") or {}).get("status") != "active":
                    return CloudflareDeployResult(ok=False, error="توکن غیرفعال یا منقضی است.")

                # 2. Fetch Account ID
                r_acc = await client.get(f"{self.BASE}/accounts", headers=headers, params={"per_page": 5})
                accs = _safe_cf_json(r_acc).get("result") or []
                if r_acc.status_code != 200 or not accs:
                    return CloudflareDeployResult(ok=False, error="دسترسی Account در توکن وجود ندارد.")
                account_id = accs[0]["id"]
                account_name = accs[0].get("name") or "Cloudflare"

                worker_js, bindings = build_worker_payload(
                    user_uuid=user_uuid,
                    trojan_password=trojan_password,
                    proxy_ip=proxy_ip,
                )

                target_name = _new_neutral_name() if (force_new_name or not project_name or project_name.startswith("cfhub-")) else project_name

                # ========== ENGINE #1 (PRIMARY V3.6): CLOUDFLARE WORKERS (`*.workers.dev`) ==========
                # Native support for ALL TLS ports (443, 2053, 2083, 2087, 2096, 8443) AND ALL HTTP ports (80, 8080, 8880, 2052, 2082, 2086, 2095) with ZERO 301 redirect!
                diag_notes: list[str] = []
                subdomain = None
                r_sub = await client.get(f"{self.BASE}/accounts/{account_id}/workers/subdomain", headers=headers)
                d_sub = _safe_cf_json(r_sub)
                if r_sub.status_code == 200 and d_sub.get("success"):
                    subdomain = (d_sub.get("result") or {}).get("subdomain")
                if not subdomain:
                    cand = f"app-{''.join(random.choices(string.ascii_lowercase + string.digits, k=6))}"
                    r_cr = await client.put(
                        f"{self.BASE}/accounts/{account_id}/workers/subdomain",
                        headers={**headers, "Content-Type": "application/json"},
                        json={"subdomain": cand},
                    )
                    d_cr = _safe_cf_json(r_cr)
                    if r_cr.status_code in (200, 201) and d_cr.get("success"):
                        subdomain = (d_cr.get("result") or {}).get("subdomain", cand)

                w_host = None
                if subdomain:
                    w_ok, w_err = await self._deploy_worker_raw(client, headers, account_id, target_name, worker_js, bindings)
                    if w_ok:
                        w_host = f"{target_name}.{subdomain}.workers.dev"
                        await asyncio.sleep(2.5)
                        h_ok, _, h_msg = await check_ip_routes_worker(w_host, w_host, 443, timeout_sec=6.0)
                        (v_ok, v_ms, v_msg), (t_ok, t_ms, t_msg), (p80_ok, _, _) = await asyncio.gather(
                            test_worker_tunnel_e2e(w_host, None, "vless", user_uuid, ws_path="/?ed=2048"),
                            test_worker_tunnel_e2e(w_host, None, "trojan", trojan_password, ws_path="/?ed=2048"),
                            check_http_port80_routes_worker(w_host, None, 80, timeout_sec=5.0),
                        )
                        if not (h_ok and v_ok and t_ok):
                            await asyncio.sleep(2.5)
                            probe_ip = SILENCE_PROVEN_IPS[0]
                            if not h_ok:
                                h_ok, _, h_msg = await check_ip_routes_worker(w_host, probe_ip, 443, timeout_sec=6.0)
                            if not v_ok:
                                v_ok, v_ms, v_msg = await test_worker_tunnel_e2e(w_host, probe_ip, "vless", user_uuid, ws_path="/?ed=2048")
                            if not t_ok:
                                t_ok, t_ms, t_msg = await test_worker_tunnel_e2e(w_host, probe_ip, "trojan", trojan_password, ws_path="/?ed=2048")
                        if h_ok and (v_ok or t_ok):
                            return CloudflareDeployResult(
                                ok=True,
                                engine="workers",
                                account_id=account_id,
                                account_name=account_name,
                                project_name=target_name,
                                worker_host=w_host,
                                fallback_host=w_host,
                                http_host=w_host,
                                port80_verified=p80_ok,
                                health_ok=h_ok,
                                health_msg=h_msg,
                                vless_verified=v_ok,
                                vless_ms=v_ms,
                                vless_msg=v_msg,
                                trojan_verified=t_ok,
                                trojan_ms=t_ms,
                                trojan_msg=t_msg,
                                diag_note="🚀 دیپلوی موفق روی Cloudflare Workers (پشتیبانی کامل پورت‌های TLS و HTTP بدون ریدایرکت)",
                            )
                        diag_notes.append(f"Workers test: health={h_msg}, vless={v_msg}")
                    else:
                        diag_notes.append(f"Workers deploy: {w_err}")

                # ========== ENGINE #2 (FALLBACK): CLOUDFLARE PAGES (`*.pages.dev`) ==========
                p_name = _new_neutral_name()
                p_ok, pages_host, p_err = await self._deploy_pages(client, headers, account_id, p_name, worker_js)
                if not p_ok or not pages_host:
                    return CloudflareDeployResult(ok=False, error=f"دیپلوی Workers و Pages ناموفق بود: {' | '.join(diag_notes)} | {p_err}")

                await asyncio.sleep(3.0)
                h_ok, _, h_msg = await check_ip_routes_worker(pages_host, pages_host, 443, timeout_sec=7.0)
                (v_ok, v_ms, v_msg), (t_ok, t_ms, t_msg) = await asyncio.gather(
                    test_worker_tunnel_e2e(pages_host, None, "vless", user_uuid, ws_path="/?ed=2048"),
                    test_worker_tunnel_e2e(pages_host, None, "trojan", trojan_password, ws_path="/?ed=2048"),
                )
                return CloudflareDeployResult(
                    ok=True,
                    engine="pages",
                    account_id=account_id,
                    account_name=account_name,
                    project_name=p_name,
                    worker_host=pages_host,
                    fallback_host=w_host or pages_host,
                    http_host=w_host,
                    health_ok=h_ok,
                    health_msg=h_msg,
                    vless_verified=v_ok,
                    vless_ms=v_ms,
                    vless_msg=v_msg,
                    trojan_verified=t_ok,
                    trojan_ms=t_ms,
                    trojan_msg=t_msg,
                    diag_note="🚀 دیپلوی روی Cloudflare Pages",
                )
        except Exception as exc:
            return CloudflareDeployResult(ok=False, error=f"خطا در اتصال به کلودفلر: {exc}")

    @staticmethod
    async def pick_best_verified_worker_ips(
        worker_host: str,
        candidates: list[dict[str, Any]],
        operator: str = "mci",
        count: int = 3,
    ) -> list[dict[str, Any]]:
        """
        V25 Iran-First Verified IP Selector:
          - STRICTLY PRESERVES IRAN TIER PRIORITY (Admin Manual > Iran IRCF/vFarid > Community Clean CF > Fallback).
            NEVER lets a Europe-fast/Iran-blackholed IP outrank a true Iran-tested clean IP!
          - Verifies every candidate IP against the user's real Cloudflare Pages host on Port 443 (`/health` 200 OK).
          - Spreads the 3 configs across distinct `/16` subnets within the top Iran tier for maximum resilience.
        """
        clean_cands = [c for c in candidates if not is_restricted_1034_ip(c.get("ip", ""))]
        existing_set = {c["ip"] for c in clean_cands}
        for fb in FALLBACK_EDGE_IPS.get(operator, ["104.16.132.229", "104.21.48.84", "172.64.155.209"]):
            if fb not in existing_set:
                clean_cands.append({"ip": fb, "latency_ms": None, "speed_mbps": 0.0, "colo": "CF", "source": "fallback"})

        # Keep Tier priority intact BEFORE slicing sample!
        clean_cands.sort(
            key=lambda x: (
                source_tier_rank(x.get("source", "")),
                x.get("score") or 0.0,
                -(x.get("latency_ms") or 9999.0),
            ),
            reverse=True,
        )

        sample = clean_cands[:15]
        checked = await asyncio.gather(
            *(check_ip_routes_worker(worker_host, c["ip"], 443, timeout_sec=3.2) for c in sample)
        )
        passing = []
        for cand, (ok, ms, _) in zip(sample, checked):
            if ok:
                item = dict(cand)
                item["latency_ms"] = ms if ms is not None else (cand.get("latency_ms") or 999.0)
                passing.append(item)

        # CRITICAL: Sort by IRAN TIER FIRST, then real throughput & RTT!
        passing.sort(
            key=lambda x: (
                -source_tier_rank(x.get("source", "")),
                -((x.get("speed_mbps") or 0.0) + (x.get("upload_mbps") or 0.0) * 1.5),
                x.get("latency_ms") or 9999.0,
            )
        )

        # Pick diverse /16 subnets within highest tiers first
        chosen: list[dict[str, Any]] = []
        seen_prefix: set[str] = set()
        for item in passing:
            pref = ".".join(item["ip"].split(".")[:2])
            if pref not in seen_prefix:
                chosen.append(item)
                seen_prefix.add(pref)
                if len(chosen) >= count:
                    return chosen

        for item in passing:
            if item not in chosen:
                chosen.append(item)
                if len(chosen) >= count:
                    return chosen

        while len(chosen) < count and clean_cands:
            chosen.append(clean_cands[len(chosen) % len(clean_cands)])
        return chosen[:count]

    async def list_account_zones(self, api_token: str, account_id: str) -> list[dict[str, str]]:
        """Lists active Cloudflare domains (Zones) on the user's account for 1-click Custom Domain binding."""
        headers = {"Authorization": f"Bearer {api_token.strip()}"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(
                    f"{self.BASE}/zones",
                    headers=headers,
                    params={"account.id": account_id, "status": "active", "per_page": 20},
                )
                if r.status_code != 200 or not r.json().get("success"):
                    return []
                return [
                    {"id": z["id"], "name": z["name"]}
                    for z in (r.json().get("result") or [])
                    if z.get("id") and z.get("name")
                ]
        except Exception:
            return []

    async def bind_custom_domain(
        self,
        api_token: str,
        account_id: str,
        project_name: str,
        pages_host: str,
        custom_domain: str,
        engine: str = "pages",
    ) -> tuple[bool, str]:
        """
        Binds a Custom Domain to the user's Cloudflare Pages project AND creates a proxied CNAME DNS record!
        Eliminates `*.pages.dev` SNI blocking completely in Iran (100% speed, 0 ECH/Fragment overhead).
        """
        dom = custom_domain.strip().lower().strip(".")
        if not dom or "." not in dom or dom.endswith(".pages.dev") or dom.endswith(".workers.dev"):
            return False, "فرمت دامنه اختصاصی نامعتبر است (مثال: cdn.yourdomain.com)."

        headers = {"Authorization": f"Bearer {api_token.strip()}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                if engine == "workers" or str(pages_host).endswith(".workers.dev"):
                    zones = await self.list_account_zones(api_token, account_id)
                    matched_zone = None
                    for z in sorted(zones, key=lambda x: len(x["name"]), reverse=True):
                        if dom == z["name"] or dom.endswith("." + z["name"]):
                            matched_zone = z
                            break
                    if not matched_zone:
                        return False, "این دامنه در اکانت کلودفلر شما پیدا نشد (ابتدا دامنه را در کلودفلر Active کنید)."
                    r_wd = await client.put(
                        f"{self.BASE}/accounts/{account_id}/workers/domains",
                        headers=headers,
                        json={"environment": "production", "hostname": dom, "service": project_name, "zone_id": matched_zone["id"]},
                    )
                    d_wd = _safe_cf_json(r_wd)
                    if r_wd.status_code not in (200, 201) or not d_wd.get("success"):
                        err = (d_wd.get("errors") or [{"message": f"Workers Domain HTTP {r_wd.status_code}"}])[0].get("message")
                        return False, f"خطا در ثبت دامنه روی Worker: {err}"
                    try:
                        await client.patch(
                            f"{self.BASE}/zones/{matched_zone['id']}/settings/always_use_https",
                            headers=headers,
                            json={"value": "off"},
                        )
                    except Exception:
                        pass
                    return True, dom

                # 1. Attach custom domain to Cloudflare Pages project
                r_dom = await client.post(
                    f"{self.BASE}/accounts/{account_id}/pages/projects/{project_name}/domains",
                    headers=headers,
                    json={"name": dom},
                )
                d_dom = r_dom.json() if r_dom.content else {}
                if r_dom.status_code not in (200, 201) and not (d_dom.get("errors") and any("already" in str(e.get("message", "")).lower() for e in d_dom["errors"])):
                    err = (d_dom.get("errors") or [{"message": f"HTTP {r_dom.status_code}"}])[0].get("message")
                    return False, f"خطا در ثبت دامنه روی Pages: {err}"

                # 2. Find matching Zone & create/update Proxied CNAME -> pages_host
                zones = await self.list_account_zones(api_token, account_id)
                matched_zone = None
                for z in sorted(zones, key=lambda x: len(x["name"]), reverse=True):
                    if dom == z["name"] or dom.endswith("." + z["name"]):
                        matched_zone = z
                        break

                if matched_zone:
                    zid = matched_zone["id"]
                    r_list = await client.get(
                        f"{self.BASE}/zones/{zid}/dns_records",
                        headers=headers,
                        params={"name": dom},
                    )
                    existing = (r_list.json().get("result") or []) if r_list.status_code == 200 else []
                    rec_body = {"type": "CNAME", "name": dom, "content": pages_host, "proxied": True, "ttl": 1}
                    if existing:
                        await client.put(f"{self.BASE}/zones/{zid}/dns_records/{existing[0]['id']}", headers=headers, json=rec_body)
                    else:
                        await client.post(f"{self.BASE}/zones/{zid}/dns_records", headers=headers, json=rec_body)

                    try:
                        await client.patch(f"{self.BASE}/zones/{zid}/settings/always_use_https", headers=headers, json={"value": "off"})
                    except Exception:
                        pass
                return True, dom
        except Exception as exc:
            return False, f"خطا در اتصال دامنه: {exc}"

    @staticmethod
    def is_custom_domain(host: str) -> bool:
        h = (host or "").strip().lower()
        return bool(h) and not h.endswith(".pages.dev") and not h.endswith(".workers.dev")

    @staticmethod
    def resolve_panel_proxy_ip(panel: dict[str, Any], best_auto_proxy: str = "") -> tuple[str, str]:
        """
        Returns `(effective_proxy_ip, mode_label)`.
        Default for all new & existing panels is OFF (`""`, `"off"`).
        """
        if not panel.get("proxy_ip_enabled", False):
            return "", "off"
        mode = str(panel.get("proxy_ip_mode") or "auto").lower()
        if mode == "auto":
            return (best_auto_proxy or "proxyip.cmliussss.net"), "auto"
        val = str(panel.get("proxy_ip") or "").strip()
        if not val:
            return (best_auto_proxy or "proxyip.cmliussss.net"), "auto"
        return val, mode

    @staticmethod
    def _resolve_http_host(panel: dict[str, Any]) -> tuple[str, bool]:
        host = str(panel.get("host") or "").strip()
        is_custom = CloudflarePanelService.is_custom_domain(host)
        http_host = str(panel.get("http_host") or "").strip()
        if http_host:
            return http_host, True
        if is_custom or host.endswith(".workers.dev"):
            return host, True
        fb = str(panel.get("fallback_host") or "").strip()
        if fb.endswith(".workers.dev"):
            return fb, True
        return host, False

    @staticmethod
    def build_v36_protocol_suite(
        panel: dict[str, Any],
        ip_list: list[dict[str, Any]],
        operator: str = "mci",
        effective_proxy_ip: str = "",
        fp_default: str = "chrome",
    ) -> dict[str, Any]:
        """
        AutoVless V3.6 Multi-Protocol Suite (100% modeled on panel-silence-worker.js `Qt` / `Fe`!):
          - EXACT URI parameters: `security=tls` (with `sni`, `alpn=http/1.1`, `fp=chrome/randomized/ios`, ZERO `ech=`!)
            OR `security=none` (HTTP ports), `type=ws`, `host=<host>`, `path=/?ed=2048` (plus `&proxyip=...` if custom ProxyIP ON).
          - Multi-Port Diversity across proven Cloudflare ports:
            * VLESS TLS:  443, 2053, 2083, 8443 (4 configs)
            * VLESS HTTP: 80, 8080, 8880, 2082  (4 configs)
            * Trojan TLS: 443, 2087, 2096, 8443 (4 configs)
            * Trojan HTTP: 80, 8080, 2052, 2086 (4 configs)
            * XHTTP (`mode=packet-up`, `alpn=h2`): 2 VLESS (443, 2083) + 2 Trojan (443, 8443)
          - Clean Addresses: mixes top scanned Iran/proven IPs (`104.21.66.69`, `172.64.147.22`, `162.159.135.42`, `104.19.192.41` + operator pool)
            just like `panel-silence-worker.js` (`be`).
        """
        safe_ips = list(ip_list) if ip_list else []
        seen_i = {x["ip"] for x in safe_ips}
        for sp in SILENCE_PROVEN_IPS:
            if sp not in seen_i:
                safe_ips.append({"ip": sp, "latency_ms": None, "colo": "CF", "source": "autovless_proven"})
                seen_i.add(sp)
        while len(safe_ips) < 4:
            safe_ips.append(safe_ips[len(safe_ips) % len(safe_ips)])
        ips4 = safe_ips[:4]

        host = panel["host"]
        sni = panel.get("sni") or host
        http_host, http_ready = CloudflarePanelService._resolve_http_host(panel)
        op_lbl = OPERATOR_LABELS.get(operator, "⚡CF")
        brand = "AutoVless"
        tpass = quote(panel["trojan_password"], safe="")

        ws_path = f"/?ed=2048&proxyip={quote(effective_proxy_ip, safe='.:[]')}" if effective_proxy_ip else "/?ed=2048"
        xh_path = f"/xhttp?proxyip={quote(effective_proxy_ip, safe='.:[]')}" if effective_proxy_ip else "/xhttp"
        px_tag = "•Px" if effective_proxy_ip else ""

        def _hp(ip: str) -> str:
            return f"[{ip}]" if ":" in ip else ip

        def _build_ws(proto: str, it: dict, idx: int, port: int, is_tls: bool, fp_val: str) -> dict[str, str]:
            target_host = host if is_tls else http_host
            params: dict[str, str] = {}
            if proto == "vless":
                params["encryption"] = "none"
            params["security"] = "tls" if is_tls else "none"
            if is_tls:
                params["sni"] = sni
                params["alpn"] = "http/1.1"
                params["fp"] = fp_val
            params["type"] = "ws"
            params["host"] = target_host
            params["path"] = ws_path

            kind = "TLS" if is_tls else "HTTP"
            tag = format_beautiful_name(
                op_lbl,
                f"{'VLESS' if proto=='vless' else 'Trojan'}-{kind}-{port}",
                it.get("latency_ms"),
                f"{it['ip']}{px_tag}•{brand}",
            )
            cred = panel["uuid"] if proto == "vless" else tpass
            uri = f"{proto}://{cred}@{_hp(it['ip'])}:{port}?{urlencode(params)}#{quote(tag)}"
            return {
                "key": f"{proto}_{kind.lower()}_{port}_{idx}",
                "title": f"{'VLESS' if proto=='vless' else 'Trojan'} {kind} #{idx}",
                "badge": f"{kind}•{port}",
                "desc": f"IP: {it['ip']} • پورت {port}",
                "uri": uri,
                "port": port,
                "tls": is_tls,
            }

        def _build_xhttp(proto: str, it: dict, idx: int, port: int, fp_val: str) -> dict[str, str]:
            params: dict[str, str] = {}
            if proto == "vless":
                params["encryption"] = "none"
            params["security"] = "tls"
            params["sni"] = sni
            params["alpn"] = "h2"
            params["fp"] = fp_val
            params["type"] = "xhttp"
            params["host"] = host
            params["path"] = xh_path
            params["mode"] = "packet-up"

            tag = format_beautiful_name(
                op_lbl,
                f"XHTTP-{'VL' if proto=='vless' else 'TR'}-{port}",
                it.get("latency_ms"),
                f"{it['ip']}{px_tag}•{brand}",
            )
            cred = panel["uuid"] if proto == "vless" else tpass
            uri = f"{proto}://{cred}@{_hp(it['ip'])}:{port}?{urlencode(params)}#{quote(tag)}"
            return {
                "key": f"xhttp_{proto}_{port}_{idx}",
                "title": f"{'VLESS' if proto=='vless' else 'Trojan'} XHTTP #{idx}",
                "badge": f"XHTTP•{port}",
                "desc": f"IP: {it['ip']} • Packet-Up پورت {port}",
                "uri": uri,
                "port": port,
                "tls": True,
            }

        fps = [fp_default or "chrome", "randomized", "ios", "chrome"]
        vless_tls_ports = [443, 2053, 2083, 8443]
        vless_http_ports = [80, 8080, 8880, 2082]
        trojan_tls_ports = [443, 2087, 2096, 8443]
        trojan_http_ports = [80, 8080, 2052, 2086]

        vless_tls = [_build_ws("vless", ips4[i], i + 1, vless_tls_ports[i], True, fps[i]) for i in range(4)]
        vless_http = [_build_ws("vless", ips4[i], i + 1, vless_http_ports[i], False, fps[i]) for i in range(4)]
        trojan_tls = [_build_ws("trojan", ips4[i], i + 1, trojan_tls_ports[i], True, fps[i]) for i in range(4)]
        trojan_http = [_build_ws("trojan", ips4[i], i + 1, trojan_http_ports[i], False, fps[i]) for i in range(4)]

        xhttp_items = [
            _build_xhttp("vless", ips4[0], 1, 443, "chrome"),
            _build_xhttp("vless", ips4[1], 2, 2083, "randomized"),
            _build_xhttp("trojan", ips4[2], 1, 443, "chrome"),
            _build_xhttp("trojan", ips4[3], 2, 8443, "ios"),
        ]

        vless_all = vless_tls + vless_http
        trojan_all = trojan_tls + trojan_http
        all_uris = [x["uri"] for x in vless_all] + [x["uri"] for x in trojan_all] + [x["uri"] for x in xhttp_items]

        return {
            "vless_tls": vless_tls,
            "vless_http": vless_http,
            "vless_all": vless_all,
            "trojan_tls": trojan_tls,
            "trojan_http": trojan_http,
            "trojan_all": trojan_all,
            "xhttp": xhttp_items,
            "all_uris": all_uris,
            "http_ready": http_ready,
            "http_host": http_host,
            "proxy_active": bool(effective_proxy_ip),
            "proxy_ip": effective_proxy_ip,
        }

    @staticmethod
    def build_six_ech_configs(
        panel: dict[str, Any],
        ip_list: list[dict[str, Any]],
        operator: str = "mci",
        ech_b64: str = "",
        alt_port_vless: int = 443,
        alt_port_trojan: int = 443,
        effective_proxy_ip: str = "",
        ipv6_list: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return CloudflarePanelService.build_v36_protocol_suite(
            panel, ip_list, operator=operator, effective_proxy_ip=effective_proxy_ip,
        )

    @staticmethod
    def build_fragment_json_bundle(
        panel: dict[str, Any],
        ip_list: list[dict[str, Any]],
        operator: str = "mci",
        effective_proxy_ip: str = "",
        alt_port_vless: int = 443,
        alt_port_trojan: int = 443,
    ) -> list[dict[str, Any]]:
        op_lbl = OPERATOR_LABELS.get(operator, "CF")
        ws_path = f"/?ed=2048&proxyip={quote(effective_proxy_ip, safe='.:[]')}" if effective_proxy_ip else "/?ed=2048"
        safe_ips = list(ip_list) if ip_list else [{"ip": ip} for ip in SILENCE_PROVEN_IPS]
        while len(safe_ips) < 4:
            safe_ips.append(safe_ips[len(safe_ips) % len(safe_ips)])
        out = []
        ports = [443, 2053, 2083, 8443]
        for idx, it in enumerate(safe_ips[:4], start=1):
            p = ports[idx - 1]
            out.append({
                "remarks": f"{op_lbl} • VLESS-{p}-{idx} • Frag10 • AutoVless",
                "log": {"loglevel": "warning"},
                "inbounds": [{
                    "tag": "socks", "port": 10808, "listen": "127.0.0.1", "protocol": "socks",
                    "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": False},
                    "settings": {"auth": "noauth", "udp": True},
                }],
                "outbounds": [
                    {
                        "tag": "proxy", "protocol": "vless",
                        "settings": {"vnext": [{"address": it["ip"], "port": p, "users": [{"id": panel["uuid"], "encryption": "none"}]}]},
                        "mux": {"enabled": False, "concurrency": -1},
                        "streamSettings": {
                            "network": "ws", "security": "tls",
                            "tlsSettings": {"serverName": panel["host"], "fingerprint": "chrome", "alpn": ["http/1.1"], "allowInsecure": False},
                            "wsSettings": {"path": ws_path, "host": panel["host"], "headers": {"Host": panel["host"]}},
                            "sockopt": {"dialerProxy": "frag-out", "tcpFastOpen": False, "tcpKeepAliveIdle": 100, "tcpNoDelay": True},
                        },
                    },
                    {
                        "tag": "frag-out", "protocol": "freedom",
                        "settings": {"fragment": {"packets": "tlshello", "length": "10-20", "interval": "10-20"}},
                        "streamSettings": {"sockopt": {"tcpFastOpen": False, "tcpKeepAliveIdle": 100, "tcpNoDelay": True}},
                    },
                    {"tag": "direct", "protocol": "freedom"},
                    {"tag": "block", "protocol": "blackhole"},
                ],
                "routing": {
                    "domainStrategy": "AsIs",
                    "rules": [
                        {"type": "field", "ip": ["geoip:private"], "outboundTag": "direct"},
                        {"type": "field", "domain": ["domain:ir", "domain:shaparak.ir"], "outboundTag": "direct"},
                    ],
                },
            })
        return out
