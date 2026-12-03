#!/usr/bin/env bash
# ============================================================================
#  AutoVless / panelcf V8.2 — FULL-STACK one-server installer
#  Installs on a FRESH Ubuntu/Debian server:
#    [1] prerequisites (git, docker, swap for weak servers)
#    [2] project from GitHub (Tools repo) to $INSTALL_DIR (/root/panelcf)
#    [3] .env with all V8.2 keys (shared IRAN_GATE_TOKEN with the pool)
#    [4] full docker stack: postgres + redis + backend_api + telegram_bot + yt_pot
#    [5] 2-minute watchdog cron
#    [6] WARP pool service (/opt/warpbot, systemd, port 8899 on the docker bridge)
#    [7] Termux scanner bundle (/root/iran-gate-bundle.tar.gz) for the daily Iran scan
#  Optional: INSTALL_IRAN_GATE=1 -> systemd agent for a server INSIDE Iran only.
#
#  Usage:
#    Interactive:   bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
#    Unattended:    TELEGRAM_BOT_TOKEN=123:ABC OWNER_TELEGRAM_IDS=123456789 \
#                     bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
#    Structure test (no docker/systemd/ufw/cron writes): SKIP_DEPLOY=1 bash install.sh
#    Re-run any time: it updates the repo and keeps existing .env credentials.
# ============================================================================
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/arjeyproject/Tools.git}"
INSTALL_DIR="${INSTALL_DIR:-/root/panelcf}"
SKIP_DEPLOY="${SKIP_DEPLOY:-0}"
INSTALL_IRAN_GATE="${INSTALL_IRAN_GATE:-0}"
WEBAPP_URL_IN="${WEBAPP_URL:-https://app.prostoreshop.site}"
ONE_LINER="bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)"

if [ "$(id -u)" -ne 0 ]; then
  echo "[!] با root اجرا کنید: sudo bash install.sh"
  exit 1
fi

ENV_MODE=0
[ -n "${TELEGRAM_BOT_TOKEN:-}" ] && ENV_MODE=1
if [ "$ENV_MODE" = "1" ] && [ -z "${OWNER_TELEGRAM_IDS:-}" ]; then
  echo "[!] در حالت غیرتعاملی OWNER_TELEGRAM_IDS هم لازم است (مثلاً OWNER_TELEGRAM_IDS=123456789)."
  exit 1
fi
if ! [ -t 0 ]; then
  if [ "$ENV_MODE" = "0" ] && [ "$SKIP_DEPLOY" != "1" ]; then
    cat <<EOF
[!] stdin ترمینال نیست (احتمالاً 'curl ... | bash').
    یکی از این دو روش درست:
      ۱) $ONE_LINER
      ۲) بدون سؤال، با متغیرها:
         TELEGRAM_BOT_TOKEN=123:ABC OWNER_TELEGRAM_IDS=123456789 \\
           bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
EOF
    exit 1
  fi
fi

echo "============================================================"
echo "  AutoVless V8.2 — Full-Stack Installer"
echo "  $INSTALL_DIR  (repo: $REPO_URL)"
echo "============================================================"

# ---------------------------------------------------------------- [1/7] prereqs
if [ "$SKIP_DEPLOY" != "1" ]; then
  echo ">>> [1/7] Installing prerequisites..."
  apt-get update -y
  apt-get install -y git curl ca-certificates ufw cron openssl python3-venv python3-pip tar
  if ! command -v docker >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  fi
  systemctl enable --now docker cron
  # weak servers: make sure the docker build has headroom
  MEM_KB=$(grep MemTotal /proc/meminfo | awk "{print \$2}")
  SWAP_KB=$(grep SwapTotal /proc/meminfo | awk "{print \$2}")
  if [ "$MEM_KB" -lt 2200000 ] && [ "$SWAP_KB" -lt 1000000 ] && [ ! -f /swapfile ]; then
    echo ">>> Low RAM detected — creating a 2G swapfile..."
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
    grep -q "/swapfile" /etc/fstab || echo "/swapfile none swap sw 0 0" >> /etc/fstab
  fi
  ufw allow 22/tcp >/dev/null 2>&1 || true
  ufw allow 8088/tcp >/dev/null 2>&1 || true
else
  echo ">>> [1/7] SKIP_DEPLOY=1 — skipping apt/docker/ufw/swap."
fi

# ---------------------------------------------------------------- [2/7] repo
echo ">>> [2/7] Fetching / updating repository at $INSTALL_DIR..."
if [ -d "$INSTALL_DIR/.git" ]; then
  git -C "$INSTALL_DIR" pull --ff-only || true
else
  git clone "$REPO_URL" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"
mkdir -p data
chmod 777 data

# ---------------------------------------------------------------- [3/7] .env
echo ">>> [3/7] Configuring .env (V8.2 full key set)..."
if [ ! -f .env ]; then
  if [ "$ENV_MODE" = "1" ]; then
    BOT_TOKEN="$TELEGRAM_BOT_TOKEN"
    ADMIN_ID_CLEAN="$(echo "${OWNER_TELEGRAM_IDS:-}" | tr -d " []")"
  else
    read -rp "Enter TELEGRAM_BOT_TOKEN: " BOT_TOKEN
    read -rp "Enter Admin Telegram numeric ID (e.g. 123456789): " ADMIN_ID
    ADMIN_ID_CLEAN="$(echo "$ADMIN_ID" | tr -d " []")"
    read -rp "Enter Mini App HTTPS URL [$WEBAPP_URL_IN]: " APP_URL
    WEBAPP_URL_IN="${APP_URL:-$WEBAPP_URL_IN}"
  fi
  IRAN_GATE_TOKEN="$(openssl rand -hex 24)"
  POSTGRES_PASSWORD="$(openssl rand -hex 16)"
  cat <<EOF > .env
TELEGRAM_BOT_TOKEN=${BOT_TOKEN}
OWNER_TELEGRAM_IDS=[${ADMIN_ID_CLEAN}]
ENCRYPTION_MASTER_KEY=$(openssl rand -hex 24)
JWT_SECRET_KEY=$(openssl rand -hex 24)
WEBAPP_URL=${WEBAPP_URL_IN}
SUPPORT_USERNAME=${SUPPORT_USERNAME:-}
POSTGRES_USER=cfhub
POSTGRES_DB=cfhub
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
IRAN_GATE_URL=http://172.17.0.1:8899
IRAN_GATE_TOKEN=${IRAN_GATE_TOKEN}
EOF
  sed -i "s/\\$/\\$\\$/g" .env
  chmod 600 .env
  echo "[OK] .env created (random keys + shared IRAN_GATE_TOKEN)."
else
  echo "[OK] Existing .env kept."
fi
# the shared secret every gate component must agree on
IRAN_GATE_TOKEN="$(grep -E "^IRAN_GATE_TOKEN=" .env | cut -d= -f2)"
if [ -z "$IRAN_GATE_TOKEN" ]; then
  IRAN_GATE_TOKEN="$(openssl rand -hex 24)"
  echo "IRAN_GATE_TOKEN=${IRAN_GATE_TOKEN}" >> .env
  echo "[OK] IRAN_GATE_TOKEN was missing — generated and appended."
fi

# ---------------------------------------------------------------- [4/7] docker stack
if [ "$SKIP_DEPLOY" != "1" ]; then
  echo ">>> [4/7] Building and starting the FULL stack (postgres, redis, backend_api, telegram_bot, yt_pot)..."
  docker compose up -d --build
  echo "    waiting for services..."
  sleep 12
else
  echo ">>> [4/7] SKIP_DEPLOY=1 — docker compose skipped."
fi

# ---------------------------------------------------------------- [5/7] watchdog
if [ "$SKIP_DEPLOY" != "1" ]; then
  echo ">>> [5/7] Installing 2-minute health watchdog (cron)..."
  cat <<__WD_EOF__ > /usr/local/bin/cfhub-watchdog.sh
#!/usr/bin/env bash
if ! curl -sf --max-time 6 http://127.0.0.1:8088/health >/dev/null 2>&1; then
  sleep 3
  if ! curl -sf --max-time 6 http://127.0.0.1:8088/health >/dev/null 2>&1; then
    echo "\$(date -u +%FT%TZ) [WATCHDOG] Unhealthy -> restarting telegram_bot" >> /var/log/cfhub-watchdog.log
    cd "$INSTALL_DIR" && docker compose up -d --no-deps telegram_bot >> /var/log/cfhub-watchdog.log 2>&1
  fi
fi
__WD_EOF__
  chmod +x /usr/local/bin/cfhub-watchdog.sh
  (crontab -l 2>/dev/null | grep -v "cfhub-watchdog.sh"; echo "*/2 * * * * /usr/local/bin/cfhub-watchdog.sh") | crontab - || true
else
  echo ">>> [5/7] SKIP_DEPLOY=1 — watchdog skipped."
fi

# ---------------------------------------------------------------- [6/7] warpbot pool
if [ "$SKIP_DEPLOY" != "1" ]; then
  echo ">>> [6/7] Installing the WARP pool service at /opt/warpbot (systemd)..."
  mkdir -p /opt/warpbot
  # code only — venv/, data/, logs/, .env survive updates untouched
  tar -C "$INSTALL_DIR/warpbot" \
      --exclude=venv --exclude=__pycache__ --exclude=data --exclude=logs \
      --exclude="./.env" --exclude="*.bak*" --exclude="*.pcap" -cf - . \
    | tar -C /opt/warpbot -xf -
  if [ ! -f /opt/warpbot/.env ]; then
    cp /opt/warpbot/.env.example /opt/warpbot/.env 2>/dev/null || cp "$INSTALL_DIR/warpbot/.env.example" /opt/warpbot/.env
    BOT="$(grep -E "^TELEGRAM_BOT_TOKEN=" "$INSTALL_DIR/.env" | cut -d= -f2)"
    OWN="$(grep -E "^OWNER_TELEGRAM_IDS=" "$INSTALL_DIR/.env" | cut -d= -f2)"
    sed -i "s|^TELEGRAM_BOT_TOKEN=.*|TELEGRAM_BOT_TOKEN=${BOT}|"  /opt/warpbot/.env
    sed -i "s|^OWNER_TELEGRAM_IDS=.*|OWNER_TELEGRAM_IDS=${OWN}|" /opt/warpbot/.env
    sed -i "s|^API_AGENT_TOKEN=.*|API_AGENT_TOKEN=${IRAN_GATE_TOKEN}|" /opt/warpbot/.env
    sed -i "s|^API_USER_TOKEN=.*|API_USER_TOKEN=$(openssl rand -hex 24)|" /opt/warpbot/.env
    chmod 600 /opt/warpbot/.env
    echo "[OK] /opt/warpbot/.env generated (API_AGENT_TOKEN = IRAN_GATE_TOKEN)."
  else
    echo "[OK] Existing /opt/warpbot/.env kept."
  fi
  if [ ! -x /opt/warpbot/venv/bin/python ]; then
    python3 -m venv /opt/warpbot/venv
    /opt/warpbot/venv/bin/pip install --upgrade pip -q
    /opt/warpbot/venv/bin/pip install -r /opt/warpbot/requirements.txt -q
  fi
  cp "$INSTALL_DIR/warpbot/scripts/warpbot.service" /etc/systemd/system/warpbot.service
  systemctl daemon-reload
  systemctl enable --now warpbot
  sleep 3
else
  echo ">>> [6/7] SKIP_DEPLOY=1 — warpbot/systemd skipped."
fi

# ---------------------------------------------------------------- [7/7] termux bundle + optional iran gate
BUNDLE_OUT="${BUNDLE_OUT:-/root/iran-gate-bundle.tar.gz}"
if [ "$SKIP_DEPLOY" = "1" ]; then
  BUNDLE_OUT="$INSTALL_DIR/iran-gate-bundle.tar.gz"
fi
echo ">>> [7/7] Building the Termux scanner bundle -> $BUNDLE_OUT ..."
BUND="$INSTALL_DIR/.bundle-build/iran-gate-bundle"
rm -rf "$INSTALL_DIR/.bundle-build" && mkdir -p "$BUND/iran-gate"
cp "$INSTALL_DIR/warpbot/agent/iran_gate_agent.py" "$BUND/iran-gate/"
cp "$INSTALL_DIR/warpbot/agent/termux/termux-run.sh" \
   "$INSTALL_DIR/warpbot/agent/termux/termux-setup-shortcuts.sh" \
   "$INSTALL_DIR/warpbot/agent/termux/README.txt" "$BUND/"
cp "$INSTALL_DIR/warpbot/scripts/iran-gate-agent.service" "$BUND/iran-gate-agent.service"
printf "IRAN_GATE_TOKEN=%s\n" "$IRAN_GATE_TOKEN" > "$BUND/iran-gate/gate.env"
chmod 600 "$BUND/iran-gate/gate.env" && chmod +x "$BUND/termux-run.sh" "$BUND/termux-setup-shortcuts.sh"
tar -C "$INSTALL_DIR/.bundle-build" -czf "$BUNDLE_OUT" iran-gate-bundle
rm -rf "$INSTALL_DIR/.bundle-build"
echo "[OK] Bundle ready. Get it on the phone:"
echo "     cd ~ && scp root@<THIS_SERVER_IP>:$BUNDLE_OUT . && tar xzf iran-gate-bundle.tar.gz"

if [ "$INSTALL_IRAN_GATE" = "1" ] && [ "$SKIP_DEPLOY" != "1" ]; then
  echo ">>> Optional: installing the Iran gate agent (ONLY useful on a server INSIDE Iran)..."
  mkdir -p /opt/iran-gate
  cp "$INSTALL_DIR/warpbot/agent/iran_gate_agent.py" /opt/iran-gate/
  printf "GATE_TOKEN=%s\n" "$IRAN_GATE_TOKEN" > /etc/iran-gate.env
  chmod 600 /etc/iran-gate.env
  cp "$INSTALL_DIR/warpbot/scripts/iran-gate-agent.service" /etc/systemd/system/
  systemctl daemon-reload && systemctl enable --now iran-gate-agent
fi

# ---------------------------------------------------------------- verify + summary
echo ""
echo ">>> Verify:"
if [ "$SKIP_DEPLOY" != "1" ]; then
  docker compose ps --format "table {{.Name}}\t{{.Status}}" || true
  echo -n "    bot /health : "; curl -s --max-time 8 http://127.0.0.1:8088/health | head -c 120 || echo "(not ready yet — try again in 2 min)"; echo ""
  echo -n "    pool status : "; curl -s --max-time 8 -H "X-Agent-Token: $IRAN_GATE_TOKEN" http://172.17.0.1:8899/api/v1/status | head -c 120 || true; echo ""
else
  echo "    (SKIP_DEPLOY=1 — nothing was deployed)"
  ls -la "$INSTALL_DIR" | head -20
fi
cat <<EOF

============================================================
  ✅ نصب کامل شد — AutoVless V8.2
  ربات + مینی‌اپ      : http://127.0.0.1:8088  (پورت عمومی 8088)
  استخر WARP (warpbot): systemd warpbot — API روی 172.17.0.1:8899
  واتچ‌داگ            : cron هر ۲ دقیقه
  باندل اسکنر ترموکس  : $BUNDLE_OUT

  لاگ‌ها:
    cd $INSTALL_DIR && docker compose logs -f telegram_bot
    journalctl -u warpbot -f

  انتقال داده از سرور قدیمی (اختیاری):
    قدیمی:  cd /root/panelcf && bash scripts/backup_db.sh
            scp backups/cfhub_*.sql.gz new:/root/panelcf/backups/
    جدید:   cd /root/panelcf && bash scripts/restore_db.sh backups/cfhub_XXX.sql.gz
            scp old:/root/panelcf/data/hub_state.json  $INSTALL_DIR/data/
            scp old:/opt/warpbot/data/warpbot.db*      /opt/warpbot/data/
            systemctl restart warpbot && cd $INSTALL_DIR && docker compose restart

  به‌روزرسانی آینده: فقط همین اسکریپت را دوباره اجرا کنید.
============================================================
EOF
