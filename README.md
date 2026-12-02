# 🚀 AutoVless — ربات تلگرام، مینی‌اپ و جعبه ابزار (Tools)

پنل کامل VPN + ربات تلگرام + مینی‌اپ iOS/Android/Web با **جعبه ابزار ۹ ابزاری حرفه‌ای** — همه در یک استک Docker.

> نسخه: V8.1 · پایتون 3.12 · aiogram 3 · FastAPI · PostgreSQL 16 · Redis 7

---

## ⚡ نصب با یک خط (One-Line Install)

روی سرور تازه اوبونتو/دبیان (کاربر روت) فقط این یک خط را اجرا کنید:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/arjeyproject/Tools/main/install.sh)
```

نصب‌کننده خودش: داکر + گیت را نصب می‌کند → ریپو را در `/root/Tools` می‌کلون → فایروال را باز می‌کند → `.env` را با کلیدهای تصادفی امن می‌سازد → واتچ‌داگ ۲۴/۷ را در کرون ثبت می‌کند → ربات و مینی‌اپ را build و اجرا می‌کند و در انتها health-check را نشان می‌دهد.

> اجرا/آپدیت بعدی هم یک خط: `bash /root/Tools/run.sh`

---

## ✨ قابلیت‌ها

| بخش | توضیح |
|---|---|
| 🤖 ربات تلگرام | پنل کاربری و ادمین کامل، چندزبانه (فارسی/انگلیسی)، قفل عضویت، آنتی‌اسپم |
| 📱 مینی‌اپ تلگرام | رابط وب کامل (روشن/تیره/خودکار)، احراز هویت با Telegram initData |
| 🧰 جعبه ابزار | ۹ ابزار فایل — تبدیل ۶۰+ فرمت، MP3، فشرده‌سازی، PDF، رمز، GIF، برش، اطلاعات فایل، PDF→عکس |
| 🛰 پروتکل‌ها | WARP / WireGuard / AmneziaWG / VLESS / Trojan / MASQUE با ساخت و توزیع خودکار |
| 🛡 کانفیگ‌ساز WG (V8.1) | یک لمس → انتخاب اپراتور → **۸ لینک `wireguard://` نویزدار** (۴×IPv4 + ۴×IPv6 — MTU ۱۲۸۰ ثابت، reserved واقعی، بدون dns، پارامترهای wnoise ضدDPI) برای v2rayNG/MahsaNG/Karing/Hiddify — اندپوینت‌ها از **استخر تمیز ایران** (۲۵×IPv4 + ۲۵×IPv6، مرتب بر اساس پینگ ساعتی) با اکانت واقعی استخر |
| 🇮🇷 گیت اسکن ایران | ایجنت داخل ایران (`warpbot/agent/iran_gate_agent.py`): هر روز **۲۵ آی‌پی تمیز IPv4 + ۲۵ IPv6** با هندشیک واقعی WireGuard اسکن و به استخر push می‌کند و **هر ساعت کل استخر را از ایران پینگ** می‌گیرد — خراب‌ها حذف، سالم‌ها دوباره بر اساس پینگ رتبه می‌شوند؛ سرور هم ساعتی کهنه‌ها (بدون تأیید ایران >۲۶ ساعت) را حذف و استخر را به ۲۵+۲۵ تریم می‌کند؛ حمل‌ونقل با HMAC امضا شده و توکن هرگز روی سیم نیست |
| ✈️ MTProto | پروکسی تلگرام + لیست آی‌پی تمیز اپراتورهای ایران |
| 🎬 یوتیوب | سرویس دانلود با yt-dlp و provider اختصاصی POT |
| 📸 اینستاگرام | دانلود پست/ریلز/IGTV و کروسل (چند رسانه‌ای) با کیفیت اصلی |
| 🧠 یادگیری اپراتور | دکمه‌های ✅/❌ زیر هر کانفیگ + انتخاب اپراتور (همراه اول/ایرانسل/رایتل/مخابرات) — اندپوینت‌های تأییدشدهٔ هر اپراتور برای کاربران بعدی همان اپراتور اولویت می‌گیرند؛ تزریق آی‌پی تمیز دلخواه با یک پیام |
| 📊 پنل ادمین | آمار زنده، اسکن اندپوینت WARP (IPv4/IPv6 با Handshake واقعی)، مدیریت کاربران |
| 🔐 امنیت | JWT + Fernet، RBAC، محافظت SSRF، Rate-limit، Healthcheck |
| ⏱ ۲۴/۷ | Watchdog کرون + Healthcheck داکر + ری‌استارت خودکار |

---

## 🧰 جعبه ابزار (۹ ابزار)

| # | ابزار | موتور |
|---|---|---|
| ۱ | 🔄 تبدیل فرمت فایل‌ها (۶۰+ فرمت صوت/ویدیو/عکس/سند) | FFmpeg · LibreOffice · Poppler · Pillow |
| ۲ | 🎬 ویدیو به MP3 (192k) | FFmpeg |
| ۳ | 🗜 فشرده‌سازی عکس (تا ~۹۰٪ کمتر) | Pillow |
| ۴ | 📄 عکس به PDF | Pillow / Img2PDF |
| ۵ | 🔐 تولید رمز امن (CSPRNG) | secrets |
| ۶ | 🌀 ساخت GIF از ویدیو (۲۰ ثانیه اول، ۱۰fps، 480px) | FFmpeg |
| ۷ | ✂️ برش ویدیو / صوت (۳۰ث تا ۵ دقیقه — بدون افت کیفیت) | FFmpeg `-c copy` |
| ۸ | 📊 اطلاعات فایل (مدت، رزولوشن، کدک، fps، بیت‌ریت) | ffprobe |
| ۹ | 🖼 PDF به عکس (صفحه اول → JPG باکیفیت) | pdftoppm |

همه ابزارها هم از **داخل چت ربات** و هم از **مینی‌اپ** در دسترس‌اند و کاملاً هماهنگ‌اند. فایل‌ها خصوصی‌اند و پس از ۴۵ دقیقه خودکار پاک می‌شوند.

---

## 🚀 اجرا و به‌روزرسانی

### ۱) اجرا — یک خط:

```bash
bash /root/Tools/run.sh
```

`run.sh` = `docker compose up -d --build` + نمایش وضعیت سرویس‌ها. لاگ زنده:

```bash
docker compose -f /root/Tools/docker-compose.yml logs -f telegram_bot
```

### ۲) نصب کامل‌تر (اختیاری)

فایروال، واتچ‌داگ کرون و راهنمای تعاملی `.env`:

```bash
sudo bash /root/Tools/install_full.sh
```

### ۳) همگام‌سازی سرور با گیت‌هاب (برای توسعه‌دهنده)

اگر کد را مستقیم روی سرور تغییر دادید، با یک خط به هر دو ریپو (panelcf + Tools) پوش کنید:

```bash
bash /root/panelcf/scripts/sync_github.sh "توضیح تغییر"
```

---

## ⚙️ متغیرهای محیطی (`.env`)

| متغیر | توضیح | نمونه |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | توکن ربات از [@BotFather](https://t.me/BotFather) | `1234567890:AA...` |
| `OWNER_TELEGRAM_IDS` | آیدی عددی ادمین‌ها (لیست JSON) | `[123456789]` |
| `ENCRYPTION_MASTER_KEY` | کلید رمزنگاری — `openssl rand -hex 24` | ۴۸ کاراکتر hex |
| `JWT_SECRET_KEY` | کلید JWT — `openssl rand -hex 24` | ۴۸ کاراکتر hex |
| `WEBAPP_URL` | آدرس HTTPS مینی‌اپ (پورت ۸۰۸۸) | `https://app.example.site` |
| `SUPPORT_USERNAME` | یوزرنیم پشتیبانی (اختیاری، بدون @) | `my_support` |

⚠️ **هرگز فایل `.env` واقعی را کامیت نکنید** — در `.gitignore` مستثنا شده است.

---

## 🐳 سرویس‌های Docker Compose

| سرویس | نقش | پورت |
|---|---|---|
| `telegram_bot` | ربات + مینی‌اپ (uvicorn داخلی 8080) | `8088 → 8080` |
| `backend_api` | API FastAPI | `127.0.0.1:8000` |
| `postgres` | دیتابیس (آله‌مبیک مایگریشن) | داخلی |
| `redis` | کش و صف | داخلی |
| `yt_pot` | ارائه‌دهنده POT برای یوتیوب | داخلی |

Healthcheck ربات: `http://127.0.0.1:8088/health`

---

## 📂 ساختار پروژه

```
Tools/
├── install.sh            ← نصب تک‌خطی (docker + clone + .env + watchdog + run)
├── run.sh                ← اجرای تک‌خطی
├── install_full.sh       ← نصب کامل (فایروال + واتچ‌داگ)
├── docker-compose.yml    ← استک کامل
├── .env.example          ← قالب تنظیمات (بدون سکرت)
├── backend/
│   ├── Dockerfile        ← FFmpeg + LibreOffice + Poppler + فونت وزیر + Warpscout
│   ├── requirements.txt
│   ├── alembic.ini · pyproject.toml
│   ├── tests/            ← تست‌های ranking/pool و security/auth
│   └── app/
│       ├── main.py       ← FastAPI
│       ├── api/          ← روت‌ها و وابستگی‌ها
│       ├── bot/          ← ربات aiogram + جعبه ابزار + مینی‌اپ
│       │   ├── bot.py    ← هسته ربات (هندلرها، FSM، پنل)
│       │   ├── toolbox.py← موتور ۹ ابزار (FFmpeg/LibreOffice/Pillow/Poppler)
│       │   ├── webapp.py ← API مینی‌اپ (initData auth، آپلود/دانلود)
│       │   ├── webapp_ui.py ← UI مینی‌اپ (HTML/CSS/JS تعبیه‌شده)
│       │   ├── localization/ (fa.json · en.json)
│       │   └── ...       ← awg/warp/vless/trojan managers، yt، ig، scanners
│       ├── core/         ← config · logging · enums
│       ├── database/     ← models · session · migrations
│       ├── protocols/    ← warp · wireguard · vless · trojan · masque
│       ├── security/     ← crypto · jwt · rbac · ssrf · rate-limit · telegram_auth
│       ├── scanners/ · ranking/ · pool/ · services/ · workers/
│       └── cloudflare/   ← کلاینت CF
├── docs/                 ← ARCHITECTURE.md · SECURITY.md
├── infrastructure/       ← nginx · monitoring
└── scripts/              ← backup_db.sh · restore_db.sh · sync_github.sh
```

---

## 🔍 نکات عملیاتی

- **آپدیت:** `cd /root/Tools && git pull && bash run.sh`
- **بکاپ دیتابیس:** `bash scripts/backup_db.sh` (بازیابی: `restore_db.sh`)
- **فایل‌های جعبه ابزار:** در volume `./data` نگهداری و پس از ۴۵ دقیقه پاک می‌شوند.
- **حد حجم:** ربات ۲۰MB (محدودیت تلگرام) — مینی‌اپ تا ۹۵MB با لینک دانلود مستقیم.
- **مینی‌اپ:** برای HTTPS، دامنه خود را روی این کانتینر (پورت ۸۰۸۸) تنظیم کنید؛ آدرس را در `.env` (`WEBAPP_URL`) بگذارید. ربات هنگام تحویل فایل‌های بزرگ لینک مینی‌اپ را می‌دهد.
- **سینک گیت‌هاب:** سرور = منبع حقیقت؛ `scripts/sync_github.sh` روی همین سرور هر دو ریپو را به‌روز نگه می‌دارد.

## 📚 مستندات بیشتر

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — معماری کامل سیستم
- [docs/SECURITY.md](docs/SECURITY.md) — مدل امنیتی و رمزنگاری

## 📄 لایسنس

استفاده شخصی/داخلی — بدون تضمین. ساخته‌شده با ❤️ برای جامعه فیلترشکن ایران.
