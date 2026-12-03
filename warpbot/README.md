# WARP Bot — سیستم Production-Grade تولید کانفیگ Cloudflare WARP برای v2rayNG

سیستم کاملاً خودکار و پایدار برای تولید کانفیگ‌های WireGuard (بر پایه Cloudflare WARP)
با اسکن حقیقی Handshake، استخر اکانت پس‌زمینه، تحویل یک‌کلیکی زیر ۲۰۰ms و معماری هیبریدی
(اسکن داخل ایران + اسکن سرور).

> **خروجی پیش‌فرض: ۶ کانفیگ** (۴×IPv4 + ۲×IPv6 در حالت ترکیبی) — قابل تنظیم با `CONFIG_COUNT`، `V4_COUNT`، `V6_COUNT`.

---

## ۱) معماری کلی

```
                       ┌────────────────────────────  سرور بات (خارج از ایران)  ───────────────────────────┐
                       │                                                                                   │
  Telegram ◄── one-click ──► telegram_bot.py ──► selector.py ──► db.py (SQLite WAL)                          │
                       │        (aiogram 3)          <200ms       │  ▲                                      │
                       │                                          │  │ swap اتمی (double buffering)         │
                       │  WebAPI (aiohttp :8899) ◄────────────────┘  │                                      │
                       │   ├─ POST /api/v1/agent/push ◄──────────── Iran Push Agent (نود داخل ایران)          │
                       │   ├─ GET  /api/v1/configs      (تحویل وب)   │ اسکن دستی IPv4+IPv6 از داخل ایران    │
                       │   └─ GET  /api/v1/status                   │ هر ۱۰ دقیقه + توکن امنیتی            │
                       │                                                                                   │
                       │  scanner.py (asyncio)  ── Handshake واقعی WireGuard (۱۴۸بایت، Noise_IKpsk2)         │
                       │   ├─ scan_loop(v4)      ── رنج‌های رسمی 162.159.192.0/24 … 188.114.99.0/24           │
                       │   ├─ scan_loop(v6)      ── 2606:4700:d0::/48 و 2606:4700:d1::/48 (نمونه‌گیری تصادفی) │
                       │   ├─ health_loop(v4/v6) ── هر ۵ دقیقه؛ حذف Loss>20٪ یا Timeout                      │
                       │   └─ source_loop()      ── خواندن منابع آنلاین + Re-verify (حالت Fallback)          │
                       │                                                                                   │
                       │  account_pool.py ── ورکر پس‌زمینه: رجیستر واقعی CF با Jitter + Exponential Backoff   │
                       │  warp_api.py     ── موتور رجیستر (X25519 + client_id → reserved سه‌بایتی)            │
                       └───────────────────────────────────────────────────────────────────────────────────┘
```

* **مسیر کاربر هرگز رجیستر/اسکن نمی‌کند** — فقط SELECT از استخر فعال + ساخت رشته (~۲ms اندازه‌گیری شده).
* **Atomic Swap (Double Buffering):** اسکنر در `ep_staging` می‌نویسد و در «یک تراکنش» استخر
  `ep_active` را جابجا می‌کند؛ کاربر هیچ‌وقت استخر خالی نمی‌بیند.
* **Self-Healing:** health loop هر ۵ دقیقه فقط استخر فعال را دوباره Handshake می‌زند؛
  هر اندپوینت با Loss>20٪ یا Timeout فوراً حذف می‌شود و در صورت افت استخر، اسکن فوری می‌گیرد.

## ۲) ساختار فایل‌ها

```
warpbot/
├── run_bot.py               # نقطه ورود: --mode all|bot|api|scanner|worker|selftest
├── .env.example             # تمام تنظیمات با توضیح فارسی
├── requirements.txt         # aiogram, aiohttp, cryptography
├── warpbot/
│   ├── config.py            # لودر تنظیمات (.env)
│   ├── log.py               # لاگ چرخشی
│   ├── db.py                # SQLite WAL: warp_accounts / ep_staging / ep_active / deliveries / meta
│   ├── endpoints.py         # رنج‌ها و پورت‌های رسمی WARP + مولد کاندیدا
│   ├── handshake.py         # موتور Handshake واقعی (ساخت ۱۴۸B + تأیید رمزنگاری پاسخ ۹۲B)
│   ├── warp_api.py          # رجیستر واقعی Cloudflare + اعتبارسنجی سخت‌گیرانه
│   ├── account_pool.py      # ورکر استخر اکانت (Jitter + Exponential Backoff)
│   ├── scanner.py           # اسکنر Dual-Stack + Health Loop + Atomic Swap + Agent Push
│   ├── uri_builder.py       # wireguard:// دقیق برای v2rayNG (MTU=1280، بدون dns، wnoise)
│   ├── selector.py          # انتخاب Weighted Random از ۲۰ برتر + تنوع ساب‌نت + بک‌فیل
│   ├── telegram_bot.py      # ربات تلگرام (دکمه یکتا + ۳ حالت + بلاک کد یکپارچه)
│   └── webapi.py            # دریافت push ایجنت + تحویل HTTP + وضعیت
├── agent/iran_agent.py      # 🇮🇷 اسکریپت مستقل نود ایران (فقط cryptography + stdlib)
├── tools/check_config.py    # CLI Health Checker: PASS/FAIL + IPv4/IPv6 + RTT
└── scripts/
    ├── warpbot.service      # یونیت systemd سرور بات
    ├── iran-agent.service   # یونیت systemd نود ایران
    └── check_ipv6.sh        # بررسی IPv6 سرور
```

## ۳) دیتابیس (SQLite WAL)

| جدول | نقش |
|---|---|
| `warp_accounts` | استخر اکانت‌ها: کلیدها، `reserved` (۳ بایت خام + دسیمال)، v4/v6، وضعیت ready/consumed |
| `ep_staging` | نتایج اسکن/ایجنت (شیت پشتی Double Buffering) |
| `ep_active` | استخر فعال تحویل — فقط با تراکنش اتمی عوض می‌شود |
| `deliveries` | Rate-limit هر کاربر (`USER_HOURLY_LIMIT` در ساعت) |
| `meta` | زمان آخرین اسکن/swap برای نمایش و سلامت سرویس |

فرمول امتیازدهی (کمتر = بهتر): `Score = avg_rtt×0.6 + loss×10 + jitter×0.4`

## ۴) نصب روی سرور بات

```bash
cd /opt/warpbot
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env       # مقدارها را پر کنید
chmod 600 .env
cp scripts/warpbot.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now warpbot
```

* `TELEGRAM_BOT_TOKEN` را از @BotFather در `.env` بگذارید و `systemctl restart warpbot`.
* تست کامل خط لوله بدون تلگرام: `venv/bin/python run_bot.py --mode selftest`

## ۵) نود ایران (Push Agent — توصیه‌شده)

چون فیلترینگ اپراتورهای ایران فقط از داخل ایران قابل سنجش است:

```bash
# روی یک سرور/خط داخل ایران (حتی خانگی):
pip install cryptography
python3 iran_agent.py --url http://<IP-or-domain>:8899 \
                      --token <API_AGENT_TOKEN از .env سرور> \
                      --interval 600 --count 300
```

* هر ۱۰ دقیقه صدها کاندیدا از رنج‌های رسمی را با Handshake واقعی می‌سنجد و
  نتایج IPv4/IPv6 را با توکن به سرور پوش می‌کند.
* سرور نتایج را در staging می‌گذارد و با رسیدن به آستانه، اتمیک روی استخر فعال swap می‌کند.
* سرویس systemd آماده: `scripts/iran-agent.service` (با `agent.env`: `AGENT_API_URL`, `AGENT_TOKEN`).
* **حالت Standalone + Fallback:** اگر نود ایران ندارید، `ENDPOINT_SOURCES` را در `.env`
  به لیست‌های آنلاین اندپوینت بدهید؛ اسکنر آن‌ها را می‌خواند و قبل از پذیرش Re-verify می‌کند.

## ۶) بررسی IPv6 سرور

```bash
bash scripts/check_ipv6.sh
```

* اگر خروجی «GLOBAL» داد: `ENABLE_IPV6=auto` کافی است (اسکن v6 خودکار فعال می‌شود).
* اگر نه: `ENABLE_IPV6=no` بگذارید و استخر IPv6 را با ایجنت پر کنید؛ بات خودکار
  کانفیگ‌های v6 را از استخر v4 بک‌فیل می‌کند تا همیشه ۶ کانفیگ تحویل داده شود.

## ۷) حداقل نسخه v2rayNG و فرمت خروجی

فرمت URI (دقیقاً مطابق پارسر v2rayNG):

```
wireguard://<priv_url-encoded>@<host>:<port>
  ?address=<v4>/32,<v6>/128&reserved=<b1>,<b2>,<b3>&publickey=<peer_pub_url-encoded>
  &mtu=1280&wnoise=quic|random&wnoisecount=10-15&wnoisedelay=10-16&wpayloadsize=1-8
  #WARP-1-IPv4-64ms
```

* **IPv6 همیشه داخل `[]`** طبق RFC 3986 (پارسر v2rayNG).
* `dns` حذف شده؛ `MTU=1280` ثابت؛ `reserved` واقعی از `config.client_id` (هرگز `0,0,0`).
* الگوی نویز بین ۶ کانفیگ می‌چرخد (`quic`/`random` × `10-15` × `10-16` × `1-8`) تا پوشش
  اپراتورهای مختلف حداکثر شود.
* **نسخه کلاینت:** هر v2rayNG که `wireguard://` را ایمپورت کند (نسخه‌های ۱.۹ به بعد)
  لینک را می‌پذیرد؛ پارامترهای `wnoise*` در نسخه‌هایی که نویز WireGuard را پیاده کرده‌اند
  اعمال می‌شوند و در نسخه‌های قدیمی‌تر نادیده گرفته می‌شوند (کانفیگ همچنان به‌صورت
  WireGuard استاندارد کار می‌کند). (حد دقیق نسخه بسته به build شما متفاوت است — آخرین نسخه را بگیرید.)
* ایمپورت: کلیک روی بلاک کد → کپی → v2rayNG → ➕ → **Import config(s) from Clipboard**.

## ۸) ابزار تست سلامت (CLI)

```bash
venv/bin/python tools/check_config.py "wireguard://…"          # یک URI
venv/bin/python tools/check_config.py uris.txt                 # فایل چند URI
# خروجی:
# #1 [PASS] | IPv4 | WARP-1-IPv4-64ms | rtt=64ms jitter=3ms loss=0% verified=True
# RESULT: ✅ ALL PASS
```

تأیید کامل رمزنگاری می‌کند (decrypt پاسخ ۹۲ بایتی) — جواب جعلی/میان‌جی را رد می‌کند.

## ۹) نکات عملی مهم (از تست واقعی این استقرار)

1. **ثابت‌های پروتکل:** در پیاده‌سازی مرجع (wireguard-go / کرنل لینوکس)
   `CONSTRUCTION="Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"` و
   `IDENTIFIER="WireGuard v1 zx2c4 Jason@zx2c4.com"` است و «HMAC» در KDF یک **HMAC
   واقعی روی BLAKE2s** است — keyed-BLAKE2s ساده پکت را بی‌سروصدا دور می‌ریزد.
   پیاده‌سازی این مخزن با تست مقابل کرنل واقعی تأیید شده است.
2. **مسدودسازی دیتاسنتر:** در تست انجام‌شده، Cloudflare به هیچ اندپوینت WARP از
   دیتاسنتر هنگ‌کنگ (AS56971) پاسخ نداد (حتی با اکانت واقعی و reserved واقعی) —
   دقیقاً سناریویی که ایجنت ایران را ضروری می‌کند. اسکنر محلی همزمان به تلاش ادامه
   می‌دهد و به‌محض باز شدن مسیر، استخر را پر می‌کند.
3. **Rate limit رجیستر:** حدود ۱۵ رجیستر پشت‌سرهم از یک IP → HTTP 429 (Error 1015).
   ورکر با `REGISTER_JITTER_*` و `REGISTER_BACKOFF_*` خودکار مدیریت می‌کند؛ مقادیر
   جیتر را خیلی پایین نیاورید.
4. **امنیت:** `API_AGENT_TOKEN` را حتماً عوض کنید؛ اگر `API_USER_TOKEN` خالی می‌ماند
   `API_HOST=127.0.0.1` بگذارید تا API تحویل از بیرون باز نباشد؛ پرمیشن `.env` = 600.
5. **لاگ‌ها:** `journalctl -u warpbot -f` و فایل `logs/warpbot.log` (چرخشی ۱۰MB).
