#!/data/data/com.termux/files/usr/bin/bash
# یک‌بار اجرا کنید: دکمهٔ «WARP-اسکن-روزانه» را روی صفحهٔ اصلی گوشی می‌سازد.
# (اپ Termux:Widget باید نصب باشد؛ بعد از اجرای این اسکریپت، ویجت Termux:Widget
#  را روی صفحه اصلی بگذارید تا دکمه ظاهر شود — یک تپ = اسکن کامل روزانه.)
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
SC="$HOME/.shortcuts"
mkdir -p "$SC"
cp "$DIR/termux-run.sh" "$SC/WARP-اسکن-روزانه.sh"
chmod +x "$SC/WARP-اسکن-روزانه.sh"
# فایل‌های باندل هم کنار شورتکات کپی می‌شوند تا مسیرها همیشه درست باشد
mkdir -p "$SC/iran-gate"
cp -f "$DIR/iran-gate/iran_gate_agent.py" "$SC/iran-gate/" 2>/dev/null || true
cp -f "$DIR/iran-gate/gate.env" "$SC/iran-gate/" 2>/dev/null || true
chmod 600 "$SC/iran-gate/gate.env" 2>/dev/null || true
echo "✅ شورتکات ساخته شد: ~/.shortcuts/WARP-اسکن-روزانه.sh"
echo "👉 حالا ویجت Termux:Widget را روی صفحه اصلی بگذارید و روی «WARP-اسکن-روزانه» بزنید."
