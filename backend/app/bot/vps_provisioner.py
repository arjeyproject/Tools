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
