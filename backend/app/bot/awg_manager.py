"""Self-hosted AmneziaWG (AWG) config issuer for the panel.

The AWG server itself runs on the VPS host (systemd service `awg-supervisor`).
Bot and supervisor share /app/data/awg (host: /root/panelcf/data/awg):

  state/server.json  -> interface params (keys, junk/obfuscation constants, port)
  state/peers.json   -> {public_key: {"ip": "10.81.0.x", "uid", "added_at"}}
  supervisor.log     -> host-side supervisor log

The bot writes server.json (once) + peers.json; the supervisor applies them to
the running awg-go daemon (`awg set awg0 peer ...`) within a few seconds.

Every client config embeds the SERVER's obfuscation constants (Jc/Jmin/Jmax,
S1/S2, H1-H4) so the obfuscated handshake is accepted, plus per-client I1/I2
junk templates (QUIC mask with an Iranian SNI + big TLS-like packet). DNS is
built into every config: 1.1.1.1, 8.8.8.8, 178.22.122.100 (Shecan).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import random
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import x25519

from app.bot.wg_profiles import build_quic_mask, render_chunks

logger = logging.getLogger(__name__)

AWG_DIR = Path(os.environ.get("AWG_STATE_DIR", "/app/data/awg"))
STATE_DIR = AWG_DIR / "state"
SERVER_FILE = STATE_DIR / "server.json"
PEERS_FILE = STATE_DIR / "peers.json"

SUBNET = "10.81.0."          # server = .1, clients = .2..250
SERVER_IP = SUBNET + "1"
DNS_LIST = "1.1.1.1, 8.8.8.8, 178.22.122.100"
MTU = 1280
MAX_PEERS = 240

ENDPOINT = os.environ.get("AWG_ENDPOINT", "217.60.207.79:4500").strip()
LISTEN_PORT = int(os.environ.get("AWG_PORT", "4500"))

IRAN_SNI = ["digikala.com", "aparat.com", "divar.ir", "snapp.ir", "filimo.com", "isna.ir"]


def _gen_keypair() -> tuple[str, str]:
    priv = x25519.X25519PrivateKey.generate()
    pb = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(pb).decode(), base64.b64encode(pub).decode()


def _default_server_params() -> dict:
    priv, pub = _gen_keypair()
    hs: list[int] = []
    while len(hs) < 4:
        v = random.randint(0x20000000, 0x7FFFFF00)
        if v not in hs:
            hs.append(v)
    return {
        "private_key": priv,
        "public_key": pub,
        "listen_port": LISTEN_PORT,
        "subnet": SUBNET,
        "server_ip": SERVER_IP,
        "jc": random.randint(4, 8),
        "jmin": random.randint(48, 64),
        "jmax": random.randint(100, 140),
        "s1": random.randint(15, 45),
        "s2": random.randint(45, 90),
        "h1": hs[0], "h2": hs[1], "h3": hs[2], "h4": hs[3],
        "endpoint": ENDPOINT,
        "dns": DNS_LIST,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def ensure_server_params() -> dict:
    """Create state/server.json exactly once (O_EXCL so bot+supervisor never race)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if SERVER_FILE.exists():
        try:
            return json.loads(SERVER_FILE.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("corrupt server.json — regenerating")
    params = _default_server_params()
    payload = json.dumps(params, ensure_ascii=False, indent=2)
    try:
        fd = os.open(str(SERVER_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
    except FileExistsError:
        return json.loads(SERVER_FILE.read_text(encoding="utf-8"))
    logger.info("AWG server params created (port %s)", params["listen_port"])
    return params


def _load_peers() -> dict:
    try:
        return json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"peers": {}}


def _save_peers(data: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PEERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PEERS_FILE)


def _next_free_ip(peers: dict) -> str | None:
    used = {p.get("ip") for p in peers["peers"].values()}
    for n in range(2, MAX_PEERS + 2):
        cand = f"{SUBNET}{n}"
        if cand not in used:
            return cand
    return None


def _junk_lines(params: dict) -> list[str]:
    lines = [
        f"Jc = {params['jc']}", f"Jmin = {params['jmin']}", f"Jmax = {params['jmax']}",
        f"S1 = {params['s1']}", f"S2 = {params['s2']}",
        f"H1 = {params['h1']}", f"H2 = {params['h2']}", f"H3 = {params['h3']}", f"H4 = {params['h4']}",
    ]
    try:
        sni = random.choice(IRAN_SNI)
        i1 = render_chunks(build_quic_mask(sni, level=random.choice([2, 3, 4])))
        lines.append(f"I1 = {i1}")
        lines.append(f"I2 = <r {random.randint(1100, 1240)}>")
    except Exception:
        logger.exception("QUIC mask build failed — using random junk instead")
        lines.append(f"I1 = <r {random.randint(600, 1240)}>")
    return lines


def issue_config(uid: int | str, platform: str = "android", note: str = "") -> dict:
    """Allocate a peer and build the AWG client config text."""
    params = ensure_server_params()
    peers_doc = _load_peers()
    ip = _next_free_ip(peers_doc)
    if not ip:
        return {"ok": False, "error": "ظرفیت کانفیگ‌های AWG پر است — با پشتیبانی تماس بگیرید."}
    cpriv, cpub = _gen_keypair()
    peers_doc["peers"][cpub] = {
        "ip": ip, "uid": str(uid), "platform": platform, "note": note[:60],
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_peers(peers_doc)

    conf_lines = [
        "# AutoVless Anti-Filter (AmneziaWG) — built-in DNS + obfuscation",
        "[Interface]",
        f"PrivateKey = {cpriv}",
        f"Address = {ip}/32",
        f"DNS = {params['dns']}",
        f"MTU = {MTU}",
        *_junk_lines(params),
        "",
        "[Peer]",
        f"PublicKey = {params['public_key']}",
        "AllowedIPs = 0.0.0.0/0, ::/0",
        f"Endpoint = {params['endpoint']}",
        "PersistentKeepalive = 25",
    ]
    conf = "\n".join(conf_lines) + "\n"
    safe = "".join(ch for ch in ip.split(".")[-1] if ch.isdigit())
    return {
        "ok": True,
        "conf": conf,
        "filename": f"autovless_awg_anti{safe}_{platform}.conf",
        "endpoint": params["endpoint"],
        "client_ip": ip,
        "server_pub": params["public_key"],
        "dns": params["dns"],
        "peer_count": len(peers_doc["peers"]),
    }


def peer_count() -> int:
    return len(_load_peers().get("peers", {}))


def server_summary() -> dict:
    try:
        params = ensure_server_params()
        return {"endpoint": params["endpoint"], "peers": peer_count(), "port": params["listen_port"]}
    except Exception as exc:  # noqa: BLE001
        return {"endpoint": "-", "peers": 0, "error": str(exc)}


async def probe_awg_selftest(wait_supervisor_sec: float = 4.0) -> dict:
    """End-to-end AWG server health check:
    register a throwaway peer -> wait for the host supervisor to apply it ->
    perform a REAL AmneziaWG handshake (H1 magic) -> remove the peer.

    Tries the public endpoint first; if unreachable (docker NAT hairpin on the
    panel host itself), falls back to the host-gateway address.
    """
    import asyncio
    from app.bot.wg_handshake import probe_awg_handshake

    params = ensure_server_params()
    doc = _load_peers()
    cpriv, cpub = _gen_keypair()
    ip = _next_free_ip(doc)
    if not ip:
        return {"ok": False, "error": "AWG peer pool exhausted"}
    doc["peers"][cpub] = {"ip": ip, "uid": "0", "platform": "selftest", "note": "health-probe",
                          "added_at": datetime.now(timezone.utc).isoformat()}
    _save_peers(doc)
    try:
        await asyncio.sleep(wait_supervisor_sec)
        host, port_s = params["endpoint"].rsplit(":", 1)
        port = int(port_s)
        targets = [host, "host.docker.internal"]
        last = None
        for tgt in targets:
            ok, rtt = await probe_awg_handshake(
                tgt, port, cpriv, params["public_key"], params["h1"], params["h2"],
                s1=params["s1"], s2=params["s2"], timeout_sec=3.0,
            )
            if ok:
                return {"ok": True, "rtt_ms": rtt, "endpoint": params["endpoint"]}
            last = {"ok": False, "rtt_ms": None, "endpoint": params["endpoint"], "target": tgt}
        return last or {"ok": False, "endpoint": params["endpoint"]}
    finally:
        doc = _load_peers()
        doc.get("peers", {}).pop(cpub, None)
        _save_peers(doc)


def prune_peers(max_age_days: int = 14) -> int:
    """Drop peers older than max_age_days so the pool never exhausts."""
    try:
        doc = _load_peers()
        now = datetime.now(timezone.utc)
        keep: dict = {"peers": {}}
        for pub, p in doc.get("peers", {}).items():
            try:
                age = (now - datetime.fromisoformat(p.get("added_at"))).days
                if age < max_age_days:
                    keep["peers"][pub] = p
            except Exception:
                keep["peers"][pub] = p
        removed = len(doc.get("peers", {})) - len(keep["peers"])
        if removed:
            _save_peers(keep)
        return removed
    except Exception:
        return 0
