#!/usr/bin/env python3
"""AmneziaWG server supervisor (host side).

Keeps awg0 up, applies peer changes from the shared state dir, keeps NAT on.
State: /root/panelcf/data/awg/state/{server.json,peers.json,supervisor.log}
"""
import base64
import json
import os
import random
import subprocess
import time


def _valid_key(pub: str) -> bool:
    try:
        raw = base64.b64decode(pub, validate=True)
        return len(raw) == 32
    except Exception:
        return False

STATE_DIR = "/root/panelcf/data/awg/state"
SERVER_F = os.path.join(STATE_DIR, "server.json")
PEERS_F = os.path.join(STATE_DIR, "peers.json")
LOG_F = os.path.join(STATE_DIR, "supervisor.log")
CONF_DIR = "/etc/awg"
CONF_F = os.path.join(CONF_DIR, "awg0.conf")
SUBNET = "10.81.0."
SERVER_IP = SUBNET + "1"
DNS = "1.1.1.1, 8.8.8.8, 178.22.122.100"
ENDPOINT = os.environ.get("AWG_ENDPOINT", "217.60.207.79:4500")


def log(msg):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(LOG_F, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def sh(cmd, timeout=30, capture=False):
    """Run a shell command.

    Default mode redirects output to the log file (NOT pipes) because daemonized
    children (awg-go) inherit the fds and would otherwise block subprocess.run
    forever waiting for pipe EOF. capture=True is only for quick commands with
    no daemon children (awg pubkey, ip route show).
    """
    if capture:
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
            return r
        except subprocess.TimeoutExpired:
            return type("R", (), {"returncode": -1, "stdout": "", "stderr": "timeout"})()
    try:
        with open(LOG_F, "ab", buffering=0) as lf:
            r = subprocess.run(cmd, shell=True, stdout=lf, stderr=lf, timeout=timeout)
            r.stdout = ""
            r.stderr = ""
            return r
    except subprocess.TimeoutExpired:
        log("sh timeout: %s" % cmd[:80])
        return type("R", (), {"returncode": -1, "stdout": "", "stderr": "timeout"})()
    except Exception as exc:
        log("sh error: %r" % exc)
        return type("R", (), {"returncode": -1, "stdout": "", "stderr": str(exc)})()


def ensure_server_json():
    if os.path.exists(SERVER_F):
        return json.load(open(SERVER_F, encoding="utf-8"))
    os.makedirs(STATE_DIR, exist_ok=True)
    hs = []
    while len(hs) < 4:
        v = random.randint(0x20000000, 0x7FFFFF00)
        if v not in hs:
            hs.append(v)
    gen = sh("awg genkey")
    priv = gen.stdout.strip()
    try:
        with open("/tmp/.awgsk", "w", encoding="utf-8") as fh:
            fh.write(priv + "\n")
        pub = sh("awg pubkey < /tmp/.awgsk", capture=True).stdout.strip()
    finally:
        try:
            os.unlink("/tmp/.awgsk")
        except Exception:
            pass
    if not priv or not pub:
        raise SystemExit("cannot generate awg keys: %s %s" % (gen.stdout, gen.stderr))
    params = {
        "private_key": priv, "public_key": pub,
        "listen_port": int(os.environ.get("AWG_PORT", "4500")),
        "subnet": SUBNET, "server_ip": SERVER_IP,
        "jc": random.randint(4, 8), "jmin": random.randint(48, 64), "jmax": random.randint(100, 140),
        "s1": random.randint(15, 45), "s2": random.randint(45, 90),
        "h1": hs[0], "h2": hs[1], "h3": hs[2], "h4": hs[3],
        "endpoint": ENDPOINT, "dns": DNS,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        fd = os.open(SERVER_F, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(params, fh, indent=2)
    except FileExistsError:
        return json.load(open(SERVER_F, encoding="utf-8"))
    log("server.json created (port %s)" % params["listen_port"])
    return params


def load_peers():
    try:
        return json.load(open(PEERS_F, encoding="utf-8")).get("peers", {})
    except Exception:
        return {}


def render_conf(p, peers):
    os.makedirs(CONF_DIR, exist_ok=True)
    lines = [
        "[Interface]",
        "PrivateKey = " + p["private_key"],
        "ListenPort = %d" % p["listen_port"],
        "Address = " + SERVER_IP + "/24",
        "S1 = %d" % p["s1"], "S2 = %d" % p["s2"],
        "Jc = %d" % p["jc"], "Jmin = %d" % p["jmin"], "Jmax = %d" % p["jmax"],
        "H1 = %d" % p["h1"], "H2 = %d" % p["h2"], "H3 = %d" % p["h3"], "H4 = %d" % p["h4"],
    ]
    for pub, meta in sorted(peers.items()):
        if not _valid_key(pub) or not str(meta.get("ip", "")).startswith(SUBNET):
            continue
        lines += ["", "[Peer]", "PublicKey = " + pub,
                  "AllowedIPs = %s/32" % meta.get("ip", SUBNET + "99")]
    tmp = CONF_F + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp, CONF_F)


def wan_iface():
    r = sh("ip route show default", capture=True)
    for tok in (r.stdout or "").split():
        if tok.startswith("dev "):
            return tok.split()[1]
    return "eth0"


def ensure_nat():
    wan = wan_iface()
    rule = "iptables -t nat -C POSTROUTING -s %s0/24 -o %s -j MASQUERADE" % (SUBNET, wan)
    rc = sh(rule).returncode
    if rc != 0:
        sh(rule.replace(" -C ", " -A "))
        log("NAT rule added for " + wan)
    # V4.2.1 fix: Docker sets FORWARD policy DROP; tunnel traffic from awg0 was
    # silently dropped (handshake OK but no internet). Accept it explicitly.
    for frule in ("iptables -C FORWARD -i awg0 -j ACCEPT",
                  "iptables -C FORWARD -o awg0 -j ACCEPT"):
        if sh(frule).returncode != 0:
            sh(frule.replace(" -C ", " -I "))
            log("FORWARD rule added: " + frule)


def iface_up():
    return sh("awg show awg0").returncode == 0


def up(p, peers):
    render_conf(p, peers)
    if not iface_up():
        r = sh("awg-quick down awg0 2>/dev/null; awg-quick up /etc/awg/awg0.conf", timeout=40)
        log("awg-quick up: rc=%s (see raw output below)" % r.returncode)
    ensure_nat()


def main():
    os.makedirs(STATE_DIR, exist_ok=True)
    sh("sysctl -w net.ipv4.ip_forward=1")
    p = ensure_server_json()
    last_peers = None
    last_mtime = 0
    last_check = 0
    log("supervisor started; endpoint=%s" % p.get("endpoint"))
    while True:
        try:
            try:
                mtime = os.path.getmtime(PEERS_F)
            except Exception:
                mtime = 0
            peers = load_peers()
            if mtime != last_mtime or last_peers is None:
                up(p, peers)
                # incremental apply so running sessions are not interrupted
                applied = set(last_peers or {})
                for pub, meta in peers.items():
                    if pub in applied or not _valid_key(pub):
                        continue
                    r = sh("awg set awg0 peer %s allowed-ips %s/32" % (pub, meta.get("ip", "")))
                    log("peer +%s ip=%s rc=%s" % (pub[:12], meta.get("ip"), r.returncode))
                if last_peers:
                    for pub in last_peers.keys() - peers.keys():
                        sh("awg set awg0 peer %s remove" % pub)
                        log("peer -%s" % pub[:12])
                last_mtime = mtime
                last_peers = dict(peers)
            if time.time() - last_check > 30:
                last_check = time.time()
                if not iface_up():
                    log("awg0 down — re-up")
                    up(p, last_peers or peers)
                ensure_nat()
        except Exception as exc:
            log("loop error: %r" % exc)
        time.sleep(2)


if __name__ == "__main__":
    main()
