"""V4.1.1 Mini App UI — iOS-style minimal theme.

Mirrors the BOT menu exactly:
WireGuard maker (device -> IPv4/IPv6 -> link + .conf + fresh-IP), MTProto proxies,
clean operator IPs, YouTube downloader (MP4/MP3), apps, guide, support, language.
No QR, no Cloudflare panel, no admin section — removed for good.

Design: iPhone minimal — system fonts, iOS system palette, frosted-glass bars,
grouped rounded lists, segmented controls, bottom tab bar, light/dark/auto theme.
"""

MINI_APP_HTML = r'''<!DOCTYPE html>
<html lang="fa" dir="rtl" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no">
<title>AutoVless</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/Vazirmatn-font-face.css">
<style>
:root{
  --bg:#F2F2F7; --card:#FFFFFF; --card2:#F7F7FA; --fill:#EFEFF4;
  --sep:rgba(60,60,67,.14); --txt:#111114; --sub:#6C6C70;
  --acc:#007AFF; --ok:#34C759; --warn:#FF9500; --bad:#FF3B30;
  --bar:rgba(246,246,249,.84);
  --shadow:0 8px 24px rgba(20,24,40,.07);
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
html[data-theme="dark"]{
  --bg:#000000; --card:#1C1C1E; --card2:#2C2C2E; --fill:#2C2C2E;
  --sep:rgba(84,84,88,.42); --txt:#F2F2F7; --sub:#98989F;
  --bar:rgba(17,17,19,.82);
  --shadow:0 10px 26px rgba(0,0,0,.55);
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{
  min-height:100vh; background:var(--bg); color:var(--txt);
  font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",Vazirmatn,"Segoe UI",Roboto,sans-serif;
  font-size:15px; line-height:1.65; overflow-x:hidden;
  transition:background .25s,color .25s;
  padding-bottom:calc(72px + env(safe-area-inset-bottom));
}
.wrap{max-width:480px;margin:0 auto;padding:0 14px}

/* ---------- top bar (frosted) ---------- */
.topbar{
  position:sticky;top:0;z-index:40;display:flex;align-items:center;gap:10px;
  padding:calc(env(safe-area-inset-top) + 10px) 4px 10px;
  background:var(--bar);backdrop-filter:blur(20px) saturate(180%);
  -webkit-backdrop-filter:blur(20px) saturate(180%);
  border-bottom:1px solid var(--sep);margin:0 -14px 14px;padding-inline:16px;
}
.iconbtn{
  width:36px;height:36px;border-radius:12px;border:1px solid var(--sep);
  background:var(--card);color:var(--txt);font-size:16px;font-weight:800;
  display:flex;align-items:center;justify-content:center;cursor:pointer;transition:.15s;
  -webkit-user-select:none;user-select:none;
}
.iconbtn:active{transform:scale(.9)}
.brand{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.brand .logo{
  width:38px;height:38px;border-radius:11px;color:#fff;font-size:19px;
  background:linear-gradient(135deg,#0A84FF,#0055D4);
  display:flex;align-items:center;justify-content:center;
  box-shadow:0 6px 16px rgba(10,95,255,.35);
}
.brand h1{font-size:17px;margin:0;font-weight:800;letter-spacing:.2px}
.brand small{display:block;color:var(--sub);font-size:11px;margin-top:-3px}

/* ---------- views ---------- */
.view{display:none}
.view.on{display:block;animation:push .26s cubic-bezier(.25,.8,.35,1)}
@keyframes push{from{opacity:0;transform:translateX(14px)}to{opacity:1;transform:none}}
html[dir="ltr"] .view.on{animation-name:pushl}
@keyframes pushl{from{opacity:0;transform:translateX(-14px)}to{opacity:1;transform:none}}

/* ---------- hero ---------- */
.hero{
  border-radius:22px;padding:18px 16px;color:#fff;
  background:linear-gradient(140deg,#0A84FF 0%,#0062DE 60%,#0044AA 100%);
  box-shadow:0 14px 30px rgba(10,90,255,.32);margin-bottom:16px;
}
.hero h2{margin:0 0 4px;font-size:19px;font-weight:800}
.hero p{margin:0;font-size:13px;opacity:.88}
.chips{display:flex;flex-wrap:wrap;gap:7px;margin-top:12px}
.chip{
  display:inline-flex;align-items:center;gap:5px;font-size:11.5px;font-weight:700;
  background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.26);
  border-radius:999px;padding:5px 11px;color:#fff;
}
.chip b{font-weight:800}
.chip.dark{background:var(--fill);border-color:var(--sep);color:var(--txt)}
.chip.dark b{color:var(--acc)}

/* skeleton shimmer */
.sk{position:relative;overflow:hidden;background:rgba(255,255,255,.18);border-radius:999px;height:26px;flex:1 1 40%}
.sk::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.35),transparent);animation:sh 1.2s infinite}
@keyframes sh{from{transform:translateX(-100%)}to{transform:translateX(100%)}}

/* ---------- feature tiles ---------- */
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.tile{
  background:var(--card);border:1px solid var(--sep);border-radius:20px;padding:16px 14px;
  cursor:pointer;box-shadow:var(--shadow);transition:.15s;-webkit-user-select:none;user-select:none;
}
.tile:active{transform:scale(.955)}
.tile.wide{grid-column:1/-1;display:flex;align-items:center;gap:14px}
.tile.wide .ico{margin-bottom:0}
.tile .ico{
  width:44px;height:44px;border-radius:13px;font-size:21px;color:#fff;
  display:flex;align-items:center;justify-content:center;margin-bottom:10px;
}
.tile .tt{font-weight:800;font-size:14.5px}
.tile .ss{color:var(--sub);font-size:11.5px;margin-top:2px}
.g-blue{background:linear-gradient(135deg,#0A84FF,#0055D4)}
.g-cyan{background:linear-gradient(135deg,#32ADE6,#0A84FF)}
.g-indigo{background:linear-gradient(135deg,#5E5CE6,#3634A3)}
.g-green{background:linear-gradient(135deg,#30D158,#1E9E46)}
.g-red{background:linear-gradient(135deg,#FF453A,#C9302B)}
.g-purple{background:linear-gradient(135deg,#BF5AF2,#8E44AD)}
.g-orange{background:linear-gradient(135deg,#FF9F0A,#D97B06)}
.g-teal{background:linear-gradient(135deg,#64D2FF,#0A84FF)}

/* ---------- cards & sections ---------- */
.card{
  background:var(--card);border:1px solid var(--sep);border-radius:18px;
  padding:16px;box-shadow:var(--shadow);margin-bottom:14px;
}
.card h3{margin:0 0 8px;font-size:16px;font-weight:800}
.sect{display:flex;align-items:center;justify-content:space-between;margin:4px 2px 10px}
.sect h3{margin:0;font-size:16px;font-weight:800}
.desc{color:var(--sub);font-size:13px;margin:0}
.sub{color:var(--sub);font-size:12.5px}
.mt8{margin-top:8px}.mt12{margin-top:12px}.mt16{margin-top:16px}

/* ---------- grouped list (iOS inset) ---------- */
.glist{
  background:var(--card);border:1px solid var(--sep);border-radius:18px;
  overflow:hidden;box-shadow:var(--shadow);
}
.grow{display:flex;align-items:center;gap:12px;padding:13px 14px;position:relative;cursor:pointer;transition:.12s;width:100%;background:none;border:none;font-family:inherit;color:var(--txt);text-align:start;font-size:14.5px}
a.grow{text-decoration:none}
.grow:active{background:var(--fill)}
.grow + .grow::before{content:"";position:absolute;top:0;inset-inline-start:58px;inset-inline-end:0;height:1px;background:var(--sep)}
.gico{width:34px;height:34px;border-radius:10px;display:flex;align-items:center;justify-content:center;font-size:17px;flex:0 0 34px;color:#fff}
.gg{background:var(--fill);color:var(--txt)}
.grow .gtt{flex:1;min-width:0}
.grow .gtt b{display:block;font-weight:700}
.grow .gtt span{display:block;color:var(--sub);font-size:11.5px;margin-top:1px}
.chev{color:var(--sub);font-size:15px}

/* ---------- buttons ---------- */
.btn{
  display:flex;align-items:center;justify-content:center;gap:7px;width:100%;
  border:none;border-radius:14px;padding:13px 16px;font-family:inherit;font-size:15px;font-weight:800;
  cursor:pointer;transition:.15s;color:#fff;background:var(--acc);
  -webkit-user-select:none;user-select:none;
}
.btn:active{transform:scale(.97);opacity:.85}
.btn.tinted{background:rgba(0,122,255,.12);color:var(--acc)}
html[data-theme="dark"] .btn.tinted{background:rgba(10,132,255,.22)}
.btn.green{background:var(--ok)}
.btn.gray{background:var(--fill);color:var(--txt)}
.btn.sm{padding:8px 12px;font-size:12.5px;border-radius:11px;width:auto}
.btn[disabled]{opacity:.5;pointer-events:none}
.rowbtns{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px}

/* ---------- segmented control ---------- */
.seg{display:grid;grid-auto-flow:column;gap:4px;background:var(--fill);border-radius:12px;padding:3px;margin:12px 0 4px}
.seg > div{
  padding:8px 8px;text-align:center;border-radius:10px;font-weight:700;font-size:13px;
  color:var(--sub);cursor:pointer;transition:.15s;-webkit-user-select:none;user-select:none;
}
.seg > div.on{background:var(--card);color:var(--txt);box-shadow:0 2px 8px rgba(0,0,0,.14)}

/* ---------- rows (lists) ---------- */
.row{
  display:flex;align-items:center;gap:10px;border:1px solid var(--sep);background:var(--card);
  border-radius:16px;padding:11px 13px;margin-bottom:9px;box-shadow:var(--shadow);
}
.row .mono{font-family:var(--mono);font-size:12.5px;word-break:break-all;flex:1;min-width:0;direction:ltr;text-align:left}
.row .grow{flex:1;min-width:0}
.row .tt{font-weight:700;font-size:13.5px}
.row .ic{font-size:20px;width:30px;text-align:center}
.bar{height:4px;border-radius:2px;background:var(--sep);width:52px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:2px;background:var(--ok)}

/* ---------- WG flow ---------- */
.stephead{display:flex;align-items:center;gap:10px;margin:4px 2px 12px}
.stephead .dots{display:flex;gap:5px}
.stephead .dots i{width:7px;height:7px;border-radius:50%;background:var(--sep)}
.stephead .dots i.on{background:var(--acc);width:20px;border-radius:4px}
.stephead .lbl{color:var(--sub);font-size:12.5px;font-weight:700}
.optcard{
  display:flex;align-items:center;gap:12px;padding:14px;border:1.5px solid var(--sep);
  border-radius:16px;background:var(--card);margin-bottom:10px;cursor:pointer;transition:.15s;
}
.optcard:active{transform:scale(.97)}
.optcard .ot{flex:1}
.optcard .ot b{display:block;font-size:15px}
.optcard .ot span{color:var(--sub);font-size:12px}
.optcard .badge{font-size:11px;font-weight:800;color:var(--acc);background:rgba(0,122,255,.1);border-radius:8px;padding:4px 9px}
.linkbox{
  background:var(--card2);border:1px solid var(--sep);border-radius:14px;
  padding:12px;font-family:var(--mono);font-size:11.5px;color:var(--acc);
  word-break:break-all;direction:ltr;text-align:left;cursor:pointer;max-height:110px;overflow:auto;
}
html[data-theme="dark"] .linkbox{background:#0F0F12}
.badges{display:flex;flex-wrap:wrap;gap:7px;margin:10px 0}
.steps{counter-reset:st;margin:10px 0 0;padding:0;list-style:none}
.steps li{counter-increment:st;display:flex;gap:11px;align-items:flex-start;margin-bottom:10px;color:var(--sub);font-size:13.5px}
.steps li::before{
  content:counter(st);flex:0 0 24px;height:24px;border-radius:8px;background:rgba(0,122,255,.12);color:var(--acc);
  font-weight:800;font-size:13px;display:flex;align-items:center;justify-content:center;margin-top:2px;
}
.okring{
  width:62px;height:62px;border-radius:50%;color:#fff;font-size:28px;
  background:linear-gradient(135deg,#30D158,#1E9E46);display:flex;align-items:center;justify-content:center;
  margin:2px auto 10px;animation:pop .5s cubic-bezier(.2,1.5,.4,1);
  box-shadow:0 10px 24px rgba(48,209,88,.4);
}
@keyframes pop{0%{transform:scale(.25);opacity:0}100%{transform:scale(1);opacity:1}}

/* ---------- youtube ---------- */
.qrow{
  display:flex;align-items:center;gap:12px;padding:12px 14px;border:1.5px solid var(--sep);
  border-radius:15px;background:var(--card);margin-bottom:9px;cursor:pointer;transition:.15s;
}
.qrow:active{transform:scale(.98)}
.qrow.sel{border-color:var(--acc);background:rgba(0,122,255,.07)}
.qrow .qt{flex:1;min-width:0}
.qrow .qt b{display:block;font-size:14px}
.qrow .qt span{color:var(--sub);font-size:11.5px}
.qradio{width:22px;height:22px;border-radius:50%;border:2px solid var(--sep);flex:0 0 22px;position:relative}
.qrow.sel .qradio{border-color:var(--acc)}
.qrow.sel .qradio::after{content:"";position:absolute;inset:4px;border-radius:50%;background:var(--acc)}

/* ---------- inputs ---------- */
.inp{
  width:100%;border:1.5px solid transparent;background:var(--fill);color:var(--txt);
  border-radius:13px;padding:12px 14px;font-family:inherit;font-size:14px;outline:none;transition:.2s;
}
.inp:focus{border-color:var(--acc)}
textarea.inp{min-height:96px;resize:vertical}

/* ---------- tab bar ---------- */
.tabbar{
  position:fixed;bottom:0;left:0;right:0;z-index:50;
  background:var(--bar);backdrop-filter:blur(20px) saturate(180%);
  -webkit-backdrop-filter:blur(20px) saturate(180%);
  border-top:1px solid var(--sep);
  padding:6px 8px calc(env(safe-area-inset-bottom) + 6px);
  display:grid;grid-template-columns:repeat(4,1fr);
}
.tabbar .tab{
  display:flex;flex-direction:column;align-items:center;gap:2px;cursor:pointer;
  color:var(--sub);font-size:10.5px;font-weight:700;padding:5px 0;border-radius:12px;
  -webkit-user-select:none;user-select:none;transition:.15s;
}
.tabbar .tab .ti{font-size:19px;line-height:1}
.tabbar .tab.on{color:var(--acc)}

/* ---------- misc ---------- */
.spinner{position:fixed;inset:0;z-index:60;display:none;align-items:center;justify-content:center;background:var(--bar);backdrop-filter:blur(6px)}
.spinner.on{display:flex}
.spin{width:44px;height:44px;border-radius:50%;border:3px solid var(--sep);border-top-color:var(--acc);animation:sp 1s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.spinlabel{margin-top:12px;font-size:13px;color:var(--sub);text-align:center}
#toast{
  position:fixed;left:50%;top:calc(env(safe-area-inset-top) + 12px);transform:translateX(-50%) translateY(-16px);z-index:70;
  background:var(--card);border:1px solid var(--sep);color:var(--txt);
  padding:10px 18px;border-radius:999px;font-size:13.5px;font-weight:700;opacity:0;transition:.25s;
  max-width:86vw;text-align:center;box-shadow:0 10px 30px rgba(0,0,0,.25);
}
#toast.on{opacity:1;transform:translateX(-50%) translateY(0)}
.lockwrap{min-height:58vh;display:flex;align-items:center;justify-content:center;padding:20px 0}
.lockcard{width:100%;text-align:center;background:var(--card);border:1px solid var(--sep);border-radius:22px;padding:28px 18px;box-shadow:var(--shadow)}
.lockcard .big{font-size:42px}
.lockcard p{color:var(--sub);font-size:13.5px}
.center{text-align:center}
.foot{text-align:center;color:var(--sub);font-size:11px;margin:18px 0 6px}
</style>
</head>
<body>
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
    <button class="iconbtn" id="btnTheme">🌓</button>
    <button class="iconbtn" id="btnLang" style="width:auto;padding:0 11px;font-size:12.5px">EN</button>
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
      <div class="mt8"><button class="btn tinted" id="btnVerify"></button></div>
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
    <p class="foot">AutoVless V4.1.1 • iOS Edition</p>
  </div>

  <!-- WIREGUARD -->
  <div class="view" id="v-wg">
    <div class="stephead">
      <div class="dots" id="wgDots"><i></i><i></i><i></i></div>
      <div class="lbl" id="wgStepLbl"></div>
    </div>
    <div id="wgStep1">
      <div class="sect"><h3 data-i18n="wg_t"></h3></div>
      <p class="desc" data-i18n="wg_pick_device" style="margin:0 2px 10px"></p>
      <div class="glist" id="wgDevices"></div>
    </div>
    <div id="wgStep2" style="display:none">
      <div class="sect"><h3 id="wgDevTitle"></h3></div>
      <p class="desc" data-i18n="wg_pick_mode" style="margin:0 2px 10px"></p>
      <div id="wgModes"></div>
      <button class="btn tinted mt12" id="btnWgBack1"></button>
    </div>
    <div id="wgStep3" style="display:none"></div>
  </div>

  <!-- YOUTUBE -->
  <div class="view" id="v-yt">
    <div class="card">
      <h3 data-i18n="yt_t"></h3>
      <p class="desc" data-i18n="yt_s"></p>
      <input class="inp mt12" id="ytUrl" dir="ltr" placeholder="https://youtu.be/..." inputmode="url">
      <button class="btn mt12" id="btnYtFetch"></button>
    </div>
    <div id="ytResult"></div>
  </div>

  <!-- TOOLS hub -->
  <div class="view" id="v-tools">
    <div class="sect"><h3 data-i18n="tools_t"></h3></div>
    <p class="desc" data-i18n="tools_s" style="margin:0 2px 12px"></p>
    <div class="glist" id="toolsList"></div>
  </div>

  <!-- MTPROTO -->
  <div class="view" id="v-mt">
    <div class="sect"><h3 data-i18n="mt_t"></h3></div>
    <p class="desc" data-i18n="mt_s" style="margin:0 2px 12px"></p>
    <div id="mtList"></div>
    <button class="btn tinted mt8" id="btnMtRefresh"></button>
  </div>

  <!-- IPS -->
  <div class="view" id="v-ips">
    <div class="sect"><h3 data-i18n="ips_t"></h3></div>
    <p class="desc" data-i18n="ips_s" style="margin:0 2px 4px"></p>
    <div class="seg" id="opSeg"></div>
    <div id="ipList" class="mt12"></div>
    <div id="ip6List"></div>
  </div>

  <!-- APPS -->
  <div class="view" id="v-apps">
    <div class="sect"><h3 data-i18n="apps_t"></h3></div>
    <div class="glist mt12" id="appsList"></div>
  </div>

  <!-- GUIDE -->
  <div class="view" id="v-guide">
    <div class="sect"><h3 data-i18n="gd_t"></h3></div>
    <div class="card">
      <ol class="steps" id="guideSteps"></ol>
      <p class="desc mt12" id="guideNote"></p>
    </div>
  </div>

  <!-- SUPPORT -->
  <div class="view" id="v-sup">
    <div class="sect"><h3 data-i18n="sup_t"></h3></div>
    <p class="desc" data-i18n="sup_s" style="margin:0 2px 12px"></p>
    <button class="btn green" id="btnSupDirect"></button>
    <textarea class="inp mt12" id="supText"></textarea>
    <button class="btn mt8" id="btnSupSend"></button>
  </div>

</div>

<!-- tab bar -->
<nav class="tabbar" id="tabbar">
  <div class="tab on" data-tab="home"><span class="ti">🏠</span><span data-i18n="tab_home"></span></div>
  <div class="tab" data-tab="wg"><span class="ti">🛡️</span><span data-i18n="tab_wg"></span></div>
  <div class="tab" data-tab="yt"><span class="ti">🎬</span><span data-i18n="tab_yt"></span></div>
  <div class="tab" data-tab="tools"><span class="ti">⚙️</span><span data-i18n="tab_tools"></span></div>
</nav>

<div class="spinner" id="spin"><div><div class="spin"></div><div class="spinlabel" id="spinLbl"></div></div></div>
<div id="toast"></div>

<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
try { if (tg) { tg.ready(); tg.expand(); } } catch(e) {}

const API = '/api/v4.1';
const state = { lang:'fa', data:null, view:'home', wg:{plat:null,mode:null,bundle:null}, op:'mci', yt:null, ytSel:null, ytFilter:'all' };

const I18N = {
fa: {
  tagline:'مرکز ابزار ضدسانسور',
  tab_home:'خانه', tab_wg:'وایرگارد', tab_yt:'یوتیوب', tab_tools:'ابزارها',
  hero_t:'⚡ همه ابزارها، یک‌جا',
  hero_s:'کانفیگ وایرگارد، پروکسی تلگرام، آی‌پی تمیز، دانلود یوتیوب و بیشتر — رایگان و خودکار.',
  hero_best:'بهترین رله', pool:'استخر سالم', ping:'پینگ', hero_ac:'ضدسانسور', hero_on:'فعال',
  f_wg:'وایرگارد', f_wg_s:'ساخت کانفیگ رایگان',
  f_mt:'پروکسی تلگرام', f_mt_s:'MTProto آماده',
  f_ips:'آی‌پی تمیز', f_ips_s:'به تفکیک اپراتور',
  f_yt:'دانلودر یوتیوب', f_yt_s:'MP4 و MP3 با هر کیفیت',
  f_apps:'برنامه‌ها', f_apps_s:'اپ‌های پیشنهادی',
  f_guide:'آموزش اتصال', f_guide_s:'۳ قدم ساده',
  f_sup:'پشتیبانی', f_sup_s:'تیکت و چت مستقیم',
  tools_t:'⚙️ ابزارها', tools_s:'بقیه ابزارهای حرفه‌ای:',
  tools_mt:'پروکسی تلگرام', tools_mt_s:'پروکسی‌های MTProto زنده',
  tools_ips:'آی‌پی تمیز', tools_ips_s:'سالم‌ترین IPهای کلودفلر',
  tools_apps:'برنامه‌های پیشنهادی', tools_apps_s:'بهترین اپ‌ها برای اتصال',
  tools_guide:'آموزش اتصال', tools_guide_s:'۳ قدم ساده تا اتصال',
  tools_sup:'پشتیبانی', tools_sup_s:'تیکت و چت مستقیم',
  wg_t:'🛡️ کانفیگ‌ساز رایگان وایرگارد',
  wg_pick_device:'قدم ۱ — دستگاه خود را انتخاب کنید:',
  wg_pick_mode:'قدم ۲ — مدل آی‌پی را انتخاب کنید:',
  wg_s1:'قدم ۱ از ۲ — انتخاب دستگاه', wg_s2:'قدم ۲ از ۲ — انتخاب مدل IP', wg_s3:'آماده شد',
  wg_d_android:'اندروید', wg_d_ios:'آیفون / آیپد', wg_d_windows:'ویندوز',
  wg_d_android_s:'اپ پیشنهادی: AmneziaWG یا v2rayNG',
  wg_d_ios_s:'اپ پیشنهادی: Streisand یا AmneziaWG',
  wg_d_windows_s:'اپ پیشنهادی: AmneziaWG / Wintun',
  wg_mode_v4:'مسیر اصلی IPv4', wg_mode_v4_s:'سازگار با اکثر اپراتورها — انتخاب اول',
  wg_mode_v6:'مسیر جایگزین IPv6', wg_mode_v6_s:'وقتی IPv4 کند یا بُریده می‌شود',
  wg_badge_v4:'پیشنهادی', wg_badge_v6:'جایگزین',
  wg_back:'تغییر دستگاه',
  wg_building:'در حال ساخت کانفیگ و انتخاب اندپوینت سالم...',
  wg_ready:'کانفیگ آماده است',
  wg_endpoint:'اندپوینت سالم', wg_ac:'ضدسانسور فورترس',
  wg_link_t:'🔗 لینک اتصال — برای کپی تپ کنید',
  wg_copy:'کپی لینک', wg_file:'دانلود فایل .conf', wg_fresh:'🔄 تعویض آی‌پی تمیز',
  wg_note:'فایل ضمیمه مخصوص AmneziaWG است — قوی‌ترین ضدفیلترینگ (پروفایل فورترس: ماسک QUIC + TLS + هدرهای تصادفی) به‌همراه DNS اصلی (1.1.1.1). لینک را در v2rayNG / MahsaNG / Streisand ایمپورت کنید.',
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
  yt_f_all:'همه', yt_f_mp4:'ویدیو', yt_f_mp3:'صوت', yt_dl:'⬇️ دانلود', yt_pickfirst:'اول یک کیفیت انتخاب کنید',
  apps_t:'📱 برنامه‌های پیشنهادی',
  gd_t:'📖 آموزش اتصال (وایرگارد)',
  gd_note:'💡 وصل نشد؟ «تعویض آی‌پی تمیز» را بزنید تا کلید و اندپوینت تازه بگیرید. ضدسانسور و انتخاب اندپوینت سالم خودکار است.',
  sup_t:'💬 پشتیبانی', sup_s:'سؤال یا مشکل دارید؟ مستقیم پیام دهید یا تیکتی بفرستید.',
  sup_direct:'چت مستقیم', sup_send:'ارسال تیکت', sup_ph:'متن پیام...', sup_ok:'تیکت ارسال شد ✅',
  nauth_t:'باز شدن داخل تلگرام', nauth_b:'این مینی‌اپ فقط از داخل ربات تلگرام قابل استفاده است.',
  lock_verify:'بررسی / تایید', lock_join:'عضویت',
  copy_ok:'کپی شد ✅', err:'خطا',
  op_mci:'همراه اول', op_mtn:'ایرانسل', op_mkh:'مخابرات',
},
en: {
  tagline:'Anti-censorship toolkit',
  tab_home:'Home', tab_wg:'WireGuard', tab_yt:'YouTube', tab_tools:'Tools',
  hero_t:'⚡ Every tool, one place',
  hero_s:'WireGuard configs, Telegram proxies, clean IPs, YouTube downloads — free & automatic.',
  hero_best:'Best relay', pool:'Healthy pool', ping:'ping', hero_ac:'Anti-censorship', hero_on:'ON',
  f_wg:'WireGuard', f_wg_s:'Free config maker',
  f_mt:'Telegram Proxy', f_mt_s:'Live MTProto',
  f_ips:'Clean IPs', f_ips_s:'By operator',
  f_yt:'YouTube Downloader', f_yt_s:'MP4 & MP3',
  f_apps:'Apps', f_apps_s:'Recommended clients',
  f_guide:'Guide', f_guide_s:'3 easy steps',
  f_sup:'Support', f_sup_s:'Ticket & direct chat',
  tools_t:'⚙️ Tools', tools_s:'The rest of the professional tools:',
  tools_mt:'Telegram Proxy', tools_mt_s:'Live MTProto proxies',
  tools_ips:'Clean IPs', tools_ips_s:'Healthiest Cloudflare IPs',
  tools_apps:'Recommended Apps', tools_apps_s:'Best clients to connect',
  tools_guide:'Connection Guide', tools_guide_s:'3 easy steps to connect',
  tools_sup:'Support', tools_sup_s:'Ticket & direct chat',
  wg_t:'🛡️ Free WireGuard Config Maker',
  wg_pick_device:'Step 1 — select your device:',
  wg_pick_mode:'Step 2 — pick the IP mode:',
  wg_s1:'Step 1 of 2 — device', wg_s2:'Step 2 of 2 — IP mode', wg_s3:'Ready',
  wg_d_android:'Android', wg_d_ios:'iPhone / iPad', wg_d_windows:'Windows',
  wg_d_android_s:'Suggested app: AmneziaWG or v2rayNG',
  wg_d_ios_s:'Suggested app: Streisand or AmneziaWG',
  wg_d_windows_s:'Suggested app: AmneziaWG / Wintun',
  wg_mode_v4:'Main IPv4 path', wg_mode_v4_s:'Works on most carriers — first choice',
  wg_mode_v6:'Alternative IPv6 path', wg_mode_v6_s:'When IPv4 is slow or throttled',
  wg_badge_v4:'Recommended', wg_badge_v6:'Alternate',
  wg_back:'Change device',
  wg_building:'Building config & picking a healthy endpoint...',
  wg_ready:'Config is ready',
  wg_endpoint:'Healthy endpoint', wg_ac:'Fortress anti-DPI',
  wg_link_t:'🔗 Connection link — tap to copy',
  wg_copy:'Copy link', wg_file:'Download .conf file', wg_fresh:'🔄 Fresh clean IP',
  wg_note:'The attached file is for AmneziaWG — strongest anti-DPI (Fortress profile: QUIC + TLS mask + randomized headers) with main DNS (1.1.1.1). Import the link into v2rayNG / MahsaNG / Streisand.',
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
  yt_f_all:'All', yt_f_mp4:'Video', yt_f_mp3:'Audio', yt_dl:'⬇️ Download', yt_pickfirst:'Pick a quality first',
  apps_t:'📱 Recommended Apps',
  gd_t:'📖 Connection Guide (WireGuard)',
  gd_note:'💡 Not connecting? Tap "Fresh clean IP" for a new key & endpoint. Anti-censorship & endpoint selection are automatic.',
  sup_t:'💬 Support', sup_s:'Questions or issues? Message us directly or open a ticket.',
  sup_direct:'Direct chat', sup_send:'Send ticket', sup_ph:'Your message...', sup_ok:'Ticket sent ✅',
  nauth_t:'Open inside Telegram', nauth_b:'This mini app can only be used from inside the Telegram bot.',
  lock_verify:'Verify', lock_join:'Join',
  copy_ok:'Copied ✅', err:'Error',
  op_mci:'MCI', op_mtn:'MTN Irancell', op_mkh:'TCI',
}
};

function t(k){ return (I18N[state.lang] && I18N[state.lang][k]) || I18N.fa[k] || k; }
function el(s){ return document.querySelector(s); }
function haptic(type){ try { if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(type||'light'); } catch(e) {} }
function escapeHtml(s){ return String(s||'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m])); }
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

/* ---------- theme (auto / light / dark) ---------- */
function applyTheme(){
  const pref = localStorage.getItem('avx_theme') || 'auto';
  const dark = pref==='dark' || (pref==='auto' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  el('#btnTheme').textContent = pref==='auto' ? '🌓' : (dark ? '☀️' : '🌙');
}
el('#btnTheme').onclick=()=>{
  haptic('light');
  const order=['auto','light','dark'];
  const cur=localStorage.getItem('avx_theme')||'auto';
  localStorage.setItem('avx_theme', order[(order.indexOf(cur)+1)%3]);
  applyTheme();
};
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{ if((localStorage.getItem('avx_theme')||'auto')==='auto') applyTheme(); });

/* ---------- navigation ---------- */
const SUB_VIEWS=['v-mt','v-ips','v-apps','v-guide','v-sup'];
const TAB_MAP={ 'v-home':'home','v-wg':'wg','v-yt':'yt','v-tools':'tools' };
function show(name){
  document.querySelectorAll('.view').forEach(v=>v.classList.remove('on'));
  const v=el('#'+name); if(v) v.classList.add('on');
  state.view=name.replace('v-','');
  el('#btnBack').style.display = (name!=='v-home'&&name!=='v-lock'&&name!=='v-nauth') ? 'flex' : 'none';
  const tab = TAB_MAP[name] || (SUB_VIEWS.includes(name) ? 'tools' : null);
  document.querySelectorAll('#tabbar .tab').forEach(x=>x.classList.toggle('on', x.dataset.tab===tab));
  window.scrollTo({top:0,behavior:'smooth'});
}
el('#btnBack').onclick=()=>{ haptic('light'); show(SUB_VIEWS.includes('v-'+state.view)?'v-tools':'v-home'); };
document.querySelectorAll('#tabbar .tab').forEach(x=>{
  x.onclick=()=>{ haptic('light'); show('v-'+x.dataset.tab); };
});

/* ---------- home ---------- */
const FEATURES=[
  {id:'wg',  ic:'🛡️', grad:'g-blue', wide:true},
  {id:'yt',  ic:'🎬', grad:'g-red'},
  {id:'mt',  ic:'✈️', grad:'g-indigo'},
  {id:'ips', ic:'📶', grad:'g-green'},
  {id:'apps',ic:'📱', grad:'g-purple'},
  {id:'guide',ic:'📖', grad:'g-orange'},
  {id:'sup', ic:'💬', grad:'g-teal'},
];
function renderHome(){
  const g=el('#homeGrid'); g.innerHTML='';
  FEATURES.forEach(f=>{
    const d=document.createElement('div');
    d.className='tile'+(f.wide?' wide':'');
    d.innerHTML='<div class="ico '+f.grad+'">'+f.ic+'</div><div><div class="tt">'+t('f_'+f.id)+'</div><div class="ss">'+t('f_'+f.id+'_s')+'</div></div>';
    d.onclick=()=>{ haptic('medium'); openFeature(f.id); };
    g.appendChild(d);
  });
}
function openFeature(id){
  if(id==='wg'){ resetWg(); show('v-wg'); }
  else if(id==='mt'){ show('v-mt'); loadMtproto(false); }
  else if(id==='ips'){ show('v-ips'); renderOps(); loadIps(); }
  else if(id==='yt'){ el('#ytResult').innerHTML=''; show('v-yt'); }
  else if(id==='apps'){ renderApps(); show('v-apps'); }
  else if(id==='guide'){ show('v-guide'); }
  else if(id==='sup'){ show('v-sup'); }
}
function renderHeroChips(){
  const w=(state.data&&state.data.warp)||{};
  const p=w.ping?Math.round(w.ping)+'ms':'—';
  el('#heroChips').innerHTML =
    '<span class="chip">🎯 '+t('hero_best')+': <b>'+(w.ep4||'—')+'</b></span>' +
    '<span class="chip">⚡ '+t('ping')+': <b>'+p+'</b></span>' +
    '<span class="chip">📦 '+t('pool')+': <b>'+((w.v4_count||0)+(w.v6_count||0))+'</b></span>' +
    '<span class="chip">🛡️ '+t('hero_ac')+': <b>'+t('hero_on')+'</b></span>';
}
function renderHeroSkeleton(){
  el('#heroChips').innerHTML='<span class="sk"></span><span class="sk"></span><span class="sk"></span>';
}

/* ---------- tools hub ---------- */
function renderTools(){
  const L=el('#toolsList'); L.innerHTML='';
  [['mt','✈️','g-indigo'],['ips','📶','g-green'],['apps','📱','g-purple'],['guide','📖','g-orange'],['sup','💬','g-teal']].forEach(([id,ic,grad])=>{
    const a=document.createElement('div'); a.className='grow';
    a.innerHTML='<div class="gico '+grad+'">'+ic+'</div><div class="gtt"><b>'+t('tools_'+id)+'</b><span>'+t('tools_'+id+'_s')+'</span></div><div class="chev">‹</div>';
    a.onclick=()=>{ haptic('medium'); openFeature(id); };
    L.appendChild(a);
  });
}

/* ---------- wireguard ---------- */
function setWgStep(n){
  const dots=el('#wgDots').children;
  for(let i=0;i<dots.length;i++) dots[i].classList.toggle('on', i<n);
  el('#wgStepLbl').textContent = n===1?t('wg_s1') : n===2?t('wg_s2') : t('wg_s3');
}
function resetWg(){
  state.wg={plat:null,mode:null,bundle:null};
  el('#wgStep1').style.display='block'; el('#wgStep2').style.display='none'; el('#wgStep3').style.display='none'; el('#wgStep3').innerHTML='';
  renderDevices(); setWgStep(1);
}
function renderDevices(){
  const g=el('#wgDevices'); g.innerHTML='';
  [['android','🤖','g-green'],['ios','🍏','g-cyan'],['windows','🪟','g-blue']].forEach(([p,ic,grad])=>{
    const d=document.createElement('div'); d.className='grow';
    d.innerHTML='<div class="gico '+grad+'">'+ic+'</div><div class="gtt"><b>'+t('wg_d_'+p)+'</b><span>'+t('wg_d_'+p+'_s')+'</span></div><div class="chev">‹</div>';
    d.onclick=()=>{ haptic('medium'); pickPlat(p); };
    g.appendChild(d);
  });
}
function pickPlat(p){
  state.wg.plat=p;
  el('#wgDevTitle').textContent = {'android':'🤖','ios':'🍏','windows':'🪟'}[p]+' '+t('wg_d_'+p);
  const M=el('#wgModes'); M.innerHTML='';
  [['ipv4','wg_mode_v4','wg_mode_v4_s','wg_badge_v4','🌐','g-blue'],['ipv6','wg_mode_v6','wg_mode_v6_s','wg_badge_v6','🌐','g-cyan']].forEach(([mode,tt,ss,bg,ic,grad])=>{
    const d=document.createElement('div'); d.className='optcard';
    d.innerHTML='<div class="gico '+grad+'">'+ic+'</div><div class="ot"><b>'+t(tt)+'</b><span>'+t(ss)+'</span></div><div class="badge">'+t(bg)+'</div>';
    d.onclick=()=>{ haptic('medium'); wgGenerate(mode); };
    M.appendChild(d);
  });
  el('#wgStep1').style.display='none'; el('#wgStep2').style.display='block'; el('#wgStep3').style.display='none';
  setWgStep(2);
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
  setWgStep(3);
  const st=el('#wgStep3');
  st.innerHTML =
    '<div class="card">' +
      '<div class="okring">✓</div>' +
      '<h3 class="center">'+t('wg_ready')+' — '+({ipv4:'IPv4',ipv6:'IPv6'}[state.wg.mode]||'')+'</h3>' +
      '<div class="badges center">' +
        '<span class="chip dark">🎯 '+t('wg_endpoint')+': <b>'+(b.endpoint||'—')+'</b></span>' +
        '<span class="chip dark">⚡ '+(b.ping_ms?Math.round(b.ping_ms)+'ms':'—')+'</span>' +
        '<span class="chip dark">🛡️ '+t('wg_ac')+'</span>' +
      '</div>' +
      '<div class="sub">'+t('wg_link_t')+'</div>' +
      '<div class="linkbox mt8" id="wgLink">'+(b.wireguard_uri||'')+'</div>' +
      '<div class="rowbtns mt12">' +
        '<button class="btn" id="btnWgCopy">📋 '+t('wg_copy')+'</button>' +
        '<button class="btn gray" id="btnWgFile">📄 '+t('wg_file')+'</button>' +
      '</div>' +
      '<div class="mt8"><button class="btn green" id="btnWgFresh">'+t('wg_fresh')+'</button></div>' +
      '<p class="desc mt12">'+t('wg_note')+'</p>' +
      '<ol class="steps"><li>'+t('wg_guide1')+'</li><li>'+t('wg_guide2')+'</li><li>'+t('wg_guide3')+'</li></ol>' +
      '<div class="mt12"><button class="btn tinted" id="btnWgAgain">'+t('wg_another')+'</button></div>' +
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
    const ms=(p.ms!==undefined&&p.ms!==null)?Math.round(p.ms):null;
    const r=document.createElement('div'); r.className='row';
    const pct = ms? Math.max(15, Math.min(100, Math.round(100-(ms-40)/3))):60;
    const col = pct>60?'var(--ok)':(pct>35?'var(--warn)':'var(--bad)');
    r.innerHTML='<div class="ic">✈️</div><div class="grow"><div class="tt">#'+(i+1)+' · '+(ms?ms+'ms':'⚡')+'</div>' +
      '<div class="bar mt8"><i style="width:'+pct+'%;background:'+col+'"></i></div>' +
      '<div class="mono mt8">'+(p.server||'')+':'+(p.port||'')+'</div></div>';
    const b1=document.createElement('button'); b1.className='btn sm green'; b1.textContent=t('mt_open');
    b1.onclick=()=>{ haptic('medium'); if(p.web) window.open(p.web,'_blank'); };
    const b2=document.createElement('button'); b2.className='btn sm gray'; b2.textContent=t('mt_copy');
    b2.onclick=()=>{ if(p.tg) copyText(p.tg); };
    const col2=document.createElement('div');
    col2.style.display='flex'; col2.style.flexDirection='column'; col2.style.gap='6px';
    col2.appendChild(b1); col2.appendChild(b2);
    r.appendChild(col2);
    L.appendChild(r);
  });
  if(!(d.proxies||[]).length) L.innerHTML='<div class="card sub">⚠️ —</div>';
}

/* ---------- ips ---------- */
const OPS=['mci','mtn','mkh'];
function renderOps(){
  const box=el('#opSeg'); box.innerHTML='';
  OPS.forEach(op=>{
    const d=document.createElement('div'); d.className=(state.op===op?'on':''); d.textContent=t('op_'+op);
    d.onclick=()=>{ haptic('light'); state.op=op; renderOps(); loadIps(); };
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
      '<span class="chip dark">🟢 '+(ms?Math.round(ms)+'ms':'⚡')+(colo?' · '+colo:'')+'</span>';
    const b=document.createElement('button'); b.className='btn sm gray'; b.textContent=t('mt_copy');
    b.onclick=()=>copyText(ip);
    r.appendChild(b); return r;
  };
  L.innerHTML=''; L6.innerHTML='';
  (d.ips||[]).forEach(x=>L.appendChild(mk(x.ip, x.latency_ms, x.colo)));
  if((d.ipv6||[]).length){
    const h=document.createElement('div'); h.className='sect'; h.innerHTML='<h3>'+t('ips_v6')+'</h3>'; L6.appendChild(h);
    const box=document.createElement('div');
    d.ipv6.forEach(x=>box.appendChild(mk(x.ip||x, x.latency_ms, x.colo)));
    L6.appendChild(box);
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
  if(!d.ok){ el('#ytResult').innerHTML='<div class="card sub">❌ '+(d.error||t('err'))+'</div>'; return; }
  state.yt=d; state.ytSel=null;
  renderYtResult();
}
function renderYtResult(){
  const d=state.yt; if(!d) return;
  const R=el('#ytResult');
  const dur=d.duration||0;
  const list=d.choices.filter(c=> state.ytFilter==='all' || c.kind===state.ytFilter);
  let html='<div class="card">' +
    '<h3>✅ '+escapeHtml(d.title)+'</h3>' +
    (dur?'<p class="sub">⏱ '+Math.floor(dur/60)+':'+String(dur%60).padStart(2,'0')+'</p>':'') +
    '<div class="seg" id="ytSeg">' +
      '<div data-f="all" class="'+(state.ytFilter==='all'?'on':'')+'">'+t('yt_f_all')+'</div>' +
      '<div data-f="mp4" class="'+(state.ytFilter==='mp4'?'on':'')+'">'+t('yt_f_mp4')+'</div>' +
      '<div data-f="mp3" class="'+(state.ytFilter==='mp3'?'on':'')+'">'+t('yt_f_mp3')+'</div>' +
    '</div>' +
    '<p class="desc mt8">'+t('yt_pick')+'</p><div class="mt8" id="ytQList">';
  list.forEach(c=>{
    html+='<div class="qrow" data-fid="'+c.id+'" data-kind="'+c.kind+'">' +
      '<div class="qradio"></div>' +
      '<div class="qt"><b>'+(c.kind==='mp4'?'🎬':'🎵')+' '+c.label+'</b><span>'+(c.kind==='mp4'?'MP4':'MP3')+'</span></div>' +
    '</div>';
  });
  html+='</div>' +
    '<button class="btn mt12" id="btnYtDl"'+(state.ytSel?'':' disabled')+'>'+(state.ytSel?t('yt_dl'):t('yt_pickfirst'))+'</button>' +
    '<p class="sub mt8">💡 '+t('yt_dl_wait')+'</p></div>';
  R.innerHTML=html;
  R.querySelectorAll('#ytSeg > div').forEach(s=>{
    s.onclick=()=>{ haptic('light'); state.ytFilter=s.dataset.f; state.ytSel=null; renderYtResult(); };
  });
  R.querySelectorAll('.qrow').forEach(q=>{
    q.onclick=()=>{ haptic('light'); state.ytSel=q.dataset.fid;
      R.querySelectorAll('.qrow').forEach(x=>x.classList.toggle('sel', x.dataset.fid===state.ytSel));
      const b=el('#btnYtDl'); b.disabled=false; b.textContent=t('yt_dl');
    };
  });
  const dl=el('#btnYtDl');
  if(dl) dl.onclick=()=>{ if(state.ytSel) ytGet(state.ytSel, dl); };
}
async function ytGet(fid, btn){
  if(!state.yt) return;
  const ch=(state.yt.choices||[]).find(c=>c.id===fid);
  btn.disabled=true; const old=btn.textContent; btn.textContent='⏳ ...';
  try{
    const headers={};
    if(tg && tg.initData) headers['X-Telegram-Init-Data']=tg.initData;
    const res=await fetch(API+'/yt/file?jid='+encodeURIComponent(state.yt.job_id)+'&fid='+encodeURIComponent(fid),{headers});
    if(!res.ok){ let e='HTTP '+res.status; try{const j=await res.json(); e=j.error||e;}catch(_){} throw new Error(e); }
    const blob=await res.blob();
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=(state.yt.title||'video')+(ch&&ch.kind==='mp3'?'.mp3':'.mp4');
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
  ['🔥','Hiddify (iOS / Android / Windows)','https://github.com/hiddify/hiddify-app/releases/latest','g-orange'],
  ['🛡️','AmneziaWG (Anti-DPI)','https://github.com/amnezia-vpn/amneziawg-android/releases/latest','g-blue'],
  ['🤖','v2rayNG (Android)','https://github.com/2dust/v2rayNG/releases/latest','g-green'],
  ['🍏','Streisand (iOS)','https://apps.apple.com/app/streisand/id6450534064','g-cyan'],
  ['🪟','v2rayN (Windows)','https://github.com/2dust/v2rayN/releases/latest','g-indigo'],
];
function renderApps(){
  const L=el('#appsList'); L.innerHTML='';
  APPS.forEach(([ic,name,url,grad])=>{
    const a=document.createElement('a');
    a.className='grow'; a.href=url; a.target='_blank';
    a.innerHTML='<div class="gico '+grad+'">'+ic+'</div><div class="gtt"><b>'+name+'</b></div><div class="chev">‹</div>';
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

/* ---------- language / boot ---------- */
el('#btnLang').onclick=async()=>{
  haptic('light');
  state.lang = state.lang==='fa'?'en':'fa';
  applyLang();
  if (state.data) await api('/lang','POST',{lang:state.lang});
};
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
  renderHome(); renderGuide(); renderTools(); renderOps(); renderDevices();
  if (state.wg.plat && el('#wgStep2').style.display!=='none') pickPlat(state.wg.plat);
  if (state.data && state.data.warp) renderHeroChips();
  if (state.yt) renderYtResult();
}

el('#btnWgBack1').onclick=()=>{ el('#wgStep2').style.display='none'; el('#wgStep1').style.display='block'; setWgStep(1); };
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

async function bootstrap(){
  renderHeroSkeleton();
  const d = await api('/bootstrap');
  if(!d.ok){ toast(d.error||t('err')); renderHeroSkeleton(); return; }
  state.lang = d.lang==='en'?'en':'fa';
  applyLang();
  if(d.authenticated===false){ show('v-nauth'); return; }
  if(d.locked){ renderLock(d); show('v-lock'); return; }
  state.data=d;
  renderHeroChips();
  show('v-home');
}

applyTheme();
renderTools();
applyLang();
show('v-home');
bootstrap();
</script>
</body>
</html>
'''
