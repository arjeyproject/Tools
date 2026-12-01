#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# AutoVless V4.1 — BYO-VPS Auto-Provisioner (Xray VLESS Reality + TCP BBR)
# - Zero Cloudflare Worker dependency -> zero account bans!
# - Zero bandwidth used on the bot's main VPS -> runs on user's own VPS
# - Automatically inspects ~/panelcf, adds asyncssh, installs vps_provisioner.py,
#   hooks vps_router into bot.py, adds menu button, and rebuilds Docker container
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
        if [[ -f "$d/backend/app/bot/bot.py" ]]; then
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
    echo "  bash upgrade_v41_byo_vps.sh /path/to/panelcf"
    exit 1
fi

BOT_DIR="$PROJECT_DIR/backend/app/bot"
BACKUP_DIR="${PROJECT_DIR}_backup_v41_pre"

if [[ "$ROLLBACK_MODE" -eq 1 ]]; then
    if [[ ! -d "$BACKUP_DIR/bot" ]]; then
        log_err "بکاپی برای بازگشت پیدا نشد!"
        exit 1
    fi
    log_warn "در حال بازگردانی فایل‌ها از بکاپ: $BACKUP_DIR"
    cp -a "$BACKUP_DIR/bot/." "$BOT_DIR/"
    rm -f "$BOT_DIR/vps_provisioner.py"
    log_ok "بازگردانی انجام شد."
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
echo -e "${GREEN}  AutoVless V4.1 — ماژول نصب خودکار Xray Reality روی سرور شخصی${NC}"
echo -e "${CYAN}=================================================================${NC}"
log_info "مسیر پروژه: $PROJECT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
    log_err "python3 روی سرور نصب نیست."
    exit 1
fi

if [[ ! -d "$BACKUP_DIR/bot" ]]; then
    mkdir -p "$BACKUP_DIR/bot"
    cp -a "$BOT_DIR/." "$BACKUP_DIR/bot/"
    log_ok "بکاپ قبل از ارتقا ذخیره شد: $BACKUP_DIR"
fi

rollback_on_error() {
    log_err "خطایی رخ داد! در حال بازگردانی خودکار..."
    cp -a "$BACKUP_DIR/bot/." "$BOT_DIR/"
    rm -f "$BOT_DIR/vps_provisioner.py"
    log_warn "فایل‌های قبلی بازگردانی شدند."
    exit 1
}
trap rollback_on_error ERR

# 1) Write vps_provisioner.py directly into backend/app/bot/
cat <<'__V41_VPS_MOD_EOF__' > "$BOT_DIR/vps_provisioner.py"
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import re
import secrets
import time
import urllib.parse
import uuid as _uuid

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

try:
    import asyncssh
except ImportError:  # pragma: no cover
    asyncssh = None  # type: ignore

vps_router = Router(name="byo_vps_router")

DATA_DIR = pathlib.Path(os.getenv("DATA_DIR", "/app/data"))
if not DATA_DIR.exists():
    DATA_DIR = pathlib.Path.cwd() / "data"
VPS_DB_PATH = DATA_DIR / "vps_nodes.json"

REALITY_SNI_CANDIDATES = [
    "www.microsoft.com",
    "www.apple.com",
    "www.cloudflare.com",
    "dl.google.com",
]


class VpsSetupStates(StatesGroup):
    waiting_ip = State()
    waiting_user = State()
    waiting_pass = State()


def _load_vps_db() -> dict:
    try:
        if VPS_DB_PATH.exists():
            data = json.loads(VPS_DB_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("users", {})
                return data
    except Exception:
        pass
    return {"users": {}}


def _save_vps_db(db: dict) -> None:
    VPS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = VPS_DB_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(VPS_DB_PATH)


def get_user_vps_node(user_id: int | str) -> dict | None:
    db = _load_vps_db()
    return db.get("users", {}).get(str(user_id))


def save_user_vps_node(user_id: int | str, node: dict) -> None:
    db = _load_vps_db()
    db.setdefault("users", {})[str(user_id)] = node
    _save_vps_db(db)


def delete_user_vps_node(user_id: int | str) -> bool:
    db = _load_vps_db()
    existed = str(user_id) in db.get("users", {})
    db.get("users", {}).pop(str(user_id), None)
    _save_vps_db(db)
    return existed


def _is_valid_public_ip(ip: str) -> bool:
    parts = ip.strip().split(".")
    if len(parts) != 4:
        return False
    nums = []
    for p in parts:
        if not p.isdigit() or len(p) > 3:
            return False
        n = int(p)
        if n < 0 or n > 255:
            return False
        nums.append(n)
    if nums[0] in (0, 10, 127) or nums[0] >= 224:
        return False
    if nums[0] == 172 and 16 <= nums[1] <= 31:
        return False
    if nums[0] == 192 and nums[1] == 168:
        return False
    if nums[0] == 169 and nums[1] == 254:
        return False
    return True


def build_reality_links(node: dict) -> list[str]:
    ip = node["ip"]
    port = int(node.get("port", 443))
    uid = node["uuid"]
    pbk = node["public_key"]
    sid = node["short_id"]
    sni = node.get("sni", "www.microsoft.com")

    links = []
    # 1) Primary VLESS + Vision + Reality (Direct, zero Cloudflare Worker dependency)
    q1 = urllib.parse.urlencode(
        {
            "encryption": "none",
            "flow": "xtls-rprx-vision",
            "security": "reality",
            "sni": sni,
            "fp": "chrome",
            "pbk": pbk,
            "sid": sid,
            "type": "tcp",
            "headerType": "none",
        }
    )
    links.append(f"vless://{uid}@{ip}:{port}?{q1}#{urllib.parse.quote(f'AutoVless-Reality-{ip}')}")

    # 2) Mobile-optimized Reality profile (iOS / Safari fingerprint)
    q2 = urllib.parse.urlencode(
        {
            "encryption": "none",
            "flow": "xtls-rprx-vision",
            "security": "reality",
            "sni": sni,
            "fp": "ios",
            "pbk": pbk,
            "sid": sid,
            "type": "tcp",
            "headerType": "none",
        }
    )
    links.append(f"vless://{uid}@{ip}:{port}?{q2}#{urllib.parse.quote(f'AutoVless-Reality-Mobile-{ip}')}")
    return links


def _build_remote_install_script(user_uuid: str, short_id: str, sni: str) -> str:
    # Self-contained idempotent bash script executed on the user's Ubuntu/Debian VPS
    return f"""set -e
export DEBIAN_FRONTEND=noninteractive

# 1) Enable TCP BBR for low latency & high throughput
if sysctl net.ipv4.tcp_available_congestion_control 2>/dev/null | grep -q bbr; then
  grep -q 'net.ipv4.tcp_congestion_control=bbr' /etc/sysctl.conf 2>/dev/null || echo 'net.ipv4.tcp_congestion_control=bbr' >> /etc/sysctl.conf
  grep -q 'net.core.default_qdisc=fq' /etc/sysctl.conf 2>/dev/null || echo 'net.core.default_qdisc=fq' >> /etc/sysctl.conf
  sysctl -w net.core.default_qdisc=fq >/dev/null 2>&1 || true
  sysctl -w net.ipv4.tcp_congestion_control=bbr >/dev/null 2>&1 || true
fi

# 2) Install curl/unzip if missing
if ! command -v curl >/dev/null 2>&1 || ! command -v unzip >/dev/null 2>&1; then
  apt-get update -qq >/dev/null 2>&1 || true
  apt-get install -y -qq curl unzip ca-certificates >/dev/null 2>&1 || true
fi

# 3) Install official Xray-core
if ! command -v xray >/dev/null 2>&1 && [ ! -x /usr/local/bin/xray ]; then
  bash -c "$(curl -fsSL https://github.com/XTLS/Xray-install/raw/main/install-release.sh)" @ install >/dev/null 2>&1
fi

XRAY_BIN="$(command -v xray || echo /usr/local/bin/xray)"
if [ ! -x "$XRAY_BIN" ]; then
  echo "ERR_XRAY_INSTALL_FAILED"
  exit 1
fi

# 4) Generate x25519 Reality keypair directly via official Xray binary
KEYS_OUT="$($XRAY_BIN x25519)"
PRIV_KEY="$(echo "$KEYS_OUT" | awk -F': ' '/Private/ {{print $2}}' | tr -d ' \\r\\n')"
PUB_KEY="$(echo "$KEYS_OUT" | awk -F': ' '/Public|Password/ {{print $2}}' | head -n1 | tr -d ' \\r\\n')"

if [ -z "$PRIV_KEY" ] || [ -z "$PUB_KEY" ]; then
  echo "ERR_KEYGEN_FAILED"
  exit 1
fi

mkdir -p /usr/local/etc/xray
cat <<'EOF_XRAY' > /usr/local/etc/xray/config.json
{{
  "log": {{
    "loglevel": "warning"
  }},
  "inbounds": [
    {{
      "tag": "vless-reality-in",
      "listen": "0.0.0.0",
      "port": 443,
      "protocol": "vless",
      "settings": {{
        "clients": [
          {{
            "id": "{user_uuid}",
            "flow": "xtls-rprx-vision"
          }}
        ],
        "decryption": "none"
      }},
      "streamSettings": {{
        "network": "tcp",
        "security": "reality",
        "realitySettings": {{
          "show": false,
          "dest": "{sni}:443",
          "xver": 0,
          "serverNames": [
            "{sni}"
          ],
          "privateKey": "__PRIV_KEY__",
          "shortIds": [
            "{short_id}"
          ]
        }}
      }},
      "sniffing": {{
        "enabled": true,
        "destOverride": [
          "http",
          "tls",
          "quic"
        ],
        "routeOnly": true
      }}
    }},
    {{
      "tag": "vless-ws-cdn-in",
      "listen": "127.0.0.1",
      "port": 8080,
      "protocol": "vless",
      "settings": {{
        "clients": [
          {{
            "id": "{user_uuid}"
          }}
        ],
        "decryption": "none"
      }},
      "streamSettings": {{
        "network": "ws",
        "wsSettings": {{
          "path": "/ws"
        }}
      }}
    }}
  ],
  "outbounds": [
    {{
      "protocol": "freedom",
      "tag": "direct"
    }},
    {{
      "protocol": "blackhole",
      "tag": "block"
    }}
  ],
  "routing": {{
    "domainStrategy": "AsIs",
    "rules": [
      {{
        "type": "field",
        "ip": [
          "geoip:private"
        ],
        "outboundTag": "block"
      }}
    ]
  }}
}}
EOF_XRAY

sed -i "s|__PRIV_KEY__|$PRIV_KEY|g" /usr/local/etc/xray/config.json

# 5) Open port 443 if UFW is active
if command -v ufw >/dev/null 2>&1; then
  if ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow 443/tcp >/dev/null 2>&1 || true
  fi
fi

# 6) Enable and restart Xray service
systemctl daemon-reload >/dev/null 2>&1 || true
systemctl enable xray >/dev/null 2>&1 || true
systemctl restart xray

sleep 1
if ! systemctl is-active --quiet xray; then
  echo "ERR_XRAY_SERVICE_DOWN"
  exit 1
fi

echo "NL_PROVISION_OK|$PUB_KEY"
"""


async def provision_user_vps(
    ip: str,
    username: str,
    password: str,
    port: int = 22,
    existing_uuid: str | None = None,
) -> tuple[bool, dict | str]:
    if asyncssh is None:
        return False, "کتابخانه asyncssh در کانتینر نصب نیست. لطفاً دستور آپدیت را دوباره اجرا کنید تا کانتینر بیلد شود."

    user_uuid = (existing_uuid or str(_uuid.uuid4())).strip().lower()
    short_id = secrets.token_hex(4)
    sni = REALITY_SNI_CANDIDATES[0]
    remote_script = _build_remote_install_script(user_uuid, short_id, sni)

    # Wrap with sudo -S in case user logged in as 'ubuntu' instead of 'root'
    if username.strip() != "root":
        escaped_pw = password.replace("'", "'\\''")
        exec_cmd = f"echo '{escaped_pw}' | sudo -S bash -s"
    else:
        exec_cmd = "bash -s"

    try:
        async with asyncio.timeout(95):
            async with asyncssh.connect(
                ip,
                port=port,
                username=username.strip(),
                password=password,
                known_hosts=None,
                connect_timeout=15,
                login_timeout=15,
            ) as conn:
                result = await conn.run(exec_cmd, input=remote_script, check=False)
                stdout = (result.stdout or "").strip()
                stderr = (result.stderr or "").strip()

                for line in stdout.splitlines():
                    if line.startswith("NL_PROVISION_OK|"):
                        pub_key = line.split("|", 1)[1].strip()
                        node_data = {
                            "ip": ip,
                            "port": 443,
                            "uuid": user_uuid,
                            "public_key": pub_key,
                            "short_id": short_id,
                            "sni": sni,
                            "protocol": "vless-reality+ws",
                            "bbr": True,
                            "created_at": int(time.time()),
                        }
                        return True, node_data

                detail = (stdout or stderr or f"exit {result.exit_status}")[-240:]
                if "Port 443" in detail or "address already in use" in detail.lower():
                    return False, "پورت ۴۴۳ روی سرور شما توسط برنامه دیگری (مثل Nginx یا پنل قبلی) اشغال است."
                return False, f"نصب روی سرور کامل نشد: {detail}"
    except asyncio.TimeoutError:
        return False, "زمان اتصال به سرور تمام شد (Timeout). مطمئن شوید آی‌پی درست است و پورت ۲۲ باز است."
    except Exception as exc:
        msg = str(exc)
        if "Permission denied" in msg or "Authentication failed" in msg:
            return False, "نام کاربری یا رمز عبور SSH اشتباه است."
        if "Connection refused" in msg:
            return False, "اتصال رد شد (Connection Refused) — پورت SSH سرور را بررسی کنید."
        return False, f"خطا در اتصال SSH به سرور: {msg[:180]}"
    finally:
        # Scrub password reference from local scope
        password = ""


async def probe_tcp_ping(host: str, port: int = 443, timeout: float = 3.5) -> tuple[bool, float | None]:
    t0 = time.perf_counter()
    writer = None
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return True, ms
    except Exception:
        return False, None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def _vps_menu_kb(has_node: bool) -> InlineKeyboardMarkup:
    if has_node:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📋 دریافت کانفیگ‌های Reality", callback_data="vps:configs")],
                [
                    InlineKeyboardButton(text="📶 تست پینگ سرور", callback_data="vps:ping"),
                    InlineKeyboardButton(text="🔄 نصب مجدد", callback_data="vps:start"),
                ],
                [InlineKeyboardButton(text="🗑️ حذف سرور از ربات", callback_data="vps:delete")],
            ]
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 شروع نصب خودکار روی سرور شخصی", callback_data="vps:start")],
        ]
    )


def _format_node_summary(node: dict) -> str:
    links = build_reality_links(node)
    return (
        "🖥️ <b>سرور شخصی اختصاصی (VLESS + Vision + Reality)</b>\n"
        "بدون نیاز به دامنه · بدون نیاز به اکانت کلودفلر · ضد مسدودسازی\n\n"
        f"🌐 <b>آی‌پی سرور:</b> <code>{node['ip']}</code>\n"
        f"🔌 <b>پورت:</b> <code>{node.get('port', 443)}</code>\n"
        f"🛡️ <b>پروتکل:</b> <code>VLESS + Reality + BBR</code>\n"
        f"🎭 <b>SNI:</b> <code>{node.get('sni', 'www.microsoft.com')}</code>\n\n"
        "📎 <b>کانفیگ اصلی (کپی و وارد کردن در v2rayNG / Hiddify):</b>\n"
        f"<code>{links[0]}</code>\n\n"
        "📱 <b>کانفیگ ویژه موبایل / آیفون:</b>\n"
        f"<code>{links[1]}</code>"
    )


@vps_router.message(Command("vps"))
@vps_router.message(F.text.contains("سرور شخصی"))
async def cmd_vps_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    node = get_user_vps_node(message.from_user.id)
    if node:
        await message.answer(
            _format_node_summary(node),
            parse_mode="HTML",
            reply_markup=_vps_menu_kb(True),
        )
    else:
        await message.answer(
            "🖥️ <b>ساخت پنل اختصاصی روی سرور شخصی (BYO-VPS)</b>\n\n"
            "✅ در این روش:\n"
            "• هیچ وابستگی به Cloudflare Workers و محدودیت‌های آن وجود ندارد و <b>هرگز مسدود نمی‌شود</b>.\n"
            "• تمام ترافیک مستقیماً روی سرور شخصی خودتان (مثل سرورهای رایگان Oracle Cloud یا هر VPS اوبونتو/دبیان) پردازش می‌شود.\n"
            "• ربات به‌صورت کاملاً خودکار <b>Xray-core + VLESS Reality + شتاب‌دهنده TCP BBR</b> را در کمتر از ۳۰ ثانیه نصب می‌کند و بلافاصله رمز SSH را پاک می‌کند.\n\n"
            "برای شروع دکمه زیر را بزنید:",
            parse_mode="HTML",
            reply_markup=_vps_menu_kb(False),
        )


@vps_router.callback_query(F.data == "vps:start")
async def cb_vps_start(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(VpsSetupStates.waiting_ip)
    await cb.message.answer(
        "۱️⃣ لطفاً <b>آدرس IP سرور مجازی</b> خود را ارسال کنید:\n"
        "مثال: <code>185.120.44.10</code>\n\n"
        "<i>(برای انصراف دستور /cancel را بفرستید)</i>",
        parse_mode="HTML",
    )


@vps_router.message(Command("cancel"))
async def cmd_vps_cancel(message: Message, state: FSMContext) -> None:
    cur = await state.get_state()
    if cur and cur.startswith("VpsSetupStates"):
        await state.clear()
        await message.answer("❌ عملیات نصب سرور شخصی لغو شد.")


@vps_router.message(VpsSetupStates.waiting_ip)
async def step_vps_ip(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    host = raw
    port = 22
    if ":" in raw and raw.count(":") == 1:
        h, p = raw.split(":", 1)
        if p.isdigit() and 1 <= int(p) <= 65535:
            host, port = h.strip(), int(p)

    if not _is_valid_public_ip(host):
        await message.answer("⚠️ آی‌پی وارد شده معتبر نیست. لطفاً یک IPv4 عمومی صحیح وارد کنید (مثال: <code>185.120.44.10</code>):", parse_mode="HTML")
        return

    await state.update_data(vps_ip=host, vps_ssh_port=port)
    await state.set_state(VpsSetupStates.waiting_user)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="root (پیش‌فرض)", callback_data="vps:user:root"),
                InlineKeyboardButton(text="ubuntu (اوراکل/آمازون)", callback_data="vps:user:ubuntu"),
            ]
        ]
    )
    await message.answer(
        "۲️⃣ <b>نام کاربری SSH</b> سرور را انتخاب کنید یا تایپ کنید:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@vps_router.callback_query(VpsSetupStates.waiting_user, F.data.startswith("vps:user:"))
async def cb_vps_user(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    username = cb.data.split(":", 2)[2]
    await state.update_data(vps_user=username)
    await state.set_state(VpsSetupStates.waiting_pass)
    await cb.message.answer(
        f"۳️⃣ نام کاربری: <code>{username}</code>\n"
        "حالا <b>رمز عبور (Password) سرور</b> را ارسال کنید:\n\n"
        "🔒 <i>پیام رمز شما بلافاصله پس از دریافت از چت پاک می‌شود و در هیچ دیتابیسی ذخیره نخواهد شد.</i>",
        parse_mode="HTML",
    )


@vps_router.message(VpsSetupStates.waiting_user)
async def step_vps_user_text(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not re.match(r"^[a-zA-Z0-9_.-]{1,32}$", username):
        await message.answer("⚠️ نام کاربری نامعتبر است. لطفاً مثلاً <code>root</code> یا <code>ubuntu</code> وارد کنید:", parse_mode="HTML")
        return
    await state.update_data(vps_user=username)
    await state.set_state(VpsSetupStates.waiting_pass)
    await message.answer(
        f"۳️⃣ نام کاربری: <code>{username}</code>\n"
        "حالا <b>رمز عبور (Password) سرور</b> را ارسال کنید:\n\n"
        "🔒 <i>پیام رمز شما بلافاصله پس از دریافت از چت پاک می‌شود و در هیچ دیتابیسی ذخیره نخواهد شد.</i>",
        parse_mode="HTML",
    )


@vps_router.message(VpsSetupStates.waiting_pass)
async def step_vps_pass(message: Message, state: FSMContext) -> None:
    password = (message.text or "").strip()
    # Immediately delete password message from Telegram chat for user safety
    try:
        await message.delete()
    except Exception:
        pass

    if not password:
        await message.answer("⚠️ رمز عبور نمی‌تواند خالی باشد. دوباره ارسال کنید:")
        return

    data = await state.get_data()
    await state.clear()

    ip = data["vps_ip"]
    port = int(data.get("vps_ssh_port", 22))
    username = data.get("vps_user", "root")
    old_node = get_user_vps_node(message.from_user.id)
    existing_uuid = old_node.get("uuid") if old_node else None

    status_msg = await message.answer(
        f"⏳ <b>در حال اتصال به سرور <code>{ip}</code> و نصب خودکار هسته Xray Reality + TCP BBR...</b>\n"
        "این فرآیند حدود ۱۵ تا ۳۰ ثانیه زمان می‌برد؛ لطفاً منتظر بمانید.",
        parse_mode="HTML",
    )

    ok, res = await provision_user_vps(
        ip=ip,
        username=username,
        password=password,
        port=port,
        existing_uuid=existing_uuid,
    )
    password = ""

    if not ok:
        await status_msg.edit_text(
            f"❌ <b>نصب ناموفق بود:</b>\n{res}\n\n"
            "می‌توانید با /vps دوباره تلاش کنید.",
            parse_mode="HTML",
        )
        return

    assert isinstance(res, dict)
    save_user_vps_node(message.from_user.id, res)
    await status_msg.edit_text(
        "✅ <b>سرور شخصی شما با موفقیت آماده شد!</b>\n\n" + _format_node_summary(res),
        parse_mode="HTML",
        reply_markup=_vps_menu_kb(True),
    )


@vps_router.callback_query(F.data == "vps:configs")
async def cb_vps_configs(cb: CallbackQuery) -> None:
    await cb.answer()
    node = get_user_vps_node(cb.from_user.id)
    if not node:
        await cb.message.answer("⚠️ سروری ثبت نشده است. دستور /vps را بزنید.")
        return
    await cb.message.edit_text(
        _format_node_summary(node),
        parse_mode="HTML",
        reply_markup=_vps_menu_kb(True),
    )


@vps_router.callback_query(F.data == "vps:ping")
async def cb_vps_ping(cb: CallbackQuery) -> None:
    node = get_user_vps_node(cb.from_user.id)
    if not node:
        await cb.answer("سروری یافت نشد.", show_alert=True)
        return
    await cb.answer("در حال تست پینگ...")
    ok, ms = await probe_tcp_ping(node["ip"], int(node.get("port", 443)))
    if ok:
        await cb.message.answer(f"📶 <b>سرور فعال است!</b>\n🌐 IP: <code>{node['ip']}</code>\n⚡ پینگ TCP پورت ۴۴۳: <code>{ms} ms</code>", parse_mode="HTML")
    else:
        await cb.message.answer(f"⚠️ پورت ۴۴۳ سرور <code>{node['ip']}</code> پاسخ نداد. ممکن است سرور خاموش باشد یا فایروال بسته باشد.", parse_mode="HTML")


@vps_router.callback_query(F.data == "vps:delete")
async def cb_vps_delete(cb: CallbackQuery) -> None:
    delete_user_vps_node(cb.from_user.id)
    await cb.answer("سرور از ربات حذف شد.", show_alert=True)
    await cb.message.edit_text(
        "🗑️ اطلاعات سرور شخصی شما از ربات حذف شد.\nهر زمان خواستید با /vps سرور جدید متصل کنید.",
        reply_markup=_vps_menu_kb(False),
    )
__V41_VPS_MOD_EOF__
log_ok "ماژول vps_provisioner.py ساخته شد."

# 2) Ensure asyncssh is listed in requirements.txt so Docker image builds it cleanly
for req_file in "$PROJECT_DIR/backend/requirements.txt" "$PROJECT_DIR/requirements.txt"; do
    if [[ -f "$req_file" ]]; then
        if ! grep -qi "asyncssh" "$req_file"; then
            echo "asyncssh>=2.14.2" >> "$req_file"
            log_ok "وابستگی asyncssh به $req_file اضافه شد."
        fi
    fi
done

# 3) Automatically hook vps_router & menu button into bot.py without needing manual paste
python3 - "$BOT_DIR/bot.py" <<'__V41_BOT_HOOK_EOF__'
import pathlib
import re
import sys

bot_path = pathlib.Path(sys.argv[1])
src = bot_path.read_text(encoding="utf-8")

if "from app.bot.vps_provisioner import vps_router" not in src:
    m_imp = re.search(r"^(from app\.bot\.[^\n]+\n)", src, re.M)
    if m_imp:
        src = src[: m_imp.end()] + "from app.bot.vps_provisioner import vps_router\n" + src[m_imp.end() :]
    else:
        src = "from app.bot.vps_provisioner import vps_router\n" + src

if "dp.include_router(vps_router)" not in src:
    m_dp = re.search(r"^([ \t]*)(dp\s*=\s*Dispatcher\([^\n]*\))\n", src, re.M)
    if m_dp:
        indent = m_dp.group(1)
        src = src[: m_dp.end()] + f"{indent}dp.include_router(vps_router)\n" + src[m_dp.end() :]
    else:
        m_poll = re.search(r"^([ \t]*)(await\s+dp\.start_polling\()", src, re.M)
        if m_poll:
            indent = m_poll.group(1)
            src = src[: m_poll.start()] + f"{indent}dp.include_router(vps_router)\n" + src[m_poll.start() :]
        else:
            raise RuntimeError("Could not find Dispatcher (`dp`) in bot.py")

if "سرور شخصی (بدون بلاک)" not in src and "KeyboardButton(" in src:
    m_kb = re.search(r'([ \t]*)\[KeyboardButton\(text="🎛️[^"]*"\)[^\n]*\],?', src)
    if m_kb:
        indent = m_kb.group(1)
        btn_line = f'{indent}[KeyboardButton(text="🖥️ سرور شخصی (بدون بلاک)")],'
        src = src[: m_kb.end()] + "\n" + btn_line + src[m_kb.end() :]

bot_path.write_text(src, encoding="utf-8")
print("[OK] bot.py -> vps_router & menu button hooked cleanly!")
__V41_BOT_HOOK_EOF__

log_info "در حال تست سینتکس فایل‌های پایتون..."
python3 -m py_compile "$BOT_DIR/vps_provisioner.py" "$BOT_DIR/bot.py"
log_ok "تست سینتکس بدون خطا پاس شد."

if [[ "$SKIP_DOCKER" -eq 0 ]]; then
    cd "$PROJECT_DIR"
    COMPOSE_CMD=""
    if docker compose version >/dev/null 2>&1; then
        COMPOSE_CMD="docker compose"
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE_CMD="docker-compose"
    fi

    if [[ -n "$COMPOSE_CMD" ]]; then
        log_info "در حال بیلد مجدد ربات (نصب asyncssh و راه‌اندازی ماژول VPS)..."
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
        log_ok "ربات تلگرام با موفقیت ری‌استارت شد."
    else
        log_warn "Docker Compose پیدا نشد؛ سرویس ربات را دستی ری‌استارت کنید."
    fi
fi

trap - ERR

echo ""
echo -e "${GREEN}=================================================================${NC}"
echo -e "${GREEN}  ✅ ماژول نصب خودکار روی سرور شخصی (V4.1) با موفقیت فعال شد!${NC}"
echo -e "${GREEN}=================================================================${NC}"
echo -e "نحوه استفاده برای شما و کاربران:"
echo -e "  1) در ربات تلگرام دستور /vps را بفرستید یا دکمه «🖥️ سرور شخصی (بدون بلاک)» را بزنید."
echo -e "  2) آی‌پی سرور، نام کاربری (root یا ubuntu) و رمز SSH را وارد کنید."
echo -e "  3) ربات در ۲۵ ثانیه Xray Reality + BBR را نصب کرده و کانفیگ تحویل می‌دهد."
echo -e ""
echo -e "بازگشت اضطراری:"
echo -e "  bash upgrade_v41_byo_vps.sh --rollback"
