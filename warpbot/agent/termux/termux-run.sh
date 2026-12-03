#!/data/data/com.termux/files/usr/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# 🇮🇷 WARP — اسکن روزانه یک‌کلیکی (Termux)
# یک بار در روز، با اینترنت داخلی گوشی (بدون VPN)، اجرا کنید:
# ۲۵ آی‌پی IPv4 + ۲۵ آی‌پی IPv6 سالم با هندشیک واقعی وایرگارد تست و وارد
# استخر ربات می‌شوند؛ ربات خودش بهترین‌ها را روی کانفیگ کاربران می‌گذارد.
# ─────────────────────────────────────────────────────────────────────────────
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT="$DIR/iran-gate/iran_gate_agent.py"
ENVF="$DIR/iran-gate/gate.env"

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "🇮🇷 اسکنر تمیز WARP — اجرای روزانه"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

# ۱) توکن از فایل باندل (یا env)
if [ -f "$ENVF" ]; then
    # shellcheck disable=SC1090
    . "$ENVF"
fi
TOKEN="${GATE_TOKEN:-${IRAN_GATE_TOKEN:-}}"
if [ -z "$TOKEN" ]; then
    echo "❌ توکن پیدا نشد — فایل iran-gate/gate.env باید کنار همین اسکریپت باشد."
    exit 1
fi
export GATE_TOKEN="$TOKEN"

# ۲) نصب پیش‌نیازها فقط بار اول
command -v python >/dev/null 2>&1 || pkg install -y python
python -c "import cryptography" >/dev/null 2>&1 || {
    pkg install -y python-cryptography 2>/dev/null || pip install cryptography
}

# ۳) جلوگیری از خواب CPU گوشی در وسط اسکن
command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

# ۴) اسکن + شارژ استخر (۲۵+۲۵) + پینگ کل استخر
python "$AGENT" --daily
RC=$?

# ۵) پایان
command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock
echo
if [ $RC -eq 0 ]; then
    echo "🏁 تمام شد — می‌توانید Termux را ببندید. کاربران حالا کانفیگ سالم می‌گیرند."
    command -v termux-notification >/dev/null 2>&1 && \
        termux-notification --title "🇮🇷 استخر WARP" --content "اسکن روزانه انجام شد — ۲۵+۲۵ آی‌پی سالم وارد ربات شد ✅" >/dev/null 2>&1
else
    echo "⚠️ اسکن با خطا تمام شد (کد $RC). اینترنت را چک کنید و دوباره اجرا کنید."
    command -v termux-notification >/dev/null 2>&1 && \
        termux-notification --title "🇮🇷 استخر WARP" --content "اسکن ناموفق بود — دوباره اجرا کنید ❌" >/dev/null 2>&1
fi
