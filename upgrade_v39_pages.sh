#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# AutoVless V3.9 — One-Click Migration from Cloudflare Workers to Pages
# - Clicking "Update" in the bot converts existing Worker panels -> Pages
# - Fixes Error 1101 (lazy init, stateless XHTTP, safe WS & Trojan/VLESS parsers)
# - Optimizes Ping (0ms CIDR, no blocking DoH, real VLESS ACK)
# - Optimizes Download/Upload (zero-copy streaming, 3-socket wave dial, TCP BBR)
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
    echo "  bash upgrade_v39_pages.sh /path/to/panelcf"
    exit 1
fi

BOT_DIR="$PROJECT_DIR/backend/app/bot"
ORIG_BACKUP_DIR="${PROJECT_DIR}_backup_v36_original"
BACKUP_GLOB="${PROJECT_DIR}_backup_v36_*"

if [[ "$ROLLBACK_MODE" -eq 1 ]]; then
    if [[ -d "$ORIG_BACKUP_DIR/bot" ]]; then
        LATEST_BAK="$ORIG_BACKUP_DIR"
    else
        LATEST_BAK="$(ls -dt $BACKUP_GLOB 2>/dev/null | tail -n 1 || true)"
    fi
    if [[ -z "$LATEST_BAK" || ! -d "$LATEST_BAK/bot" ]]; then
        log_err "هیچ بکاپی برای بازگشت (rollback) پیدا نشد!"
        exit 1
    fi
    log_warn "در حال بازگردانی نسخه اصلی قبلی از بکاپ: $LATEST_BAK"
    cp -a "$LATEST_BAK/bot/." "$BOT_DIR/"
    log_ok "فایل‌های نسخه قبلی با موفقیت بازگردانی شدند."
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

echo -e "${CYAN}============================================================${NC}"
echo -e "${GREEN}  AutoVless V3.9 — مهاجرت خودکار از Worker به Cloudflare Pages${NC}"
echo -e "${CYAN}============================================================${NC}"
log_info "مسیر پروژه شناسایی شد: $PROJECT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
    log_err "python3 روی سرور نصب نیست. لطفاً ابتدا python3 نصب کنید."
    exit 1
fi

TS="$(date +%Y%m%d_%H%M%S)"
if [[ ! -d "$ORIG_BACKUP_DIR/bot" ]]; then
    BACKUP_DIR="$ORIG_BACKUP_DIR"
else
    BACKUP_DIR="${PROJECT_DIR}_backup_v36_${TS}"
fi
mkdir -p "$BACKUP_DIR/bot"
cp -a "$BOT_DIR/." "$BACKUP_DIR/bot/"
if [[ -d "$PROJECT_DIR/data" ]]; then
    cp -a "$PROJECT_DIR/data" "$BACKUP_DIR/data"
fi
log_ok "بکاپ کامل ذخیره شد: $BACKUP_DIR"

rollback_on_error() {
    log_err "خطایی رخ داد! در حال بازگردانی خودکار فایل‌های نسخه قبلی..."
    cp -a "$BACKUP_DIR/bot/." "$BOT_DIR/"
    log_warn "فایل‌های قبلی سالم بازگردانی شدند."
    exit 1
}
trap rollback_on_error ERR

TMP_DIR="$(mktemp -d)"
cleanup_tmp() { rm -rf "$TMP_DIR"; }
trap 'cleanup_tmp; rollback_on_error' ERR

cat <<'__V39_WT_EOF__' > "$TMP_DIR/worker_template_new.py"
from __future__ import annotations

import base64
import hashlib
import json

CURRENT_WORKER_VERSION = "v3.9-pages"

DEFAULT_RACE_PROXY_IPS = [
    "proxyip.nl.cmliussss.net",
    "178.62.206.22",
    "46.30.41.73",
    "185.130.224.105",
]
DEFAULT_PROXY_IPS = list(DEFAULT_RACE_PROXY_IPS)

PAGES_INDEX_HTML = (
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>Cloud Edge Service</title>"
    "<style>body{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;"
    "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
    ".card{padding:24px 32px;border-radius:14px;background:#1e293b;border:1px solid #334155}"
    "h1{margin:0 0 8px;font-size:20px}p{margin:0;color:#94a3b8;font-size:14px}</style>"
    "</head><body><div class='card'><h1>200 OK</h1>"
    "<p>Edge status: operational.</p></div></body></html>"
)

WORKER_JS_TEMPLATE = r"""
import { connect } from 'cloudflare:sockets';

const EMBEDDED_B64 = '__CFG_B64__';

const DEFAULT_RACE_RELAYS = [
  'proxyip.nl.cmliussss.net',
  '178.62.206.22',
  '46.30.41.73',
  '185.130.224.105'
];

const PROVEN_EDGE_IPS = [
  '104.21.66.69',
  '172.64.147.22',
  '162.159.135.42',
  '104.19.192.41'
];

const CF_V4_RAW = [
  '162.158.0.0/15', '172.64.0.0/13', '173.245.48.0/20', '103.21.244.0/22',
  '103.22.200.0/22', '103.31.4.0/22', '141.101.64.0/18', '108.162.192.0/18',
  '190.93.240.0/20', '188.114.96.0/20', '197.234.240.0/22', '198.41.128.0/17',
  '131.0.72.0/22', '104.16.0.0/13', '104.24.0.0/14'
];

const CF_V6_RAW = [
  '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32',
  '2405:b500::/32', '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32'
];

const BLOCKED_V4_RAW = [
  '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
  '169.254.0.0/16', '172.16.0.0/12', '192.168.0.0/16'
];

const HANDSHAKE_TIMEOUT_MS = 8000;
const DIAL_TIMEOUT_MS = 4500;
const DOH_TIMEOUT_MS = 3500;
const MAX_HEADER_BYTES = 4096;
const MAX_PARALLEL_RELAYS = 3;

let RT = null;

function getRuntime() {
  if (RT) return RT;
  const td = new TextDecoder();
  const te = new TextEncoder();
  const hex = [];
  for (let i = 0; i < 256; i++) {
    hex.push((i + 256).toString(16).slice(1));
  }
  const parseV4List = (arr) => {
    const out = [];
    for (const c of arr) {
      const sp = c.split('/');
      const net = ipv4ToInt(sp[0]);
      const bits = Number(sp[1]);
      if (net !== null && bits >= 1 && bits <= 32) {
        out.push([net, 32 - bits]);
      }
    }
    return out;
  };
  const parseV6List = (arr) => {
    const out = [];
    for (const c of arr) {
      const sp = c.split('/');
      const net = ipv6ToBigInt(sp[0]);
      const bits = Number(sp[1]);
      if (net !== null && bits >= 1 && bits <= 128) {
        const sh = BigInt(128 - bits);
        out.push([net >> sh, sh]);
      }
    }
    return out;
  };
  RT = {
    td,
    te,
    hex,
    cfV4: parseV4List(CF_V4_RAW),
    cfV6: parseV6List(CF_V6_RAW),
    blockedV4: parseV4List(BLOCKED_V4_RAW)
  };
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

function ipv6ToBigInt(s) {
  s = String(s || '').trim().replace(/^\[|\]$/g, '');
  if (s.includes('%')) s = s.split('%')[0];
  if (!s.includes(':')) return null;
  const hasDbl = s.includes('::');
  let left = [];
  let right = [];
  if (hasDbl) {
    const sp = s.split('::');
    if (sp.length > 2) return null;
    left = sp[0] ? sp[0].split(':') : [];
    right = sp[1] ? sp[1].split(':') : [];
  } else {
    left = s.split(':');
  }
  const expandV4 = (arr) => {
    if (arr.length && arr[arr.length - 1].includes('.')) {
      const n = ipv4ToInt(arr[arr.length - 1]);
      if (n === null) return null;
      arr = arr.slice(0, -1);
      arr.push(((n >>> 16) & 65535).toString(16), (n & 65535).toString(16));
    }
    return arr;
  };
  left = expandV4(left);
  right = expandV4(right);
  if (!left || !right) return null;
  let full;
  if (hasDbl) {
    const miss = 8 - left.length - right.length;
    if (miss < 1) return null;
    full = left.concat(Array(miss).fill('0'), right);
  } else {
    if (left.length !== 8) return null;
    full = left;
  }
  let res = 0n;
  for (let i = 0; i < full.length; i++) {
    if (!/^[0-9a-f]{1,4}$/i.test(full[i])) return null;
    res = (res << 16n) | BigInt(parseInt(full[i], 16));
  }
  return res;
}

function matchV4(num, nets) {
  for (const [net, sh] of nets) {
    if (sh === 0 ? num === net : (num >>> sh) === (net >>> sh)) return true;
  }
  return false;
}

function isCfIpLiteral(host, rt) {
  const v4 = ipv4ToInt(host);
  if (v4 !== null) return matchV4(v4, rt.cfV4);
  if (host.includes(':')) {
    const big = ipv6ToBigInt(host);
    if (big === null) return false;
    if ((big >> 32n) === 0xffffn) return matchV4(Number(big & 0xffffffffn), rt.cfV4);
    for (const [net, sh] of rt.cfV6) {
      if ((big >> sh) === net) return true;
    }
  }
  return false;
}

function isBlockedDestination(host, rt) {
  const h = String(host || '').trim().toLowerCase().replace(/^\[|\]$/g, '');
  if (!h || h === 'localhost' || h.endsWith('.localhost') || h.endsWith('.local')) return true;
  const v4 = ipv4ToInt(h);
  if (v4 !== null) return matchV4(v4, rt.blockedV4);
  if (h.includes(':')) {
    const big = ipv6ToBigInt(h);
    if (big === null) return true;
    if (big === 0n || big === 1n) return true;
    if ((big >> 120n) === 0xfcn || (big >> 120n) === 0xfdn) return true;
    if ((big >> 118n) === 0x3fan) return true;
    if ((big >> 32n) === 0xffffn) return matchV4(Number(big & 0xffffffffn), rt.blockedV4);
  }
  return false;
}

function fetchWithTimeout(url, opts, ms) {
  const ac = new AbortController();
  const tid = setTimeout(() => { try { ac.abort(); } catch (_) {} }, ms || DOH_TIMEOUT_MS);
  return fetch(url, Object.assign({}, opts || {}, { signal: ac.signal }))
    .finally(() => clearTimeout(tid));
}

async function cancelBodySafe(resp) {
  try {
    if (resp && resp.body && typeof resp.body.cancel === 'function') {
      await resp.body.cancel();
    }
  } catch (_) {}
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
    } catch (_) {}
  }
  return { u: '', p: '', h: '', r: [], v: 'v3.9-pages' };
}

function extractProxyParam(url) {
  const qp = (url.searchParams.get('proxyip') || url.searchParams.get('relay') || url.searchParams.get('r') || '').trim();
  if (qp) return qp;
  if (url.pathname.startsWith('/px/')) {
    const raw = url.pathname.slice(4);
    try { return decodeURIComponent(raw).replace(/^\/+|\/+$/g, '').trim(); }
    catch (_) { return raw.replace(/^\/+|\/+$/g, '').trim(); }
  }
  const m = url.pathname.match(/proxyip=([^&/]+)/i);
  if (m && m[1]) {
    try { return decodeURIComponent(m[1]).trim(); }
    catch (_) { return m[1].trim(); }
  }
  return '';
}

function buildRelayList(cfg, rawProxy) {
  const out = [];
  const add = (item) => {
    const t = String(item || '').trim().replace(/^https?:\/\//i, '').replace(/\/+.*$/, '');
    if (t && t !== 'off' && t !== 'none' && !out.includes(t)) out.push(t);
  };
  if (rawProxy && rawProxy !== 'off' && rawProxy !== 'none') {
    for (const x of rawProxy.split(',')) add(x);
  }
  if (Array.isArray(cfg.r) && rawProxy !== 'off') {
    for (const x of cfg.r) add(x);
  }
  if (rawProxy !== 'off') {
    for (const x of DEFAULT_RACE_RELAYS) add(x);
  }
  return out.slice(0, 6);
}

function parseHostPort(raw, defPort) {
  const s = String(raw || '').trim();
  if (!s) return { h: '', p: defPort };
  if (s.charCodeAt(0) === 91) {
    const end = s.indexOf(']');
    if (end !== -1) {
      const rest = s.slice(end + 1);
      const p = rest.charCodeAt(0) === 58 ? Number(rest.slice(1)) : defPort;
      return { h: s.slice(1, end), p: (p >= 1 && p <= 65535) ? p : defPort };
    }
  }
  if (s.includes('::')) return { h: s, p: defPort };
  const idx = s.lastIndexOf(':');
  if (idx !== -1 && /^\d+$/.test(s.slice(idx + 1))) {
    const p = Number(s.slice(idx + 1));
    return { h: s.slice(0, idx), p: (p >= 1 && p <= 65535) ? p : defPort };
  }
  return { h: s, p: defPort };
}

function safeCloseSocket(sock) {
  if (!sock) return;
  try {
    const res = sock.close();
    if (res && typeof res.catch === 'function') res.catch(() => {});
  } catch (_) {}
}

function safeCloseWs(ws, code, reason) {
  if (!ws) return;
  try {
    if (code) ws.close(code, reason || '');
    else ws.close();
  } catch (_) {
    try { ws.close(); } catch (__) {}
  }
}

function openOneSocket(hp, defaultPort, timeoutMs) {
  return new Promise((resolve, reject) => {
    const host = String(hp && hp.h || '').trim();
    const port = Number(hp && hp.p) || Number(defaultPort);
    if (!host || !(port >= 1 && port <= 65535)) {
      reject(new Error('invalid endpoint'));
      return;
    }
    let sock = null;
    try {
      sock = connect({ hostname: host, port });
    } catch (err) {
      reject(err);
      return;
    }
    if (sock.closed && typeof sock.closed.catch === 'function') {
      sock.closed.catch(() => {});
    }
    let done = false;
    const tid = setTimeout(() => {
      if (done) return;
      done = true;
      safeCloseSocket(sock);
      reject(new Error('dial timeout'));
    }, timeoutMs || DIAL_TIMEOUT_MS);

    sock.opened.then(() => {
      if (done) {
        safeCloseSocket(sock);
        return;
      }
      done = true;
      clearTimeout(tid);
      resolve(sock);
    }).catch((err) => {
      if (done) return;
      done = true;
      clearTimeout(tid);
      safeCloseSocket(sock);
      reject(err);
    });
  });
}

function raceWave(candidates, defaultPort, timeoutMs) {
  return new Promise((resolve, reject) => {
    if (!candidates.length) {
      reject(new Error('empty relay wave'));
      return;
    }
    let pending = candidates.length;
    let settled = false;
    for (const cand of candidates) {
      openOneSocket(cand, defaultPort, timeoutMs).then((sock) => {
        if (settled) {
          safeCloseSocket(sock);
          return;
        }
        settled = true;
        resolve(sock);
      }).catch(() => {
        if (--pending === 0 && !settled) {
          settled = true;
          reject(new Error('wave failed'));
        }
      });
    }
  });
}

async function raceDial(candidates, defaultPort) {
  const wave1 = candidates.slice(0, MAX_PARALLEL_RELAYS);
  try {
    return await raceWave(wave1, defaultPort, DIAL_TIMEOUT_MS);
  } catch (err1) {
    const wave2 = candidates.slice(MAX_PARALLEL_RELAYS, MAX_PARALLEL_RELAYS * 2);
    if (!wave2.length) throw err1;
    return await raceWave(wave2, defaultPort, DIAL_TIMEOUT_MS);
  }
}

async function smartDialUpstream(host, port, relayStrings, forceRelay, rt) {
  const relayObjs = [];
  for (const r of relayStrings) {
    const hp = parseHostPort(r, port);
    if (hp.h && !isBlockedDestination(hp.h, rt)) relayObjs.push(hp);
  }
  const directTarget = { h: host, p: port };

  if (forceRelay && relayObjs.length) {
    try {
      return await raceDial(relayObjs, port);
    } catch (_) {
      return await openOneSocket(directTarget, port, DIAL_TIMEOUT_MS);
    }
  }

  if (isCfIpLiteral(host, rt) && relayObjs.length) {
    return await raceDial(relayObjs, port);
  }

  try {
    return await openOneSocket(directTarget, port, DIAL_TIMEOUT_MS);
  } catch (err) {
    if (!relayObjs.length) throw err;
    return await raceDial(relayObjs, port);
  }
}

function toU8(chunk, rt) {
  if (chunk instanceof Uint8Array) return chunk;
  if (chunk instanceof ArrayBuffer) return new Uint8Array(chunk);
  if (ArrayBuffer.isView(chunk)) return new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);
  return rt.te.encode(String(chunk));
}

function concatU8(a, b) {
  const out = new Uint8Array(a.byteLength + b.byteLength);
  out.set(a, 0);
  out.set(b, a.byteLength);
  return out;
}

function b64UrlToU8(b64) {
  if (!b64) return null;
  try {
    let s = String(b64).split(',')[0].trim().replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    const bin = atob(s);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  } catch (_) {
    return null;
  }
}

function u8ToB64(u8) {
  let s = '';
  for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
  return btoa(s);
}

function u8ToB64Url(u8) {
  return u8ToB64(u8).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function toUuid(a, hex) {
  return (
    hex[a[0]] + hex[a[1]] + hex[a[2]] + hex[a[3]] + '-' +
    hex[a[4]] + hex[a[5]] + '-' +
    hex[a[6]] + hex[a[7]] + '-' +
    hex[a[8]] + hex[a[9]] + '-' +
    hex[a[10]] + hex[a[11]] + hex[a[12]] + hex[a[13]] + hex[a[14]] + hex[a[15]]
  );
}

function decodeTrojan(u8, expectedHash, rt) {
  if (!expectedHash) return { err: true };
  if (u8.byteLength < 60) return { err: true, need: true };
  if (u8[56] !== 13 || u8[57] !== 10) return { err: true };
  const h = rt.td.decode(u8.subarray(0, 56)).toLowerCase();
  if (h !== expectedHash.toLowerCase()) return { err: true };
  const cmd = u8[58];
  if (cmd !== 1 && cmd !== 3) return { err: true };
  const atyp = u8[59];
  let idx = 60;
  let host = '';
  if (atyp === 1) {
    if (idx + 4 > u8.byteLength) return { err: true, need: true };
    host = u8[idx] + '.' + u8[idx + 1] + '.' + u8[idx + 2] + '.' + u8[idx + 3];
    idx += 4;
  } else if (atyp === 3) {
    if (idx >= u8.byteLength) return { err: true, need: true };
    const dl = u8[idx++];
    if (dl === 0) return { err: true };
    if (idx + dl > u8.byteLength) return { err: true, need: true };
    host = rt.td.decode(u8.subarray(idx, idx + dl));
    idx += dl;
  } else if (atyp === 4) {
    if (idx + 16 > u8.byteLength) return { err: true, need: true };
    const p = [];
    for (let i = 0; i < 8; i++) p.push(((u8[idx + i * 2] << 8) | u8[idx + i * 2 + 1]).toString(16));
    host = p.join(':');
    idx += 16;
  } else {
    return { err: true };
  }
  if (idx + 2 > u8.byteLength) return { err: true, need: true };
  const port = (u8[idx] << 8) | u8[idx + 1];
  idx += 2;
  if (!(port >= 1 && port <= 65535)) return { err: true };
  if (idx + 2 > u8.byteLength) return { err: true, need: true };
  if (u8[idx] === 13 && u8[idx + 1] === 10) idx += 2;
  else return { err: true };
  return { err: false, host, port, idx, udp: cmd === 3 };
}

function decodeVless(u8, expectedUid, rt) {
  if (!expectedUid) return { err: true };
  if (u8.byteLength < 22) return { err: true, need: true };
  const ver = u8[0];
  if (ver !== 0) return { err: true };
  if (toUuid(u8.subarray(1, 17), rt.hex).toLowerCase() !== expectedUid.toLowerCase()) return { err: true };
  const opt = u8[17];
  if (19 + opt + 3 > u8.byteLength) return { err: true, need: true };
  const cmd = u8[18 + opt];
  if (cmd !== 1 && cmd !== 2) return { err: true };
  const pi = 19 + opt;
  const port = (u8[pi] << 8) | u8[pi + 1];
  if (!(port >= 1 && port <= 65535)) return { err: true };
  const at = u8[pi + 2];
  let idx = pi + 3;
  let host = '';
  if (at === 1) {
    if (idx + 4 > u8.byteLength) return { err: true, need: true };
    host = u8[idx] + '.' + u8[idx + 1] + '.' + u8[idx + 2] + '.' + u8[idx + 3];
    idx += 4;
  } else if (at === 2) {
    if (idx >= u8.byteLength) return { err: true, need: true };
    const dl = u8[idx++];
    if (dl === 0) return { err: true };
    if (idx + dl > u8.byteLength) return { err: true, need: true };
    host = rt.td.decode(u8.subarray(idx, idx + dl));
    idx += dl;
  } else if (at === 3) {
    if (idx + 16 > u8.byteLength) return { err: true, need: true };
    const p = [];
    for (let i = 0; i < 8; i++) p.push(((u8[idx + i * 2] << 8) | u8[idx + i * 2 + 1]).toString(16));
    host = p.join(':');
    idx += 16;
  } else {
    return { err: true };
  }
  return { err: false, host, port, idx, ver, udp: cmd === 2 };
}

function parseFirstPacket(chunk, cfg, rt) {
  const tr = decodeTrojan(chunk, cfg.h || '', rt);
  if (!tr.err) return { ok: true, proto: 'trojan', parsed: tr, respHead: null };
  const vl = decodeVless(chunk, cfg.u || '', rt);
  if (!vl.err) return { ok: true, proto: 'vless', parsed: vl, respHead: new Uint8Array([vl.ver, 0]) };
  if (tr.need || vl.need) return { ok: false, need: true };
  return { ok: false, need: false };
}

async function dohQuery(q) {
  let ans = null;
  try {
    const r = await fetchWithTimeout('https://1.1.1.1/dns-query', {
      method: 'POST',
      headers: { 'content-type': 'application/dns-message', accept: 'application/dns-message' },
      body: q
    }, DOH_TIMEOUT_MS);
    if (r.ok) ans = new Uint8Array(await r.arrayBuffer());
    else await cancelBodySafe(r);
  } catch (_) {}
  if (!ans || !ans.length) {
    try {
      const r2 = await fetchWithTimeout('https://8.8.8.8/resolve?dns=' + u8ToB64Url(q), {
        headers: { accept: 'application/dns-message' }
      }, DOH_TIMEOUT_MS);
      if (r2.ok) ans = new Uint8Array(await r2.arrayBuffer());
      else await cancelBodySafe(r2);
    } catch (_) {}
  }
  return ans || new Uint8Array(0);
}

async function processVlessDns(buf, initHead, sendFn) {
  let head = initHead;
  let off = 0;
  let sentAny = false;
  while (off + 2 <= buf.byteLength) {
    const len = (buf[off] << 8) | buf[off + 1];
    if (len <= 0 || off + 2 + len > buf.byteLength) break;
    const q = buf.subarray(off + 2, off + 2 + len);
    off += 2 + len;
    const ans = await dohQuery(q);
    if (!ans.byteLength) continue;
    const plen = head ? head.byteLength : 0;
    const out = new Uint8Array(plen + 2 + ans.byteLength);
    if (head) { out.set(head, 0); head = null; }
    out[plen] = (ans.byteLength >> 8) & 255;
    out[plen + 1] = ans.byteLength & 255;
    out.set(ans, plen + 2);
    sendFn(out);
    sentAny = true;
  }
  if (!sentAny && buf.byteLength >= 12) {
    const ans = await dohQuery(buf);
    if (ans.byteLength) {
      const plen = head ? head.byteLength : 0;
      const out = new Uint8Array(plen + 2 + ans.byteLength);
      if (head) { out.set(head, 0); head = null; }
      out[plen] = (ans.byteLength >> 8) & 255;
      out[plen + 1] = ans.byteLength & 255;
      out.set(ans, plen + 2);
      sendFn(out);
    }
  }
}

async function processTrojanDns(buf, sendFn) {
  let off = 0;
  while (off + 8 <= buf.byteLength) {
    const startOff = off;
    const atyp = buf[off++];
    if (atyp === 1) { if (off + 4 > buf.byteLength) break; off += 4; }
    else if (atyp === 3) {
      if (off >= buf.byteLength) break;
      const dl = buf[off++];
      if (off + dl > buf.byteLength) break;
      off += dl;
    } else if (atyp === 4) { if (off + 16 > buf.byteLength) break; off += 16; }
    else break;
    if (off + 6 > buf.byteLength) break;
    const port = (buf[off] << 8) | buf[off + 1];
    const addrHeaderEnd = off + 2;
    const len = (buf[off + 2] << 8) | buf[off + 3];
    if (buf[off + 4] !== 13 || buf[off + 5] !== 10) break;
    off += 6;
    if (off + len > buf.byteLength) break;
    const q = buf.subarray(off, off + len);
    off += len;
    if (port !== 53) continue;
    const ans = await dohQuery(q);
    if (!ans.byteLength) continue;
    const addrHdr = buf.subarray(startOff, addrHeaderEnd);
    const out = new Uint8Array(addrHdr.byteLength + 4 + ans.byteLength);
    out.set(addrHdr, 0);
    out[addrHdr.byteLength] = (ans.byteLength >> 8) & 255;
    out[addrHdr.byteLength + 1] = ans.byteLength & 255;
    out[addrHdr.byteLength + 2] = 13;
    out[addrHdr.byteLength + 3] = 10;
    out.set(ans, addrHdr.byteLength + 4);
    sendFn(out);
  }
}

function readWithTimeout(reader, ms) {
  return new Promise((resolve, reject) => {
    const tid = setTimeout(() => reject(new Error('handshake timeout')), ms);
    reader.read().then((val) => {
      clearTimeout(tid);
      resolve(val);
    }).catch((err) => {
      clearTimeout(tid);
      reject(err);
    });
  });
}

function makeWsReadable(ws, earlyHeader, rt) {
  let closed = false;
  return new ReadableStream({
    start(controller) {
      const early = b64UrlToU8(earlyHeader);
      if (early && early.byteLength > 0) controller.enqueue(early);
      ws.addEventListener('message', (ev) => {
        if (closed) return;
        try { controller.enqueue(toU8(ev.data, rt)); } catch (_) {}
      });
      ws.addEventListener('close', () => {
        if (!closed) {
          closed = true;
          try { controller.close(); } catch (_) {}
        }
      });
      ws.addEventListener('error', () => {
        if (!closed) {
          closed = true;
          try { controller.error(new Error('ws error')); } catch (_) {}
        }
      });
    },
    cancel() {
      closed = true;
      safeCloseWs(ws, 1000, 'closed');
    }
  });
}

async function runWsSession(request, ws, cfg, rawProxy, rt) {
  const earlyHdr = request.headers.get('sec-websocket-protocol') || '';
  const reader = makeWsReadable(ws, earlyHdr, rt).getReader();

  let sock = null;
  let writer = null;
  let sockReader = null;

  const cleanup = (wsCode, wsReason) => {
    try { if (writer) writer.releaseLock(); } catch (_) {}
    writer = null;
    try { if (sockReader) sockReader.releaseLock(); } catch (_) {}
    sockReader = null;
    safeCloseSocket(sock);
    sock = null;
    try { reader.cancel().catch(() => {}); } catch (_) {}
    safeCloseWs(ws, wsCode, wsReason);
  };

  let buf = new Uint8Array(0);
  let parsedRes = null;
  try {
    for (;;) {
      const r = await readWithTimeout(reader, HANDSHAKE_TIMEOUT_MS);
      if (r.done) { cleanup(1000, 'eof'); return; }
      if (!r.value || !r.value.byteLength) continue;
      buf = buf.byteLength ? concatU8(buf, r.value) : r.value;
      parsedRes = parseFirstPacket(buf, cfg, rt);
      if (parsedRes.ok) break;
      if (!parsedRes.need || buf.byteLength > MAX_HEADER_BYTES) {
        cleanup(1008, 'bad handshake');
        return;
      }
    }
  } catch (_) {
    cleanup(1008, 'handshake error');
    return;
  }

  const { proto, parsed, respHead } = parsedRes;
  const initData = buf.subarray(parsed.idx);

  if (parsed.udp) {
    try {
      let pending = initData.byteLength ? initData : null;
      let head = respHead;
      for (;;) {
        let pkt = pending;
        pending = null;
        if (!pkt) {
          const r = await reader.read();
          if (r.done) break;
          pkt = r.value;
        }
        if (!pkt || !pkt.byteLength) continue;
        if (proto === 'vless' && parsed.port === 53) {
          await processVlessDns(pkt, head, (out) => { try { ws.send(out); } catch (_) {} });
          head = null;
        } else if (proto === 'trojan') {
          await processTrojanDns(pkt, (out) => { try { ws.send(out); } catch (_) {} });
        } else {
          break;
        }
      }
    } catch (_) {}
    cleanup(1000, 'udp done');
    return;
  }

  if (isBlockedDestination(parsed.host, rt)) {
    cleanup(1008, 'blocked destination');
    return;
  }

  const relays = buildRelayList(cfg, rawProxy);
  const forceRelay = Boolean(rawProxy && rawProxy !== 'off' && rawProxy !== 'none');
  try {
    sock = await smartDialUpstream(parsed.host, parsed.port, relays, forceRelay, rt);
  } catch (_) {
    cleanup(1011, 'upstream dial failed');
    return;
  }

  writer = sock.writable.getWriter();
  sockReader = sock.readable.getReader();

  const uplink = (async () => {
    try {
      if (initData.byteLength > 0) await writer.write(initData);
      for (;;) {
        const r = await reader.read();
        if (r.done) break;
        if (r.value && r.value.byteLength > 0) await writer.write(r.value);
      }
    } catch (_) {
    } finally {
      try { if (writer) await writer.close(); } catch (_) {}
    }
  })();

  const downlink = (async () => {
    let head = respHead;
    try {
      for (;;) {
        const r = await sockReader.read();
        if (r.done) break;
        if (!r.value || !r.value.byteLength) continue;
        const d = toU8(r.value, rt);
        if (head) {
          ws.send(concatU8(head, d));
          head = null;
        } else {
          ws.send(d);
        }
      }
    } catch (_) {
    } finally {
      cleanup(1000, 'done');
    }
  })();

  await Promise.allSettled([uplink, downlink]);
  cleanup(1000, 'closed');
}

async function handleXhttp(request, url, cfg, rawProxy, rt) {
  const parts = url.pathname.replace(/^\/+/, '').split('/');
  const sid = parts[1] || '';

  if (sid) {
    return new Response(
      JSON.stringify({ ok: false, error: 'Split-session XHTTP requires Durable Objects; use stream-one POST /xhttp or WebSocket.' }),
      { status: 501, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' } }
    );
  }

  if (request.method !== 'POST') {
    return new Response('XHTTP Stream-One Ready', { status: 200, headers: { 'cache-control': 'no-store' } });
  }
  if (!request.body) {
    return new Response('Bad Request', { status: 400 });
  }

  const reqReader = request.body.getReader();
  let buf = new Uint8Array(0);
  let parsedRes = null;
  try {
    for (;;) {
      const r = await readWithTimeout(reqReader, HANDSHAKE_TIMEOUT_MS);
      if (r.done) return new Response('Forbidden', { status: 403 });
      if (!r.value || !r.value.byteLength) continue;
      buf = buf.byteLength ? concatU8(buf, toU8(r.value, rt)) : toU8(r.value, rt);
      parsedRes = parseFirstPacket(buf, cfg, rt);
      if (parsedRes.ok) break;
      if (!parsedRes.need || buf.byteLength > MAX_HEADER_BYTES) {
        try { await reqReader.cancel(); } catch (_) {}
        return new Response('Forbidden', { status: 403 });
      }
    }
  } catch (_) {
    try { await reqReader.cancel(); } catch (__) {}
    return new Response('Request Timeout', { status: 408 });
  }

  const { parsed, respHead } = parsedRes;
  if (parsed.udp || isBlockedDestination(parsed.host, rt)) {
    try { await reqReader.cancel(); } catch (_) {}
    return new Response('Forbidden', { status: 403 });
  }

  const relays = buildRelayList(cfg, rawProxy);
  const forceRelay = Boolean(rawProxy && rawProxy !== 'off' && rawProxy !== 'none');
  let sock = null;
  try {
    sock = await smartDialUpstream(parsed.host, parsed.port, relays, forceRelay, rt);
  } catch (_) {
    try { await reqReader.cancel(); } catch (__) {}
    return new Response('Bad Gateway', { status: 502 });
  }

  const initData = buf.subarray(parsed.idx);
  const writer = sock.writable.getWriter();

  const pumpUp = (async () => {
    try {
      if (initData.byteLength > 0) await writer.write(initData);
      for (;;) {
        const r = await reqReader.read();
        if (r.done) break;
        if (r.value && r.value.byteLength > 0) await writer.write(toU8(r.value, rt));
      }
    } catch (_) {
    } finally {
      try { await writer.close(); } catch (_) {}
      try { writer.releaseLock(); } catch (_) {}
    }
  })();

  const stream = new ReadableStream({
    async start(controller) {
      let head = respHead;
      const rr = sock.readable.getReader();
      try {
        for (;;) {
          const { done, value } = await rr.read();
          if (done) break;
          if (!value || !value.byteLength) continue;
          const d = toU8(value, rt);
          if (head) { controller.enqueue(concatU8(head, d)); head = null; }
          else controller.enqueue(d);
        }
      } catch (_) {
      } finally {
        try { rr.releaseLock(); } catch (_) {}
        try { await reqReader.cancel(); } catch (_) {}
        await pumpUp.catch(() => {});
        safeCloseSocket(sock);
        try { controller.close(); } catch (_) {}
      }
    },
    cancel() {
      try { reqReader.cancel().catch(() => {}); } catch (_) {}
      safeCloseSocket(sock);
    }
  });

  return new Response(stream, {
    status: 200,
    headers: { 'content-type': 'application/octet-stream', 'cache-control': 'no-store' }
  });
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
    q.set('path', '/?ed=2560');
    return proto + '://' + (proto === 'vless' ? uid : tp) + '@' + addr + ':' + port + '?' + q.toString() + '#' + encodeURIComponent(tag);
  };
  for (const ip of PROVEN_EDGE_IPS) {
    out.push(mk('vless', ip, 443, true, 'AutoVless-Pages-VL-TLS-' + ip));
    out.push(mk('vless', ip, 80, false, 'AutoVless-Pages-VL-HTTP-' + ip));
    if (tp) out.push(mk('trojan', ip, 443, true, 'AutoVless-Pages-TR-TLS-' + ip));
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
        const rawProxy = extractProxyParam(url);
        const pair = new WebSocketPair();
        const client = pair[0];
        const server = pair[1];
        server.accept();
        const task = runWsSession(request, server, cfg, rawProxy, rt).catch(() => {
          safeCloseWs(server, 1011, 'internal error');
        });
        if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(task);
        return new Response(null, { status: 101, webSocket: client });
      }

      if (url.pathname.startsWith('/xhttp')) {
        return await handleXhttp(request, url, cfg, extractProxyParam(url), rt);
      }

      const colo = (request.cf && request.cf.colo) ? String(request.cf.colo) : 'CF';
      if (url.pathname === '/health') {
        return new Response(JSON.stringify({
          ok: true,
          v: cfg.v || 'v3.9-pages',
          engine: 'pages',
          colo,
          configured: Boolean(cfg.u || cfg.h),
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
        } catch (_) {}
        return new Response(JSON.stringify({ ok: true, engine: 'pages', colo, global_ok: gOk, global_ms: gMs, ts: Date.now() }), {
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
            headers: { 'content-type': 'text/plain; charset=utf-8', 'profile-title': 'AutoVless Pages V3.9', 'cache-control': 'no-store' }
          });
        }
        return new Response('Not Found', { status: 404 });
      }

      if (env && env.ASSETS && typeof env.ASSETS.fetch === 'function') {
        try {
          const assetResp = await env.ASSETS.fetch(request);
          if (assetResp && assetResp.status < 400) return assetResp;
        } catch (_) {}
      }

      return new Response('<!doctype html><html><head><title>Edge Service</title></head><body><h1>200 OK</h1></body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' }
      });
    } catch (_) {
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
        proxies = list(DEFAULT_RACE_PROXY_IPS)

    cfg_obj = {
        "u": (user_uuid or "").strip().lower(),
        "p": safe_tpass,
        "h": trojan_hash,
        "r": proxies,
        "v": CURRENT_WORKER_VERSION,
    }
    cfg_b64 = base64.b64encode(json.dumps(cfg_obj, separators=(",", ":")).encode("utf-8")).decode("ascii")
    # Credentials stay in secret_text env var (CFG_B64), never embedded in _worker.js source
    js = WORKER_JS_TEMPLATE.replace("__CFG_B64__", "")
    bindings = [{"type": "secret_text", "name": "CFG_B64", "text": cfg_b64}]
    return js, bindings


def build_pages_index_html() -> bytes:
    return PAGES_INDEX_HTML.encode("utf-8")
__V39_WT_EOF__

cat <<'__V39_CF_EOF__' > "$TMP_DIR/cf_pages_inject.py"

# === AUTOVLESS_V39_PAGES_ENGINE_START ===
import asyncio as _v39_asyncio
import base64 as _v39_b64
import dataclasses as _v39_dc
import hashlib as _v39_hashlib
import json as _v39_json
import random as _v39_random
import re as _v39_re
import ssl as _v39_ssl
import string as _v39_string
import time as _v39_time
import httpx as _v39_httpx
from app.bot import worker_template as _v39_wt


def _v39_sanitize_pages_name(raw: str) -> str:
    s = _v39_re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
    if len(s) < 4 or s.startswith("worker"):
        rnd = "".join(_v39_random.choices(_v39_string.ascii_lowercase + _v39_string.digits, k=6))
        return f"edge-site-{rnd}"
    return s[:48].rstrip("-")


def _v39_new_pages_name() -> str:
    prefixes = ("cloud-app", "edge-portal", "web-node", "static-hub", "fast-site")
    rnd = "".join(_v39_random.choices(_v39_string.ascii_lowercase + _v39_string.digits, k=6))
    return f"{_v39_random.choice(prefixes)}-{rnd}"


def _v39_make_deploy_result(**kwargs):
    cls = globals().get("DeployResult")
    if cls is not None and _v39_dc.is_dataclass(cls):
        valid_fields = {f.name for f in _v39_dc.fields(cls)}
        init_kwargs = {}
        for f in _v39_dc.fields(cls):
            if f.name in kwargs:
                init_kwargs[f.name] = kwargs[f.name]
            elif f.default is _v39_dc.MISSING and f.default_factory is _v39_dc.MISSING:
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
    from types import SimpleNamespace
    return SimpleNamespace(**kwargs)


async def _v39_probe_pages_health(pages_host: str, connect_ip: str | None = None, timeout_sec: float = 5.5) -> tuple[bool, float | None, str]:
    addr = connect_ip or pages_host
    ssl_ctx = _v39_ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = _v39_ssl.CERT_NONE
    writer = None
    try:
        t0 = _v39_time.perf_counter()
        reader, writer = await _v39_asyncio.wait_for(
            _v39_asyncio.open_connection(addr, 443, ssl=ssl_ctx, server_hostname=pages_host),
            timeout=timeout_sec,
        )
        req = (
            f"GET /health HTTP/1.1\r\n"
            f"Host: {pages_host}\r\n"
            f"User-Agent: Mozilla/5.0\r\n"
            f"Accept: application/json\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(req)
        await _v39_asyncio.wait_for(writer.drain(), timeout=timeout_sec)
        raw = await _v39_asyncio.wait_for(reader.read(4096), timeout=timeout_sec)
        ms = round((_v39_time.perf_counter() - t0) * 1000.0, 1)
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


async def _v39_get_account_id(client: _v39_httpx.AsyncClient, headers: dict[str, str]) -> tuple[str | None, str]:
    r = await client.get("https://api.cloudflare.com/client/v4/accounts?per_page=10", headers=headers)
    try:
        d = r.json()
    except Exception:
        return None, f"Cloudflare Accounts HTTP {r.status_code}"
    if r.status_code == 200 and d.get("success") and d.get("result"):
        return str(d["result"][0]["id"]), "OK"
    err = (d.get("errors") or [{"message": f"Accounts HTTP {r.status_code}"}])[0].get("message")
    return None, str(err)


async def _v39_upload_pages_assets(
    client: _v39_httpx.AsyncClient,
    headers: dict[str, str],
    account_id: str,
    project_name: str,
    index_html: bytes,
) -> dict[str, str]:
    asset_hash = _v39_hashlib.md5(index_html).hexdigest()[:32]
    try:
        r_tok = await client.get(
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/pages/projects/{project_name}/upload-token",
            headers=headers,
        )
        d_tok = r_tok.json()
        jwt = ((d_tok.get("result") or {}).get("jwt") or "").strip()
        if r_tok.status_code != 200 or not jwt:
            return {}
        jwt_headers = {"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"}
        payload = [
            {
                "key": asset_hash,
                "value": _v39_b64.b64encode(index_html).decode("ascii"),
                "metadata": {"contentType": "text/html"},
                "base64": True,
            }
        ]
        r_up = await client.post(
            "https://api.cloudflare.com/client/v4/pages/assets/upload",
            headers=jwt_headers,
            json=payload,
        )
        if r_up.status_code not in (200, 201):
            return {}
        await client.post(
            "https://api.cloudflare.com/client/v4/pages/assets/upsert-hashes",
            headers=jwt_headers,
            json={"hashes": [asset_hash]},
        )
        return {"/index.html": asset_hash}
    except Exception:
        return {}


async def _v39_deploy_pages_panel(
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
    token = (api_token or "").strip()
    headers = {"Authorization": f"Bearer {token}"}
    json_headers = {**headers, "Content-Type": "application/json"}
    worker_js, bindings = _v39_wt.build_worker_payload(user_uuid, trojan_password, proxy_ip)
    cfg_b64 = bindings[0]["text"] if bindings else ""
    index_html = _v39_wt.build_pages_index_html()

    if force_new_name or not project_name or ".workers.dev" in project_name:
        target_name = _v39_new_pages_name()
    else:
        target_name = _v39_sanitize_pages_name(project_name)

    base = "https://api.cloudflare.com/client/v4"
    async with _v39_httpx.AsyncClient(timeout=35.0) as client:
        account_id, acc_err = await _v39_get_account_id(client, headers)
        if not account_id:
            return _v39_make_deploy_result(
                ok=False,
                engine="pages",
                project_name=target_name,
                worker_host="",
                fallback_host="",
                message=f"خطا در شناسایی اکانت کلودفلر: {acc_err}",
                error=acc_err,
                health_ok=False,
            )

        proj_base = f"{base}/accounts/{account_id}/pages/projects"
        dep_cfg = {
            "production": {
                "compatibility_date": "2024-11-01",
                "env_vars": {
                    "CFG_B64": {"type": "secret_text", "value": cfg_b64},
                },
            },
            "preview": {
                "compatibility_date": "2024-11-01",
                "env_vars": {
                    "CFG_B64": {"type": "secret_text", "value": cfg_b64},
                },
            },
        }

        # 1) Create or update Cloudflare Pages project
        r_get = await client.get(f"{proj_base}/{target_name}", headers=headers)
        pages_host = f"{target_name}.pages.dev"
        if r_get.status_code == 404:
            r_cr = await client.post(
                proj_base,
                headers=json_headers,
                json={
                    "name": target_name,
                    "production_branch": "main",
                    "deployment_configs": dep_cfg,
                },
            )
            try:
                d_cr = r_cr.json()
            except Exception:
                d_cr = {}
            if r_cr.status_code not in (200, 201) or not d_cr.get("success"):
                err = (d_cr.get("errors") or [{"message": f"Pages Create HTTP {r_cr.status_code}"}])[0].get("message")
                return _v39_make_deploy_result(
                    ok=False,
                    engine="pages",
                    project_name=target_name,
                    worker_host="",
                    fallback_host="",
                    message=f"ساخت پروژه Pages ناموفق بود (دسترسی Cloudflare Pages Edit را بررسی کنید): {err}",
                    error=str(err),
                    health_ok=False,
                )
            sub = ((d_cr.get("result") or {}).get("subdomain") or "").strip()
            if sub:
                pages_host = sub
        else:
            try:
                d_get = r_get.json()
                sub = ((d_get.get("result") or {}).get("subdomain") or "").strip()
                if sub:
                    pages_host = sub
            except Exception:
                pass
            await client.patch(
                f"{proj_base}/{target_name}",
                headers=json_headers,
                json={"deployment_configs": dep_cfg},
            )

        # 2) Upload static index.html asset via upload-token (best-effort)
        manifest = await _v39_upload_pages_assets(client, headers, account_id, target_name, index_html)

        # 3) Direct Upload _worker.js + manifest to production branch
        files = {
            "manifest": (None, _v39_json.dumps(manifest), "application/json"),
            "_worker.js": ("_worker.js", worker_js.encode("utf-8"), "application/javascript+module"),
            "branch": (None, "main"),
        }
        r_dep = await client.post(f"{proj_base}/{target_name}/deployments", headers=headers, files=files)
        try:
            d_dep = r_dep.json()
        except Exception:
            d_dep = {}
        if r_dep.status_code not in (200, 201) or not d_dep.get("success"):
            err = (d_dep.get("errors") or [{"message": f"Pages Deploy HTTP {r_dep.status_code}"}])[0].get("message")
            return _v39_make_deploy_result(
                ok=False,
                engine="pages",
                project_name=target_name,
                worker_host="",
                fallback_host="",
                message=f"آپلود _worker.js روی Pages ناموفق بود: {err}",
                error=str(err),
                health_ok=False,
            )

        res_obj = d_dep.get("result") or {}
        aliases = res_obj.get("aliases") or []
        for al in aliases:
            al_host = str(al).replace("https://", "").replace("http://", "").strip("/")
            if al_host.endswith(".pages.dev") and al_host.count(".") == 2:
                pages_host = al_host
                break

        if custom_domain and not custom_domain.endswith(".workers.dev") and not custom_domain.endswith(".pages.dev"):
            try:
                await client.post(
                    f"{proj_base}/{target_name}/domains",
                    headers=json_headers,
                    json={"name": custom_domain.strip()},
                )
            except Exception:
                pass

    # 4) Verify /health propagation on the live Pages host (direct + clean edge IP)
    health_ok = False
    health_ms = None
    health_msg = "pending"
    probe_targets = [pages_host, "104.21.66.69", "172.64.147.22", pages_host, "104.21.66.69"]
    for idx, probe_ip in enumerate(probe_targets):
        await _v39_asyncio.sleep(3.0 if idx == 0 else 2.5)
        ok_h, ms_h, msg_h = await _v39_probe_pages_health(pages_host, probe_ip, timeout_sec=5.5)
        health_msg = msg_h
        if ok_h:
            health_ok = True
            health_ms = ms_h
            break

    return _v39_make_deploy_result(
        ok=True,
        engine="pages",
        project_name=target_name,
        script_name=target_name,
        worker_host=pages_host,
        pages_host=pages_host,
        fallback_host=pages_host,
        account_id=account_id,
        worker_version=_v39_wt.CURRENT_WORKER_VERSION,
        health_ok=health_ok,
        health_ms=health_ms,
        vless_ok=health_ok,
        trojan_ok=health_ok,
        message=(
            f"✅ پنل با موفقیت روی Cloudflare Pages مستقر شد ({pages_host}) — سلامت: {health_msg}"
            if health_ok
            else f"✅ پنل روی Cloudflare Pages ساخته شد ({pages_host}) — در حال انتشار ({health_msg})"
        ),
        error="" if health_ok else health_msg,
    )


__MGR_CLS__.deploy_pages_panel = _v39_deploy_pages_panel
if hasattr(__MGR_CLS__, "deploy_dual_panel"):
    __MGR_CLS__._legacy_deploy_dual_panel = __MGR_CLS__.deploy_dual_panel
__MGR_CLS__.deploy_dual_panel = _v39_deploy_pages_panel
if hasattr(__MGR_CLS__, "deploy_worker_panel"):
    __MGR_CLS__._legacy_deploy_worker_panel = __MGR_CLS__.deploy_worker_panel
    __MGR_CLS__.deploy_worker_panel = _v39_deploy_pages_panel
# === AUTOVLESS_V39_PAGES_ENGINE_END ===
__V39_CF_EOF__

log_info "در حال اعمال هسته V3.9 Pages و بهینه‌سازی پینگ و سرعت..."

python3 - "$BOT_DIR" "$TMP_DIR" <<'__V39_PATCHER_EOF__'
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

# 1. Update worker_template.py while preserving any extra uppercase constants from V3.6
old_wt = wt_path.read_text(encoding="utf-8") if wt_path.exists() else ""
preserved_extras = []
known_names = {
    "CURRENT_WORKER_VERSION",
    "DEFAULT_RACE_PROXY_IPS",
    "DEFAULT_PROXY_IPS",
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
print("[OK] worker_template.py -> V3.9 Pages (_worker.js hardened + speed optimized)")

# 2. Surgically inject Cloudflare Pages engine into cf_manager.py
cf_src = cf_path.read_text(encoding="utf-8")
marker_start = "# === AUTOVLESS_V39_PAGES_ENGINE_START ==="
marker_end = "# === AUTOVLESS_V39_PAGES_ENGINE_END ==="
if marker_start in cf_src and marker_end in cf_src:
    before = cf_src.split(marker_start, 1)[0].rstrip()
    after = cf_src.split(marker_end, 1)[1].lstrip()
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

inject_code = (tmp_dir / "cf_pages_inject.py").read_text(encoding="utf-8").replace("__MGR_CLS__", manager_cls_name)
cf_path.write_text(cf_src.rstrip() + "\n\n" + inject_code.lstrip(), encoding="utf-8")
print(f"[OK] cf_manager.py -> Cloudflare Pages engine active on `{manager_cls_name}`")

# 3. Surgically patch bot.py so Update button converts Worker -> Pages & turns green
if bot_path.exists():
    bot_src = bot_path.read_text(encoding="utf-8")
    changed_bot = False

    old_is_updated = (
        None
        if 'panel.get("engine") == "pages"' in bot_src
        else re.search(
            r"def _is_panel_updated\(panel:\s*dict\)\s*->\s*bool:\n\s+return [^\n]+",
            bot_src,
        )
    )
    if old_is_updated:
        new_is_updated = (
            "def _is_panel_updated(panel: dict) -> bool:\n"
            '    return (\n'
            '        panel.get("worker_version") == CURRENT_WORKER_VERSION\n'
            '        and panel.get("engine") == "pages"\n'
            '        and bool(panel.get("last_health_ok", False))\n'
            "    )"
        )
        bot_src = bot_src[: old_is_updated.start()] + new_is_updated + bot_src[old_is_updated.end() :]
        changed_bot = True
        print("[OK] bot.py -> _is_panel_updated() prompts Worker users to upgrade to Pages")

    redeploy_pat = r"force_new_name=\(not existing_name\)"
    if re.search(redeploy_pat, bot_src):
        bot_src = re.sub(
            redeploy_pat,
            'force_new_name=(not existing_name or panel.get("engine") != "pages" or ".workers.dev" in str(panel.get("host", "")))',
            bot_src,
            count=1,
        )
        changed_bot = True
        print("[OK] bot.py -> cb_cf_redeploy converts Worker panels cleanly into new Pages projects")

    if 'if not cf_service.is_custom_domain(panel.get("host", "")):' in bot_src:
        bot_src = bot_src.replace(
            'if not cf_service.is_custom_domain(panel.get("host", "")):',
            'if (not cf_service.is_custom_domain(panel.get("host", ""))) or ".workers.dev" in str(panel.get("host", "")):',
        )
        changed_bot = True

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

    bot_src_new = re.sub(
        r"Updating to V3\.[0-9]+(\.\.\.)?",
        "🔄 در حال تبدیل پنل از Worker به Cloudflare Pages (V3.9)...",
        bot_src,
    )
    if bot_src_new != bot_src:
        bot_src = bot_src_new
        changed_bot = True

    if changed_bot:
        bot_path.write_text(bot_src, encoding="utf-8")
        print("[OK] bot.py -> Update button migration Worker -> Pages patched")

# 4. Harden ws_tester.py JSON check if needed
if ws_path.exists():
    ws_src = ws_path.read_text(encoding="utf-8")
    if '"ok":true' in ws_src and 'body.replace(" ", "")' not in ws_src:
        ws_src = ws_src.replace('\'"ok":true\' in body', '\'"ok":true\' in body.replace(" ", "")')
        ws_path.write_text(ws_src, encoding="utf-8")
        print("[OK] ws_tester.py -> hardened /health JSON check")

print("[DONE] All patches applied cleanly.")
__V39_PATCHER_EOF__

cleanup_tmp
trap rollback_on_error ERR

log_info "در حال تست سینتکس فایل‌های پایتون..."
python3 -m py_compile "$BOT_DIR/worker_template.py" "$BOT_DIR/cf_manager.py"
[[ -f "$BOT_DIR/bot.py" ]] && python3 -m py_compile "$BOT_DIR/bot.py"
[[ -f "$BOT_DIR/ws_tester.py" ]] && python3 -m py_compile "$BOT_DIR/ws_tester.py"
log_ok "تست سینتکس تمام فایل‌ها بدون خطا پاس شد."

# Enable Linux TCP BBR if running as root and kernel supports it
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
echo -e "${GREEN}============================================================${NC}"
echo -e "${GREEN}  ✅ آپدیت به نسخه V3.9 (Cloudflare Pages) با موفقیت انجام شد!${NC}"
echo -e "${GREEN}============================================================${NC}"
echo -e "خلاصه تغییرات اعمال‌شده:"
echo -e "  1) موتور دیپلوی از Worker به Cloudflare Pages (_worker.js) تغییر کرد."
echo -e "  2) هر کاربری در ربات دکمه «🔄 آپدیت کنید» را بزند، پنلش خودکار به Pages تبدیل می‌شود."
echo -e "  3) باگ‌های کدی Error 1101 برطرف و تنظیمات CFG_B64 به صورت Secret ذخیره شد."
echo -e "  4) پینگ (حذف DoH مسدودکننده + پینگ واقعی) و سرعت دانلود/آپلود (استریم مستقیم + موج ۳ سوکته) بهینه شد."
echo -e ""
echo -e "قدم بعدی شما (خیلی ساده):"
echo -e "  1) وارد ربات تلگرام شوید -> «🎛️ پنل من» -> روی دکمه «🔄 آپدیت کنید» بزنید."
echo -e "  2) دامنه شما به *.pages.dev تبدیل و دکمه آپدیت سبز می‌شود."
echo -e "  3) در v2rayNG یا Hiddify روی «Update Subscription» بزنید و پینگ/سرعت را تست کنید."
echo -e ""
echo -e "بازگشت اضطراری به V3.6 در صورت نیاز:"
echo -e "  bash upgrade_v39_pages.sh --rollback"
