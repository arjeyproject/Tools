"""V4.1 Mini App UI — single-page, dark aurora-glass theme.

Mirrors the BOT menu exactly:
WireGuard maker (device -> IPv4/IPv6 -> link + .conf + fresh-IP), MTProto proxies,
clean operator IPs, YouTube downloader (MP4/MP3), apps, guide, support, language.
No QR, no Cloudflare panel, no admin section — removed for good.
"""

MINI_APP_HTML = r'''<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no">
<title>AutoVless V4.1</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/Vazirmatn-font-face.css">
<style>
:root{
  --bg0:#05070f; --bg1:#0a0f22;
  --card:rgba(255,255,255,.055); --card2:rgba(255,255,255,.085);
  --br:rgba(255,255,255,.10); --br2:rgba(255,255,255,.18);
  --txt:#eef2ff; --sub:#9aa7c7;
  --a1:#22d3ee; --a2:#818cf8; --a3:#c084fc;
  --ok:#34d399; --warn:#fbbf24; --bad:#f87171;
  --grad:linear-gradient(135deg,#22d3ee,#818cf8 55%,#c084fc);
  --r:20px;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{
  min-height:100vh; background:var(--bg0); color:var(--txt);
  font-family:Vazirmatn,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  font-size:15px; line-height:1.7; overflow-x:hidden;
  padding-bottom:env(safe-area-inset-bottom);
}
.aurora{position:fixed;inset:0;z-index:0;overflow:hidden;pointer-events:none}
.aurora i{position:absolute;border-radius:50%;filter:blur(70px);opacity:.32;animation:float 14s ease-in-out infinite}
.aurora i:nth-child(1){width:320px;height:320px;background:#0ea5e9;top:-90px;inset-inline-start:-80px}
.aurora i:nth-child(2){width:280px;height:280px;background:#7c3aed;top:32%;inset-inline-end:-90px;animation-delay:-5s}
.aurora i:nth-child(3){width:300px;height:300px;background:#2563eb;bottom:-110px;inset-inline-start:22%;animation-delay:-9s}
@keyframes float{0%,100%{transform:translateY(0) scale(1)}50%{transform:translateY(-26px) scale(1.06)}}
.wrap{position:relative;z-index:1;max-width:520px;margin:0 auto;padding:0 14px 34px}

.topbar{
  position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:10px;
  padding:12px 4px 10px;margin-bottom:6px;
  background:linear-gradient(180deg,rgba(5,7,15,.92),rgba(5,7,15,.65) 75%,transparent);
  backdrop-filter:blur(10px);
}
.iconbtn{
  width:38px;height:38px;border-radius:13px;border:1px solid var(--br);
  background:var(--card);color:var(--txt);font-size:17px;display:flex;align-items:center;justify-content:center;
  cursor:pointer;transition:.2s;
}
.iconbtn:active{transform:scale(.92)}
.brand{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.brand .logo{
  width:40px;height:40px;border-radius:14px;background:var(--grad);
  display:flex;align-items:center;justify-content:center;font-size:20px;
  box-shadow:0 6px 18px rgba(99,102,241,.45);
}
.brand h1{font-size:17px;margin:0;font-weight:800;letter-spacing:.3px}
.brand small{display:block;color:var(--sub);font-size:11px;font-weight:500;margin-top:-3px}
.langpill{
  border:1px solid var(--br);background:var(--card);color:var(--txt);
  border-radius:999px;padding:7px 14px;font-size:13px;font-weight:700;cursor:pointer;transition:.2s;
}
.langpill:active{transform:scale(.94)}

.view{display:none;animation:fadein .25s ease}
.view.on{display:block}
@keyframes fadein{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}

.hero{
  position:relative;border-radius:24px;padding:18px 16px;margin:8px 0 14px;
  background:linear-gradient(140deg,rgba(34,211,238,.14),rgba(129,140,248,.16) 55%,rgba(192,132,252,.14));
  border:1px solid var(--br2);overflow:hidden;
}
.hero::after{content:"";position:absolute;inset:0;background:radial-gradient(120px 60px at 85% 0%,rgba(255,255,255,.14),transparent)}
.hero h2{margin:0 0 4px;font-size:19px;font-weight:800}
.hero p{margin:0;color:var(--sub);font-size:13px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.chip{
  display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;
  background:rgba(5,10,25,.5);border:1px solid var(--br);border-radius:999px;padding:5px 12px;color:var(--txt);
}
.chip b{color:var(--a1)}
.chip.ok{border-color:rgba(52,211,153,.4);color:#c7f7e3}

.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:6px}
.fcard{
  border:1px solid var(--br);background:var(--card);border-radius:var(--r);
  padding:16px 14px;cursor:pointer;transition:.18s;position:relative;overflow:hidden;
}
.fcard:active{transform:scale(.965);background:var(--card2)}
.fcard .ic{font-size:26px;margin-bottom:8px}
.fcard .tt{font-weight:800;font-size:14.5px}
.fcard .ss{color:var(--sub);font-size:11.5px;margin-top:3px}
.fcard.wide{grid-column:1/-1;display:flex;align-items:center;gap:14px}
.fcard.wide .ic{margin:0;font-size:28px}
.fcard.accent{background:linear-gradient(135deg,rgba(34,211,238,.16),rgba(129,140,248,.18));border-color:var(--br2)}

.card{border:1px solid var(--br);background:var(--card);border-radius:var(--r);padding:16px;margin:12px 0}
.card h3{margin:0 0 10px;font-size:16px;font-weight:800}
.card .desc{color:var(--sub);font-size:13px}

.btn{
  display:flex;align-items:center;justify-content:center;gap:8px;width:100%;
  border:none;border-radius:16px;padding:14px 16px;font-family:inherit;font-size:15px;font-weight:800;
  cursor:pointer;transition:.18s;color:#061224;background:var(--grad);
  box-shadow:0 8px 22px rgba(99,102,241,.35);
}
.btn:active{transform:scale(.97)}
.btn.ghost{background:var(--card);color:var(--txt);border:1px solid var(--br);box-shadow:none}
.btn.green{background:linear-gradient(135deg,#34d399,#10b981);box-shadow:0 8px 22px rgba(16,185,129,.3)}
.btn.red{background:rgba(248,113,113,.14);color:#fecaca;border:1px solid rgba(248,113,113,.35);box-shadow:none}
.btn.sm{padding:9px 12px;font-size:13px;border-radius:12px;width:auto}
.btn[disabled]{opacity:.55;pointer-events:none}
.rowbtns{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px}

.sect{display:flex;align-items:center;justify-content:space-between;margin:16px 2px 8px}
.sect h3{margin:0;font-size:15.5px;font-weight:800}
.sect .act{color:var(--a1);font-size:12.5px;font-weight:700;cursor:pointer}

.row{
  display:flex;align-items:center;gap:10px;border:1px solid var(--br);background:var(--card);
  border-radius:16px;padding:11px 13px;margin-bottom:9px;
}
.row .mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;word-break:break-all;flex:1;min-width:0;direction:ltr;text-align:left}
.row .meta{color:var(--sub);font-size:11px;white-space:nowrap}
.row .grow{flex:1;min-width:0}
.row .tt{font-weight:700;font-size:13.5px}

.linkbox{
  background:rgba(3,7,18,.55);border:1px dashed var(--br2);border-radius:14px;
  padding:12px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px;color:#a5f3fc;
  word-break:break-all;direction:ltr;text-align:left;cursor:pointer;max-height:110px;overflow:auto;
}
.badges{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}
.steps{counter-reset:st;margin:8px 0 0;padding:0;list-style:none}
.steps li{
  counter-increment:st;display:flex;gap:11px;align-items:flex-start;margin-bottom:10px;color:var(--sub);font-size:13.5px;
}
.steps li::before{
  content:counter(st);flex:0 0 24px;height:24px;border-radius:8px;background:var(--grad);color:#061224;
  font-weight:800;font-size:13px;display:flex;align-items:center;justify-content:center;margin-top:2px;
}
.steps li b{color:var(--txt)}

.tabs{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin:10px 0}
.tab{
  border:1px solid var(--br);background:var(--card);border-radius:14px;padding:10px 6px;
  text-align:center;font-weight:700;font-size:13px;cursor:pointer;transition:.15s;color:var(--sub);
}
.tab.on{background:linear-gradient(135deg,rgba(34,211,238,.2),rgba(129,140,248,.22));color:var(--txt);border-color:var(--br2)}

.inp{
  width:100%;border:1px solid var(--br);background:rgba(3,7,18,.5);color:var(--txt);
  border-radius:14px;padding:13px 14px;font-family:inherit;font-size:14px;outline:none;transition:.2s;
}
.inp:focus{border-color:var(--a2)}
textarea.inp{min-height:96px;resize:vertical}
.mt8{margin-top:8px}.mt12{margin-top:12px}.mt16{margin-top:16px}
.sub{color:var(--sub);font-size:12.5px}

.spinner{position:fixed;inset:0;z-index:60;display:none;align-items:center;justify-content:center;background:rgba(3,6,14,.55);backdrop-filter:blur(4px)}
.spinner.on{display:flex}
.spin{width:44px;height:44px;border-radius:50%;border:3px solid rgba(255,255,255,.15);border-top-color:var(--a1);animation:sp 1s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.spinlabel{margin-top:12px;font-size:13px;color:var(--sub);text-align:center}

#toast{
  position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(30px);z-index:70;
  background:rgba(10,15,34,.95);border:1px solid var(--br2);color:var(--txt);
  padding:10px 18px;border-radius:14px;font-size:13.5px;font-weight:600;opacity:0;transition:.25s;max-width:86vw;text-align:center;
}
#toast.on{opacity:1;transform:translateX(-50%) translateY(0)}

.lockwrap{min-height:60vh;display:flex;align-items:center;justify-content:center;padding:20px 0}
.lockcard{width:100%;text-align:center;border:1px solid var(--br);background:var(--card);border-radius:24px;padding:28px 18px}
.lockcard .big{font-size:44px}
.lockcard p{color:var(--sub);font-size:13.5px}

.approw{display:flex;align-items:center;gap:12px}
.approw .ic{font-size:22px}
.center{text-align:center}
</style>
</head>
<body>
<div class="aurora"><i></i><i></i><i></i></div>
<div class="wrap">

  <div class="topbar">
    <button class="iconbtn" id="btnBack" style="display:none">‹</button>
    <div class="brand">
      <div class="logo">🛡️</div>
      <div>
        <h1>AutoVless</h1>
        <small data-i18n="tagline"></small>
      </div>
    </div>
    <button class="langpill" id="btnLang">EN</button>
  </div>

  <!-- not authenticated -->
  <div class="view" id="v-nauth">
    <div class="lockwrap"><div class="lockcard">
      <div class="big">🔒</div>
      <h3 data-i18n="nauth_t"></h3>
      <p data-i18n="nauth_b"></p>
    </div></div>
  </div>

  <!-- lock screen -->
  <div class="view" id="v-lock">
    <div class="lockwrap"><div class="lockcard">
      <div class="big">🔐</div>
      <h3 id="lockTitle"></h3>
      <p id="lockText"></p>
      <div class="mt12"><button class="btn green" id="btnJoin"></button></div>
      <div class="mt8"><button class="btn ghost" id="btnVerify"></button></div>
    </div></div>
  </div>

  <!-- HOME -->
  <div class="view" id="v-home">
    <div class="hero">
      <h2 data-i18n="hero_t"></h2>
      <p data-i18n="hero_s"></p>
      <div class="chips" id="heroChips"></div>
    </div>
    <div class="grid" id="homeGrid"></div>
  </div>

  <!-- WIREGUARD -->
  <div class="view" id="v-wg">
    <div id="wgStep1">
      <div class="card">
        <h3 data-i18n="wg_t"></h3>
        <p class="desc" data-i18n="wg_pick_device"></p>
        <div class="grid mt12" id="wgDevices"></div>
      </div>
    </div>
    <div id="wgStep2" style="display:none">
      <div class="card">
        <h3 id="wgDevTitle"></h3>
        <p class="desc" data-i18n="wg_pick_mode"></p>
        <div class="rowbtns mt12">
          <button class="btn" id="btnV4">🌐 IPv4</button>
          <button class="btn" id="btnV6">🌐 IPv6</button>
        </div>
        <div class="mt8"><button class="btn ghost sm" id="btnWgBack1">‹ </button></div>
      </div>
    </div>
    <div id="wgStep3" style="display:none"></div>
  </div>

  <!-- MTPROTO -->
  <div class="view" id="v-mt">
    <div class="card">
      <h3 data-i18n="mt_t"></h3>
      <p class="desc" data-i18n="mt_s"></p>
    </div>
    <div id="mtList"></div>
    <button class="btn ghost mt8" id="btnMtRefresh"></button>
  </div>

  <!-- IPS -->
  <div class="view" id="v-ips">
    <div class="card">
      <h3 data-i18n="ips_t"></h3>
      <p class="desc" data-i18n="ips_s"></p>
      <div class="tabs" id="opTabs"></div>
    </div>
    <div id="ipList"></div>
    <div id="ip6List"></div>
  </div>

  <!-- YOUTUBE -->
  <div class="view" id="v-yt">
    <div class="card">
      <h3 data-i18n="yt_t"></h3>
      <p class="desc" data-i18n="yt_s"></p>
      <input class="inp mt12" id="ytUrl" dir="ltr" placeholder="https://youtu.be/...">
      <button class="btn mt12" id="btnYtFetch">🔎 </button>
    </div>
    <div id="ytResult"></div>
  </div>

  <!-- APPS -->
  <div class="view" id="v-apps">
    <div class="card">
      <h3 data-i18n="apps_t"></h3>
      <div id="appsList" class="mt12"></div>
    </div>
  </div>

  <!-- GUIDE -->
  <div class="view" id="v-guide">
    <div class="card">
      <h3 data-i18n="gd_t"></h3>
      <ol class="steps" id="guideSteps"></ol>
      <p class="desc mt12" id="guideNote"></p>
    </div>
  </div>

  <!-- SUPPORT -->
  <div class="view" id="v-sup">
    <div class="card">
      <h3 data-i18n="sup_t"></h3>
      <p class="desc" data-i18n="sup_s"></p>
      <button class="btn green mt12" id="btnSupDirect"></button>
      <textarea class="inp mt12" id="supText"></textarea>
      <button class="btn mt8" id="btnSupSend">📩 </button>
    </div>
  </div>

</div>

<div class="spinner" id="spin"><div><div class="spin"></div><div class="spinlabel" id="spinLbl"></div></div></div>
<div id="toast"></div>

<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
try { if (tg) { tg.ready(); tg.expand(); } } catch(e) {}

const API = '/api/v4.1';
const state = { lang:'fa', data:null, view:'home', wg:{plat:null,mode:null,bundle:null}, op:'mci', yt:null };

const I18N = {
fa: {
  tagline:'مرکز ابزار ضدسانسور',
  hero_t:'⚡ همه ابزارها، یک‌جا',
  hero_s:'کانفیگ وایرگارد، پروکسی تلگرام، آی‌پی تمیز، دانلود یوتیوب و بیشتر — رایگان و خودکار.',
  hero_best:'بهترین رله', pool:'استخر سالم', ping:'پینگ',
  f_wg:'وایرگارد', f_wg_s:'ساخت کانفیگ رایگان',
  f_mt:'پروکسی تلگرام', f_mt_s:'MTProto آماده',
  f_ips:'آی‌پی تمیز', f_ips_s:'به تفکیک اپراتور',
  f_yt:'دانلودر یوتیوب', f_yt_s:'MP4 و MP3',
  f_apps:'برنامه‌ها', f_apps_s:'اپ‌های پیشنهادی',
  f_guide:'آموزش اتصال', f_guide_s:'۳ قدم ساده',
  f_sup:'پشتیبانی', f_sup_s:'تیکت و چت مستقیم',
  wg_t:'🛡️ کانفیگ‌ساز رایگان وایرگارد',
  wg_pick_device:'قدم ۱ — دستگاه خود را انتخاب کنید:',
  wg_pick_mode:'قدم ۲ — مدل آی‌پی را انتخاب کنید:',
  wg_d_android:'اندروید', wg_d_ios:'آیفون / آیپد', wg_d_windows:'ویندوز',
  wg_mode_v4:'مسیر اصلی، سازگار با اکثر اپراتورها',
  wg_mode_v6:'مسیر جایگزین، وقتی IPv4 کند است',
  wg_back:'تغییر دستگاه',
  wg_building:'در حال ساخت کانفیگ و انتخاب اندپوینت سالم...',
  wg_ready:'✅ کانفیگ آماده است',
  wg_endpoint:'اندپوینت سالم', wg_ac:'ضدسانسور فعال',
  wg_link_t:'🔗 لینک اتصال — برای کپی تپ کنید',
  wg_copy:'کپی لینک', wg_file:'دانلود فایل .conf', wg_fresh:'🔄 تعویض آی‌پی تمیز',
  wg_note:'فایل ضمیمه مخصوص AmneziaWG است (قوی‌ترین ضدسانسور). لینک را در v2rayNG / MahsaNG / Streisand ایمپورت کنید.',
  wg_guide1:'لینک را کپی کنید', wg_guide2:'در اپ بزنید «Import from Clipboard»', wg_guide3:'اتصال را روشن کنید',
  wg_another:'دستگاه یا حالت دیگر؟',
  mt_t:'✈️ پروکسی تلگرام (MTProto)', mt_s:'سریع‌ترین پروکسی‌های زنده تست‌شده:',
  mt_open:'اتصال', mt_copy:'کپی', mt_refresh:'🔄 تست و بروزرسانی زنده',
  mt_loading:'در حال تست زنده پروکسی‌ها...',
  ips_t:'📶 آی‌پی تمیز اپراتورها', ips_s:'سالم‌ترین IPهای کلودفلر به تفکیک اپراتور — کپی و در کانفیگ استفاده کنید.',
  ips_v6:'IPv6 اپراتور',
  yt_t:'🎬 دانلودر یوتیوب', yt_s:'لینک ویدیو را بفرستید و با کیفیت دلخواه MP4 (ویدیو) یا MP3 (صوت) دانلود کنید.',
  yt_fetch:'دریافت کیفیت‌ها', yt_need:'اول لینک یوتیوب را وارد کنید',
  yt_wait:'در حال دریافت اطلاعات ویدیو...', yt_dl_wait:'در حال آماده‌سازی فایل... (تا یک دقیقه)',
  yt_downloading:'دانلود شروع شد', yt_pick:'کیفیت مورد نظر را انتخاب کنید:',
  apps_t:'📱 برنامه‌های پیشنهادی',
  gd_t:'📖 آموزش اتصال (وایرگارد)',
  gd_note:'💡 وصل نشد؟ «تعویض آی‌پی تمیز» را بزنید تا کلید و اندپوینت تازه بگیرید. ضدسانسور و انتخاب اندپوینت سالم خودکار است.',
  sup_t:'💬 پشتیبانی', sup_s:'سؤال یا مشکل دارید؟ مستقیم پیام دهید یا تیکتی بفرستید.',
  sup_direct:'چت مستقیم', sup_send:'ارسال تیکت', sup_ph:'متن پیام...', sup_ok:'تیکت ارسال شد ✅',
  nauth_t:'باز شدن داخل تلگرام', nauth_b:'این مینی‌اپ فقط از داخل ربات تلگرام قابل استفاده است.',
  lock_verify:'بررسی / تایید', lock_join:'عضویت',
  copy_ok:'کپی شد ✅', err:'خطا',
  op_mci:'🔵 همراه اول', op_mtn:'🟡 ایرانسل', op_mkh:'🟢 مخابرات',
},
en: {
  tagline:'Anti-censorship toolkit',
  hero_t:'⚡ Every tool, one place',
  hero_s:'WireGuard configs, Telegram proxies, clean IPs, YouTube downloads — free & automatic.',
  hero_best:'Best relay', pool:'Healthy pool', ping:'ping',
  f_wg:'WireGuard', f_wg_s:'Free config maker',
  f_mt:'Telegram Proxy', f_mt_s:'Live MTProto',
  f_ips:'Clean IPs', f_ips_s:'By operator',
  f_yt:'YouTube Downloader', f_yt_s:'MP4 & MP3',
  f_apps:'Apps', f_apps_s:'Recommended clients',
  f_guide:'Guide', f_guide_s:'3 easy steps',
  f_sup:'Support', f_sup_s:'Ticket & direct chat',
  wg_t:'🛡️ Free WireGuard Config Maker',
  wg_pick_device:'Step 1 — select your device:',
  wg_pick_mode:'Step 2 — pick the IP mode:',
  wg_d_android:'Android', wg_d_ios:'iPhone / iPad', wg_d_windows:'Windows',
  wg_mode_v4:'Main path, works on most carriers',
  wg_mode_v6:'Alternative path, when IPv4 is slow',
  wg_back:'Change device',
  wg_building:'Building config & picking a healthy endpoint...',
  wg_ready:'✅ Config is ready',
  wg_endpoint:'Healthy endpoint', wg_ac:'Anti-censorship ON',
  wg_link_t:'🔗 Connection link — tap to copy',
  wg_copy:'Copy link', wg_file:'Download .conf file', wg_fresh:'🔄 Fresh clean IP',
  wg_note:'The attached file is for AmneziaWG (strongest anti-DPI). Import the link into v2rayNG / MahsaNG / Streisand.',
  wg_guide1:'Copy the link', wg_guide2:'Tap "Import from Clipboard" in the app', wg_guide3:'Turn the connection on',
  wg_another:'Other device or mode?',
  mt_t:'✈️ Telegram Proxy (MTProto)', mt_s:'Fastest live-tested proxies:',
  mt_open:'Connect', mt_copy:'Copy', mt_refresh:'🔄 Live test & refresh',
  mt_loading:'Live-testing proxies...',
  ips_t:'📶 Clean IPs by Operator', ips_s:'Healthiest Cloudflare IPs per operator — copy & use in configs.',
  ips_v6:'Operator IPv6',
  yt_t:'🎬 YouTube Downloader', yt_s:'Send a video link and download it as MP4 (video) or MP3 (audio).',
  yt_fetch:'Fetch qualities', yt_need:'Enter a YouTube link first',
  yt_wait:'Fetching video info...', yt_dl_wait:'Preparing file... (up to a minute)',
  yt_downloading:'Download started', yt_pick:'Pick a quality:',
  apps_t:'📱 Recommended Apps',
  gd_t:'📖 Connection Guide (WireGuard)',
  gd_note:'💡 Not connecting? Tap "Fresh clean IP" for a new key & endpoint. Anti-censorship & endpoint selection are automatic.',
  sup_t:'💬 Support', sup_s:'Questions or issues? Message us directly or open a ticket.',
  sup_direct:'Direct chat', sup_send:'Send ticket', sup_ph:'Your message...', sup_ok:'Ticket sent ✅',
  nauth_t:'Open inside Telegram', nauth_b:'This mini app can only be used from inside the Telegram bot.',
  lock_verify:'Verify', lock_join:'Join',
  copy_ok:'Copied ✅', err:'Error',
  op_mci:'🔵 MCI', op_mtn:'🟡 MTN Irancell', op_mkh:'🟢 TCI',
}
};

function t(k){ return (I18N[state.lang] && I18N[state.lang][k]) || I18N.fa[k] || k; }
function el(s){ return document.querySelector(s); }
function haptic(type){ try { if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(type||'light'); } catch(e) {} }
let toastTimer=null;
function toast(msg){ const x=el('#toast'); x.textContent=msg; x.classList.add('on'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>x.classList.remove('on'),2600); }
function busy(on,label){ const s=el('#spin'); el('#spinLbl').textContent=label||''; s.classList.toggle('on',!!on); }

async function api(path, method='GET', body=null){
  const headers = {'Content-Type':'application/json'};
  if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
  let res;
  try { res = await fetch(API + path, {method, headers, body: body?JSON.stringify(body):undefined}); }
  catch(e){ return {ok:false,error:'network'}; }
  const d = await res.json().catch(()=>({ok:false,error:'HTTP '+res.status}));
  if (!res.ok && !d.error) d.error = 'HTTP '+res.status;
  return d;
}

async function copyText(txt){
  try { await navigator.clipboard.writeText(txt); toast(t('copy_ok')); return; } catch(e){}
  const ta=document.createElement('textarea'); ta.value=txt; ta.style.position='fixed'; ta.style.opacity='0';
  document.body.appendChild(ta); ta.select();
  try{ document.execCommand('copy'); toast(t('copy_ok')); }catch(e){ toast('⚠️'); }
  ta.remove();
}

function applyLang(){
  document.documentElement.lang = state.lang;
  document.documentElement.dir = state.lang==='fa' ? 'rtl' : 'ltr';
  el('#btnLang').textContent = state.lang==='fa' ? 'EN' : 'فا';
  document.querySelectorAll('[data-i18n]').forEach(n=>{ n.textContent = t(n.getAttribute('data-i18n')); });
  el('#btnWgBack1').textContent = '‹ ' + t('wg_back');
  el('#btnYtFetch').textContent = '🔎 ' + t('yt_fetch');
  el('#btnMtRefresh').textContent = t('mt_refresh');
  el('#btnSupSend').textContent = '📩 ' + t('sup_send');
  el('#btnSupDirect').textContent = '💬 ' + t('sup_direct');
  el('#btnVerify').textContent = t('lock_verify');
  el('#supText').placeholder = t('sup_ph');
  renderHome();
  renderGuide();
  renderTabs();
  if (state.data && state.data.warp) renderHeroChips();
}

function show(name){
  document.querySelectorAll('.view').forEach(v=>v.classList.remove('on'));
  const v = el('#'+name); if (v) v.classList.add('on');
  state.view = name.replace('v-','');
  el('#btnBack').style.display = (name!=='v-home' && name!=='v-lock' && name!=='v-nauth') ? 'flex' : 'none';
  window.scrollTo({top:0,behavior:'smooth'});
}

/* ---------- home ---------- */
const FEATURES = [
  {id:'wg',  ic:'🛡️', wide:true, accent:true},
  {id:'mt',  ic:'✈️'},
  {id:'ips', ic:'📶'},
  {id:'yt',  ic:'🎬'},
  {id:'apps',ic:'📱'},
  {id:'guide',ic:'📖'},
  {id:'sup', ic:'💬'},
];
function renderHome(){
  const g = el('#homeGrid'); g.innerHTML='';
  FEATURES.forEach(f=>{
    const d=document.createElement('div');
    d.className='fcard'+(f.wide?' wide':'')+(f.accent?' accent':'');
    d.innerHTML = '<div class="ic">'+f.ic+'</div><div><div class="tt">'+t('f_'+f.id)+'</div><div class="ss">'+t('f_'+f.id+'_s')+'</div></div>';
    d.onclick=()=>{ haptic('medium'); openFeature(f.id); };
    g.appendChild(d);
  });
}
function openFeature(id){
  if(id==='wg'){ resetWg(); show('v-wg'); }
  else if(id==='mt'){ show('v-mt'); loadMtproto(false); }
  else if(id==='ips'){ show('v-ips'); renderTabs(); loadIps(); }
  else if(id==='yt'){ el('#ytResult').innerHTML=''; show('v-yt'); }
  else if(id==='apps'){ renderApps(); show('v-apps'); }
  else if(id==='guide'){ show('v-guide'); }
  else if(id==='sup'){ show('v-sup'); }
}
function renderHeroChips(){
  const w = state.data.warp||{};
  const p = w.ping ? Math.round(w.ping)+'ms' : '—';
  el('#heroChips').innerHTML =
    '<span class="chip ok">🟢 '+t('hero_best')+': <b>'+(w.ep4||'—')+'</b></span>' +
    '<span class="chip">⚡ '+t('ping')+': <b>'+p+'</b></span>' +
    '<span class="chip">📦 '+t('pool')+': <b>'+((w.v4_count||0)+(w.v6_count||0))+'</b></span>';
}

/* ---------- wireguard ---------- */
function resetWg(){
  state.wg={plat:null,mode:null,bundle:null};
  el('#wgStep1').style.display='block'; el('#wgStep2').style.display='none'; el('#wgStep3').style.display='none'; el('#wgStep3').innerHTML='';
  renderDevices();
}
function renderDevices(){
  const g=el('#wgDevices'); g.innerHTML='';
  [['android','🤖'],['ios','🍏'],['windows','🪟']].forEach(([p,ic])=>{
    const d=document.createElement('div');
    d.className='fcard accent';
    d.innerHTML='<div class="ic">'+ic+'</div><div class="tt">'+t('wg_d_'+p)+'</div>';
    d.onclick=()=>{ haptic('medium'); pickPlat(p); };
    g.appendChild(d);
  });
}
function pickPlat(p){
  state.wg.plat=p;
  el('#wgDevTitle').textContent = {'android':'🤖','ios':'🍏','windows':'🪟'}[p]+' '+t('wg_d_'+p);
  el('#wgStep1').style.display='none'; el('#wgStep2').style.display='block'; el('#wgStep3').style.display='none';
}
async function wgGenerate(mode){
  state.wg.mode=mode;
  busy(true, t('wg_building'));
  const d = await api('/warp/generate','POST',{ip_mode:mode, platform:state.wg.plat});
  busy(false);
  if(!d.ok){ toast('❌ '+(d.error||t('err'))); return; }
  haptic('success');
  state.wg.bundle=d;
  renderWgResult(d);
}
function renderWgResult(b){
  const st=el('#wgStep3');
  st.innerHTML =
    '<div class="card accent" style="border-color:var(--br2)">' +
      '<h3>'+t('wg_ready')+' — '+({ipv4:'🌐 IPv4',ipv6:'🌐 IPv6'}[state.wg.mode]||'')+'</h3>' +
      '<div class="badges">' +
        '<span class="chip ok">🎯 '+t('wg_endpoint')+': <b>'+(b.endpoint||'—')+'</b></span>' +
        '<span class="chip">⚡ '+(b.ping_ms?Math.round(b.ping_ms)+'ms':'—')+'</span>' +
        '<span class="chip ok">🛡️ '+t('wg_ac')+'</span>' +
      '</div>' +
      '<div class="sub">'+t('wg_link_t')+'</div>' +
      '<div class="linkbox mt8" id="wgLink">'+(b.wireguard_uri||'')+'</div>' +
      '<div class="rowbtns mt12">' +
        '<button class="btn" id="btnWgCopy">📋 '+t('wg_copy')+'</button>' +
        '<button class="btn ghost" id="btnWgFile">📄 '+t('wg_file')+'</button>' +
      '</div>' +
      '<div class="mt8"><button class="btn green" id="btnWgFresh">'+t('wg_fresh')+'</button></div>' +
      '<p class="desc mt12">'+t('wg_note')+'</p>' +
      '<ol class="steps"><li>'+t('wg_guide1')+'</li><li>'+t('wg_guide2')+'</li><li>'+t('wg_guide3')+'</li></ol>' +
      '<div class="mt12"><button class="btn ghost sm" id="btnWgAgain">'+t('wg_another')+'</button></div>' +
    '</div>';
  el('#wgStep2').style.display='none'; st.style.display='block';
  el('#wgLink').onclick=()=>copyText(b.wireguard_uri);
  el('#btnWgCopy').onclick=()=>copyText(b.wireguard_uri);
  el('#btnWgFile').onclick=()=>{
    const blob=new Blob([b.amnezia_conf||''],{type:'text/plain'});
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=b.amnezia_filename||'autovless-amnezia.conf';
    document.body.appendChild(a); a.click(); a.remove();
  };
  el('#btnWgFresh').onclick=()=>wgGenerate(state.wg.mode);
  el('#btnWgAgain').onclick=()=>resetWg();
}

/* ---------- mtproto ---------- */
async function loadMtproto(force){
  if(force) busy(true, t('mt_loading'));
  const d = await api('/mtproto'+(force?'?refresh=1':''));
  busy(false);
  const L=el('#mtList');
  if(!d.ok){ L.innerHTML='<div class="card sub">❌ '+(d.error||t('err'))+'</div>'; return; }
  L.innerHTML='';
  (d.proxies||[]).slice(0,8).forEach((p,i)=>{
    const ms = (p.ms!==undefined && p.ms!==null) ? Math.round(p.ms)+'ms' : '⚡';
    const r=document.createElement('div'); r.className='row';
    r.innerHTML='<div class="grow"><div class="tt">#'+(i+1)+'</div><div class="mono">'+(p.server||'')+':'+(p.port||'')+'</div></div>' +
      '<span class="chip">🟢 '+ms+'</span>';
    const b1=document.createElement('button'); b1.className='btn sm green'; b1.textContent=t('mt_open');
    b1.onclick=()=>{ haptic('medium'); if(p.web) window.open(p.web,'_blank'); };
    const b2=document.createElement('button'); b2.className='btn sm ghost'; b2.textContent=t('mt_copy');
    b2.onclick=()=>{ if(p.tg) copyText(p.tg); };
    r.appendChild(b1); r.appendChild(b2);
    L.appendChild(r);
  });
  if(!(d.proxies||[]).length) L.innerHTML='<div class="card sub">⚠️ —</div>';
}

/* ---------- ips ---------- */
const OPS=['mci','mtn','mkh'];
function renderTabs(){
  const box=el('#opTabs'); if(!box) return; box.innerHTML='';
  OPS.forEach(op=>{
    const d=document.createElement('div'); d.className='tab'+(state.op===op?' on':''); d.textContent=t('op_'+op);
    d.onclick=()=>{ haptic('light'); state.op=op; renderTabs(); loadIps(); };
    box.appendChild(d);
  });
}
async function loadIps(){
  const d = await api('/ips?op='+state.op);
  const L=el('#ipList'), L6=el('#ip6List');
  if(!d.ok){ L.innerHTML='<div class="card sub">❌ '+(d.error||t('err'))+'</div>'; return; }
  const mk=(ip,ms,colo)=>{
    const r=document.createElement('div'); r.className='row';
    r.innerHTML='<div class="mono">'+ip+'</div>' +
      '<span class="chip">🟢 '+(ms?Math.round(ms)+'ms':'⚡')+(colo?' · '+colo:'')+'</span>';
    const b=document.createElement('button'); b.className='btn sm ghost'; b.textContent=t('mt_copy');
    b.onclick=()=>copyText(ip);
    r.appendChild(b); return r;
  };
  L.innerHTML=''; L6.innerHTML='';
  (d.ips||[]).forEach(x=>L.appendChild(mk(x.ip, x.latency_ms, x.colo)));
  if((d.ipv6||[]).length){
    const h=document.createElement('div'); h.className='sect'; h.innerHTML='<h3>'+t('ips_v6')+'</h3>'; L6.appendChild(h);
    d.ipv6.forEach(x=>L6.appendChild(mk(x.ip||x, x.latency_ms, x.colo)));
  }
  if(!(d.ips||[]).length) L.innerHTML='<div class="card sub">⏳ —</div>';
}

/* ---------- youtube ---------- */
async function ytFetch(){
  const url = el('#ytUrl').value.trim();
  if(!url){ toast(t('yt_need')); return; }
  busy(true, t('yt_wait'));
  const d = await api('/yt/info','POST',{url});
  busy(false);
  const R=el('#ytResult');
  if(!d.ok){ R.innerHTML='<div class="card sub">❌ '+(d.error||t('err'))+'</div>'; return; }
  state.yt=d;
  let html='<div class="card"><h3>✅ '+escapeHtml(d.title)+'</h3>';
  const dur=d.duration||0;
  if(dur) html+='<p class="sub">⏱ '+Math.floor(dur/60)+':'+String(dur%60).padStart(2,'0')+'</p>';
  html+='<p class="desc">'+t('yt_pick')+'</p><div class="mt8">';
  d.choices.forEach(c=>{
    html+='<button class="btn ghost mt8" data-fid="'+c.id+'" data-kind="'+c.kind+'">'+(c.kind==='mp4'?'🎬':'🎵')+' '+c.label+'</button>';
  });
  html+='</div><p class="sub mt8">💡 '+t('yt_dl_wait')+'</p></div>';
  R.innerHTML=html;
  R.querySelectorAll('button[data-fid]').forEach(b=>{
    b.onclick=()=>ytGet(b.getAttribute('data-fid'), b.getAttribute('data-kind'), b);
  });
}
async function ytGet(fid, kind, btn){
  if(!state.yt) return;
  btn.disabled=true; const old=btn.textContent; btn.textContent='⏳ ...';
  try{
    const headers={};
    if(tg && tg.initData) headers['X-Telegram-Init-Data']=tg.initData;
    const res=await fetch(API+'/yt/file?jid='+encodeURIComponent(state.yt.job_id)+'&fid='+encodeURIComponent(fid),{headers});
    if(!res.ok){ let e='HTTP '+res.status; try{const j=await res.json(); e=j.error||e;}catch(_){} throw new Error(e); }
    const blob=await res.blob();
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=(state.yt.title||'video')+(kind==='mp3'?'.mp3':'.mp4');
    document.body.appendChild(a); a.click(); a.remove();
    toast('⬇️ '+t('yt_downloading'));
  }catch(e){
    toast('❌ '+e.message);
  }finally{
    btn.disabled=false; btn.textContent=old;
  }
}

/* ---------- apps / guide ---------- */
const APPS=[
  ['🔥','Hiddify (iOS / Android / Windows)','https://github.com/hiddify/hiddify-app/releases/latest'],
  ['🛡️','AmneziaWG (Anti-DPI)','https://github.com/amnezia-vpn/amneziawg-android/releases/latest'],
  ['🤖','v2rayNG (Android)','https://github.com/2dust/v2rayNG/releases/latest'],
  ['🍏','Streisand (iOS)','https://apps.apple.com/app/streisand/id6450534064'],
  ['🪟','v2rayN (Windows)','https://github.com/2dust/v2rayN/releases/latest'],
];
function renderApps(){
  const L=el('#appsList'); L.innerHTML='';
  APPS.forEach(([ic,name,url])=>{
    const a=document.createElement('a');
    a.className='row'; a.href=url; a.target='_blank'; a.style.textDecoration='none'; a.style.color='inherit';
    a.innerHTML='<div class="ic">'+ic+'</div><div class="tt">'+name+'</div>';
    L.appendChild(a);
  });
}
function renderGuide(){
  const g=el('#guideSteps'); if(!g) return;
  g.innerHTML='<li>'+t('wg_guide1')+'</li><li>'+t('wg_guide2')+'</li><li>'+t('wg_guide3')+'</li>';
  el('#guideNote').textContent=t('gd_note');
}

/* ---------- support ---------- */
async function sendTicket(){
  const txt=el('#supText').value.trim();
  if(!txt){ toast('⚠️'); return; }
  busy(true);
  const d=await api('/support/ticket','POST',{text:txt});
  busy(false);
  if(d.ok){ toast(t('sup_ok')+' #'+d.ticket_id); el('#supText').value=''; }
  else toast('❌ '+(d.error||t('err')));
}

/* ---------- locks ---------- */
function renderLock(d){
  el('#lockTitle').textContent = d.lock_type==='tg' ? '🔒 Telegram' : '🎬 YouTube';
  el('#lockText').textContent = d.lock_text || '';
  const j=el('#btnJoin');
  if(d.lock_url){ j.style.display='flex'; j.textContent='📢 '+t('lock_join'); j.onclick=()=>window.open(d.lock_url,'_blank'); }
  else j.style.display='none';
}

/* ---------- nav / lang / boot ---------- */
el('#btnBack').onclick=()=>{ haptic('light'); show('v-home'); };
el('#btnLang').onclick=async()=>{
  haptic('light');
  state.lang = state.lang==='fa'?'en':'fa';
  applyLang();
  if (state.data) await api('/lang','POST',{lang:state.lang});
};
el('#btnV4').onclick=()=>wgGenerate('ipv4');
el('#btnV6').onclick=()=>wgGenerate('ipv6');
el('#btnWgBack1').onclick=()=>{ el('#wgStep2').style.display='none'; el('#wgStep1').style.display='block'; };
el('#btnMtRefresh').onclick=()=>loadMtproto(true);
el('#btnYtFetch').onclick=()=>{ haptic('medium'); ytFetch(); };
el('#btnSupSend').onclick=()=>sendTicket();
el('#btnVerify').onclick=async()=>{
  busy(true);
  const d=await api('/lock/verify','POST',{});
  busy(false);
  if(d.ok && d.unlocked) bootstrap();
  else toast('⚠️');
};

function escapeHtml(s){ return String(s||'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m])); }

async function bootstrap(){
  const d = await api('/bootstrap');
  if(!d.ok){ toast(d.error||t('err')); return; }
  state.lang = d.lang==='en'?'en':'fa';
  applyLang();
  if(d.authenticated===false){ show('v-nauth'); return; }
  if(d.locked){ renderLock(d); show('v-lock'); return; }
  state.data=d;
  renderHeroChips();
  show('v-home');
}

bootstrap();
</script>
</body>
</html>
'''
