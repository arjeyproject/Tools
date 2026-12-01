from __future__ import annotations

import base64
import hashlib
import json

CURRENT_WORKER_VERSION = "v4.6"

# Exact ProxyIP Race Pool from panel-silence-worker.js (`he` / `gr`)
DEFAULT_RACE_PROXY_IPS = [
    "proxyip.nl.cmliussss.net",
    "178.62.206.22",
    "46.30.41.73",
    "185.130.224.105",
]

CURATED_PROXY_IPS = [
    "proxyip.nl.cmliussss.net",
    "178.62.206.22",
    "46.30.41.73",
    "185.130.224.105",
    "proxyip.cmliussss.net",
    "proxyip.sg.cmliussss.net",
]

DEFAULT_PROXY_IPS = CURATED_PROXY_IPS

# AutoVless V3.6 Pure-ASCII ES Module (Cloudflare Workers & Pages):
#   1) 100% faithful connection & routing architecture from panel-silence-worker.js:
#      - Cloudflare IPv4 & IPv6 CIDR matcher + cached DoH lookup (`1.1.1.1/dns-query`).
#      - Parallel ProxyIP Race (`raceDial`) across all relays (`gr`) -> fastest socket wins, losers closed immediately!
#      - Dual-layer DoH UDP DNS (`POST https://1.1.1.1/dns-query` -> fallback `GET https://8.8.8.8/resolve?dns=<b64url>`).
#      - Supports BOTH `/?ed=2048` (with optional `&proxyip=...`) AND `/px/<proxyip>` paths.
#   2) Full Multi-Protocol Engine:
#      - VLESS over WebSocket (TLS ports 443/2053/2083/8443 + HTTP ports 80/8080/8880/2082)
#      - Trojan over WebSocket (TLS ports 443/2087/2096/8443 + HTTP ports 80/8080/2052/2086)
#      - XHTTP `mode=packet-up` (`GET /xhttp/<sid>` downlink + `POST /xhttp/<sid>/<seq>` uplink — VLESS & Trojan)
WORKER_JS_TEMPLATE = r"""
import { connect } from 'cloudflare:sockets';

const EMBEDDED_B64 = '__CFG_B64__';

const TD = new TextDecoder();
const TE = new TextEncoder();
const HEX = [];
for (let i = 0; i < 256; i++) {
  HEX.push((i + 256).toString(16).slice(1));
}

const DEFAULT_RACE_RELAYS = [
  'proxyip.nl.cmliussss.net',
  '178.62.206.22',
  '46.30.41.73',
  '185.130.224.105',
  'proxyip.cmliussss.net',
  'proxyip.sg.cmliussss.net'
];

// Exact Cloudflare IPv4 & IPv6 CIDR ranges from panel-silence-worker.js
const CF_V4_RAW = '162.158.0.0/15 172.64.0.0/13 173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 131.0.72.0/22 104.16.0.0/13 104.24.0.0/14';
const CF_V6_RAW = [
  '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32',
  '2405:b500::/32', '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32'
];

function ipv4ToInt(s) {
  const parts = String(s || '').split('.');
  if (parts.length !== 4) return null;
  let v = 0;
  for (let i = 0; i < 4; i++) {
    const n = +parts[i];
    if (!(n >= 0 && n <= 255)) return null;
    v = v * 256 + n;
  }
  return v >>> 0;
}

function ipv6ToBigInt(s) {
  s = String(s || '').trim().replace(/^\[|\]$/g, '');
  if (s.includes('%')) s = s.split('%')[0];
  if (!s.includes(':')) return null;
  const hasDbl = s.includes('::');
  let left = [], right = [];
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

const CF_V4_NETS = CF_V4_RAW.split(' ').map((c) => {
  const [ip, bits] = c.split('/');
  return [ipv4ToInt(ip), 32 - (+bits)];
});

const CF_V6_NETS = CF_V6_RAW.map((c) => {
  const [ip, bits] = c.split('/');
  const shift = BigInt(128 - (+bits));
  return [ipv6ToBigInt(ip) >> shift, shift];
});

function isCfIpv4(num) {
  return CF_V4_NETS.some(([net, sh]) => (num >>> sh) === (net >>> sh));
}

function isCfIpv6(big) {
  if ((big >> 32n) === 0xffffn) return isCfIpv4(Number(big & 0xffffffffn));
  return CF_V6_NETS.some(([net, sh]) => (big >> sh) === net);
}

function fetchWithTimeout(url, opts, ms) {
  const ac = new AbortController();
  const tid = setTimeout(() => { try { ac.abort(); } catch (_) {} }, ms || 3500);
  return fetch(url, Object.assign({}, opts || {}, { signal: ac.signal })).finally(() => clearTimeout(tid));
}

const CF_HOST_CACHE = new Map();
async function isCloudflareHost(host) {
  const v4 = ipv4ToInt(host);
  if (v4 !== null) return isCfIpv4(v4);
  if (host.includes(':')) {
    const v6 = ipv6ToBigInt(host);
    return v6 !== null && isCfIpv6(v6);
  }
  const now = Date.now();
  const cached = CF_HOST_CACHE.get(host);
  if (cached && cached.exp > now) return cached.v;
  let isCf = false;
  try {
    for (const qtype of ['A', 'AAAA']) {
      const r = await fetchWithTimeout(
        'https://1.1.1.1/dns-query?name=' + encodeURIComponent(host) + '&type=' + qtype,
        { headers: { accept: 'application/dns-json' } },
        2500
      );
      if (!r.ok) continue;
      const ans = ((await r.json()).Answer || []).filter((x) => qtype === 'A' ? x.type === 1 : x.type === 28).map((x) => x.data);
      for (const ip of ans) {
        if (qtype === 'A') {
          const n = ipv4ToInt(ip);
          if (n !== null && isCfIpv4(n)) { isCf = true; break; }
        } else {
          const b = ipv6ToBigInt(ip);
          if (b !== null && isCfIpv6(b)) { isCf = true; break; }
        }
      }
      if (isCf || ans.length) break;
    }
  } catch (_) {}
  if (CF_HOST_CACHE.size > 500) CF_HOST_CACHE.clear();
  CF_HOST_CACHE.set(host, { v: isCf, exp: now + 300000 });
  return isCf;
}

function loadConfig(env) {
  const raw = (env && env.CFG_B64) ? env.CFG_B64 : EMBEDDED_B64;
  try {
    if (raw) {
      const bin = atob(raw);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return JSON.parse(TD.decode(bytes));
    }
  } catch (_) {}
  return { u: '', h: '', r: [], v: 'v3.6' };
}

function extractProxyParam(url) {
  const qp = (url.searchParams.get('proxyip') || url.searchParams.get('relay') || url.searchParams.get('r') || '').trim();
  if (qp) return qp;
  if (url.pathname.startsWith('/px/')) {
    try { return decodeURIComponent(url.pathname.slice(4)).replace(/^\/+|\/+$/g, '').trim(); }
    catch (_) { return url.pathname.slice(4).replace(/^\/+|\/+$/g, '').trim(); }
  }
  const m = url.pathname.match(/proxyip=([^&/]+)/i);
  if (m && m[1]) {
    try { return decodeURIComponent(m[1]).trim(); } catch (_) { return m[1].trim(); }
  }
  return '';
}

function buildRelayList(cfg, rawProxy) {
  const out = [];
  const add = (item) => {
    const t = String(item || '').trim();
    if (t && t !== 'off' && t !== 'none' && !out.includes(t)) out.push(t);
  };
  if (rawProxy && rawProxy !== 'off' && rawProxy !== 'none') {
    for (const x of rawProxy.split(',')) add(x);
  }
  if (Array.isArray(cfg.r) && cfg.r.length > 0 && rawProxy !== 'off') {
    for (const x of cfg.r) add(x);
  }
  // Always keep the fast panel-silence race relays available for CF targets & failover unless explicitly 'off'
  if (rawProxy !== 'off') {
    for (const x of DEFAULT_RACE_RELAYS) add(x);
  }
  return out;
}

function parseHostPort(raw, defPort) {
  const s = String(raw || '').trim();
  if (!s) return { h: '', p: defPort };
  if (s.charCodeAt(0) === 91) {
    const end = s.indexOf(']');
    if (end !== -1) {
      const rest = s.slice(end + 1);
      const p = rest.charCodeAt(0) === 58 ? Number(rest.slice(1)) : defPort;
      return { h: s.slice(1, end), p: p || defPort };
    }
  }
  if (s.includes('::')) return { h: s, p: defPort };
  const idx = s.lastIndexOf(':');
  if (idx !== -1 && /^\d+$/.test(s.slice(idx + 1))) {
    return { h: s.slice(0, idx), p: Number(s.slice(idx + 1)) || defPort };
  }
  return { h: s, p: defPort };
}

function openOneSocket(hp, defaultPort) {
  const sock = connect({ hostname: hp.h, port: hp.p || defaultPort });
  if (sock.closed && typeof sock.closed.catch === 'function') sock.closed.catch(() => {});
  return sock.opened.then(() => sock).catch((err) => {
    try { sock.close(); } catch (_) {}
    throw err;
  });
}

// Exact Parallel ProxyIP Race (`ke`) from panel-silence-worker.js: fastest open socket wins!
function raceDial(candidates, defaultPort) {
  return new Promise((resolve, reject) => {
    let pending = candidates.length;
    let settled = false;
    const errs = [];
    if (!pending) { reject(new Error('No relays')); return; }
    for (const cand of candidates) {
      openOneSocket(cand, defaultPort).then((sock) => {
        if (settled) {
          try { sock.close(); } catch (_) {}
          return;
        }
        settled = true;
        resolve(sock);
      }).catch((e) => {
        errs.push(cand.h + '(' + (e && e.message || e) + ')');
        if (--pending === 0 && !settled) {
          settled = true;
          reject(new Error('ProxyIP race failed: ' + errs.join(', ')));
        }
      });
    }
  });
}

// Exact Smart Target Router (`Sr`) from panel-silence-worker.js
async function smartDialUpstream(host, port, relayStrings) {
  const relayObjs = [];
  for (const r of relayStrings) {
    const hp = parseHostPort(r, port);
    if (hp.h) relayObjs.push(hp);
  }
  const directTarget = { h: host, p: port };
  const isCf = await isCloudflareHost(host);
  if (isCf) {
    return await raceDial(relayObjs.concat([directTarget]), port);
  }
  try {
    return await openOneSocket(directTarget, port);
  } catch (err) {
    if (!relayObjs.length) throw err;
    return await raceDial(relayObjs, port);
  }
}

// ==================== XHTTP `mode=packet-up` SESSION STORE ====================
const XHTTP_SESSIONS = new Map();

function cleanupXhttpSessions() {
  const now = Date.now();
  for (const [sid, s] of XHTTP_SESSIONS) {
    if (now - s.ts > 90000) {
      closeSession(sid);
    }
  }
}

function closeSession(sid) {
  const s = XHTTP_SESSIONS.get(sid);
  if (!s) return;
  XHTTP_SESSIONS.delete(sid);
  try { if (s.writer) s.writer.releaseLock(); } catch (_) {}
  try { if (s.sock) s.sock.close(); } catch (_) {}
  try { if (s.ctrl) s.ctrl.close(); } catch (_) {}
}

async function handleXhttpPacketUp(request, url, cfg, rawProxy, ctx) {
  cleanupXhttpSessions();
  const parts = url.pathname.replace(/^\/+/, '').split('/');
  // /xhttp/<sid> (GET downlink) or /xhttp/<sid>/<seq> (POST uplink) or POST /xhttp (stream-one)
  const sid = parts[1] || '';
  if (!sid) {
    if (request.method !== 'POST') return new Response('AutoVless XHTTP Ready', { status: 200 });
    const body = new Uint8Array(await request.arrayBuffer());
    const res = parseFirstPacket(body, cfg);
    if (!res.ok) return new Response('Forbidden', { status: 403 });
    const initData = body.subarray(res.parsed.idx);
    let sock = null;
    try { sock = await smartDialUpstream(res.parsed.host, res.parsed.port, buildRelayList(cfg, rawProxy)); }
    catch (_) { return new Response('Bad Gateway', { status: 502 }); }
    const writer = sock.writable.getWriter();
    if (initData.byteLength > 0) await writer.write(initData);
    try { await writer.close(); } catch (_) {}
    const stream = new ReadableStream({
      async start(controller) {
        let head = res.respHead;
        const rr = sock.readable.getReader();
        try {
          while (true) {
            const { done, value } = await rr.read();
            if (done) break;
            if (!value || value.byteLength === 0) continue;
            const d = toU8(value);
            if (head) { controller.enqueue(concatU8(head, d)); head = null; }
            else { controller.enqueue(d); }
          }
        } catch (_) {}
        finally {
          try { rr.releaseLock(); } catch (_) {}
          try { sock.close(); } catch (_) {}
          try { controller.close(); } catch (_) {}
        }
      }
    });
    return new Response(stream, { status: 200, headers: { 'content-type': 'application/octet-stream', 'cache-control': 'no-store' } });
  }

  if (request.method === 'GET') {
    let sess = XHTTP_SESSIONS.get(sid);
    if (!sess) {
      sess = { ts: Date.now(), sock: null, writer: null, ctrl: null, pendingOut: [], initialized: false, relays: buildRelayList(cfg, rawProxy) };
      XHTTP_SESSIONS.set(sid, sess);
    }
    const stream = new ReadableStream({
      start(controller) {
        sess.ctrl = controller;
        if (sess.pendingOut.length) {
          for (const chunk of sess.pendingOut) {
            try { controller.enqueue(chunk); } catch (_) {}
          }
          sess.pendingOut = [];
        }
      },
      cancel() {
        closeSession(sid);
      }
    });
    return new Response(stream, {
      status: 200,
      headers: {
        'content-type': 'application/octet-stream',
        'cache-control': 'no-store',
        'x-accel-buffering': 'no'
      }
    });
  }

  if (request.method === 'POST') {
    const body = new Uint8Array(await request.arrayBuffer());
    let sess = XHTTP_SESSIONS.get(sid);
    if (!sess) {
      sess = { ts: Date.now(), sock: null, writer: null, ctrl: null, pendingOut: [], initialized: false, relays: buildRelayList(cfg, rawProxy) };
      XHTTP_SESSIONS.set(sid, sess);
    }
    sess.ts = Date.now();
    const enqueueOut = (chunk) => {
      if (sess.ctrl) {
        try { sess.ctrl.enqueue(chunk); } catch (_) {}
      } else {
        sess.pendingOut.push(chunk);
      }
    };

    if (!sess.initialized) {
      sess.initialized = true;
      const res = parseFirstPacket(body, cfg);
      if (!res.ok) {
        closeSession(sid);
        return new Response('Forbidden', { status: 403 });
      }
      const { proto, parsed, respHead } = res;
      const initData = body.subarray(parsed.idx);

      if (parsed.udp) {
        if (proto === 'vless' && parsed.port === 53) {
          await processVlessDns(initData, respHead, enqueueOut);
          return new Response('', { status: 200 });
        }
        if (proto === 'trojan') {
          await processTrojanDns(initData, enqueueOut);
          return new Response('', { status: 200 });
        }
        closeSession(sid);
        return new Response('UDP Unsupported', { status: 400 });
      }

      try {
        const sock = await smartDialUpstream(parsed.host, parsed.port, sess.relays);
        sess.sock = sock;
        sess.writer = sock.writable.getWriter();
        if (initData.byteLength > 0) await sess.writer.write(initData);
        const xhPump = (async () => {
          let head = respHead;
          let reader = null;
          try {
            reader = sock.readable.getReader();
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              if (!value || value.byteLength === 0) continue;
              const d = toU8(value);
              if (head) { enqueueOut(concatU8(head, d)); head = null; }
              else { enqueueOut(d); }
              sess.ts = Date.now();
            }
          } catch (_) {
          } finally {
            try { if (reader) reader.releaseLock(); } catch (_) {}
            closeSession(sid);
          }
        })();
        if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(xhPump);
        return new Response('', { status: 200 });
      } catch (_) {
        closeSession(sid);
        return new Response('Bad Gateway', { status: 502 });
      }
    }

    if (sess.writer && body.byteLength > 0) {
      try { await sess.writer.write(body); }
      catch (_) { closeSession(sid); return new Response('Closed', { status: 410 }); }
    }
    return new Response('', { status: 200 });
  }

  return new Response('Method Not Allowed', { status: 405 });
}

export default {
  async fetch(request, env, ctx) {
    try {
      const cfg = loadConfig(env);
      const url = new URL(request.url);
      const upgrade = (request.headers.get('Upgrade') || '').toLowerCase();

      if (upgrade === 'websocket') {
        const rawProxy = extractProxyParam(url);
        return await handleWebSocket(request, cfg, rawProxy, ctx);
      }

      if (url.pathname.startsWith('/xhttp')) {
        const rawProxy = extractProxyParam(url);
        return await handleXhttpPacketUp(request, url, cfg, rawProxy, ctx);
      }

      if (url.pathname === '/health') {
        return new Response(JSON.stringify({
          ok: true,
          brand: 'AutoVless',
          v: cfg.v || 'v3.6',
          protocols: ['vless-ws', 'trojan-ws', 'xhttp-packet-up'],
          ts: Date.now()
        }), {
          status: 200,
          headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' }
        });
      }

      return new Response('<!doctype html><html><head><title>AutoVless Edge</title></head><body><h1>200 OK</h1></body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' }
      });
    } catch (err) {
      return new Response(JSON.stringify({ ok: false, error: String(err && err.message || err) }), {
        status: 500,
        headers: { 'content-type': 'application/json; charset=utf-8' }
      });
    }
  }
};

function toU8(chunk) {
  if (chunk instanceof Uint8Array) return chunk;
  if (chunk instanceof ArrayBuffer) return new Uint8Array(chunk);
  if (ArrayBuffer.isView(chunk)) return new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);
  return TE.encode(String(chunk));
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

function u8ToB64Url(u8) {
  let s = '';
  for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function parseFirstPacket(chunk, cfg) {
  const tr = decodeTrojan(chunk, cfg.h || '');
  if (!tr.err) return { ok: true, proto: 'trojan', parsed: tr, respHead: null };
  const vl = decodeVless(chunk, cfg.u || '');
  if (!vl.err) return { ok: true, proto: 'vless', parsed: vl, respHead: new Uint8Array([vl.ver, 0]) };
  return { ok: false };
}

function makeReadableWebSocketStream(ws, earlyHeader) {
  let canceled = false;
  return new ReadableStream({
    start(controller) {
      const early = b64UrlToU8(earlyHeader);
      if (early && early.byteLength > 0) controller.enqueue(early);
      ws.addEventListener('message', (event) => {
        if (canceled) return;
        try { controller.enqueue(toU8(event.data)); } catch (_) {}
      });
      ws.addEventListener('close', () => {
        safeClose(ws);
        if (!canceled) { canceled = true; try { controller.close(); } catch (_) {} }
      });
      ws.addEventListener('error', (err) => {
        if (!canceled) { canceled = true; try { controller.error(err); } catch (_) {} }
      });
    },
    cancel() {
      canceled = true;
      safeClose(ws);
    }
  });
}

function closeRemote(remoteBox) {
  remoteBox.ready = false;
  try { if (remoteBox.writer) remoteBox.writer.releaseLock(); } catch (_) {}
  remoteBox.writer = null;
  try { if (remoteBox.sock) remoteBox.sock.close(); } catch (_) {}
  remoteBox.sock = null;
}

async function handleWebSocket(request, cfg, rawProxy, ctx) {
  const pair = new WebSocketPair();
  const client = pair[0];
  const server = pair[1];
  server.accept();

  const relays = buildRelayList(cfg, rawProxy);
  const remoteBox = { sock: null, writer: null, ready: false };
  let udpHandler = null;
  let initialized = false;

  const earlyHdr = request.headers.get('sec-websocket-protocol') || '';
  const readable = makeReadableWebSocketStream(server, earlyHdr);

  const pipeDone = readable.pipeTo(new WritableStream({
    async write(chunk) {
      if (udpHandler) {
        await udpHandler(chunk);
        return;
      }
      if (initialized) {
        if (remoteBox.ready && remoteBox.writer && chunk && chunk.byteLength > 0) {
          await remoteBox.writer.write(chunk);
        }
        return;
      }
      initialized = true;

      const res = parseFirstPacket(chunk, cfg);
      if (!res.ok) {
        safeClose(server);
        return;
      }
      const { proto, parsed, respHead } = res;
      const initData = chunk.subarray(parsed.idx);

      if (parsed.udp) {
        if (proto === 'vless' && parsed.port === 53) {
          let head = respHead;
          udpHandler = async (buf) => {
            await processVlessDns(buf, head, (out) => { try { server.send(out); } catch (_) {} });
            head = null;
          };
          await udpHandler(initData);
          return;
        }
        if (proto === 'trojan') {
          udpHandler = async (buf) => {
            await processTrojanDns(buf, (out) => { try { server.send(out); } catch (_) {} });
          };
          await udpHandler(initData);
          return;
        }
        safeClose(server);
        return;
      }

      try {
        const sock = await smartDialUpstream(parsed.host, parsed.port, relays);
        const writer = sock.writable.getWriter();
        remoteBox.sock = sock;
        remoteBox.writer = writer;
        if (initData && initData.byteLength > 0) await writer.write(initData);
        remoteBox.ready = true;
        const dlTask = pipeRemoteToWs(sock, remoteBox, server, respHead).catch(() => safeClose(server));
        if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(dlTask);
      } catch (_) {
        closeRemote(remoteBox);
        safeClose(server);
      }
    },
    close() {
      closeRemote(remoteBox);
      safeClose(server);
    },
    abort() {
      closeRemote(remoteBox);
      safeClose(server);
    }
  })).catch(() => {
    closeRemote(remoteBox);
    safeClose(server);
  });
  if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(pipeDone);

  return new Response(null, { status: 101, webSocket: client });
}

async function pipeRemoteToWs(sock, remoteBox, ws, respHead) {
  let head = respHead;
  let reader = null;
  try {
    reader = sock.readable.getReader();
    while (true) {
      const res = await reader.read();
      if (res.done) break;
      const value = res.value;
      if (!value || value.byteLength === 0) continue;
      const data = toU8(value);
      if (head) {
        ws.send(concatU8(head, data));
        head = null;
      } else {
        ws.send(data);
      }
    }
  } catch (_) {
  } finally {
    try { if (reader) reader.releaseLock(); } catch (_) {}
    if (remoteBox.sock === sock) closeRemote(remoteBox);
    else { try { sock.close(); } catch (_) {} }
    safeClose(ws);
  }
}

// Exact Dual-Layer DoH (`Tr`) from panel-silence-worker.js: POST 1.1.1.1 -> GET 8.8.8.8?dns=
async function dohQuery(q) {
  let ans = null;
  try {
    const r = await fetchWithTimeout('https://1.1.1.1/dns-query', {
      method: 'POST',
      headers: { 'content-type': 'application/dns-message', accept: 'application/dns-message' },
      body: q
    }, 4000);
    if (r.ok) ans = new Uint8Array(await r.arrayBuffer());
  } catch (_) {}
  if (!ans || !ans.length) {
    try {
      const r2 = await fetchWithTimeout('https://8.8.8.8/resolve?dns=' + u8ToB64Url(q), {
        headers: { accept: 'application/dns-message' }
      }, 4000);
      if (r2.ok) ans = new Uint8Array(await r2.arrayBuffer());
    } catch (_) {}
  }
  return ans || new Uint8Array(0);
}

async function processVlessDns(buf, initHead, sendFn) {
  let head = initHead;
  let off = 0;
  while (off + 2 <= buf.byteLength) {
    const len = (buf[off] << 8) | buf[off + 1];
    if (off + 2 + len > buf.byteLength) break;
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
  }
}

async function processTrojanDns(buf, sendFn) {
  let off = 0;
  while (off + 8 <= buf.byteLength) {
    const startOff = off;
    const atyp = buf[off++];
    if (atyp === 1) { if (off + 4 > buf.byteLength) break; off += 4; }
    else if (atyp === 3) { const dl = buf[off++]; if (off + dl > buf.byteLength) break; off += dl; }
    else if (atyp === 4) { if (off + 16 > buf.byteLength) break; off += 16; }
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

function decodeTrojan(u8, expectedHash) {
  if (!expectedHash || u8.byteLength < 64 || u8[56] !== 13 || u8[57] !== 10) return { err: true };
  const h = TD.decode(u8.subarray(0, 56)).toLowerCase();
  if (h !== expectedHash.toLowerCase()) return { err: true };
  const cmd = u8[58];
  if (cmd !== 1 && cmd !== 3) return { err: true };
  const atyp = u8[59];
  let idx = 60, host = '';
  if (atyp === 1) {
    if (idx + 4 > u8.byteLength) return { err: true };
    host = u8[idx] + '.' + u8[idx + 1] + '.' + u8[idx + 2] + '.' + u8[idx + 3];
    idx += 4;
  } else if (atyp === 3) {
    const dl = u8[idx++];
    if (idx + dl > u8.byteLength) return { err: true };
    host = TD.decode(u8.subarray(idx, idx + dl));
    idx += dl;
  } else if (atyp === 4) {
    if (idx + 16 > u8.byteLength) return { err: true };
    const p = [];
    for (let i = 0; i < 8; i++) p.push(((u8[idx + i * 2] << 8) | u8[idx + i * 2 + 1]).toString(16));
    host = p.join(':');
    idx += 16;
  } else return { err: true };
  if (idx + 2 > u8.byteLength) return { err: true };
  const port = (u8[idx] << 8) | u8[idx + 1];
  idx += 2;
  if (idx + 2 <= u8.byteLength && u8[idx] === 13 && u8[idx + 1] === 10) idx += 2;
  return { err: false, host, port, idx, udp: cmd === 3 };
}

function decodeVless(u8, expectedUid) {
  if (!expectedUid || u8.byteLength < 24) return { err: true };
  const ver = u8[0];
  if (toUuid(u8.subarray(1, 17)).toLowerCase() !== expectedUid.toLowerCase()) return { err: true };
  const opt = u8[17];
  if (19 + opt + 3 > u8.byteLength) return { err: true };
  const cmd = u8[18 + opt];
  if (cmd !== 1 && cmd !== 2) return { err: true };
  const pi = 19 + opt;
  const port = (u8[pi] << 8) | u8[pi + 1];
  const at = u8[pi + 2];
  let idx = pi + 3, host = '';
  if (at === 1) {
    if (idx + 4 > u8.byteLength) return { err: true };
    host = u8[idx] + '.' + u8[idx + 1] + '.' + u8[idx + 2] + '.' + u8[idx + 3];
    idx += 4;
  } else if (at === 2) {
    const dl = u8[idx++];
    if (idx + dl > u8.byteLength) return { err: true };
    host = TD.decode(u8.subarray(idx, idx + dl));
    idx += dl;
  } else if (at === 3) {
    if (idx + 16 > u8.byteLength) return { err: true };
    const p = [];
    for (let i = 0; i < 8; i++) p.push(((u8[idx + i * 2] << 8) | u8[idx + i * 2 + 1]).toString(16));
    host = p.join(':');
    idx += 16;
  } else return { err: true };
  return { err: false, host, port, idx, ver, udp: cmd === 2 };
}

function toUuid(a) {
  return (
    HEX[a[0]] + HEX[a[1]] + HEX[a[2]] + HEX[a[3]] + '-' +
    HEX[a[4]] + HEX[a[5]] + '-' +
    HEX[a[6]] + HEX[a[7]] + '-' +
    HEX[a[8]] + HEX[a[9]] + '-' +
    HEX[a[10]] + HEX[a[11]] + HEX[a[12]] + HEX[a[13]] + HEX[a[14]] + HEX[a[15]]
  );
}

function safeClose(ws) {
  try { ws.close(); } catch (_) {}
}
""".strip()

CANARY_JS = r"""
export default {
  async fetch(request) {
    return new Response(JSON.stringify({ ok: true, canary: true }), {
      status: 200,
      headers: { 'content-type': 'application/json' }
    });
  }
};
""".strip()


def build_worker_payload(
    user_uuid: str,
    trojan_password: str,
    proxy_ip: str = "",
) -> tuple[str, list[dict]]:
    safe_tpass = trojan_password.replace("'", "").replace('"', "").strip()
    trojan_hash = hashlib.sha224(safe_tpass.encode("utf-8")).hexdigest()
    proxies = [p.strip() for p in [proxy_ip] if p and p.strip()]
    if not proxies:
        proxies = list(DEFAULT_RACE_PROXY_IPS)

    cfg_obj = {
        "u": user_uuid.strip(),
        "p": safe_tpass,
        "h": trojan_hash,
        "r": proxies,
        "v": CURRENT_WORKER_VERSION,
    }
    cfg_b64 = base64.b64encode(json.dumps(cfg_obj, separators=(",", ":")).encode("utf-8")).decode("ascii")
    js = WORKER_JS_TEMPLATE.replace("__CFG_B64__", cfg_b64)
    bindings = [{"type": "plain_text", "name": "CFG_B64", "text": cfg_b64}]
    return js, bindings
