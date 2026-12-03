🇮🇷 باندل گیت ایران WARP — نسخه ۳ (Termux-ready)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

محتوا:
  iran-gate/iran_gate_agent.py   اسکنر اصلی (هندشیک واقعی وایرگارد، موازی)
  iran-gate/gate.env             توکن (مخفی نگه دارید — chmod 600)
  termux-run.sh                  اجرای روزانه یک‌کلیکی روی Termux
  termux-setup-shortcuts.sh      ساخت دکمه روی صفحه اصلی گوشی (Termux:Widget)
  iran-gate-agent.service        سرویس systemd برای لینوکس ۲۴ساعته (اختیاری)

روی Termux (اندروید) — فقط روزی یک بار، با اینترنت داخلی و بدون VPN:
  1) اپ Termux (از F-Droid) را باز کنید
  2) باندل را کپی و باز کنید:
       termux-setup-storage          # فقط بار اول (اجازه دسترسی)
       cd ~/storage/downloads        # جایی که tar.gz را گذاشته‌اید
       tar xzf iran-gate-bundle.tar.gz
       cd iran-gate-bundle
  3) یک‌بار:  bash termux-setup-shortcuts.sh
  4) هر روز:  bash termux-run.sh
     (یا از صفحه اصلی: ویجت Termux:Widget → دکمه «WARP-اسکن-روزانه»)
  5) چند دقیقه صبر کنید تا «✅ سهمیه روزانه پر شد: 25v4 + 25v6» را ببینید

خروجی مورد انتظار:
  🔄 round 1/5: +32v4 +28v6 → total … | push ✅
  ✅ سهمیه روزانه پر شد: 25v4 + 25v6
  💓 health: NN alive / NN dead | push ✅
  سرور هر خانواده را به دقیقاً ۲۵ اندپوینتِ برترین پینگ محدود می‌کند؛
  ربات به‌صورت خودکار ۴×IPv4 + ۴×IPv6 برتر را روی کانفیگ کاربران می‌گذارد.

نکته IPv6: اگر گوشی/شبکه IPv6 نداشته باشد فقط ۲۵ تای IPv4 پر می‌شود
(پیام «این نود IPv6 ندارد» می‌آید). برای پرشدن کامل، یک‌بار روی
دیتای موبایل (همراه اول/ایرانسل اغلب IPv6 دارند) یا WiFi دارای IPv6 اجرا کنید.

تست بدون push (اختیاری):
  python iran-gate/iran_gate_agent.py --daily --dry-run

لینوکس ۲۴ساعته (اختیاری):
  sudo mkdir -p /opt/iran-gate && cp iran-gate/iran_gate_agent.py /opt/iran-gate/
  sudo sed 's/^IRAN_GATE_TOKEN=/GATE_TOKEN=/' iran-gate/gate.env | sudo tee /etc/iran-gate.env
  sudo cp iran-gate-agent.service /etc/systemd/system/
  sudo systemctl daemon-reload && sudo systemctl enable --now iran-gate-agent
