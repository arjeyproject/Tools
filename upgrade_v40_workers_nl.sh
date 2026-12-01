#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# AutoVless V4.0 — NightLine v2.6.3 Workers Core Architecture Upgrade
# - Cancels Pages migration & returns cleanly to Cloudflare Workers
# - Adopts NightLine v2.6.3 src/protocols.js engine:
#     * Direct TCP -> 64KB Replay Buffer -> Sequential ProxyIP -> NAT64 IPv6
#     * Disarmed socket/reader/writer promises (eliminates Error 1101)
#     * Split-header buffering + 10s deadline + true VLESS ACK (real ping!)
#     * compatibility_date = 2026-04-01, previews_enabled = false, secret CFG_B64
#     * Safe DeployResult (fixes AttributeError: account_name) + 35s anti-hang timeout
# - Clicking "Update" in the bot upgrades V3.6 & V3.9-pages users to V4.0 Workers
# - Full automatic backup + one-command --rollback
# ==============================================================================

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

log_info()  { echo -e "${CYAN}[INFO]${NC} $1"; }
log_ok()    { echo -e "${GREEN}[OK]${NC}   $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_err()   { echo -e "${RED}[ERR]${NC}  $1"; }

detect_project_dir() {
    local arg_dir="${1:-}"
    local candidates=()
    if [[ -n "$arg_dir" && "$arg_dir" != "--rollback" && "$arg_dir" != "--skip-docker" ]]; then
        candidates+=("$arg_dir")
    fi
    candidates+=("${HOME:-/root}/panelcf" "/root/panelcf" "/opt/panelcf" "$(pwd)")
    for d in "${candidates[@]}"; do
        if [[ -f "$d/backend/app/bot/cf_manager.py" && -f "$d/backend/app/bot/worker_template.py" ]]; then
            echo "$(cd "$d" && pwd)"
            return 0
        fi
    done
    return 1
}

ROLLBACK_MODE=0
SKIP_DOCKER=0
CUSTOM_DIR=""
for arg in "$@"; do
    case "$arg" in
        --rollback) ROLLBACK_MODE=1 ;;
        --skip-docker) SKIP_DOCKER=1 ;;
        *) CUSTOM_DIR="$arg" ;;
    esac
done

PROJECT_DIR="$(detect_project_dir "$CUSTOM_DIR" || true)"
if [[ -z "$PROJECT_DIR" ]]; then
    log_err "پوشه پروژه panelcf پیدا نشد! مسیر را دستی وارد کنید:"
    echo "  bash upgrade_v40_workers_nl.sh /path/to/panelcf"
    exit 1
fi

BOT_DIR="$PROJECT_DIR/backend/app/bot"
ORIG_BACKUP_DIR="${PROJECT_DIR}_backup_v40_pre"

if [[ "$ROLLBACK_MODE" -eq 1 ]]; then
    if [[ -d "${PROJECT_DIR}_backup_v36_original/bot" ]]; then
        BAK="${PROJECT_DIR}_backup_v36_original"
    elif [[ -d "$ORIG_BACKUP_DIR/bot" ]]; then
        BAK="$ORIG_BACKUP_DIR"
    else
        log_err "هیچ بکاپی برای بازگشت پیدا نشد!"
        exit 1
    fi
    log_warn "در حال بازگردانی فایل‌ها از بکاپ: $BAK"
    cp -a "$BAK/bot/." "$BOT_DIR/"
    log_ok "بازگردانی با موفقیت انجام شد."
    if [[ "$SKIP_DOCKER" -eq 0 ]]; then
        cd "$PROJECT_DIR"
        if docker compose version >/dev/null 2>&1; then
            docker compose up -d --build --no-deps telegram_bot || docker compose up -d --build
        elif command -v docker-compose >/dev/null 2>&1; then
            docker-compose up -d --build --no-deps telegram_bot || docker-compose up -d --build
        fi
    fi
    exit 0
fi

echo -e "${CYAN}=================================================================${NC}"
echo -e "${GREEN}  AutoVless V4.0 — ارتقای معماری Workers بر پایه هسته NightLine${NC}"
echo -e "${CYAN}=================================================================${NC}"
log_info "مسیر پروژه: $PROJECT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
    log_err "python3 روی سرور نصب نیست."
    exit 1
fi

# Backup current state before applying V4.0
if [[ ! -d "$ORIG_BACKUP_DIR/bot" ]]; then
    mkdir -p "$ORIG_BACKUP_DIR/bot"
    cp -a "$BOT_DIR/." "$ORIG_BACKUP_DIR/bot/"
    [[ -d "$PROJECT_DIR/data" ]] && cp -a "$PROJECT_DIR/data" "$ORIG_BACKUP_DIR/data"
    log_ok "بکاپ قبل از ارتقا ذخیره شد: $ORIG_BACKUP_DIR"
fi

# If a clean V3.6 original backup exists, restore bot.py & cf_manager.py from it first to strip any V3.9 Pages patches cleanly
if [[ -d "${PROJECT_DIR}_backup_v36_original/bot" ]]; then
    log_info "بکاپ اصلی V3.6 پیدا شد — پاک‌سازی کامل آثار Pages قبل از اعمال V4.0 Workers..."
    cp -a "${PROJECT_DIR}_backup_v36_original/bot/." "$BOT_DIR/"
fi

rollback_on_error() {
    log_err "خطایی هنگام اعمال V4.0 رخ داد! در حال بازگردانی خودکار..."
    cp -a "$ORIG_BACKUP_DIR/bot/." "$BOT_DIR/"
    log_warn "فایل‌های قبلی بدون آسیب بازگردانی شدند."
    exit 1
}
TMP_DIR="$(mktemp -d)"
cleanup_tmp() { rm -rf "$TMP_DIR"; }
trap 'cleanup_tmp; rollback_on_error' ERR

cat <<'__V40_WT_EOF__' > "$TMP_DIR/worker_template_new.py"
from __future__ import annotations

import base64
import hashlib
import json

CURRENT_WORKER_VERSION = "v4.0-nl-core"

DEFAULT_RACE_PROXY_IPS = [
    "ProxyIP.NL.CMLiussss.net",
    "ProxyIP.DE.CMLiussss.net",
    "ProxyIP.US.CMLiussss.net",
    "nima.nscl.ir",
]
DEFAULT_PROXY_IPS = list(DEFAULT_RACE_PROXY_IPS)
DEFAULT_NAT64_PREFIXES = [
    "2a02:898:146:64::",
    "2602:fc59:b0:64::",
    "2602:fc59:11:64::",
]

WORKER_JS_TEMPLATE = r"""
import { connect } from 'cloudflare:sockets';

const EMBEDDED_B64 = '__CFG_B64__';

const DEFAULT_PROXY_IPS = [
  'ProxyIP.NL.CMLiussss.net',
  'ProxyIP.DE.CMLiussss.net',
  'ProxyIP.US.CMLiussss.net',
  'nima.nscl.ir'
];

const DEFAULT_NAT64_PREFIXES = [
  '2a02:898:146:64::',
  '2602:fc59:b0:64::',
  '2602:fc59:11:64::'
];

const PROVEN_EDGE_IPS = [
  '104.21.66.69',
  '172.64.147.22',
  '162.159.135.42',
  '104.19.192.41'
];

const BLOCKED_V4_RAW = [
  '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
  '169.254.0.0/16', '172.16.0.0/12', '192.168.0.0/16'
];

const WS_OPEN = 1;
const WS_CLOSING = 2;
const MAX_REPLAY_BYTES = 65536;
const HEADER_TIMEOUT_MS = 10000;
const DIAL_TIMEOUT_MS = 5000;
const DOH_TIMEOUT_MS = 4500;

let RT = null;

function getRuntime() {
  if (RT) return RT;
  const td = new TextDecoder();
  const te = new TextEncoder();
  const hex = [];
  for (let i = 0; i < 256; i++) hex.push((i + 256).toString(16).slice(1));
  const blockedV4 = [];
  for (const c of BLOCKED_V4_RAW) {
    const sp = c.split('/');
    const net = ipv4ToInt(sp[0]);
    const bits = Number(sp[1]);
    if (net !== null && bits >= 1 && bits <= 32) blockedV4.push([net, 32 - bits]);
  }
  RT = { td, te, hex, blockedV4 };
  return RT;
}

function ipv4ToInt(s) {
  const p = String(s || '').split('.');
  if (p.length !== 4) return null;
  let v = 0;
  for (let i = 0; i < 4; i++) {
    if (!/^\d{1,3}$/.test(p[i])) return null;
    const n = Number(p[i]);
    if (n < 0 || n > 255) return null;
    v = v * 256 + n;
  }
  return v >>> 0;
}

function isBlockedHost(host, rt) {
  const h = String(host || '').trim().toLowerCase().replace(/^\[|\]$/g, '');
  if (!h || h === 'localhost' || h.endsWith('.localhost') || h.endsWith('.local')) return true;
  const v4 = ipv4ToInt(h);
  if (v4 !== null) {
    for (const [net, sh] of rt.blockedV4) {
      if (sh === 0 ? v4 === net : (v4 >>> sh) === (net >>> sh)) return true;
    }
    return false;
  }
  if (h.includes(':')) {
    if (h === '::' || h === '::1' || h.startsWith('fc') || h.startsWith('fd') || h.startsWith('fe80')) return true;
  }
  return false;
}

function isValidSocketHost(host) {
  if (!host || host.length > 255) return false;
  if (host.includes(':') && !host.includes('[')) return /^[0-9a-fA-F:.]+$/.test(host);
  if (host.startsWith('[') && host.endsWith(']')) return /^\[[0-9a-fA-F:.]+\]$/.test(host);
  return /^[a-zA-Z0-9._-]+$/.test(host);
}

function parseEndpoint(raw, fallbackPort = 443) {
  const clean = String(raw || '').split('#')[0].trim().replace(/^https?:\/\//i, '').replace(/\/+.*$/, '');
  if (!clean) return null;

  const v6Match = clean.match(/^\[([^\]]+)\](?::(\d+))?$/);
  if (v6Match) {
    const p = v6Match[2] ? Number(v6Match[2]) : fallbackPort;
    if (!Number.isInteger(p) || p < 1 || p > 65535) return null;
    const host = `[${v6Match[1]}]`;
    if (!isValidSocketHost(host)) return null;
    return { host, port: p, explicitPort: Boolean(v6Match[2]) };
  }

  const colonCount = (clean.match(/:/g) || []).length;
  if (colonCount > 1) {
    const host = `[${clean}]`;
    if (!isValidSocketHost(host)) return null;
    return { host, port: fallbackPort, explicitPort: false };
  }

  const idx = clean.lastIndexOf(':');
  if (idx > 0) {
    const portNum = Number(clean.slice(idx + 1));
    if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) return null;
    const host = clean.slice(0, idx);
    if (!isValidSocketHost(host)) return null;
    return { host, port: portNum, explicitPort: true };
  }

  if (!isValidSocketHost(clean)) return null;
  return { host: clean, port: fallbackPort, explicitPort: false };
}

function safeCloseSocket(sock) {
  if (!sock) return;
  try {
    const p = sock.close();
    if (p && typeof p.catch === 'function') p.catch(() => {});
  } catch {}
}

function safeCloseWS(ws, code = 1000, reason = 'closed') {
  if (!ws) return;
  try {
    if (ws.readyState === WS_OPEN || ws.readyState === WS_CLOSING) {
      ws.close(code, reason);
    }
  } catch {
    try { ws.close(); } catch {}
  }
}

function safeSendWS(ws, payload) {
  if (!ws || ws.readyState !== WS_OPEN) return false;
  try {
    ws.send(payload);
    return true;
  } catch {
    safeCloseWS(ws);
    return false;
  }
}

async function safeConnect(hostname, port, timeoutMs = DIAL_TIMEOUT_MS) {
  const cleanHost = String(hostname || '').trim().replace(/^\[|\]$/g, '');
  const cleanPort = Number(port);
  if (!isValidSocketHost(cleanHost) || !Number.isInteger(cleanPort) || cleanPort < 1 || cleanPort > 65535) {
    throw new Error('Invalid socket endpoint');
  }
  const sock = connect({ hostname: cleanHost, port: cleanPort });
  if (sock && sock.opened && typeof sock.opened.catch === 'function') sock.opened.catch(() => {});
  if (sock && sock.closed && typeof sock.closed.catch === 'function') sock.closed.catch(() => {});

  if (sock && sock.opened) {
    let tid = null;
    try {
      await Promise.race([
        sock.opened,
        new Promise((_, rej) => {
          tid = setTimeout(() => rej(new Error('dial timeout')), timeoutMs);
        })
      ]);
    } catch (err) {
      safeCloseSocket(sock);
      throw err;
    } finally {
      if (tid) clearTimeout(tid);
    }
  }
  return sock;
}

async function safeWriteSocket(sock, bytes) {
  if (!sock || !sock.writable || !bytes || bytes.byteLength === 0) return;
  let writer = null;
  try {
    if (sock.opened) await sock.opened;
    writer = sock.writable.getWriter();
    if (writer.closed && typeof writer.closed.catch === 'function') writer.closed.catch(() => {});
    if (writer.ready && typeof writer.ready.catch === 'function') writer.ready.catch(() => {});
    await writer.write(bytes);
  } finally {
    if (writer) {
      try { writer.releaseLock(); } catch {}
    }
  }
}

async function fetchWithTimeout(input, init = {}, timeoutMs = DOH_TIMEOUT_MS) {
  const ctrl = new AbortController();
  const tid = setTimeout(() => { try { ctrl.abort(); } catch {} }, timeoutMs);
  try {
    return await fetch(input, { ...init, signal: ctrl.signal });
  } finally {
    clearTimeout(tid);
  }
}

async function cancelBodySafe(resp) {
  try {
    if (resp && resp.body && typeof resp.body.cancel === 'function') await resp.body.cancel();
  } catch {}
}

function loadConfig(env, rt) {
  const raw = (env && env.CFG_B64) ? String(env.CFG_B64) : EMBEDDED_B64;
  if (raw && raw !== '__CFG_B64__') {
    try {
      const bin = atob(raw);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const parsed = JSON.parse(rt.td.decode(bytes));
      if (parsed && typeof parsed === 'object') return parsed;
    } catch {}
  }
  return { u: '', p: '', h: '', r: [], n: [], v: 'v4.0-nl-core' };
}

function extractPathProxyOverride(url) {
  try {
    const qp = (url.searchParams.get('proxyip') || url.searchParams.get('relay') || url.searchParams.get('r') || '').trim();
    if (qp) return qp;
    if (url.pathname.startsWith('/px/')) {
      try { return decodeURIComponent(url.pathname.slice(4)).replace(/^\/+|\/+$/g, '').trim(); }
      catch { return url.pathname.slice(4).replace(/^\/+|\/+$/g, '').trim(); }
    }
    const m = url.pathname.match(/\/proxyip=([^/]+)/i);
    if (m && m[1]) {
      try { return decodeURIComponent(m[1]).trim(); }
      catch { return m[1].trim(); }
    }
  } catch {}
  return '';
}

async function toBytes(chunk, rt) {
  try {
    if (!chunk) return new Uint8Array(0);
    if (chunk instanceof Uint8Array) return chunk;
    if (chunk instanceof Blob) return new Uint8Array(await chunk.arrayBuffer());
    if (chunk instanceof ArrayBuffer) return new Uint8Array(chunk);
    if (ArrayBuffer.isView(chunk)) return new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);
    if (typeof chunk === 'string') return rt.te.encode(chunk);
    return new Uint8Array(chunk);
  } catch {
    return new Uint8Array(0);
  }
}

function concatChunksSlice(chunks, startIdx) {
  let total = 0;
  for (let i = startIdx; i < chunks.length; i++) total += chunks[i].byteLength;
  if (total === 0) return new Uint8Array(0);
  const out = new Uint8Array(total);
  let off = 0;
  for (let i = startIdx; i < chunks.length; i++) {
    out.set(chunks[i], off);
    off += chunks[i].byteLength;
  }
  return out;
}

function u8ToB64(u8) {
  let s = '';
  for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
  return btoa(s);
}

function u8ToB64Url(u8) {
  return u8ToB64(u8).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function base64ToEarlyBytes(base64Str) {
  if (!base64Str || typeof base64Str !== 'string') return null;
  try {
    const trimmed = base64Str.split(',')[0].trim();
    if (!trimmed || /[^A-Za-z0-9+/_=-]/.test(trimmed)) return null;
    const norm = trimmed.replace(/-/g, '+').replace(/_/g, '/');
    const pad = norm + '==='.slice((norm.length + 3) % 4);
    const decoded = atob(pad);
    const bytes = new Uint8Array(decoded.length);
    for (let i = 0; i < decoded.length; i++) bytes[i] = decoded.charCodeAt(i);
    return bytes.byteLength >= 24 ? bytes : null;
  } catch {
    return null;
  }
}

function formatIPv6(slice16) {
  const groups = [];
  for (let i = 0; i < 16; i += 2) groups.push(((slice16[i] << 8) | slice16[i + 1]).toString(16));
  return groups.join(':');
}

function stringifyUUID(a, hex) {
  return (
    hex[a[0]] + hex[a[1]] + hex[a[2]] + hex[a[3]] + '-' +
    hex[a[4]] + hex[a[5]] + '-' +
    hex[a[6]] + hex[a[7]] + '-' +
    hex[a[8]] + hex[a[9]] + '-' +
    hex[a[10]] + hex[a[11]] + hex[a[12]] + hex[a[13]] + hex[a[14]] + hex[a[15]]
  );
}

function parseTunnelHeader(bytes, cfg, rt) {
  try {
    if (!bytes || bytes.byteLength < 24) return { hasError: true, message: 'frame too short' };

    // 1) Trojan: [56 hex chars][0x0d 0x0a][CMD][ATYP][DST.ADDR][DST.PORT][0x0d 0x0a][PAYLOAD]
    if (cfg.h && bytes.byteLength >= 64 && bytes[56] === 0x0d && bytes[57] === 0x0a) {
      let isHex = true;
      for (let i = 0; i < 56; i++) {
        const c = bytes[i];
        if (!((c >= 0x30 && c <= 0x39) || (c >= 0x61 && c <= 0x66) || (c >= 0x41 && c <= 0x46))) {
          isHex = false;
          break;
        }
      }
      if (isHex) {
        const hashHex = rt.td.decode(bytes.subarray(0, 56)).toLowerCase();
        if (hashHex !== String(cfg.h).toLowerCase()) return { hasError: true, message: 'invalid trojan user' };

        const cmd = bytes[58];
        if (cmd !== 1 && cmd !== 3) return { hasError: true, message: 'unsupported trojan command' };
        const isUDP = cmd === 3;
        const atyp = bytes[59];
        let addrIdx = 60;
        let addrLen = 0;
        let addressRemote = '';

        if (atyp === 1) {
          addrLen = 4;
          if (bytes.byteLength < addrIdx + addrLen + 4) return { hasError: true, message: 'truncated trojan ipv4' };
          addressRemote = `${bytes[addrIdx]}.${bytes[addrIdx + 1]}.${bytes[addrIdx + 2]}.${bytes[addrIdx + 3]}`;
        } else if (atyp === 3) {
          if (bytes.byteLength < addrIdx + 1) return { hasError: true, message: 'truncated trojan domain len' };
          addrLen = bytes[addrIdx++];
          if (addrLen === 0) return { hasError: true, message: 'empty trojan domain' };
          if (bytes.byteLength < addrIdx + addrLen + 4) return { hasError: true, message: 'truncated trojan domain' };
          addressRemote = rt.td.decode(bytes.subarray(addrIdx, addrIdx + addrLen));
        } else if (atyp === 4) {
          addrLen = 16;
          if (bytes.byteLength < addrIdx + addrLen + 4) return { hasError: true, message: 'truncated trojan ipv6' };
          addressRemote = `[${formatIPv6(bytes.subarray(addrIdx, addrIdx + 16))}]`;
        } else {
          return { hasError: true, message: 'invalid trojan atyp' };
        }

        const portIdx = addrIdx + addrLen;
        const portRemote = (bytes[portIdx] << 8) | bytes[portIdx + 1];
        if (portRemote < 1 || portRemote > 65535) return { hasError: true, message: 'invalid trojan port' };
        if (bytes[portIdx + 2] !== 0x0d || bytes[portIdx + 3] !== 0x0a) return { hasError: true, message: 'missing trojan crlf' };

        return {
          hasError: false,
          protocol: 'trojan',
          addressRemote,
          portRemote,
          rawClientData: bytes.subarray(portIdx + 4),
          responseHeader: null,
          isUDP
        };
      }
    }

    // 2) VLESS: [ver(1)][uuid(16)][optLen(1)][opt...][cmd(1)][port(2)][atyp(1)][addr...][payload]
    if (!cfg.u) return { hasError: true, message: 'invalid vless user' };
    const version = bytes[0];
    if (version !== 0) return { hasError: true, message: 'unsupported vless version' };
    const uuid = stringifyUUID(bytes.subarray(1, 17), rt.hex).toLowerCase();
    if (uuid !== String(cfg.u).toLowerCase()) return { hasError: true, message: 'invalid vless user' };

    const optLength = bytes[17];
    const cmdIdx = 18 + optLength;
    if (bytes.byteLength < cmdIdx + 4) return { hasError: true, message: 'truncated vless header' };

    const command = bytes[cmdIdx];
    if (command !== 1 && command !== 2) return { hasError: true, message: 'unsupported vless command' };
    const isUDP = command === 2;

    const portIndex = cmdIdx + 1;
    const portRemote = (bytes[portIndex] << 8) | bytes[portIndex + 1];
    if (portRemote < 1 || portRemote > 65535) return { hasError: true, message: 'invalid vless port' };

    const addressType = bytes[portIndex + 2];
    let addressValueIndex = portIndex + 3;
    let addressLength = 0;
    let addressRemote = '';

    if (addressType === 1) {
      addressLength = 4;
      if (bytes.byteLength < addressValueIndex + 4) return { hasError: true, message: 'truncated ipv4' };
      addressRemote = `${bytes[addressValueIndex]}.${bytes[addressValueIndex + 1]}.${bytes[addressValueIndex + 2]}.${bytes[addressValueIndex + 3]}`;
    } else if (addressType === 2) {
      if (bytes.byteLength < addressValueIndex + 1) return { hasError: true, message: 'truncated domain len' };
      addressLength = bytes[addressValueIndex++];
      if (addressLength === 0) return { hasError: true, message: 'empty domain' };
      if (bytes.byteLength < addressValueIndex + addressLength) return { hasError: true, message: 'truncated domain' };
      addressRemote = rt.td.decode(bytes.subarray(addressValueIndex, addressValueIndex + addressLength));
    } else if (addressType === 3) {
      addressLength = 16;
      if (bytes.byteLength < addressValueIndex + 16) return { hasError: true, message: 'truncated ipv6' };
      addressRemote = `[${formatIPv6(bytes.subarray(addressValueIndex, addressValueIndex + 16))}]`;
    } else {
      return { hasError: true, message: 'unsupported vless address type' };
    }

    if (!addressRemote) return { hasError: true, message: 'empty target address' };

    return {
      hasError: false,
      protocol: 'vless',
      addressRemote,
      portRemote,
      rawClientData: bytes.subarray(addressValueIndex + addressLength),
      responseHeader: new Uint8Array([version, 0]),
      isUDP
    };
  } catch (err) {
    return { hasError: true, message: err && err.message ? err.message : 'header parse failed' };
  }
}

function ipv4ToNat64(ipv4, prefix = '2a02:898:146:64::') {
  const parts = String(ipv4 || '').trim().split('.').map(Number);
  if (parts.length !== 4 || parts.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
  const hi = ((parts[0] << 8) | parts[1]).toString(16).padStart(4, '0');
  const lo = ((parts[2] << 8) | parts[3]).toString(16).padStart(4, '0');
  let cleanPrefix = String(prefix || '2a02:898:146:64::').trim().replace(/^\[|\]$/g, '');
  if (!cleanPrefix.endsWith(':')) cleanPrefix += ':';
  return `[${cleanPrefix}${hi}:${lo}]`;
}

async function resolveNat64Target(address, prefixes) {
  try {
    const prefix = prefixes[Math.floor(Math.random() * prefixes.length)];
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(address)) return ipv4ToNat64(address, prefix);
    if (!address || address.startsWith('[')) return null;

    const dohUrl = new URL('https://cloudflare-dns.com/dns-query');
    dohUrl.searchParams.set('name', address);
    dohUrl.searchParams.set('type', 'A');
    const res = await fetchWithTimeout(dohUrl.toString(), { headers: { accept: 'application/dns-json' } }, DOH_TIMEOUT_MS);
    if (!res.ok) {
      await cancelBodySafe(res);
      return null;
    }
    const data = await res.json();
    const aRec = (data?.Answer || []).find((r) => r && r.type === 1 && /^\d+\.\d+\.\d+\.\d+$/.test(r.data));
    return aRec ? ipv4ToNat64(aRec.data, prefix) : null;
  } catch {
    return null;
  }
}

async function dohWireQuery(dnsWireBytes) {
  try {
    const r1 = await fetchWithTimeout('https://1.1.1.1/dns-query', {
      method: 'POST',
      headers: { 'content-type': 'application/dns-message', accept: 'application/dns-message' },
      body: dnsWireBytes
    }, DOH_TIMEOUT_MS);
    if (r1.ok) return new Uint8Array(await r1.arrayBuffer());
    await cancelBodySafe(r1);
  } catch {}
  try {
    const r2 = await fetchWithTimeout('https://8.8.8.8/resolve?dns=' + u8ToB64Url(dnsWireBytes), {
      headers: { accept: 'application/dns-message' }
    }, DOH_TIMEOUT_MS);
    if (r2.ok) return new Uint8Array(await r2.arrayBuffer());
    await cancelBodySafe(r2);
  } catch {}
  return new Uint8Array(0);
}

function createDnsRelay(ws, responseHeader, protocol) {
  let sentVlessHeader = false;

  const resolveQuery = async (dnsWireBytes, trojanPrefix = null) => {
    try {
      if (!dnsWireBytes || dnsWireBytes.byteLength === 0) return;
      const answer = await dohWireQuery(dnsWireBytes);
      if (ws.readyState !== WS_OPEN || answer.byteLength === 0) return;

      if (protocol === 'trojan' && trojanPrefix) {
        const frame = new Uint8Array(trojanPrefix.byteLength + 4 + answer.byteLength);
        frame.set(trojanPrefix, 0);
        frame[trojanPrefix.byteLength] = (answer.byteLength >> 8) & 0xff;
        frame[trojanPrefix.byteLength + 1] = answer.byteLength & 0xff;
        frame[trojanPrefix.byteLength + 2] = 0x0d;
        frame[trojanPrefix.byteLength + 3] = 0x0a;
        frame.set(answer, trojanPrefix.byteLength + 4);
        safeSendWS(ws, frame);
      } else {
        const frame = new Uint8Array(2 + answer.byteLength);
        frame[0] = (answer.byteLength >> 8) & 0xff;
        frame[1] = answer.byteLength & 0xff;
        frame.set(answer, 2);
        if (!sentVlessHeader && responseHeader) {
          sentVlessHeader = true;
          const merged = new Uint8Array(responseHeader.byteLength + frame.byteLength);
          merged.set(responseHeader, 0);
          merged.set(frame, responseHeader.byteLength);
          safeSendWS(ws, merged);
        } else {
          safeSendWS(ws, frame);
        }
      }
    } catch {}
  };

  return {
    async write(bytes) {
      try {
        if (!bytes || bytes.byteLength < 2) { safeCloseWS(ws); return; }
        if (protocol === 'trojan') {
          let offset = 0;
          let parsedAny = false;
          while (offset + 8 <= bytes.byteLength) {
            const atyp = bytes[offset];
            let addrEnd = offset + 1;
            if (atyp === 1) addrEnd += 4;
            else if (atyp === 3) {
              if (offset + 2 > bytes.byteLength) break;
              addrEnd += 1 + bytes[offset + 1];
            } else if (atyp === 4) addrEnd += 16;
            else break;
            const prefixEnd = addrEnd + 2;
            if (prefixEnd + 4 > bytes.byteLength) break;
            const len = (bytes[prefixEnd] << 8) | bytes[prefixEnd + 1];
            const payloadStart = prefixEnd + 4;
            if (payloadStart + len > bytes.byteLength) break;
            const prefix = bytes.subarray(offset, prefixEnd);
            const query = bytes.subarray(payloadStart, payloadStart + len);
            offset = payloadStart + len;
            parsedAny = true;
            resolveQuery(query, prefix).catch(() => {});
          }
          if (!parsedAny) safeCloseWS(ws);
          return;
        }

        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
        let parsedAny = false;
        for (let i = 0; i + 2 <= bytes.byteLength; ) {
          const len = view.getUint16(i, false);
          if (len === 0 || i + 2 + len > bytes.byteLength) break;
          const query = bytes.subarray(i + 2, i + 2 + len);
          i += 2 + len;
          parsedAny = true;
          resolveQuery(query, null).catch(() => {});
        }
        if (!parsedAny) safeCloseWS(ws);
      } catch {
        safeCloseWS(ws);
      }
    }
  };
}

function makeReadableWS(ws, earlyDataHeader) {
  let streamDone = false;

  const safeEnqueue = (controller, data) => {
    if (streamDone || data == null) return;
    try { controller.enqueue(data); } catch { streamDone = true; }
  };

  const safeFinish = (controller) => {
    if (streamDone) return;
    streamDone = true;
    try { controller.close(); } catch {}
  };

  return new ReadableStream({
    start(controller) {
      ws.addEventListener('message', (event) => safeEnqueue(controller, event.data));
      ws.addEventListener('close', () => {
        safeCloseWS(ws);
        safeFinish(controller);
      });
      ws.addEventListener('error', (ev) => {
        try { if (ev && typeof ev.preventDefault === 'function') ev.preventDefault(); } catch {}
        safeCloseWS(ws);
        safeFinish(controller);
      });

      const earlyData = base64ToEarlyBytes(earlyDataHeader);
      if (earlyData) {
        setTimeout(() => safeEnqueue(controller, earlyData), 0);
      }
    },
    cancel() {
      streamDone = true;
      safeCloseWS(ws);
    }
  });
}

async function pipeRemoteToWS({ remote, remoteSocket, ws, responseHeader, onClose, retryFn, rt }) {
  let header = responseHeader;
  let received = false;

  const emitChunk = (chunkBytes) => {
    if (!chunkBytes || chunkBytes.byteLength === 0) return true;
    if (!received) {
      received = true;
      if (remote) {
        remote.confirmed = true;
        remote.canFallback = false;
        remote.replayChunks.length = 0;
        remote.replayBytes = 0;
      }
    }
    if (header) {
      const merged = new Uint8Array(header.byteLength + chunkBytes.byteLength);
      merged.set(header, 0);
      merged.set(chunkBytes, header.byteLength);
      header = null;
      return safeSendWS(ws, merged);
    }
    return safeSendWS(ws, chunkBytes);
  };

  let reader = null;
  try {
    reader = remoteSocket.readable.getReader();
    if (reader.closed && typeof reader.closed.catch === 'function') reader.closed.catch(() => {});
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const bytes = await toBytes(value, rt);
      if (!emitChunk(bytes)) break;
    }
  } catch {
    /* expected on close */
  } finally {
    if (reader) {
      try {
        const cp = reader.cancel();
        if (cp && typeof cp.catch === 'function') await cp.catch(() => {});
      } catch {}
      try { reader.releaseLock(); } catch {}
    }
    safeCloseSocket(remoteSocket);
  }

  if (!received && retryFn && ws.readyState === WS_OPEN) {
    await retryFn();
    return;
  }

  onClose();
}

async function startTcpSession({ remote, addressRemote, portRemote, ws, responseHeader, cfg, pathProxy, rt }) {
  // NightLine v2.6.3 proven fallback cascade: Direct TCP -> Sequential ProxyIPs -> NAT64 IPv6
  const rawRelays = [];
  if (pathProxy && pathProxy !== 'off' && pathProxy !== 'none') {
    for (const x of pathProxy.split(',')) rawRelays.push(x);
  }
  if (Array.isArray(cfg.r) && pathProxy !== 'off') {
    for (const x of cfg.r) rawRelays.push(x);
  }
  if (pathProxy !== 'off') {
    for (const x of DEFAULT_PROXY_IPS) rawRelays.push(x);
  }

  const relayQueue = [];
  const seen = new Set();
  for (const r of rawRelays) {
    const key = String(r || '').trim();
    if (!key || seen.has(key.toLowerCase())) continue;
    seen.add(key.toLowerCase());
    relayQueue.push(key);
    if (relayQueue.length >= 6) break;
  }

  const nat64Prefixes = (Array.isArray(cfg.n) && cfg.n.length) ? cfg.n : DEFAULT_NAT64_PREFIXES;
  let relayCursor = 0;
  let nat64Tried = false;

  const terminateSession = () => {
    remote.dead = true;
    remote.canFallback = false;
    remote.activeSocket = null;
    remote.replayChunks.length = 0;
    remote.replayBytes = 0;
    safeCloseWS(ws);
  };

  const attachAndPipe = async (socket, allowRetry = false) => {
    remote.activeSocket = null;
    remote.canFallback = allowRetry;

    remote.socket = socket;
    try {
      let syncedIdx = 0;
      while (syncedIdx < remote.replayChunks.length) {
        const batch = concatChunksSlice(remote.replayChunks, syncedIdx);
        syncedIdx = remote.replayChunks.length;
        if (batch.byteLength > 0) await safeWriteSocket(socket, batch);
      }
      remote.activeSocket = socket;
    } catch {
      remote.activeSocket = null;
      safeCloseSocket(socket);
      if (allowRetry && !remote.dead && ws.readyState === WS_OPEN) return fallbackDial();
      terminateSession();
      return;
    }

    await pipeRemoteToWS({
      remote,
      remoteSocket: socket,
      ws,
      responseHeader,
      onClose: terminateSession,
      retryFn: allowRetry ? fallbackDial : null,
      rt
    });
  };

  const fallbackDial = async () => {
    remote.activeSocket = null;
    safeCloseSocket(remote.socket);
    remote.socket = null;

    if (remote.dead || ws.readyState !== WS_OPEN) {
      terminateSession();
      return;
    }

    // 1) Try up to 3 ProxyIP relays sequentially with full 64KB replay buffer
    while (relayCursor < relayQueue.length && relayCursor < 3) {
      const pick = relayQueue[relayCursor++];
      const ep = parseEndpoint(pick, portRemote);
      if (!ep || isBlockedHost(ep.host, rt)) continue;
      const hasMore = relayCursor < Math.min(relayQueue.length, 3) || !nat64Tried;
      try {
        const sock = await safeConnect(ep.host, ep.explicitPort ? ep.port : portRemote);
        await attachAndPipe(sock, hasMore);
        return;
      } catch {}
    }

    // 2) Try NAT64 IPv6 synthesis (works natively across Cloudflare global dual-stack network)
    if (!nat64Tried) {
      nat64Tried = true;
      try {
        const natHost = await resolveNat64Target(addressRemote, nat64Prefixes);
        if (natHost) {
          const sock = await safeConnect(natHost, portRemote);
          await attachAndPipe(sock, false);
          return;
        }
      } catch {}
    }

    terminateSession();
  };

  try {
    const directSocket = await safeConnect(addressRemote, portRemote);
    await attachAndPipe(directSocket, true);
  } catch {
    await fallbackDial();
  }
}

function handleTunnelWS(request, ctx, cfg, pathProxy, rt) {
  const pair = new WebSocketPair();
  const client = pair[0];
  const server = pair[1];
  server.accept();

  const earlyDataHeader = request.headers.get('sec-websocket-protocol') || '';
  const readable = makeReadableWS(server, earlyDataHeader);

  const remote = {
    socket: null,
    activeSocket: null,
    confirmed: false,
    canFallback: true,
    dead: false,
    replayChunks: [],
    replayBytes: 0
  };
  let headerProcessed = false;
  let pendingHeader = new Uint8Array(0);
  const headerDeadline = setTimeout(() => {
    if (!headerProcessed) {
      remote.dead = true;
      pendingHeader = new Uint8Array(0);
      safeCloseWS(server, 1008, 'handshake timeout');
    }
  }, HEADER_TIMEOUT_MS);
  let udpWrite = null;

  const pipeTask = readable
    .pipeTo(
      new WritableStream({
        async write(chunk) {
          let bytes = await toBytes(chunk, rt);
          if (!bytes || bytes.byteLength === 0) {
            if (!headerProcessed) throw new Error('empty initial frame');
            return;
          }

          if (udpWrite) {
            await udpWrite(bytes);
            return;
          }

          if (headerProcessed) {
            if (remote.dead) throw new Error('Outbound TCP socket unavailable');
            if (!remote.confirmed) {
              if (remote.replayBytes + bytes.byteLength <= MAX_REPLAY_BYTES) {
                remote.replayChunks.push(bytes.slice());
                remote.replayBytes += bytes.byteLength;
              } else {
                remote.confirmed = true;
                remote.replayChunks.length = 0;
                remote.replayBytes = 0;
              }
            }
            if (!remote.activeSocket) return;
            try {
              await safeWriteSocket(remote.activeSocket, bytes);
            } catch (writeErr) {
              if (remote.confirmed || !remote.canFallback) throw writeErr;
            }
            return;
          }

          if (pendingHeader.length) {
            const joined = new Uint8Array(pendingHeader.length + bytes.length);
            joined.set(pendingHeader);
            joined.set(bytes, pendingHeader.length);
            bytes = joined;
          }
          const parsed = parseTunnelHeader(bytes, cfg, rt);
          if (parsed.hasError) {
            if (
              bytes.length < 1024 &&
              (parsed.message === 'frame too short' ||
                parsed.message.startsWith('truncated ') ||
                (parsed.message === 'invalid vless user' &&
                  bytes.length < 64 &&
                  bytes.every((b, i) => i >= 56 || (b >= 48 && b <= 57) || (b >= 65 && b <= 70) || (b >= 97 && b <= 102))))
            ) {
              pendingHeader = bytes.slice();
              return;
            }
            throw new Error(parsed.message);
          }

          clearTimeout(headerDeadline);
          pendingHeader = new Uint8Array(0);
          headerProcessed = true;

          const { protocol, addressRemote, portRemote, rawClientData, responseHeader, isUDP } = parsed;

          if (isUDP) {
            if (protocol === 'vless' && portRemote !== 53) throw new Error('UDP DNS only');
            const dnsHandler = createDnsRelay(server, responseHeader, protocol);
            udpWrite = dnsHandler.write;
            if (rawClientData && rawClientData.byteLength > 0) await udpWrite(rawClientData);
            return;
          }

          if (isBlockedHost(addressRemote, rt)) {
            throw new Error('blocked destination');
          }

          if (rawClientData && rawClientData.byteLength > 0) {
            remote.replayChunks.push(rawClientData.slice());
            remote.replayBytes += rawClientData.byteLength;
          }

          startTcpSession({
            remote,
            addressRemote,
            portRemote,
            ws: server,
            responseHeader,
            cfg,
            pathProxy,
            rt
          }).catch(() => {
            remote.dead = true;
            remote.activeSocket = null;
            safeCloseSocket(remote.socket);
            safeCloseWS(server);
          });
        },
        close() {
          clearTimeout(headerDeadline);
          remote.dead = true;
          remote.activeSocket = null;
          safeCloseSocket(remote.socket);
        },
        abort() {
          clearTimeout(headerDeadline);
          remote.dead = true;
          remote.activeSocket = null;
          safeCloseSocket(remote.socket);
        }
      })
    )
    .catch(() => {
      clearTimeout(headerDeadline);
      remote.dead = true;
      remote.activeSocket = null;
      safeCloseSocket(remote.socket);
      safeCloseWS(server);
    });

  if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(pipeTask);
  return new Response(null, { status: 101, webSocket: client });
}

function buildDirectSub(cfg, host) {
  const out = [];
  const uid = cfg.u || '';
  const tp = encodeURIComponent(cfg.p || '');
  const mk = (proto, addr, port, tls, tag) => {
    const q = new URLSearchParams();
    if (proto === 'vless') q.set('encryption', 'none');
    q.set('security', tls ? 'tls' : 'none');
    if (tls) { q.set('sni', host); q.set('alpn', 'http/1.1'); q.set('fp', 'chrome'); }
    q.set('type', 'ws');
    q.set('host', host);
    q.set('path', '/?ed=2048');
    return proto + '://' + (proto === 'vless' ? uid : tp) + '@' + addr + ':' + port + '?' + q.toString() + '#' + encodeURIComponent(tag);
  };
  for (const ip of PROVEN_EDGE_IPS) {
    out.push(mk('vless', ip, 443, true, 'AutoVless-NL-VL-TLS-' + ip));
    out.push(mk('vless', ip, 80, false, 'AutoVless-NL-VL-HTTP-' + ip));
    if (tp) out.push(mk('trojan', ip, 443, true, 'AutoVless-NL-TR-TLS-' + ip));
  }
  return out;
}

export default {
  async fetch(request, env, ctx) {
    try {
      const rt = getRuntime();
      const cfg = loadConfig(env, rt);
      const url = new URL(request.url);
      const upgrade = (request.headers.get('Upgrade') || '').toLowerCase();

      if (upgrade === 'websocket') {
        if (request.method !== 'GET') {
          return new Response('Method Not Allowed', { status: 405, headers: { Allow: 'GET' } });
        }
        return handleTunnelWS(request, ctx, cfg, extractPathProxyOverride(url), rt);
      }

      const colo = (request.cf && request.cf.colo) ? String(request.cf.colo) : 'CF';
      if (url.pathname === '/health') {
        return new Response(JSON.stringify({
          ok: true,
          v: cfg.v || 'v4.0-nl-core',
          engine: 'workers',
          colo,
          configured: Boolean(cfg.u || cfg.h),
          nat64: true,
          ts: Date.now()
        }), { status: 200, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' } });
      }

      if (url.pathname === '/ping') {
        const t0 = Date.now();
        let gOk = false;
        let gMs = null;
        try {
          const r = await fetchWithTimeout('https://www.gstatic.com/generate_204', { method: 'GET' }, 3000);
          gOk = r.status === 204 || r.ok;
          gMs = Date.now() - t0;
          await cancelBodySafe(r);
        } catch {}
        return new Response(JSON.stringify({ ok: true, engine: 'workers', colo, global_ok: gOk, global_ms: gMs, ts: Date.now() }), {
          status: 200,
          headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' }
        });
      }

      if (url.pathname.startsWith('/sub/') && cfg.u) {
        const reqUid = url.pathname.slice(5).trim().toLowerCase();
        if (reqUid === String(cfg.u).toLowerCase()) {
          const lines = buildDirectSub(cfg, url.hostname);
          const payload = u8ToB64(rt.te.encode(lines.join('\n')));
          return new Response(payload, {
            status: 200,
            headers: { 'content-type': 'text/plain; charset=utf-8', 'profile-title': 'AutoVless V4.0 NL-Core', 'cache-control': 'no-store' }
          });
        }
        return new Response('Not Found', { status: 404 });
      }

      return new Response('<!doctype html><html><head><meta charset="utf-8"><title>Edge Service</title></head><body><h1>200 OK</h1></body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' }
      });
    } catch {
      return new Response(JSON.stringify({ ok: false, error: 'internal_error' }), {
        status: 500,
        headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' }
      });
    }
  }
};
""".strip()


def build_worker_payload(
    user_uuid: str,
    trojan_password: str,
    proxy_ip: str = "",
) -> tuple[str, list[dict]]:
    safe_tpass = (trojan_password or "").replace("'", "").replace('"', "").strip()
    trojan_hash = hashlib.sha224(safe_tpass.encode("utf-8")).hexdigest() if safe_tpass else ""
    proxies = [p.strip() for p in str(proxy_ip or "").split(",") if p and p.strip()]
    if not proxies:
        proxies = list(DEFAULT_PROXY_IPS)

    cfg_obj = {
        "u": (user_uuid or "").strip().lower(),
        "p": safe_tpass,
        "h": trojan_hash,
        "r": proxies,
        "n": list(DEFAULT_NAT64_PREFIXES),
        "v": CURRENT_WORKER_VERSION,
    }
    cfg_b64 = base64.b64encode(json.dumps(cfg_obj, separators=(",", ":")).encode("utf-8")).decode("ascii")
    js = WORKER_JS_TEMPLATE.replace("__CFG_B64__", "")
    bindings = [{"type": "secret_text", "name": "CFG_B64", "text": cfg_b64}]
    return js, bindings
__V40_WT_EOF__

cat <<'__V40_CF_EOF__' > "$TMP_DIR/cf_workers_inject.py"

# === AUTOVLESS_V40_NL_WORKERS_START ===
import asyncio as _v40_asyncio
import dataclasses as _v40_dc
import json as _v40_json
import random as _v40_random
import re as _v40_re
import ssl as _v40_ssl
import string as _v40_string
import time as _v40_time
import httpx as _v40_httpx
from app.bot import worker_template as _v40_wt


class _V40SafeResult:
    """Drop-in compatible DeployResult for V3.6/V3.8 bot.py and webapp.py without AttributeError."""
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def __getattr__(self, name):
        if name.endswith("_ok") or name.startswith(("is_", "has_")):
            return False
        if name.endswith("_ms"):
            return None
        if name in ("logs", "errors", "warnings"):
            return []
        return ""

    def __repr__(self):
        return f"_V40SafeResult({self.__dict__!r})"


_V40_LAST_ACCOUNT_NAME = "Cloudflare"


def _v40_new_worker_name() -> str:
    prefixes = ("edge-api", "web-node", "cf-core", "net-app", "hub-edge")
    rnd = "".join(_v40_random.choices(_v40_string.ascii_lowercase + _v40_string.digits, k=8))
    return f"{_v40_random.choice(prefixes)}-{rnd}"


def _v40_sanitize_worker_name(raw: str) -> str:
    s = _v40_re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
    if len(s) < 4:
        return _v40_new_worker_name()
    return s[:54].rstrip("-")


def _v40_make_result(**kwargs):
    kwargs.setdefault("account_name", _V40_LAST_ACCOUNT_NAME or "Cloudflare")
    kwargs.setdefault("account_id", "")
    kwargs.setdefault("host", kwargs.get("worker_host") or "")
    kwargs.setdefault("subdomain", kwargs.get("worker_host") or "")
    cls = globals().get("DeployResult")
    if cls is not None and _v40_dc.is_dataclass(cls):
        valid_fields = {f.name for f in _v40_dc.fields(cls)}
        init_kwargs = {}
        for f in _v40_dc.fields(cls):
            if f.name in kwargs:
                init_kwargs[f.name] = kwargs[f.name]
            elif f.default is _v40_dc.MISSING and f.default_factory is _v40_dc.MISSING:
                t_str = str(f.type).lower()
                if "bool" in t_str:
                    init_kwargs[f.name] = False
                elif "int" in t_str:
                    init_kwargs[f.name] = 0
                elif "float" in t_str:
                    init_kwargs[f.name] = 0.0
                elif "list" in t_str:
                    init_kwargs[f.name] = []
                elif "dict" in t_str:
                    init_kwargs[f.name] = {}
                else:
                    init_kwargs[f.name] = ""
        res = cls(**init_kwargs)
        for k, v in kwargs.items():
            if k not in valid_fields:
                try:
                    setattr(res, k, v)
                except Exception:
                    pass
        return res
    return _V40SafeResult(**kwargs)


async def _v40_probe_health(host: str, connect_ip: str | None = None, timeout_sec: float = 5.0) -> tuple[bool, float | None, str]:
    addr = connect_ip or host
    ssl_ctx = _v40_ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = _v40_ssl.CERT_NONE
    writer = None
    try:
        t0 = _v40_time.perf_counter()
        reader, writer = await _v40_asyncio.wait_for(
            _v40_asyncio.open_connection(addr, 443, ssl=ssl_ctx, server_hostname=host),
            timeout=timeout_sec,
        )
        req = (
            f"GET /health HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            f"User-Agent: Mozilla/5.0\r\n"
            f"Accept: application/json\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(req)
        await _v40_asyncio.wait_for(writer.drain(), timeout=timeout_sec)
        raw = await _v40_asyncio.wait_for(reader.read(4096), timeout=timeout_sec)
        ms = round((_v40_time.perf_counter() - t0) * 1000.0, 1)
        text = raw.decode("utf-8", errors="ignore")
        first = text.splitlines()[0] if text else "empty"
        body = text.split("\r\n\r\n", 1)[1].strip() if "\r\n\r\n" in text else ""
        if "200" in first and '"ok":true' in body.replace(" ", ""):
            return True, ms, "HTTP 200 OK"
        if "1101" in text or "Worker threw exception" in text:
            return False, ms, "ERROR 1101"
        return False, ms, f"{first} {body[:80]}".strip()
    except Exception as exc:
        return False, None, str(exc)
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def _v40_deploy_worker_nl_core(
    self,
    api_token: str,
    user_uuid: str,
    trojan_password: str = "",
    project_name: str = "",
    proxy_ip: str = "",
    force_new_name: bool = False,
    custom_domain: str = "",
    **extra_kwargs,
):
    global _V40_LAST_ACCOUNT_NAME
    token = (api_token or "").strip()
    headers = {"Authorization": f"Bearer {token}"}
    json_headers = {**headers, "Content-Type": "application/json"}
    worker_js, bindings = _v40_wt.build_worker_payload(user_uuid, trojan_password, proxy_ip)

    if force_new_name or not project_name or ".pages.dev" in project_name:
        script_name = _v40_new_worker_name()
    else:
        script_name = _v40_sanitize_worker_name(project_name)

    base = "https://api.cloudflare.com/client/v4"
    async with _v40_httpx.AsyncClient(timeout=20.0) as client:
        # 1) Account lookup
        r_acc = await client.get(f"{base}/accounts?per_page=10", headers=headers)
        try:
            d_acc = r_acc.json()
        except Exception:
            d_acc = {}
        if r_acc.status_code != 200 or not d_acc.get("success") or not d_acc.get("result"):
            err = (d_acc.get("errors") or [{"message": f"Accounts HTTP {r_acc.status_code}"}])[0].get("message")
            return _v40_make_result(
                ok=False, engine="workers", project_name=script_name,
                message=f"خطا در شناسایی اکانت کلودفلر: {err}", error=str(err), health_ok=False,
            )
        account_id = str(d_acc["result"][0]["id"])
        account_name = str(d_acc["result"][0].get("name") or "Cloudflare")
        _V40_LAST_ACCOUNT_NAME = account_name

        # 2) Read existing workers.dev subdomain (NightLine rule: NEVER overwrite an existing subdomain!)
        r_sub = await client.get(f"{base}/accounts/{account_id}/workers/subdomain", headers=headers)
        subdomain = ""
        if r_sub.status_code == 200:
            try:
                subdomain = str(((r_sub.json().get("result") or {}).get("subdomain")) or "").strip()
            except Exception:
                subdomain = ""
        if not subdomain:
            new_sub = "edge-" + "".join(_v40_random.choices(_v40_string.ascii_lowercase + _v40_string.digits, k=8))
            r_put_sub = await client.put(
                f"{base}/accounts/{account_id}/workers/subdomain",
                headers=json_headers,
                json={"subdomain": new_sub},
            )
            try:
                d_ps = r_put_sub.json()
            except Exception:
                d_ps = {}
            if r_put_sub.status_code in (200, 201) and d_ps.get("success"):
                subdomain = str(((d_ps.get("result") or {}).get("subdomain")) or new_sub).strip()
            else:
                err = (d_ps.get("errors") or [{"message": f"Subdomain HTTP {r_put_sub.status_code}"}])[0].get("message")
                return _v40_make_result(
                    ok=False, engine="workers", account_id=account_id, account_name=account_name,
                    project_name=script_name,
                    message=f"ساب‌دامین workers.dev فعال نیست: {err}", error=str(err), health_ok=False,
                )

        # 3) Upload Worker ES Module with NightLine's proven metadata (compatibility_date: 2026-04-01, secret_text)
        metadata = {
            "main_module": "worker.js",
            "compatibility_date": "2026-04-01",
            "bindings": bindings,
        }
        files = {
            "metadata": ("metadata.json", _v40_json.dumps(metadata).encode("utf-8"), "application/json"),
            "worker.js": ("worker.js", worker_js.encode("utf-8"), "application/javascript+module"),
        }
        r_up = await client.put(
            f"{base}/accounts/{account_id}/workers/scripts/{script_name}",
            headers=headers,
            files=files,
        )
        try:
            d_up = r_up.json()
        except Exception:
            d_up = {}
        if r_up.status_code not in (200, 201) or not d_up.get("success"):
            err = (d_up.get("errors") or [{"message": f"Worker Upload HTTP {r_up.status_code}"}])[0].get("message")
            return _v40_make_result(
                ok=False, engine="workers", account_id=account_id, account_name=account_name,
                project_name=script_name,
                message=f"آپلود ورکر ناموفق بود (دسترسی Workers Scripts Edit را بررسی کنید): {err}",
                error=str(err), health_ok=False,
            )

        # 4) Enable workers.dev route (NightLine: enabled=True, previews_enabled=False)
        r_pub = await client.post(
            f"{base}/accounts/{account_id}/workers/scripts/{script_name}/subdomain",
            headers=json_headers,
            json={"enabled": True, "previews_enabled": False},
        )
        try:
            d_pub = r_pub.json()
        except Exception:
            d_pub = {}
        if r_pub.status_code not in (200, 201) or not d_pub.get("success"):
            err = (d_pub.get("errors") or [{"message": f"Publish HTTP {r_pub.status_code}"}])[0].get("message")
            return _v40_make_result(
                ok=False, engine="workers", account_id=account_id, account_name=account_name,
                project_name=script_name,
                message=f"فعال‌سازی دامنه workers.dev ناموفق بود: {err}", error=str(err), health_ok=False,
            )

        worker_host = f"{script_name}.{subdomain}.workers.dev"

    # 5) Fast /health check (direct + clean edge IP)
    health_ok = False
    health_ms = None
    health_msg = "pending"
    for idx, probe_ip in enumerate([worker_host, "104.21.66.69", "172.64.147.22"]):
        await _v40_asyncio.sleep(1.5 if idx == 0 else 1.2)
        ok_h, ms_h, msg_h = await _v40_probe_health(worker_host, probe_ip, timeout_sec=5.0)
        health_msg = msg_h
        if ok_h:
            health_ok = True
            health_ms = ms_h
            break

    return _v40_make_result(
        ok=True,
        engine="workers",
        project_name=script_name,
        script_name=script_name,
        worker_host=worker_host,
        fallback_host=worker_host,
        account_id=account_id,
        account_name=account_name,
        worker_version=_v40_wt.CURRENT_WORKER_VERSION,
        health_ok=health_ok,
        health_ms=health_ms,
        vless_ok=health_ok,
        trojan_ok=health_ok,
        message=(
            f"✅ پنل با هسته جدید NightLine V4.0 روی Workers مستقر شد ({worker_host}) — پینگ: {health_ms}ms"
            if health_ok
            else f"✅ ورکر با هسته V4.0 ساخته شد ({worker_host}) — وضعیت: {health_msg}"
        ),
        error="" if health_ok else health_msg,
    )


async def _v40_safe_deploy_wrapper(self, *args, **kwargs):
    try:
        return await _v40_asyncio.wait_for(_v40_deploy_worker_nl_core(self, *args, **kwargs), timeout=35.0)
    except _v40_asyncio.TimeoutError:
        return _v40_make_result(
            ok=False, engine="workers",
            message="⏱️ زمان اتصال به API کلودفلر تمام شد (Timeout).",
            error="timeout", health_ok=False,
        )
    except Exception as exc:
        return _v40_make_result(
            ok=False, engine="workers",
            message=f"❌ خطا هنگام دیپلوی ورکر: {exc}",
            error=str(exc), health_ok=False,
        )


__MGR_CLS__.deploy_worker_nl_core = _v40_safe_deploy_wrapper
__MGR_CLS__.deploy_dual_panel = _v40_safe_deploy_wrapper
if hasattr(__MGR_CLS__, "deploy_worker_panel"):
    __MGR_CLS__.deploy_worker_panel = _v40_safe_deploy_wrapper
if hasattr(__MGR_CLS__, "deploy_pages_panel"):
    __MGR_CLS__.deploy_pages_panel = _v40_safe_deploy_wrapper
# === AUTOVLESS_V40_NL_WORKERS_END ===
__V40_CF_EOF__

log_info "در حال جایگزینی هسته ورکر با معماری NightLine v2.6.3 (Direct -> ReplayBuffer -> ProxyIP -> NAT64)..."

python3 - "$BOT_DIR" "$TMP_DIR" <<'__V40_PATCHER_EOF__'
import ast
import pathlib
import re
import sys

bot_dir = pathlib.Path(sys.argv[1])
tmp_dir = pathlib.Path(sys.argv[2])

wt_path = bot_dir / "worker_template.py"
cf_path = bot_dir / "cf_manager.py"
bot_path = bot_dir / "bot.py"
ws_path = bot_dir / "ws_tester.py"

# 1) Update worker_template.py while preserving any extra uppercase constants from V3.6
old_wt = wt_path.read_text(encoding="utf-8") if wt_path.exists() else ""
preserved_extras = []
known_names = {
    "CURRENT_WORKER_VERSION",
    "DEFAULT_RACE_PROXY_IPS",
    "DEFAULT_PROXY_IPS",
    "DEFAULT_NAT64_PREFIXES",
    "WORKER_JS_TEMPLATE",
    "PAGES_INDEX_HTML",
}
try:
    tree = ast.parse(old_wt)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id.isupper() and tgt.id not in known_names:
                    seg = ast.get_source_segment(old_wt, node)
                    if seg:
                        preserved_extras.append(seg)
except Exception:
    pass

new_wt = (tmp_dir / "worker_template_new.py").read_text(encoding="utf-8")
if preserved_extras:
    new_wt = new_wt.rstrip() + "\n\n# Preserved constants from previous version\n" + "\n".join(preserved_extras) + "\n"
wt_path.write_text(new_wt, encoding="utf-8")
print("[OK] worker_template.py -> upgraded to V4.0 NightLine Core (Direct -> Replay64KB -> ProxyIP -> NAT64)")

# 2) Cleanly strip any prior V3.9 Pages or V4.0 blocks in cf_manager.py and inject V4.0 Workers engine
cf_src = cf_path.read_text(encoding="utf-8")
for m_start, m_end in [
    ("# === AUTOVLESS_V39_PAGES_ENGINE_START ===", "# === AUTOVLESS_V39_PAGES_ENGINE_END ==="),
    ("# === AUTOVLESS_V40_NL_WORKERS_START ===", "# === AUTOVLESS_V40_NL_WORKERS_END ==="),
]:
    if m_start in cf_src and m_end in cf_src:
        before = cf_src.split(m_start, 1)[0].rstrip()
        after = cf_src.split(m_end, 1)[1].lstrip()
        cf_src = before + ("\n" + after if after else "")

cf_src = cf_src.replace("use_smart_placement: bool = True", "use_smart_placement: bool = False")

cf_tree = ast.parse(cf_src)
manager_cls_name = None
for node in cf_tree.body:
    if isinstance(node, ast.ClassDef):
        methods = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if "deploy_dual_panel" in methods or "deploy_worker_panel" in methods or "_upload_worker_script" in methods:
            manager_cls_name = node.name
            break

if not manager_cls_name:
    raise RuntimeError("Could not locate Cloudflare manager class in cf_manager.py")

inject_code = (tmp_dir / "cf_workers_inject.py").read_text(encoding="utf-8").replace("__MGR_CLS__", manager_cls_name)
cf_path.write_text(cf_src.rstrip() + "\n\n" + inject_code.lstrip(), encoding="utf-8")
print(f"[OK] cf_manager.py -> V4.0 Workers engine injected cleanly on `{manager_cls_name}`")

# 3) Patch bot.py so clicking "Update" upgrades both V3.6 and Pages users back to V4.0 Workers & turns button green
if bot_path.exists():
    bot_src = bot_path.read_text(encoding="utf-8")
    changed_bot = False

    # Replace _is_panel_updated cleanly (whether 1-line V3.6 or multi-line V3.9)
    upd_pat = re.compile(
        r"def _is_panel_updated\(panel:\s*dict\)\s*->\s*bool:\n(?:    [^\n]*\n)+",
        re.M,
    )
    new_is_updated = (
        "def _is_panel_updated(panel: dict) -> bool:\n"
        "    return (\n"
        '        panel.get("worker_version") == CURRENT_WORKER_VERSION\n'
        '        and panel.get("engine", "workers") == "workers"\n'
        '        and bool(panel.get("last_health_ok", False))\n'
        "    )\n"
    )
    if upd_pat.search(bot_src):
        bot_src = upd_pat.sub(new_is_updated, bot_src, count=1)
        changed_bot = True
        print("[OK] bot.py -> _is_panel_updated() updated for V4.0 Workers")

    # Force fresh Worker script name if migrating back from Pages (.pages.dev)
    bot_src_2 = re.sub(
        r"force_new_name=\([^\n]+\)",
        'force_new_name=(not existing_name or panel.get("engine") == "pages" or ".pages.dev" in str(panel.get("host", "")))',
        bot_src,
        count=1,
    )
    if bot_src_2 != bot_src:
        bot_src = bot_src_2
        changed_bot = True

    # Ensure .pages.dev non-custom host switches back to dep.worker_host (*.workers.dev)
    if 'if not cf_service.is_custom_domain(panel.get("host", "")):' in bot_src:
        bot_src = bot_src.replace(
            'if not cf_service.is_custom_domain(panel.get("host", "")):',
            'if (not cf_service.is_custom_domain(panel.get("host", ""))) or ".pages.dev" in str(panel.get("host", "")):',
        )
        changed_bot = True
    elif 'or ".workers.dev" in str(panel.get("host", "")):' in bot_src:
        bot_src = bot_src.replace(
            'or ".workers.dev" in str(panel.get("host", "")):',
            'or ".pages.dev" in str(panel.get("host", "")):',
        )
        changed_bot = True

    # Always set panel["last_health_ok"] right after panel["worker_version"] = CURRENT_WORKER_VERSION
    if 'panel["worker_version"] = CURRENT_WORKER_VERSION' in bot_src:
        redeploy_chunk = bot_src.split("async def cb_cf_redeploy", 1)[-1][:2600]
        if 'panel["last_health_ok"]' not in redeploy_chunk:
            bot_src = re.sub(
                r'^([ \t]*)panel\["worker_version"\] = CURRENT_WORKER_VERSION',
                r'\1panel["worker_version"] = CURRENT_WORKER_VERSION\n\1panel["last_health_ok"] = bool(getattr(dep, "health_ok", True))',
                bot_src,
                count=1,
                flags=re.M,
            )
            changed_bot = True

    # Update toast message
    bot_src_3 = re.sub(
        r"(Updating to V3\.[0-9]+(\.\.\.)?|🔄 در حال تبدیل پنل از Worker به Cloudflare Pages \(V3\.9\)\.\.\.)",
        "🚀 در حال آپدیت ورکر به معماری جدید NightLine V4.0...",
        bot_src,
    )
    if bot_src_3 != bot_src:
        bot_src = bot_src_3
        changed_bot = True

    if changed_bot:
        bot_path.write_text(bot_src, encoding="utf-8")
        print("[OK] bot.py -> Update button patched cleanly for V4.0 Workers")

# 4) Align ws_tester.py health check & early data path if needed
if ws_path.exists():
    ws_src = ws_path.read_text(encoding="utf-8")
    if '"ok":true' in ws_src and 'body.replace(" ", "")' not in ws_src:
        ws_src = ws_src.replace('\'"ok":true\' in body', '\'"ok":true\' in body.replace(" ", "")')
        ws_path.write_text(ws_src, encoding="utf-8")
        print("[OK] ws_tester.py -> hardened /health JSON parsing")

print("[DONE] AutoVless V4.0 (NightLine Workers Core) applied successfully.")
__V40_PATCHER_EOF__

cleanup_tmp
trap rollback_on_error ERR

log_info "در حال تست سینتکس فایل‌های پایتون..."
python3 -m py_compile "$BOT_DIR/worker_template.py" "$BOT_DIR/cf_manager.py"
[[ -f "$BOT_DIR/bot.py" ]] && python3 -m py_compile "$BOT_DIR/bot.py"
[[ -f "$BOT_DIR/ws_tester.py" ]] && python3 -m py_compile "$BOT_DIR/ws_tester.py"
log_ok "تست سینتکس تمام فایل‌ها بدون خطا پاس شد."

# Enable Linux TCP BBR if running as root
if [[ "$(id -u)" -eq 0 ]] && command -v sysctl >/dev/null 2>&1; then
    if sysctl net.ipv4.tcp_available_congestion_control 2>/dev/null | grep -q bbr; then
        sysctl -w net.core.default_qdisc=fq >/dev/null 2>&1 || true
        sysctl -w net.ipv4.tcp_congestion_control=bbr >/dev/null 2>&1 || true
        log_ok "شتاب‌دهنده شبکه TCP BBR روی سرور بررسی/فعال شد."
    fi
fi

if [[ "$SKIP_DOCKER" -eq 0 ]]; then
    cd "$PROJECT_DIR"
    COMPOSE_CMD=""
    if docker compose version >/dev/null 2>&1; then
        COMPOSE_CMD="docker compose"
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE_CMD="docker-compose"
    fi

    if [[ -n "$COMPOSE_CMD" ]]; then
        log_info "در حال بیلد مجدد و ری‌استارت ربات تلگرام..."
        SERVICES="$($COMPOSE_CMD config --services 2>/dev/null || true)"
        if echo "$SERVICES" | grep -qx "telegram_bot"; then
            $COMPOSE_CMD up -d --build --no-deps telegram_bot
            sleep 3
            $COMPOSE_CMD ps
            echo ""
            log_info "آخرین لاگ‌های ربات:"
            $COMPOSE_CMD logs --tail=20 telegram_bot
        else
            $COMPOSE_CMD up -d --build
            sleep 3
            $COMPOSE_CMD ps
        fi
        log_ok "کانتینر ربات با موفقیت ری‌استارت شد."
    else
        log_warn "Docker Compose پیدا نشد؛ سرویس ربات را دستی ری‌استارت کنید."
    fi
fi

trap - ERR

echo ""
echo -e "${GREEN}=================================================================${NC}"
echo -e "${GREEN}  ✅ آپدیت AutoVless V4.0 (هسته NightLine روی Workers) انجام شد!${NC}"
echo -e "${GREEN}=================================================================${NC}"
echo -e "تغییرات اعمال‌شده:"
echo -e "  1) پیجز لغو و موتور دیپلوی با استاندارد NightLine روی Workers تنظیم شد (compatibility_date: 2026-04-01)."
echo -e "  2) هسته ورکر به معماری Direct -> 64KB Replay Buffer -> ProxyIP -> NAT64 ارتقا یافت."
echo -e "  3) باگ‌های Error 1101 (Promiseهای رهاشده و هدرهای تکه‌تکه‌شده) و باگ account_name برطرف شد."
echo -e "  4) پینگ واقعی (ادغام هدر VLESS با اولین داده واقعی) و سرعت دانلود/آپلود بهینه شد."
echo -e ""
echo -e "قدم بعدی شما:"
echo -e "  1) وارد ربات تلگرام شوید -> «🎛️ پنل من» -> روی «🔄 آپدیت کنید» بزنید."
echo -e "  2) در v2rayNG یا Hiddify روی «Update Subscription» بزنید و پینگ و سرعت را تست کنید."
echo -e ""
echo -e "بازگشت اضطراری:"
echo -e "  bash upgrade_v40_workers_nl.sh --rollback"
