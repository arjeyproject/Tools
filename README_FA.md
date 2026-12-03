# Cloudflare Config Hub — راهنمای فارسی

پلتفرم جامع و ماژولار مدیریت، اسکن واقعی، رتبه‌بندی هوشمند و ساخت کانفیگ‌های شبکه از طریق **ربات تلگرام**، **مینی‌اپ تلگرام (پشتیبانی کامل فارسی RTL)** و **پنل ادمین وب**.

## نصب تک‌خطی روی سرور جدید (V8.2)

یک سرور Ubuntu/Debian تازه، دسترسی root، و فقط این دستور:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
```

نصب‌کننده به‌ترتیب این‌ها را انجام می‌دهد: نصب docker و پیش‌نیازها (روی سرور کم‌رم، خودکار swap می‌سازد)، کلون پروژه به `/root/panelcf`، ساخت کامل `.env` با کلیدهای تصادفی امن، اجرای کل استک داکر (postgres + redis + backend_api + telegram_bot + yt_pot)، واتچ‌داگ هر ۲ دقیقه، سرویس استخر WARP روی `/opt/warpbot` (systemd، پورت 8899 روی بریج داکر)، و ساخت باندل اسکنر ترموکس در `/root/iran-gate-bundle.tar.gz`.

حالت بدون سؤال (برای اسکریپت‌نویسی):

```bash
TELEGRAM_BOT_TOKEN=123456:ABC OWNER_TELEGRAM_IDS=123456789 \
  bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
```

نکته‌ها:
- اجرای دوبارهٔ اسکریپت = به‌روزرسانی؛ `.env` موجود حفظ می‌شود.
- توکن مشترک `IRAN_GATE_TOKEN` بین سه بخش (panelcf ↔ warpbot ↔ اسکنر ترموکس) خودکار هم‌خوان می‌شود.
- سرویس اسکنر ایران (`iran-gate-agent`) فقط روی سرور داخل ایران معنا دارد؛ برای فعال‌سازی: `INSTALL_IRAN_GATE=1`
- تست ساختار بدون هیچ deploy: `SKIP_DEPLOY=1 bash install.sh`

## انتقال داده از سرور قدیمی (اختیاری)

```bash
# روی سرور قدیمی:
cd /root/panelcf && bash scripts/backup_db.sh
scp backups/cfhub_*.sql.gz new-server:/root/panelcf/backups/
scp /root/panelcf/data/hub_state.json new-server:/root/panelcf/data/
scp /opt/warpbot/data/warpbot.db* new-server:/opt/warpbot/data/

# روی سرور جدید:
cd /root/panelcf && bash scripts/restore_db.sh backups/cfhub_XXX.sql.gz
systemctl restart warpbot && docker compose restart
```

## ساختار پروژه

| مسیر | توضیح |
|---|---|
| `backend/` | ربات تلگرام + مینی‌اپ + API پنل (docker، پورت 8088) |
| `warpbot/` | سرویس استخر WARP: استخر اکانت، اسکنر، API تمیز ۲۵+۲۵ (runtime: `/opt/warpbot`) |
| `warpbot/agent/` | اسکنر ایران (`iran_gate_agent.py`) + اسکریپت‌های ترموکس در `agent/termux/` |
| `scripts/` | پشتیبان‌گیری/بازیابی DB و سینک گیت‌هاب |
| `install.sh` | نصب‌کنندهٔ تک‌خطی کامل |
| `docker-compose.yml` | کل استک سرویس‌ها |

## اسکنر روزانه ترموکس (استخر ۲۵×IPv4 + ۲۵×IPv6)

روی گوشی با Termux، روزی یک بار با اینترنت داخلی و بدون VPN:

```bash
cd ~ && scp root@<SERVER_IP>:/root/iran-gate-bundle.tar.gz . && tar xzf iran-gate-bundle.tar.gz && cd iran-gate-bundle
bash termux-setup-shortcuts.sh   # فقط بار اول — دکمهٔ صفحهٔ اصلی
bash termux-run.sh               # اجرای روزانه
```

خروجی مورد انتظار: `✅ سهمیه روزانه پر شد: 25v4 + 25v6` — ربات خودش بهترین‌ها را روی کانفیگ کاربران می‌گذارد (۴×IPv4 + ۴×IPv6 با پینگ ساعتی).

## اصول مهندسی پلتفرم
- **شفافیت کامل در وضعیت تست:** هیچ آی‌پی یا اندپوینت تست‌نشده‌ای سالم معرفی نمی‌شود و نتایج تست هرگز جعلی تولید نمی‌شوند.
- **الگوریتم ۷ مرحله‌ای انتخاب IP:** ترکیب نرخ موفقیت، تاخیر، پایداری، Jitter، سازگاری پروتکل و سابقه تاریخی (کاندیدای پایدار بر کاندیدای ناپایدار کم‌تاخیر اولویت دارد).
- **پشتیبانی تفکیک‌شده پروتکل‌ها:** WireGuard، Cloudflare WARP، MASQUE (RFC 9298)، VLESS و Trojan با اعتبارسنجی دقیق پارامترها و تولید QR.
- **امنیت پیشرفته:** جلوگیری از SSRF، اعتبارسنجی رسمی HMAC مینی‌اپ تلگرام، رمزنگاری توکن Cloudflare، سطوح دسترسی RBAC و حذف خودکار اسرار از لاگ‌ها.

## راه‌اندازی سریع با Docker
```bash
cp .env.example .env
docker compose up -d --build
```
