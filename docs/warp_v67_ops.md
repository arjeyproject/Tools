# V6.7 — عملیات استخر اکانت، health-checker و ایجنت ایران

## ۱) استخر اکانت WARP (`warp_pool.py`)

هر تحویل کانفیگ (دکمه اول ربات + مینی‌اپ `/warp/generate`) به‌جای ثبت‌نام زنده،
اکانت آماده از استخر می‌گیرد → تحویل آنی، بدون ریسک rate-limit. اگر استخر
خالی باشد، خودکار ثبت‌نام زنده انجام می‌شود (زنجیره هرگز نمی‌شکند).

- دیتابیس: `/app/data/warp_pool.db` (SQLite در حالت WAL — روی والوم دائمی `data/`، از rebuild جان سالم می‌برد)
- هدف استخر: ۸ اکانت آماده (متغیر محیطی `WARP_POOL_TARGET`)
- حلقه شارژ خودکار هر ۳۰۰ ثانیه (`WARP_POOL_INTERVAL`)؛ اگر Cloudflare موقتاً 429 بدهد، در چرخه بعدی ادامه می‌دهد

### دستورات (داخل کانتینر ربات)

```bash
cd /root/panelcf
docker exec panelcf-telegram_bot-1 python -m app.bot.warp_pool stats    # موجودی
docker exec panelcf-telegram_bot-1 python -m app.bot.warp_pool refill   # شارژ دستی تا هدف
docker exec panelcf-telegram_bot-1 python -m app.bot.warp_pool check    # تست handshake واقعی یک اکانت
```

## ۲) CLI Health Checker (`health_check.py`)

کانفیگ‌ها را با Handshake **واقعی** وایرگارد (همان کلید و همان reserved که اپ
کاربر می‌فرستد) تست می‌کند → PASS/FAIL + RTT.

```bash
# فایل کانفیگ
docker exec panelcf-telegram_bot-1 python -m app.bot.health_check --conf /app/data/warp_wg_ipv4_android.conf

# لینک wireguard://
docker exec panelcf-telegram_bot-1 python -m app.bot.health_check --uri 'wireguard://...'

# دو اکانت استخر
docker exec panelcf-telegram_bot-1 python -m app.bot.health_check --pool 2

# تست یک کلید روی اندپوینت خاص
docker exec panelcf-telegram_bot-1 python -m app.bot.health_check --pool 1 --endpoint 188.114.96.1:2408
```

⚠️ **نکته مهم — vantage point:** پاسخ Handshake از هر نقطه اینترنت متفاوت است.
از دیتاسنتر هنگ‌کنگ این سرور، Cloudflare فعلاً به هیچ رله‌ای جواب نمی‌دهد
(تأیید‌شده با ماتریس کنترل روی ۴ رله) — پس FAIL از سرور **طبیعی** است و به
معنی خرابی کانفیگ نیست. تست معنادار = اجرا از داخل ایران (اینجاست که PASS/FAIL
واقعی معنا دارد). تست کانفیگِ واقعی کاربر از سرور: ممکن است FAIL باشد؛
معیار اصلی، بازخورد ✅/❌ خود کاربر و ایجنت ایران است.

خروجی: exit code صفر فقط اگر همه PASS شوند (مناسب cron/مانیتورینگ).

## ۳) ایجنت ایران (از قبل فعال — V4.6/V4.8)

مسیرهای عمومی روی پورت **8088** فعال‌اند:

- `GET  /api/probe/queue?token=...&limit=40[&family=4|6]` — صف اندپوینت‌ها
- `POST /api/probe/results` — برگرداندن نتایج Handshake از داخل ایران
- صف فوری: `GET /api/probe/urgent` (اینجنت IranGate هر ~۷ ثانیه pull می‌کند)

### گرفتن اسکریپت ایجنت

از پنل ادمین مینی‌اپ، بخش «تست ایرانی» فایل آماده را دانلود کنید (اسکریپت با
آدرس و توکن شما رندر می‌شود؛ توکن در `settings.probe_token` ذخیره است). اجرا
روی هر اتصال ایرانی:

```bash
pip install cryptography
python iran_probe.py --watch 30      # هر ۳۰ دقیقه، خودکار
```

هر اندپوینتی که از ایران جواب بدهد `ir_ok=True` می‌گیرد و خودکار صدر همه
کانفیگ‌ها می‌رود.

## ۴) چک سلامت کلی

```bash
docker ps --format "{{.Names}}\t{{.Status}}" | grep panelcf   # هر دو healthy
curl -s http://127.0.0.1:8088/health                           # HTTP 200
docker logs panelcf-telegram_bot-1 2>&1 | grep warp_pool | tail -5
```
