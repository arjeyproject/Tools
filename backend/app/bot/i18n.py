from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "fa": {
        "home_title": "⚡ <b>AutoVless V4.0 — وایرگارد</b>",
        "home_panel_ok": "🟢 فعال و آپدیت",
        "home_panel_upd": "🟡 نیاز به آپدیت",
        "home_panel_none": "⚪ هنوز ساخته نشده",
        "home_panel_line": "🎛️ پنل شما: <b>{status}</b>",
        "home_pools": "🔵 همراه اول: <b>{mci}</b> | 🟡 ایرانسل: <b>{mtn}</b> | 🟢 مخابرات: <b>{mkh}</b>",
        "home_warp": "🛡️ رله WARP سالم: <b>{v4}</b> IPv4 • <b>{v6}</b> IPv6",
        "home_pick": "👇 گزینه مورد نظر را انتخاب کنید:",
        "mtproto_title": "✈️ <b>پروکسی پرسرعت تلگرام (MTProto) — AutoVless</b>",
        "mtproto_desc": "پروکسی‌های زیر همین الان زنده تست TCP شده‌اند و با ۱ کلیک مستقیم روی تلگرام وصل می‌شوند:",
        "banned": "🚫 دسترسی شما مسدود شده است.",
        "maintenance": "🛠️ ربات موقتاً در حال به‌روزرسانی است.",
        "turbo_title": "🚀 <b>ساخت پنل رایگان (VLESS + Trojan)</b>",
        "turbo_body": (
            "1️⃣ اگر اکانت کلودفلر نداری، اول ثبت‌نام کن.\n"
            "2️⃣ دکمه سبز <b>دریافت مستقیم توکن</b> را بزن.\n"
            "3️⃣ در کلودفلر روی <b>Continue to summary</b> و سپس <b>Create Token</b> بزن.\n"
            "4️⃣ توکن را کپی کن و <b>همینجا بفرست</b>.\n\n"
            "🔐 <i>پیام توکن بلافاصله پاک و رمزنگاری می‌شود. پنل به‌صورت پیش‌فرض بدون ProxyIP (مستقیم و پرسرعت) ساخته می‌شود.</i>"
        ),
        "btn_get_token": "🔑 دریافت مستقیم توکن کلودفلر",
        "btn_cf_signup": "🌐 ثبت‌نام رایگان کلودفلر",
        "btn_my_panel": "🎛️ ورود به پنل من",
        "btn_back": "🔙 بازگشت",
        "btn_home": "🔙 صفحه اول",
        "btn_cancel": "❌ انصراف",
        "bad_token": "⚠️ فرمت توکن نامعتبر است. توکن را بدون فاصله ارسال کنید:",
        "deploying": "⏳ <b>در حال دیپلوی V3.6 روی Cloudflare Pages و تست واقعی VLESS و Trojan...</b>",
        "deploy_fail": "❌ <b>دیپلوی ناموفق بود:</b>",
        "deploy_ok": "🎉 <b>پنل V3.6 ({engine}) آماده شد!</b>",
        "panel_empty": "🎛️ <b>پنل من</b>\n━━━━━━━━━━━━━━━━━━━━\nهنوز پنل رایگان نساخته‌اید. روی دکمه سبز زیر بزنید:",
        "btn_create_panel": "🚀 ساخت پنل رایگان (VLESS + Trojan)",
        "panel_title": "🎛️ <b>پنل اختصاصی من</b>",
        "panel_engine": "⚡ موتور: <b>{engine}</b>",
        "panel_domain": "🌐 دامنه: <code>{host}</code>",
        "panel_op": "📶 اپراتور: <b>{op}</b>",
        "panel_proxy_off": "🔀 ProxyIP: <b>⚪ خاموش (اتصال مستقیم و سریع)</b>",
        "panel_proxy_auto": "🔀 ProxyIP: <b>🟢 خودکار ({val})</b>",
        "panel_proxy_on": "🔀 ProxyIP: <b>🟢 فعال ({val})</b>",
        "panel_ver_ok": "📦 نسخه: <b>✅ آپدیت ({ver})</b>",
        "panel_ver_old": "📦 نسخه: <b>⚠️ نیاز به آپدیت — دکمه «آپدیت» را بزنید</b>",
        "panel_pick_op": "اپراتور خود را انتخاب کنید تا به کانفیگ‌های چندپورتی <b>VLESS • Trojan • XHTTP</b> (پورت‌های TLS و HTTP) دسترسی داشته باشید:",
        "op_mci": "🔵 همراه اول",
        "op_mtn": "🟡 ایرانسل",
        "op_mkh": "🟢 مخابرات",
        "btn_e2e": "🩺 تست پنل",
        "btn_updated": "✅ آپدیت هستید",
        "btn_update": "🔄 آپدیت کنید",
        "btn_proxy_menu": "🔀 تنظیمات ProxyIP ({st})",
        "btn_disconnect": "🗑️ حذف پنل",
        "btn_custom_dom": "🌐 دامنه اختصاصی",
        "btn_frag_sub": "🛡️ ساب فرگمنت (JSON)",
        "dom_title": "🌐 <b>اتصال دامنه اختصاصی (بالاترین سرعت)</b>",
        "dom_desc": "دامنه اختصاصی کلودفلر SNI شما را از <code>pages.dev</code> جدا می‌کند تا بدون نیاز به ECH یا فرگمنت، پینگ ۶۰ تا ۱۱۰ میلی‌ثانیه و حداکثر سرعت بگیرید.\n\nیک دامنه از اکانت کلودفلر خود انتخاب کنید یا زیردامنه دلخواه بفرستید (مثال: <code>cdn.domain.com</code>):",
        "dom_none": "هیچ دامنه فعالی در اکانت کلودفلر شما پیدا نشد. اگر دامنه دارید آن را در کلودفلر ثبت کنید یا نام زیردامنه آن را ارسال کنید:",
        "dom_ok": "✅ دامنه اختصاصی <code>{dom}</code> با موفقیت به پنل وصل و DNS آن تنظیم شد!\nحالا کانفیگ‌های شما مستقیم و با حداکثر سرعت بدون نیاز به ECH کار می‌کنند.",
        "dom_revert": "↩️ بازگشت به دامنه رایگان pages.dev",
        "st_on": "روشن",
        "st_off": "خاموش",
        "cfg_title": "🚀 <b>۸ کانفیگ VLESS (۴ پورت ۴۴۳ + ۴ پورت ۸۰) — {op}</b>",
        "cfg_proxy_line": "🔀 حالت ProxyIP: <b>{mode}</b>",
        "cfg_sub_title": "🔗 <b>لینک اشتراک خودکار (Auto-Sub):</b>",
        "cfg_note": "⚡ <i>۴ کانفیگ اول VLESS روی پورت ۴۴۳ (TLS/ECH) و ۴ کانفیگ دوم VLESS روی پورت ۸۰ (بدون TLS) با سریع‌ترین IPهای تمیز اپراتور شما ساخته شده‌اند.</i>",
        "btn_rotate_ips": "🔄 تعویض با ۴ IP جدید ({op})",
        "proxy_title": "🔀 <b>تنظیمات اختیاری ProxyIP</b>",
        "proxy_desc": (
            "در حالت پیش‌فرض <b>ProxyIP خاموش</b> است تا کانفیگ‌ها مستقیم، بدون اختلال و با بالاترین سرعت وصل شوند.\n"
            "فقط اگر برای سایت‌های پشت کلودفلر نیاز داشتید، از گزینه‌های زیر آن را روشن کنید:"
        ),
        "btn_proxy_disable": "⚪ خاموش کردن ProxyIP (پیشنهادی • مستقیم)",
        "btn_proxy_auto": "⚡ فعال‌سازی خودکار (سریع‌ترین ProxyIP تست‌شده)",
        "btn_proxy_custom": "✏️ وارد کردن ProxyIP اختصاصی",
        "proxy_list_lbl": "یا یکی از ProxyIPهای لیست زیر را انتخاب کنید:",
        "proxy_saved_off": "⚪ ProxyIP خاموش شد (حالت مستقیم فعال).",
        "proxy_saved_auto": "⚡ ProxyIP خودکار روی سریع‌ترین رله فعال شد!",
        "proxy_saved_val": "✅ ProxyIP روی {val} تنظیم و فعال شد.",
        "proxy_ask_custom": "✏️ آدرس ProxyIP اختصاصی خود را بفرستید (مثال: <code>1.2.3.4:443</code> یا <code>proxy.domain.com</code>):",
        "warp_title": "🛡️ <b>کانفیگ‌های WARP و WireGuard</b>",
        "warp_pick": "نسخه IP مورد نظر را انتخاب کنید:",
        "btn_warp_v6": "🌐 IPv6 (پرسرعت و ضد اختلال)",
        "btn_warp_dual": "⚡ Dual-Stack (IPv4 + IPv6)",
        "btn_warp_v4": "🌐 IPv4 (سازگار با همه خطوط)",
        "btn_warp_scan": "🔍 اسکن زنده اندپوینت‌های WARP",
        "warp_pick_os": "دستگاه خود را انتخاب کنید:",
        "btn_ios": "🍏 آیفون (iOS)",
        "btn_android": "🤖 اندروید (Android)",
        "btn_windows": "🪟 ویندوز (Windows)",
        "isp_title": "📶 <b>آی‌پی‌های تمیز بر اساس اپراتور</b>",
        "btn_get_6_op": "⚡ دریافت ۸ کانفیگ VLESS {op}",
        "apps_title": "📱 <b>اپلیکیشن‌های پیشنهادی:</b>",
        "guide_title": "📖 <b>راهنمای اتصال سریع</b>",
        "guide_body": (
            "1️⃣ <b>پنل VLESS + Trojan:</b>\n"
            "• کانفیگ‌های <b>#1 (Turbo-TLS)</b> و <b>#2 (AltPort)</b> برای پینگ سریع و پایدار در تمام برنامه‌ها هستند.\n"
            "• اگر ProxyIP خاموش باشد سرعت و پینگ بهترین حالت است؛ در صورت نیاز می‌توانید از دکمه ProxyIP آن را روشن کنید.\n"
            "• در تنظیمات v2rayNG گزینه <b>Enable Mux</b> را خاموش بگذارید.\n\n"
            "2️⃣ <b>کانفیگ WARP:</b>\n"
            "• لینک WARP را در <b>Hiddify</b> یا فایل <code>.conf</code> را در <b>AmneziaWG</b> وارد کنید."
        ),
        "support_title": "💬 <b>پشتیبانی</b>",
        "btn_direct_chat": "💬 چت مستقیم با پشتیبانی",
        "btn_send_ticket": "✉️ ارسال تیکت داخل ربات",
        "ticket_prompt": "✉️ پیام یا مشکل خود را بنویسید:",
        "ticket_sent": "✅ تیکت <b>#{id}</b> ثبت و به مدیریت ارسال شد.",
        "up_to_date_alert": "✅ پنل شما روی آخرین نسخه ({ver}) آپدیت و سالم است!",
        "disconnect_ok": "🗑️ پنل حذف شد.",
        "wg_home_title": "🛡️ <b>هاب وایرگارد — کانفیگ‌ساز رایگان</b>",
        "wg_home_body": (
            "کانفیگ‌های وایرگارد واقعی Cloudflare WARP با کلید اختصاصی برای شما ساخته می‌شود:\n"
            "• اندپوینت‌ها با <b>Handshake واقعی</b> تست می‌شوند (نه فقط پینگ)\n"
            "• قابلیت انتخاب <b>IPv4 / IPv6 / ترکیبی</b>\n"
            "• پروفایل‌های ضد اختلال (AmneziaWG / Noise)\n"
            "• خروجی کامل: لینک، QR و فایل .conf\n"
            "• سازگار با Hiddify، Streisand، v2rayNG، MahsaNG و AmneziaWG"
        ),
        "wg_pick": "👇 یک حالت را انتخاب کنید:",
        "btn_wg_quick": "⚡ کانفیگ فوری (همه حالت‌ها)",
        "btn_wg_v4": "🌐 IPv4",
        "btn_wg_v6": "🌐 IPv6",
        "btn_wg_dual": "⚡ ترکیبی (IPv4 + IPv6)",
        "btn_wg_dpi": "🎭 پروفایل ضد اختلال (DPI)",
        "btn_wg_top": "🏆 بهترین اندپوینت‌ها",
        "btn_wg_guide": "📖 آموزش اتصال وایرگارد",
        "wg_dpi_title": "🎭 <b>پروفایل‌های ضد اختلال (WarpScout)</b>",
        "wg_dpi_body": "اگر اپراتور شما ترافیک WireGuard را اختلال می‌دهد، یک پروفایل انتخاب کنید؛ بسته‌های جعلی (Junk) دقیقاً طبق معماری WarpScout به کانفیگ اضافه می‌شود:",
        "wg_profile_chosen": "پروفایل انتخابی",
        "wg_quick_done": "کانفیگ‌های فوری وایرگارد آماده شد!",
        "wg_quick_note": "سه کانفیگ کامل <b>IPv4</b>، <b>IPv6</b> و <b>ترکیبی</b> با همین کلید در پیام‌های بعدی ارسال می‌شود 👇",
        "wg_ready": "کانفیگ وایرگارد آماده است",
        "wg_scan_done": "اسکن زنده اندپوینت‌ها کامل شد",
        "wg_top_title": "🏆 بهترین اندپوینت‌های تست‌شده (Handshake واقعی)",
        "wg_top_empty": "هنوز اندپوینتی تست نشده. اول یک اسکن زنده اجرا کنید.",
        "wg_top_note": "اندپوینت‌های بالا با Handshake واقعی WireGuard تست شده‌اند و در بهترین حالت به‌صورت خودکار روی کانفیگ‌های جدید اعمال می‌شوند.",
        "wg_guide_title": "📖 <b>آموزش اتصال وایرگارد</b>",
        "wg_guide_body": (
            "1️⃣ <b>iOS:</b> برنامه Streisand یا Hiddify → دکمه + → اسکن QR یا Import از لینک.\n\n"
            "2️⃣ <b>Android:</b> v2rayNG / MahsaNG / Hiddify → لینک <code>wireguard://</code> را Import کنید؛ برای پروفایل‌های ضد اختلال از <b>AmneziaWG</b> استفاده کنید.\n\n"
            "3️⃣ <b>Windows:</b> فایل <code>.conf</code> را در AmneziaWG یا WireGuard الرسمی Import کنید.\n\n"
            "4️⃣ فایل <code>.conf</code> و QR کانفیگ در همین گفتگو ارسال می‌شود؛ فقط کافی است Download و سپس Import کنید.\n\n"
            "💡 اگر وصل شد ولی اینترنت نداشتید: پروفایل ضد اختلال (DPI) را عوض کنید یا یک اسکن زنده اجرا کنید تا اندپوینت سالم اپراتور شما پیدا شود."
        ),
    },
    "en": {
        "home_title": "⚡ <b>AutoVless V4.0 — WireGuard</b>",
        "home_panel_ok": "🟢 Active & Updated",
        "home_panel_upd": "🟡 Update Available",
        "home_panel_none": "⚪ Not Created Yet",
        "home_panel_line": "🎛️ Your Panel: <b>{status}</b>",
        "home_pools": "🔵 MCI: <b>{mci}</b> | 🟡 Irancell: <b>{mtn}</b> | 🟢 TCI: <b>{mkh}</b>",
        "home_warp": "🛡️ Healthy WARP Relays: <b>{v4}</b> IPv4 • <b>{v6}</b> IPv6",
        "home_pick": "👇 Choose an option below:",
        "mtproto_title": "✈️ <b>High-Speed Telegram MTProto Proxies — AutoVless</b>",
        "mtproto_desc": "Live TCP-tested Telegram proxies ready for 1-tap connect:",
        "banned": "🚫 Your access has been restricted.",
        "maintenance": "🛠️ The bot is temporarily under maintenance.",
        "turbo_title": "🚀 <b>Create Free Panel (VLESS + Trojan)</b>",
        "turbo_body": (
            "1️⃣ Sign up for a free Cloudflare account if you don't have one.\n"
            "2️⃣ Tap <b>Get Cloudflare Token</b> below (Pages & Workers permissions are pre-selected).\n"
            "3️⃣ Click <b>Continue to summary</b> → <b>Create Token</b>.\n"
            "4️⃣ Copy the token and <b>paste it here</b>.\n\n"
            "🔐 <i>Your token message is deleted & encrypted immediately. ProxyIP is OFF by default for max speed & stability.</i>"
        ),
        "btn_get_token": "🔑 Get Cloudflare Token",
        "btn_cf_signup": "🌐 Free Cloudflare Sign-up",
        "btn_my_panel": "🎛️ Open My Panel",
        "btn_back": "🔙 Back",
        "btn_home": "🔙 Main Menu",
        "btn_cancel": "❌ Cancel",
        "bad_token": "⚠️ Invalid token format. Please send the token without spaces:",
        "deploying": "⏳ <b>Deploying V3.6 to Cloudflare Pages & running live VLESS/Trojan tests...</b>",
        "deploy_fail": "❌ <b>Deployment failed:</b>",
        "deploy_ok": "🎉 <b>Panel V3.6 ({engine}) is ready!</b>",
        "panel_empty": "🎛️ <b>My Panel</b>\n━━━━━━━━━━━━━━━━━━━━\nYou haven't created a panel yet. Tap the button below:",
        "btn_create_panel": "🚀 Create Free Panel (VLESS + Trojan)",
        "panel_title": "🎛️ <b>My Private Panel</b>",
        "panel_engine": "⚡ Engine: <b>{engine}</b>",
        "panel_domain": "🌐 Domain: <code>{host}</code>",
        "panel_op": "📶 Operator: <b>{op}</b>",
        "panel_proxy_off": "🔀 ProxyIP: <b>⚪ OFF (Direct High-Speed)</b>",
        "panel_proxy_auto": "🔀 ProxyIP: <b>🟢 Auto ({val})</b>",
        "panel_proxy_on": "🔀 ProxyIP: <b>🟢 ON ({val})</b>",
        "panel_ver_ok": "📦 Version: <b>✅ Up to date ({ver})</b>",
        "panel_ver_old": "📦 Version: <b>⚠️ Update needed — tap Update</b>",
        "panel_pick_op": "Select your operator to get <b>4 VLESS Port 443 + 4 VLESS Port 80</b> configs:",
        "op_mci": "🔵 MCI",
        "op_mtn": "🟡 Irancell",
        "op_mkh": "🟢 TCI",
        "btn_e2e": "🩺 Health Test",
        "btn_updated": "✅ Up to Date",
        "btn_update": "🔄 Update Core",
        "btn_proxy_menu": "🔀 ProxyIP ({st})",
        "btn_disconnect": "🗑️ Delete Panel",
        "btn_custom_dom": "🌐 Custom Domain",
        "btn_frag_sub": "🛡️ Fragment Sub (JSON)",
        "dom_title": "🌐 <b>Bind Custom Domain (Max Speed)</b>",
        "dom_desc": "A Cloudflare custom domain replaces <code>pages.dev</code> SNI so all 6 configs run at full speed without ECH or Fragment.\n\nPick a domain from your Cloudflare account or type a subdomain (e.g. <code>cdn.domain.com</code>):",
        "dom_none": "No active domain found in your Cloudflare account. Add a domain to Cloudflare first, or send a subdomain:",
        "dom_ok": "✅ Custom domain <code>{dom}</code> bound & DNS configured!\nAll 6 configs now run in direct high-speed TLS mode.",
        "dom_revert": "↩️ Revert to free pages.dev",
        "st_on": "ON",
        "st_off": "OFF",
        "cfg_title": "🚀 <b>8 VLESS Configs (4×443 + 4×80) — {op}</b>",
        "cfg_proxy_line": "🔀 ProxyIP Mode: <b>{mode}</b>",
        "cfg_sub_title": "🔗 <b>Auto-Updating Subscription (Auto-Sub):</b>",
        "cfg_note": "⚡ <i>4 VLESS Port 443 (TLS/ECH) + 4 VLESS Port 80 (Non-TLS) configs built with top clean operator IPs.</i>",
        "btn_rotate_ips": "🔄 Rotate 4 Fresh IPs ({op})",
        "proxy_title": "🔀 <b>Optional ProxyIP Settings</b>",
        "proxy_desc": (
            "By default, <b>ProxyIP is OFF</b> so connections route directly through Cloudflare Edge without public-proxy lag.\n"
            "Enable it only if you need access to Cloudflare-hosted websites:"
        ),
        "btn_proxy_disable": "⚪ Turn OFF ProxyIP (Recommended • Direct)",
        "btn_proxy_auto": "⚡ Enable Auto ProxyIP (Fastest Live-Tested)",
        "btn_proxy_custom": "✏️ Enter Custom ProxyIP",
        "proxy_list_lbl": "Or pick a verified ProxyIP from the list below:",
        "proxy_saved_off": "⚪ ProxyIP disabled (Direct mode active).",
        "proxy_saved_auto": "⚡ Auto ProxyIP enabled with fastest relay!",
        "proxy_saved_val": "✅ ProxyIP set to {val}.",
        "proxy_ask_custom": "✏️ Send your custom ProxyIP (e.g. <code>1.2.3.4:443</code> or <code>proxy.domain.com</code>):",
        "warp_title": "🛡️ <b>WARP & WireGuard Configs</b>",
        "warp_pick": "Select IP version:",
        "btn_warp_v6": "🌐 IPv6 (Fast & Anti-DPI)",
        "btn_warp_dual": "⚡ Dual-Stack (IPv4 + IPv6)",
        "btn_warp_v4": "🌐 IPv4 (Universal)",
        "btn_warp_scan": "🔍 Live WARP Endpoint Scan",
        "warp_pick_os": "Select your device:",
        "btn_ios": "🍏 iPhone (iOS)",
        "btn_android": "🤖 Android",
        "btn_windows": "🪟 Windows",
        "isp_title": "📶 <b>Clean Edge IPs by Operator</b>",
        "btn_get_6_op": "⚡ Get 6 Configs ({op})",
        "apps_title": "📱 <b>Recommended Client Apps:</b>",
        "guide_title": "📖 <b>Quick Connection Guide</b>",
        "guide_body": (
            "1️⃣ <b>VLESS + Trojan Panel:</b>\n"
            "• Configs <b>#1 (Turbo-TLS)</b> and <b>#2 (AltPort)</b> provide instant ping and maximum speed on all clients.\n"
            "• Keep ProxyIP OFF for best stability; turn it ON only when needed.\n"
            "• In v2rayNG settings, keep <b>Enable Mux</b> turned OFF.\n\n"
            "2️⃣ <b>WARP Configs:</b>\n"
            "• Import the WARP link in <b>Hiddify</b> or the <code>.conf</code> file in <b>AmneziaWG</b>."
        ),
        "support_title": "💬 <b>Support</b>",
        "btn_direct_chat": "💬 Direct Chat with Support",
        "btn_send_ticket": "✉️ Submit Ticket",
        "ticket_prompt": "✉️ Write your message or issue:",
        "ticket_sent": "✅ Ticket <b>#{id}</b> submitted to admin.",
        "up_to_date_alert": "✅ Your panel is already on the latest version ({ver})!",
        "disconnect_ok": "🗑️ Panel deleted.",
        "wg_home_title": "🛡️ <b>WireGuard Hub — Free Config Maker</b>",
        "wg_home_body": (
            "Real Cloudflare WARP WireGuard configs with your own private key:\n"
            "• Endpoints are verified with a <b>real WireGuard handshake</b> (not just ping)\n"
            "• Choose <b>IPv4 / IPv6 / Dual-Stack</b>\n"
            "• Anti-DPI profiles (AmneziaWG / Noise)\n"
            "• Full output: link, QR and .conf file\n"
            "• Works with Hiddify, Streisand, v2rayNG, MahsaNG and AmneziaWG"
        ),
        "wg_pick": "👇 Pick a mode:",
        "btn_wg_quick": "⚡ Instant Config (all modes)",
        "btn_wg_v4": "🌐 IPv4",
        "btn_wg_v6": "🌐 IPv6",
        "btn_wg_dual": "⚡ Dual (IPv4 + IPv6)",
        "btn_wg_dpi": "🎭 Anti-DPI Profile",
        "btn_wg_top": "🏆 Best Endpoints",
        "btn_wg_guide": "📖 WireGuard Guide",
        "wg_dpi_title": "🎭 <b>Anti-DPI Profiles (WarpScout)</b>",
        "wg_dpi_body": "If your ISP throttles WireGuard, pick a profile; junk packets are added exactly per the WarpScout architecture:",
        "wg_profile_chosen": "Selected profile",
        "wg_quick_done": "Instant WireGuard configs are ready!",
        "wg_quick_note": "Three full configs — <b>IPv4</b>, <b>IPv6</b> and <b>Dual</b> — with the same key arrive in the next messages 👇",
        "wg_ready": "WireGuard config is ready",
        "wg_scan_done": "Live endpoint scan finished",
        "wg_top_title": "🏆 Best tested endpoints (real handshake)",
        "wg_top_empty": "No endpoint tested yet. Run a live scan first.",
        "wg_top_note": "The endpoints above passed a real WireGuard handshake and are auto-applied to new configs.",
        "wg_guide_title": "📖 <b>WireGuard Setup Guide</b>",
        "wg_guide_body": (
            "1️⃣ <b>iOS:</b> Streisand or Hiddify → + → Scan QR or import the link.\n\n"
            "2️⃣ <b>Android:</b> v2rayNG / MahsaNG / Hiddify → import the <code>wireguard://</code> link; for anti-DPI profiles use <b>AmneziaWG</b>.\n\n"
            "3️⃣ <b>Windows:</b> import the <code>.conf</code> file into AmneziaWG or official WireGuard.\n\n"
            "4️⃣ The <code>.conf</code> file and QR are sent right here — just download and import.\n\n"
            "💡 Connected but no internet? Switch the DPI profile or run a live scan to find a healthy endpoint for your ISP."
        ),
    },
}


def tr(lang: str, key: str, **kwargs) -> str:
    d = TEXTS.get(lang, TEXTS["fa"])
    raw = d.get(key, TEXTS["fa"].get(key, key))
    return raw.format(**kwargs) if kwargs else raw


def op_label(op: str, lang: str = "fa") -> str:
    return tr(lang, f"op_{op}") if op in ("mci", "mtn", "mkh") else op
