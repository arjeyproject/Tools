#!/usr/bin/env bash
# بررسی فعال بودن IPv6 روی سرور — قبل از ENABLE_IPV6=yes اجرا کنید
set -u

ok_global=0
echo "== /proc/net/if_inet6 =="
if [[ -f /proc/net/if_inet6 ]]; then
    while read -r addr rest; do
        # expand to full form
        ip=$(python3 - "$addr" <<'PY'
import sys, ipaddress
print(ipaddress.IPv6Address(bytes.fromhex(sys.argv[1])))
PY
)
        case "$ip" in
            fe*|fc*|fd*|::1*) echo "  (local) $ip" ;;
            *) echo "  ✅ GLOBAL: $ip"; ok_global=1 ;;
        esac
    done < /proc/net/if_inet6
else
    echo "  /proc/net/if_inet6 وجود ندارد"
fi

echo "== UDP connect test to 2606:4700:d0::a29f:c001 =="
if python3 - <<'PY'
import socket
s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
s.settimeout(3)
try:
    s.sendto(b"x" * 8, ("2606:4700:d0::a29f:c001", 2408))
    try:
        s.recv(64)
        print("  ✅ پاسخ UDP IPv6 دریافت شد")
    except socket.timeout:
        print("  ⚠️ ارسال شد ولی پاسخ نیامد (شاید مسیر فیلتر است)")
except OSError as e:
    print(f"  ❌ ارسال IPv6 ناموفق: {e}")
    raise SystemExit(1)
PY
then :; fi

echo
if [[ "$ok_global" == "1" ]]; then
    echo "نتیجه: IPv6 GLOBAL موجود است — ENABLE_IPV6=auto یا yes مشکلی ندارد ✅"
else
    echo "نتیجه: IPv6 GLOBAL ندارید — ENABLE_IPV6=no بگذارید و از Iran Push Agent برای استخر IPv6 استفاده کنید ❌"
fi
