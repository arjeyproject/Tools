"""V4.3 Mini App UI — iPhone-minimal PRO theme.

Full iOS-style redesign: SF Pro / Vazirmatn typography, iOS system palette
(light/dark/auto), frosted-glass top bar with large titles, grouped rounded
cards, segmented controls, iOS list rows, bottom tab bar, haptics, skeletons.

Features mirrored from the bot (and upgraded):
  - WireGuard maker: WARP (clean endpoints) + Anti-Filter AmneziaWG (own
    server, junk/obfuscation + built-in DNS), device + IPv4/IPv6 pickers,
    copy link, .conf download, app guides.
  - YouTube downloader: thumbnail (served through the origin /thumb proxy so
    it renders inside Iran) + channel + duration card, quality list,
    in-app download with live progress bar, HTTP file delivery (bypasses the
    Telegram 45 MB limit), saved via Telegram.WebApp.openLink.
  - Instagram downloader: real anonymous extraction of public posts/reels
    (video + photo + carousel), same in-app download pipeline.
  - MTProto proxies, clean IPs by operator, apps, guide, support, language.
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
  --bg:#F2F2F7; --bg2:#E9E9EF; --card:#FFFFFF; --fill:#EFEFF4; --fill2:#E3E3EA;
  --sep:rgba(60,60,67,.13); --txt:#0A0A0C; --sub:#7C7C82; --faint:#AEAEB4;
  --acc:#007AFF; --acc2:#0063E1; --ok:#34C759; --warn:#FF9500; --bad:#FF3B30;
  --indigo:#5856D6; --teal:#30B0C7;
  --bar:rgba(246,246,249,.86); --sheet:rgba(255,255,255,.92);
  --shadow:0 6px 22px rgba(18,22,40,.08); --shadow2:0 14px 34px rgba(18,22,40,.14);
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --r-lg:22px; --r-md:16px; --r-sm:12px;
}
html[data-theme="dark"]{
  --bg:#000000; --bg2:#0C0C0F; --card:#1C1C1E; --fill:#2C2C2E; --fill2:#3A3A3D;
  --sep:rgba(84,84,88,.44); --txt:#F5F5F7; --sub:#98989F; --faint:#6A6A70;
  --acc:#0A84FF; --acc2:#0066E0; --ok:#30D158; --warn:#FF9F0A; --bad:#FF453A;
  --indigo:#5E5CE6; --teal:#40C8E0;
  --bar:rgba(18,18,20,.86); --sheet:rgba(28,28,30,.94);
  --shadow:0 8px 26px rgba(0,0,0,.5); --shadow2:0 16px 40px rgba(0,0,0,.6);
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{
  min-height:100vh;background:var(--bg);color:var(--txt);
  font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",Vazirmatn,"Segoe UI",Roboto,sans-serif;
  font-size:15px;line-height:1.62;overflow-x:hidden;
  transition:background .25s,color .25s;
  padding-bottom:calc(84px + env(safe-area-inset-bottom));
}
.wrap{max-width:500px;margin:0 auto;padding:0 16px}
button{font-family:inherit;color:inherit;background:none;border:none;cursor:pointer}
input,textarea,select{font-family:inherit;color:var(--txt)}
::-webkit-scrollbar{width:0;height:0}

/* ---------- top bar ---------- */
.topbar{
  position:sticky;top:0;z-index:50;margin:0 -16px 6px;
  padding:calc(env(safe-area-inset-top) + 12px) 16px 10px;
  background:var(--bar);backdrop-filter:blur(22px) saturate(180%);
  -webkit-backdrop-filter:blur(22px) saturate(180%);
  border-bottom:.5px solid var(--sep);
}
.topbar .tb{display:flex;align-items:center;gap:10px}
.brand{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.brand .logo{
  width:40px;height:40px;border-radius:12px;color:#fff;font-size:20px;flex:none;
  background:linear-gradient(135deg,#0A84FF,#0044CC);
  display:flex;align-items:center;justify-content:center;
  box-shadow:0 6px 18px rgba(10,95,255,.4);
}
.brand .bt h1{font-size:17px;margin:0;font-weight:800;letter-spacing:.2px}
.brand .bt small{display:block;color:var(--sub);font-size:11px;margin-top:-2px;font-weight:600}
.tb-actions{display:flex;gap:8px}
.iconbtn{
  width:36px;height:36px;border-radius:11px;border:1px solid var(--sep);
  background:var(--card);font-size:15px;display:flex;align-items:center;justify-content:center;
  transition:.15s;-webkit-user-select:none;user-select:none;
}
.iconbtn:active{transform:scale(.88)}
.pagetitle{font-size:26px;font-weight:800;margin:8px 0 2px;letter-spacing:-.3px}
.pagesub{color:var(--sub);font-size:12.5px;margin:0 0 12px;font-weight:600}

/* ---------- views & tabbar ---------- */
.view{display:none}
.view.on{display:block;animation:vin .28s cubic-bezier(.25,.8,.35,1)}
@keyframes vin{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
.tabbar{
  position:fixed;bottom:0;left:0;right:0;z-index:60;
  background:var(--bar);backdrop-filter:blur(22px) saturate(180%);
  -webkit-backdrop-filter:blur(22px) saturate(180%);
  border-top:.5px solid var(--sep);
  padding-bottom:env(safe-area-inset-bottom);
}
.tabbar .in{max-width:500px;margin:0 auto;display:flex;padding:6px 8px 8px}
.tab{
  flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;
  padding:6px 0 4px;border-radius:12px;color:var(--faint);transition:.15s;
}
.tab .ti{font-size:19px;line-height:1;filter:grayscale(1);opacity:.6;transition:.15s}
.tab .tt{font-size:10.5px;font-weight:700}
.tab.on{color:var(--acc)}
.tab.on .ti{filter:none;opacity:1;transform:translateY(-1px)}
.tab:active{transform:scale(.94)}

/* ---------- cards & sections ---------- */
.card{
  background:var(--card);border-radius:var(--r-lg);border:1px solid var(--sep);
  box-shadow:var(--shadow);padding:16px;margin-bottom:14px;
}
.card.tight{padding:12px}
.sec{margin:16px 0 8px;font-size:13px;font-weight:800;color:var(--sub);padding-inline:4px}
.hero{
  border-radius:var(--r-lg);padding:18px 16px;color:#fff;position:relative;overflow:hidden;
  background:linear-gradient(145deg,#0A84FF 0%,#0062DE 55%,#003E9E 100%);
  box-shadow:0 16px 34px rgba(10,90,255,.35);margin-bottom:16px;
}
.hero::after{content:"";position:absolute;inset:0;background:radial-gradient(600px 200px at 110% -20%,rgba(255,255,255,.22),transparent 60%)}
.hero h2{margin:0 0 4px;font-size:19px;font-weight:800}
.hero p{margin:0;font-size:12.5px;opacity:.9;position:relative}
.hero .row{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;position:relative}
.pill{
  display:inline-flex;align-items:center;gap:6px;font-size:11.5px;font-weight:800;
  background:rgba(255,255,255,.17);border:1px solid rgba(255,255,255,.3);
  border-radius:999px;padding:6px 12px;color:#fff;
}
.pill b{font-weight:900}
.pill.dark{background:var(--fill);border-color:var(--sep);color:var(--txt)}
.pill.dark b{color:var(--acc)}

/* feature tiles */
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.tile{
  background:var(--card);border:1px solid var(--sep);border-radius:var(--r-lg);
  padding:15px 14px;box-shadow:var(--shadow);text-align:start;transition:.16s;
}
.tile:active{transform:scale(.955)}
.tile .ico{width:42px;height:42px;border-radius:12px;font-size:20px;color:#fff;display:flex;align-items:center;justify-content:center;margin-bottom:9px}
.tile .tt{font-weight:800;font-size:14px}
.tile .ss{color:var(--sub);font-size:11px;margin-top:2px;line-height:1.5}
.g-blue{background:linear-gradient(135deg,#0A84FF,#0055D4)}
.g-teal{background:linear-gradient(135deg,#30B0C7,#0A84FF)}
.g-indigo{background:linear-gradient(135deg,#5E5CE6,#3634A3)}
.g-green{background:linear-gradient(135deg,#30D158,#1E9E46)}
.g-red{background:linear-gradient(135deg,#FF453A,#C9302B)}
.g-orange{background:linear-gradient(135deg,#FF9F0A,#E07800)}

/* ---------- segmented control ---------- */
.seg{
  display:flex;background:var(--fill);border-radius:13px;padding:3px;gap:3px;margin:10px 0;
}
.seg button{
  flex:1;padding:9px 6px;border-radius:10.5px;font-size:12.5px;font-weight:800;color:var(--sub);
  transition:.18s;white-space:nowrap;
}
.seg button.on{background:var(--card);color:var(--txt);box-shadow:0 2px 8px rgba(0,0,0,.12)}
.seg.small button{padding:7px 4px;font-size:11.5px}

/* ---------- list rows ---------- */
.rows{display:flex;flex-direction:column}
.row{
  display:flex;align-items:center;gap:12px;padding:13px 6px;min-height:50px;
  border-bottom:.5px solid var(--sep);transition:.12s;
}
.row:last-child{border-bottom:none}
.row .ric{width:34px;height:34px;border-radius:9px;font-size:16px;display:flex;align-items:center;justify-content:center;color:#fff;flex:none}
.row .rt{flex:1;min-width:0}
.row .rt b{display:block;font-size:14px;font-weight:700}
.row .rt span{display:block;color:var(--sub);font-size:11.5px;margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .rend{color:var(--faint);font-size:12px;font-weight:700;flex:none}
.row.tappable{border-radius:12px;cursor:pointer}
.row.tappable:active{background:var(--fill)}
.row.sel{background:var(--fill);border-radius:14px;border-bottom-color:transparent}

/* ---------- buttons ---------- */
.btn{
  display:flex;align-items:center;justify-content:center;gap:8px;width:100%;
  padding:14px;border-radius:15px;font-size:15px;font-weight:800;transition:.16s;
  -webkit-user-select:none;user-select:none;
}
.btn:active{transform:scale(.97);opacity:.85}
.btn.primary{background:var(--acc);color:#fff;box-shadow:0 8px 20px rgba(10,95,255,.35)}
.btn.dark{background:var(--txt);color:var(--bg)}
.btn.ghost{background:var(--fill);color:var(--txt)}
.btn.danger{background:var(--fill);color:var(--bad);font-weight:800}
.btn.subtle{background:var(--fill);color:var(--sub)}
.btn:disabled{opacity:.45;pointer-events:none}
.btnrow{display:flex;gap:10px}
.btnrow .btn{flex:1}

/* ---------- inputs ---------- */
.inp{
  width:100%;background:var(--fill);border:1.5px solid transparent;border-radius:14px;
  padding:13px 14px;font-size:14.5px;outline:none;transition:.15s;
}
.inp:focus{border-color:var(--acc);background:var(--card)}
textarea.inp{resize:none;min-height:90px}

/* ---------- badges / status ---------- */
.badge{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:800;border-radius:999px;padding:4px 10px}
.b-ok{background:rgba(52,199,89,.14);color:var(--ok)}
.b-warn{background:rgba(255,149,0,.15);color:var(--warn)}
.b-acc{background:rgba(10,132,255,.14);color:var(--acc)}
.b-bad{background:rgba(255,59,48,.14);color:var(--bad)}
.dot{width:7px;height:7px;border-radius:50%;background:currentColor;display:inline-block}

/* ---------- progress ---------- */
.prog{height:8px;background:var(--fill);border-radius:999px;overflow:hidden}
.prog>i{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#0A84FF,#30B0C7);transition:width .4s ease}
.prostats{display:flex;justify-content:space-between;color:var(--sub);font-size:11.5px;font-weight:700;margin-top:8px}

/* ---------- youtube ---------- */
.ytcard{display:flex;gap:12px;align-items:flex-start}
.ytthumb{position:relative;width:128px;height:74px;border-radius:12px;overflow:hidden;background:var(--fill);flex:none}
.ytthumb img{width:100%;height:100%;object-fit:cover;display:block}
.ytthumb .dur{position:absolute;bottom:4px;inset-inline-end:4px;background:rgba(0,0,0,.75);color:#fff;font-size:10px;font-weight:800;border-radius:5px;padding:1.5px 5px}
.ytmeta{flex:1;min-width:0}
.ytmeta b{display:block;font-size:13.5px;font-weight:800;line-height:1.45;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.ytmeta span{color:var(--sub);font-size:11.5px;display:block;margin-top:3px}
.qrow{display:flex;align-items:center;gap:12px;padding:12px 10px;border-radius:14px;border:.5px solid transparent;transition:.12s;cursor:pointer}
.qrow:active{background:var(--fill)}
.qrow.sel{background:var(--fill);border-color:var(--sep)}
.qrow .radio{width:21px;height:21px;border-radius:50%;border:1.6px solid var(--faint);flex:none;transition:.15s;position:relative}
.qrow.sel .radio{border-color:var(--acc);border-width:6.5px}

/* ---------- conf result ---------- */
code.k{font-family:var(--mono);font-size:12px;background:var(--fill);border-radius:8px;padding:3px 8px;color:var(--acc2);direction:ltr;unicode-bidi:embed}
.epbox{display:flex;align-items:center;gap:10px;background:var(--fill);border-radius:14px;padding:12px;margin:10px 0}
.epbox .e{flex:1;min-width:0;font-family:var(--mono);font-size:12.5px;font-weight:700;direction:ltr;unicode-bidi:embed;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* ---------- misc ---------- */
.note{display:flex;gap:9px;background:var(--fill);border-radius:14px;padding:11px 13px;font-size:12px;color:var(--sub);line-height:1.7;margin:10px 0}
.note b{color:var(--txt)}
.note.blue{background:rgba(10,132,255,.1);color:var(--acc2)}
html[data-theme="dark"] .note.blue{color:#6EB8FF}
.skel{position:relative;overflow:hidden;background:var(--fill);border-radius:14px;height:44px;margin-bottom:10px}
.skel::after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(140,140,150,.22),transparent);animation:shim 1.15s infinite}
@keyframes shim{from{transform:translateX(-100%)}to{transform:translateX(100%)}}
.empty{text-align:center;color:var(--faint);font-size:13px;padding:26px 10px;line-height:2}
.empty .e{font-size:34px;margin-bottom:4px}
.toast{
  position:fixed;bottom:calc(96px + env(safe-area-inset-bottom));left:50%;transform:translateX(-50%) translateY(16px);
  background:var(--sheet);backdrop-filter:blur(18px);color:var(--txt);border:1px solid var(--sep);
  padding:11px 18px;border-radius:999px;font-size:13px;font-weight:800;box-shadow:var(--shadow2);
  opacity:0;pointer-events:none;transition:.25s;z-index:99;max-width:86vw;text-align:center;
}
.toast.on{opacity:1;transform:translateX(-50%) translateY(0)}
.copybox{
  background:var(--fill);border-radius:14px;padding:11px 13px;font-family:var(--mono);font-size:11.5px;
  direction:ltr;unicode-bidi:embed;word-break:break-all;max-height:110px;overflow:auto;color:var(--acc2);
}
.link{color:var(--acc);text-decoration:none;font-weight:800}
.divider{height:.5px;background:var(--sep);margin:12px 0}
.kv{display:flex;justify-content:space-between;align-items:center;padding:9px 4px;border-bottom:.5px solid var(--sep);font-size:13px}
.kv:last-child{border-bottom:none}
.kv .k{color:var(--sub);font-weight:700}
.kv .v{font-weight:800;text-align:start}
.sticky-cta{position:sticky;bottom:calc(74px + env(safe-area-inset-bottom));z-index:30;padding-top:8px}
</style>
</head>
<body>

<div class="wrap">
  <div class="topbar">
    <div class="tb">
      <div class="brand">
        <div class="logo">🛡️</div>
        <div class="bt"><h1 id="brandTitle">AutoVless</h1><small id="brandSub">پنل ضد فیلترینگ</small></div>
      </div>
      <div class="tb-actions">
        <button class="iconbtn" id="btnLang" onclick="toggleLang()">🌐</button>
        <button class="iconbtn" id="btnTheme" onclick="cycleTheme()">◐</button>
      </div>
    </div>
    <div class="pagetitle" id="pageTitle">خانه</div>
    <div class="pagesub" id="pageSub">وضعیت سرویس‌ها و دسترسی سریع</div>
  </div>

  <!-- ================= HOME ================= -->
  <div class="view on" id="v-home">
    <div class="hero">
      <h2 id="heroTitle">کانفیگ‌ساز رایگان وایرگارد</h2>
      <p id="heroText">اندپوینت تمیز + ضد فیلترینگ AmneziaWG + دانلودر یوتیوب</p>
      <div class="row" id="heroStats"><span class="pill">…</span></div>
    </div>

    <div class="grid2">
      <button class="tile" onclick="go('wg')">
        <div class="ico g-blue">🛡️</div>
        <div class="tt" data-t="tile_wg_t">کانفیگ وایرگارد</div>
        <div class="ss" data-t="tile_wg_s">WARP و ضد فیلترینگ</div>
      </button>
      <button class="tile" onclick="go('yt')">
        <div class="ico g-red">🎬</div>
        <div class="tt" data-t="tile_yt_t">دانلودر یوتیوب</div>
        <div class="ss" data-t="tile_yt_s">با تامنیل و بدون محدودیت حجم</div>
      </button>
      <button class="tile" onclick="go('ig')">
        <div class="ico g-red">📸</div>
        <div class="tt" data-t="tile_ig_t">دانلودر اینستاگرام</div>
        <div class="ss" data-t="tile_ig_s">ریلز، پست و کروسل</div>
      </button>
      <button class="tile" onclick="go('tools')">
        <div class="ico g-teal">✈️</div>
        <div class="tt" data-t="tile_mt_t">پروکسی تلگرام</div>
        <div class="ss" data-t="tile_mt_s">MTProto سالم و تست‌شده</div>
      </button>
      <button class="tile" onclick="go('tools')">
        <div class="ico g-orange">📶</div>
        <div class="tt" data-t="tile_ip_t">آی‌پی تمیز اپراتورها</div>
        <div class="ss" data-t="tile_ip_s">همراه اول، ایرانسل، مخابرات</div>
      </button>
    </div>

    <div class="sec" data-t="sec_status">وضعیت زنده سرویس</div>
    <div class="card tight" id="statusCard"><div class="skel"></div><div class="skel" style="height:26px"></div></div>

    <div class="sec" data-t="sec_quick">دسترسی سریع</div>
    <div class="card tight">
      <div class="rows">
        <div class="row tappable" onclick="go('wg')"><div class="ric g-green">⚡</div><div class="rt"><b data-t="q_awg">کانفیگ ضد فیلترینگ قوی</b><span data-t="q_awg_s">AmneziaWG با سرور اختصاصی</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="openSupport()"><div class="ric g-indigo">💬</div><div class="rt"><b data-t="q_sup">پشتیبانی</b><span data-t="q_sup_s">مشکل در اتصال؟ پیام بدهید</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="go('tools')"><div class="ric g-blue">📱</div><div class="rt"><b data-t="q_apps">برنامه‌های پیشنهادی</b><span data-t="q_apps_s">اپ مناسب گوشی شما</span></div><div class="rend">›</div></div>
      </div>
    </div>
  </div>

  <!-- ================= WIREGUARD ================= -->
  <div class="view" id="v-wg">
    <div class="card">
      <div class="sec" style="margin-top:0" data-t="wg_engine">موتور کانفیگ</div>
      <div class="seg" id="segEngine">
        <button class="on" onclick="pickEngine('warp')">🌐 وارپ (رایگان)</button>
        <button onclick="pickEngine('awg')">🛡 ضد فیلترینگ</button>
      </div>
      <div class="note" id="engineNote"></div>

      <div class="sec" data-t="wg_device">دستگاه شما</div>
      <div class="seg" id="segPlat">
        <button onclick="pickPlat('android')">🤖 اندروید</button>
        <button class="on" onclick="pickPlat('ios')">🍏 آیفون</button>
        <button onclick="pickPlat('windows')">🪟 ویندوز</button>
      </div>

      <div id="modeWrap">
        <div class="sec" data-t="wg_mode">مسیر آی‌پی</div>
        <div class="seg" id="segMode">
          <button class="on" onclick="pickMode('ipv4')">IPv4</button>
          <button onclick="pickMode('ipv6')">IPv6</button>
        </div>
        <div class="note" id="modeNote"></div>
      </div>
    </div>

    <div class="sticky-cta"><button class="btn primary" id="btnGen" onclick="generateWG()">⚡ ساخت کانفیگ</button></div>
    <div id="wgResult"></div>
  </div>

  <!-- ================= YOUTUBE ================= -->
  <div class="view" id="v-yt">
    <div class="card">
      <div class="sec" style="margin-top:0" data-t="yt_link">لینک ویدیو</div>
      <input class="inp" id="ytUrl" data-ph="yt_ph" placeholder="https://youtu.be/…" dir="ltr" style="text-align:start">
      <div style="height:10px"></div>
      <button class="btn primary" id="ytFetchBtn" onclick="ytFetch()">🔎 دریافت اطلاعات</button>
      <div class="note" id="ytHint" data-html="yt_hint"><b>💡 دانلود مستقیم داخل مینی‌اپ:</b> هر حجمی تا حدود ۱.۵ گیگ — فایل‌های بزرگ از طریق مرورگر ذخیره می‌شوند.</div>
    </div>
    <div id="ytResult"></div>
  </div>

  <!-- ================= INSTAGRAM ================= -->
  <div class="view" id="v-ig">
    <div class="card">
      <div class="sec" style="margin-top:0" data-t="ig_link">لینک پست یا ریلز</div>
      <input class="inp" id="igUrl" data-ph="ig_ph" placeholder="https://www.instagram.com/reel/…" dir="ltr" style="text-align:start">
      <div style="height:10px"></div>
      <button class="btn primary" id="igFetchBtn" onclick="igFetch()">🔎 دریافت اطلاعات</button>
      <div class="note" id="igHint" data-html="ig_hint"><b>💡 واقعی و بدون لاگین:</b> پست‌های عمومی، ریلز، IGTV و کروسل — ویدیو و عکس با کیفیت اصلی.</div>
    </div>
    <div id="igResult"></div>
  </div>

  <!-- ================= TOOLS ================= -->
  <div class="view" id="v-tools">
    <div class="sec" style="margin-top:2px">✈️ <span data-t="t_mt">پروکسی تلگرام (MTProto)</span></div>
    <div class="card tight" id="mtCard"><div class="skel"></div><div class="skel" style="height:26px"></div></div>

    <div class="sec">📶 <span data-t="t_ips">آی‌پی تمیز اپراتورها</span></div>
    <div class="card">
      <div class="seg small" id="segOp">
        <button class="on" onclick="pickOp('mci')">🔵 همراه اول</button>
        <button onclick="pickOp('mtn')">🟡 ایرانسل</button>
        <button onclick="pickOp('mkh')">🟢 مخابرات</button>
      </div>
      <div class="rows" id="ipRows"><div class="empty"><div class="e">…</div></div></div>
    </div>

    <div class="sec">📱 <span data-t="t_apps">برنامه‌های پیشنهادی</span></div>
    <div class="card tight" id="appsCard"></div>

    <div class="sec">📖 <span data-t="t_guide">آموزش اتصال</span></div>
    <div class="card tight" id="guideCard"></div>

    <div class="sec">⚙️ <span data-t="t_set">تنظیمات و پشتیبانی</span></div>
    <div class="card tight">
      <div class="rows">
        <div class="row"><div class="ric g-indigo">🎨</div><div class="rt"><b data-t="set_theme">ظاهر برنامه</b><span data-t="set_theme_s">روشن، تیره یا خودکار</span></div>
          <div class="rend"><div class="seg small" style="margin:0;width:130px" id="segTheme">
            <button onclick="setTheme('auto')" class="on">خودکار</button><button onclick="setTheme('light')">روشن</button><button onclick="setTheme('dark')">تیره</button>
          </div></div></div>
        <div class="row tappable" onclick="openSupport()"><div class="ric g-green">💬</div><div class="rt"><b data-t="set_sup">تماس با پشتیبانی</b><span data-t="set_sup_s">تلگرام</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="ticketFlow()"><div class="ric g-orange">✉️</div><div class="rt"><b data-t="set_ticket">ارسال پیام به مدیر</b><span data-t="set_ticket_s">مشکل یا پیشنهاد</span></div><div class="rend">›</div></div>
      </div>
    </div>
  </div>
</div>

<div class="tabbar"><div class="in">
  <button class="tab on" id="tab-home" onclick="go('home')"><span class="ti">🏠</span><span class="tt" data-t="tab_home">خانه</span></button>
  <button class="tab" id="tab-wg" onclick="go('wg')"><span class="ti">🛡️</span><span class="tt" data-t="tab_wg">وایرگارد</span></button>
  <button class="tab" id="tab-yt" onclick="go('yt')"><span class="ti">🎬</span><span class="tt" data-t="tab_yt">یوتیوب</span></button>
  <button class="tab" id="tab-ig" onclick="go('ig')"><span class="ti">📸</span><span class="tt" data-t="tab_ig">اینستاگرام</span></button>
  <button class="tab" id="tab-tools" onclick="go('tools')"><span class="ti">🧰</span><span class="tt" data-t="tab_tools">ابزارها</span></button>
</div></div>

<div class="toast" id="toast"></div>

<script>
"use strict";
/* ============================ core ============================ */
const API = '/api/v4.1';
const TG = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
const LS = window.localStorage;
const S = {
  lang: LS.getItem('av_lang') || 'fa',
  theme: LS.getItem('av_theme') || 'auto',
  bs: null,
  wg: { engine: 'warp', platform: 'ios', mode: 'ipv4', busy: false },
  yt: { info: null, jid: null, fid: null, poll: null, lastState: null },
  ig: { info: null, jid: null, fid: null, poll: null },
  op: 'mci',
};
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const T = {
  fa: {
    title:'AutoVless', sub:'پنل ضد فیلترینگ', tab_home:'خانه', tab_wg:'وایرگارد', tab_yt:'یوتیوب', tab_tools:'ابزارها',
    home_t:'خانه', home_s:'وضعیت سرویس‌ها و دسترسی سریع',
    heroTitle:'کانفیگ‌ساز رایگان وایرگارد', heroText:'اندپوینت تمیز + ضد فیلترینگ AmneziaWG + دانلودر یوتیوب',
    tile_wg_t:'کانفیگ وایرگارد', tile_wg_s:'WARP و ضد فیلترینگ',
    tile_yt_t:'دانلودر یوتیوب', tile_yt_s:'با تامنیل و بدون محدودیت حجم',
    tile_ig_t:'دانلودر اینستاگرام', tile_ig_s:'ریلز، پست و کروسل',
    tile_mt_t:'پروکسی تلگرام', tile_mt_s:'MTProto سالم و تست‌شده',
    tile_ip_t:'آی‌پی تمیز اپراتورها', tile_ip_s:'همراه اول، ایرانسل، مخابرات',
    sec_status:'وضعیت زنده سرویس', sec_quick:'دسترسی سریع',
    q_awg:'کانفیگ ضد فیلترینگ قوی', q_awg_s:'AmneziaWG با سرور اختصاصی',
    q_sup:'پشتیبانی', q_sup_s:'مشکل در اتصال؟ پیام بدهید',
    q_apps:'برنامه‌های پیشنهادی', q_apps_s:'اپ مناسب گوشی شما',
    wg_t:'کانفیگ‌ساز وایرگارد', wg_s:'دو موتور: WARP رایگان و ضد فیلترینگ اختصاصی',
    wg_engine:'موتور کانفیگ', wg_device:'دستگاه شما', wg_mode:'مسیر آی‌پی',
    warp_note:'<b>WARP کلودفلر:</b> رایگان و نامحدود؛ اندپوینت تمیز خودکار + نویز ضد DPI روی لینک.',
    awg_note:'<b>ضد فیلترینگ (AmneziaWG):</b> کانفیگ با بسته‌های مزاحم QUIC/TLS و هدرهای مخفی روی سرور اختصاصی پنل — قوی‌ترین حالت برای اختلال سنگین.',
    mode_note_4:'IPv4 مسیر اصلی و سازگار با همه اپراتورهاست.',
    mode_note_6:'IPv6 مسیر جایگزین است؛ اگر IPv4 کند یا قطع بود امتحانش کنید.',
    btn_gen:'⚡ ساخت کانفیگ', gen_busy:'⏳ در حال ساخت…',
    r_ready:'کانفیگ آماده شد', r_endpoint:'اندپوینت سالم', r_dns:'DNS داخلی کانفیگ', r_ping:'پینگ',
    r_copy:'📋 کپی لینک اتصال', r_conf:'⬇️ دانلود فایل کانفیگ', r_copyconf:'📋 کپی متن کانفیگ',
    apps_android:'اپ پیشنهادی: v2rayNG / MahsaNG / Hiddify', apps_ios:'اپ پیشنهادی: Streisand (لینک اتصال) یا Amnezia (فایل)', apps_windows:'اپ پیشنهادی: Amnezia / Hiddify / WireSock',
    apps_android_awg:'اپ مناسب: AmneziaVPN (فایل را ایمپورت کنید)', apps_ios_awg:'اپ مناسب: AmneziaVPN از اپ‌استور (فایل را ایمپورت کنید)', apps_windows_awg:'اپ مناسب: AmneziaVPN برای ویندوز (فایل را ایمپورت کنید)',
    guide_import:'۱) لینک را کپی کنید ۲) در اپ «Import from Clipboard» بزنید ۳) اتصال را روشن کنید. اگر اولین تلاش وصل نشد، ۵ ثانیه بعد دوباره وصل شوید.',
    guide_awg:'فایل را دانلود و در اپ Amnezia ایمپورت کنید. DNS و ضد فیلترینگ داخل خود کانفیگ فعال است.',
    yt_t:'دانلودر یوتیوب', yt_s:'تامنیل، کیفیت‌ها و دانلود داخل مینی‌اپ',
    yt_link:'لینک ویدیو', yt_ph:'https://youtu.be/…', yt_fetch:'🔎 دریافت اطلاعات', yt_fetching:'⏳ در حال دریافت…',
    yt_hint:'<b>💡 دانلود مستقیم داخل مینی‌اپ:</b> هر حجمی تا حدود ۱.۵ گیگ — فایل‌های بزرگ از طریق مرورگر ذخیره می‌شوند.',
    yt_pick:'کیفیت را انتخاب کنید', yt_dl:'⬇️ شروع دانلود', yt_ready:'✅ دانلود کامل شد — ذخیره فایل',
    yt_dl_big:'این فایل بزرگ است و در مرورگر ذخیره می‌شود (خارج از محدودیت تلگرام)',
    yt_open_file:'⬇️ ذخیره فایل', yt_err:'خطا', yt_big:'حجم بالا', yt_speed:'سرعت', yt_eta:'زمان باقی‌مانده',
    tab_ig:'اینستاگرام',
    ig_t:'دانلودر اینستاگرام', ig_s:'ریلز، پست، کروسل — واقعی و بدون لاگین',
    ig_link:'لینک پست یا ریلز', ig_ph:'https://www.instagram.com/reel/…', ig_fetch:'🔎 دریافت اطلاعات', ig_fetching:'⏳ در حال دریافت…',
    ig_hint:'<b>💡 واقعی و بدون لاگین:</b> پست‌های عمومی، ریلز، IGTV و کروسل — ویدیو و عکس با کیفیت اصلی.',
    ig_pick:'رسانه را انتخاب کنید', ig_dl:'⬇️ شروع دانلود', ig_ready:'✅ آماده — ذخیره فایل',
    ig_video:'ویدیو', ig_photo:'عکس', ig_owner:'دسته',
    t_mt:'پروکسی تلگرام (MTProto)', t_ips:'آی‌پی تمیز اپراتورها', t_apps:'برنامه‌های پیشنهادی', t_guide:'آموزش اتصال', t_set:'تنظیمات و پشتیبانی',
    set_theme:'ظاهر برنامه', set_theme_s:'روشن، تیره یا خودکار', set_sup:'تماس با پشتیبانی', set_sup_s:'تلگرام',
    set_ticket:'ارسال پیام به مدیر', set_ticket_s:'مشکل یا پیشنهاد',
    th_auto:'خودکار', th_light:'روشن', th_dark:'تیره',
    guide_title:'📚 راهنمای سریع اتصال',
    guide_body:'<b>وایرگارد:</b> لینک را کپی → در اپ → Import from Clipboard → روشن.<br><b>فایل کانفیگ:</b> دانلود → ایمپورت در Amnezia.<br><b>نکته:</b> اگر یک اندپوینت وصل نشد، دکمه «ساخت مجدد» را بزنید تا اندپوینت تازه بگیرید.',
    ticket_title:'✉️ پیام به مدیر',
    ticket_body:'متن پیام را بنویسید؛ مستقیم برای مدیر ارسال می‌شود.',
    ticket_send:'📨 ارسال', ticket_ok:'پیام شما ارسال شد — ممنون!',
    copied:'کپی شد ✅', copy_fail:'کپی نشد — دستی کپی کنید', generic_err:'خطا — دوباره تلاش کنید',
    net_err:'ارتباط با سرور برقرار نشد — اینترنت را چک کنید',
    no_mt:'فعلاً پروکسی فعالی پیدا نشد — بعداً دوباره چک کنید',
    no_ips:'آی‌پی فعالی برای این اپراتور نیست',
    st_pool:'استخر اندپوینت', st_best:'بهترین پینگ', st_awg:'سرور ضد فیلترینگ', st_users:'کاربران فعال',
    online:'آنلاین', offline:'قطع',
    lat_ago:'دقایقی پیش',
  },
  en: {
    title:'AutoVless', sub:'Anti-filter panel', tab_home:'Home', tab_wg:'WireGuard', tab_yt:'YouTube', tab_tools:'Tools',
    home_t:'Home', home_s:'Live status & quick access',
    heroTitle:'Free WireGuard Config Maker', heroText:'Clean endpoints + AmneziaWG anti-filter + YouTube downloader',
    tile_wg_t:'WireGuard Config', tile_wg_s:'WARP & anti-filter',
    tile_yt_t:'YouTube Downloader', tile_yt_s:'Thumbnails, big files',
    tile_ig_t:'Instagram Downloader', tile_ig_s:'Reels, posts & carousels',
    tile_mt_t:'Telegram Proxy', tile_mt_s:'Tested MTProto proxies',
    tile_ip_t:'Clean IPs', tile_ip_s:'MCI, MTN, TCI operators',
    sec_status:'Live status', sec_quick:'Quick access',
    q_awg:'Strong anti-filter config', q_awg_s:'AmneziaWG on our own server',
    q_sup:'Support', q_sup_s:'Connection issues? Message us',
    q_apps:'Recommended apps', q_apps_s:'The right app for your device',
    wg_t:'WireGuard Maker', wg_s:'Two engines: free WARP & dedicated anti-filter',
    wg_engine:'Config engine', wg_device:'Your device', wg_mode:'IP path',
    warp_note:'<b>Cloudflare WARP:</b> free & unlimited; auto clean endpoint + client-side DPI noise.',
    awg_note:'<b>Anti-Filter (AmneziaWG):</b> QUIC/TLS junk + hidden headers on our own server — strongest mode under heavy shutdowns.',
    mode_note_4:'IPv4 is the main path, compatible with every carrier.',
    mode_note_6:'IPv6 is the alternative path; try it when IPv4 is slow or blocked.',
    btn_gen:'⚡ Build config', gen_busy:'⏳ Building…',
    r_ready:'Config ready', r_endpoint:'Healthy endpoint', r_dns:'Built-in DNS', r_ping:'Ping',
    r_copy:'📋 Copy connect link', r_conf:'⬇️ Download .conf', r_copyconf:'📋 Copy conf text',
    apps_android:'Apps: v2rayNG / MahsaNG / Hiddify', apps_ios:'Apps: Streisand (link) or Amnezia (file)', apps_windows:'Apps: Amnezia / Hiddify / WireSock',
    apps_android_awg:'App: AmneziaVPN (import the file)', apps_ios_awg:'App: AmneziaVPN from App Store (import the file)', apps_windows_awg:'App: AmneziaVPN for Windows (import the file)',
    guide_import:'1) copy the link 2) Import from Clipboard in the app 3) connect. If the first try fails, reconnect after 5 seconds.',
    guide_awg:'Download the file and import it into Amnezia. DNS and anti-filter are built into the config.',
    yt_t:'YouTube Downloader', yt_s:'Thumbnail, qualities & in-app download',
    yt_link:'Video link', yt_ph:'https://youtu.be/…', yt_fetch:'🔎 Fetch info', yt_fetching:'⏳ Fetching…',
    yt_hint:'<b>💡 In-app download:</b> up to ~1.5 GB — big files are saved via the browser.',
    yt_pick:'Pick a quality', yt_dl:'⬇️ Start download', yt_ready:'✅ Ready — save file',
    yt_dl_big:'This file is large and saves via the browser (outside Telegram limits)',
    yt_open_file:'⬇️ Save file', yt_err:'Error', yt_big:'Big file', yt_speed:'Speed', yt_eta:'ETA',
    tab_ig:'Instagram',
    ig_t:'Instagram Downloader', ig_s:'Reels, posts, carousels — real, no login',
    ig_link:'Post or reel link', ig_ph:'https://www.instagram.com/reel/…', ig_fetch:'🔎 Fetch info', ig_fetching:'⏳ Fetching…',
    ig_hint:'<b>💡 Real & login-free:</b> public posts, reels, IGTV and carousels — original-quality video and photos.',
    ig_pick:'Pick a media', ig_dl:'⬇️ Start download', ig_ready:'✅ Ready — save file',
    ig_video:'Video', ig_photo:'Photo', ig_owner:'Owner',
    t_mt:'Telegram Proxy (MTProto)', t_ips:'Clean IPs by operator', t_apps:'Recommended apps', t_guide:'Connection guide', t_set:'Settings & support',
    set_theme:'Appearance', set_theme_s:'Light, dark or auto', set_sup:'Contact support', set_sup_s:'Telegram',
    set_ticket:'Message the admin', set_ticket_s:'Issue or suggestion',
    th_auto:'Auto', th_light:'Light', th_dark:'Dark',
    guide_title:'📚 Quick connection guide',
    guide_body:'<b>WireGuard:</b> copy link → app → Import from Clipboard → connect.<br><b>Conf file:</b> download → import into Amnezia.<br><b>Tip:</b> if an endpoint fails, tap rebuild to get a fresh one.',
    ticket_title:'✉️ Message the admin',
    ticket_body:'Write your message; it goes straight to the admin.',
    ticket_send:'📨 Send', ticket_ok:'Message sent — thank you!',
    copied:'Copied ✅', copy_fail:'Copy failed — copy manually', generic_err:'Error — try again',
    net_err:'Cannot reach the server — check your internet',
    no_mt:'No active proxy right now — check again later',
    no_ips:'No live IP for this operator',
    st_pool:'Endpoint pool', st_best:'Best ping', st_awg:'Anti-filter server', st_users:'Active users',
    online:'Online', offline:'Down',
    lat_ago:'a while ago',
  }
};
const tr = (k) => (T[S.lang] && T[S.lang][k]) || T.fa[k] || k;

function applyLang() {
  document.documentElement.lang = S.lang;
  document.documentElement.dir = S.lang === 'fa' ? 'rtl' : 'ltr';
  LS.setItem('av_lang', S.lang);
  $('brandTitle').textContent = tr('title');
  $('brandSub').textContent = tr('sub');
  document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = tr(el.getAttribute('data-t')); });
  document.querySelectorAll('[data-html]').forEach((el) => { el.innerHTML = tr(el.getAttribute('data-html')); });
  const ph = $('ytUrl'); if (ph) ph.placeholder = tr('yt_ph');
  const phIg = $('igUrl'); if (phIg) phIg.placeholder = tr('ig_ph');
  const cur = $('pageTitle').getAttribute('data-view') || 'home';
  setHeader(cur);
  $('segTheme').querySelectorAll('button').forEach((b, i) => { b.textContent = [tr('th_auto'), tr('th_light'), tr('th_dark')][i]; });
  renderApps(); renderGuide(); renderStatus(); renderEngineNote(); renderModeNote();
}

function setHeader(view) {
  const map = {
    home: ['home_t', 'home_s'], wg: ['wg_t', 'wg_s'], yt: ['yt_t', 'yt_s'],
    ig: ['ig_t', 'ig_s'], tools: ['t_set', 't_apps'],
  };
  const m = map[view] || map.home;
  $('pageTitle').textContent = tr(m[0]);
  $('pageSub').textContent = view === 'tools' ? tr('t_apps') : tr(m[1]);
  $('pageTitle').setAttribute('data-view', view);
}

function go(view) {
  document.querySelectorAll('.view').forEach((v) => v.classList.remove('on'));
  const target = $('v-' + view) || $('v-home');
  target.classList.add('on');
  document.querySelectorAll('.tab').forEach((t) => t.classList.remove('on'));
  const tb = $('tab-' + view); if (tb) tb.classList.add('on');
  setHeader(view);
  window.scrollTo({ top: 0, behavior: 'smooth' });
  if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged();
  if (view === 'tools') { loadMtproto(); loadIps(); }
}

function toast(msg) {
  const t = $('toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove('on'), 2300);
}

async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json' };
  try {
    if (TG && TG.initData) headers['X-Telegram-Init-Data'] = TG.initData;
  } catch (e) {}
  const res = await fetch(API + path, {
    method: opts.method || 'GET',
    headers,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch (e) {}
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function copyText(txt, okMsg) {
  const done = () => { toast(okMsg || tr('copied')); if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success'); };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(txt).then(done).catch(() => fallbackCopy(txt, done));
  } else fallbackCopy(txt, done);
}
function fallbackCopy(txt, done) {
  try {
    const ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); document.body.removeChild(ta); done();
  } catch (e) { toast(tr('copy_fail')); }
}

/* ============================ theme ============================ */
function applyTheme() {
  let dark = false;
  if (S.theme === 'dark') dark = true;
  else if (S.theme === 'auto') {
    try { dark = !!(TG && TG.colorScheme === 'dark'); } catch (e) {}
    if (!TG && window.matchMedia) dark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  }
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  const seg = $('segTheme');
  if (seg) seg.querySelectorAll('button').forEach((b) => b.classList.remove('on'));
  const idx = S.theme === 'auto' ? 0 : S.theme === 'light' ? 1 : 2;
  if (seg) seg.querySelectorAll('button')[idx].classList.add('on');
  $('btnTheme').textContent = dark ? '☀' : '◐';
}
function setTheme(t) { S.theme = t; LS.setItem('av_theme', t); applyTheme(); if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged(); }
function cycleTheme() { setTheme(S.theme === 'auto' ? 'light' : S.theme === 'light' ? 'dark' : 'auto'); }
function toggleLang() { S.lang = S.lang === 'fa' ? 'en' : 'fa'; applyLang(); }

/* ============================ home ============================ */
function fmtDur(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0');
}
function renderStatus() {
  const c = $('statusCard');
  if (!S.bs) return;
  const w = S.bs.warp || {}, a = S.bs.awg || {};
  const ping = w.ping ? Math.round(w.ping) + ' ms' : '—';
  c.innerHTML = '<div class="rows">'
    + '<div class="row"><div class="ric g-blue">🌐</div><div class="rt"><b>' + tr('st_pool') + '</b><span>' + esc(w.ep4 || '—') + '</span></div><div class="rend badge b-ok"><span class="dot"></span>' + tr('online') + '</div></div>'
    + '<div class="row"><div class="ric g-teal">⚡</div><div class="rt"><b>' + tr('st_best') + '</b><span>' + (w.v4_count || 0) + ' v4 • ' + (w.v6_count || 0) + ' v6</span></div><div class="rend">' + ping + '</div></div>'
    + '<div class="row"><div class="ric g-indigo">🛡️</div><div class="rt"><b>' + tr('st_awg') + '</b><span>' + esc(a.endpoint || '—') + '</span></div><div class="rend">' + (a.peers || 0) + ' 👥</div></div>'
    + '</div>';
}
async function boot() {
  applyTheme();
  try { if (TG) { TG.ready(); TG.expand(); if (TG.setHeaderColor) TG.setHeaderColor('#F2F2F7'); } } catch (e) {}
  applyLang();
  try {
    S.bs = await api('/bootstrap');
    if (S.bs.lang) { S.lang = S.bs.lang; LS.setItem('av_lang', S.lang); applyLang(); }
    if (S.bs.locked) {
      $('heroTitle').textContent = S.bs.lock_type === 'tg' ? '🔒' : '🎬';
      $('heroText').textContent = S.bs.lock_text || '';
      $('heroStats').innerHTML = '<a class="pill" href="' + esc(S.bs.lock_url || '#') + '" style="text-decoration:none">🔓 Open / Unlock</a>';
      return;
    }
    const w = S.bs.warp || {};
    $('heroStats').innerHTML =
      '<span class="pill">🟢 <b>' + (w.v4_count || 0) + '</b> v4</span>'
      + '<span class="pill">🟢 <b>' + (w.v6_count || 0) + '</b> v6</span>'
      + '<span class="pill">⚡ <b>' + (w.ping ? Math.round(w.ping) + 'ms' : '—') + '</b></span>';
    renderStatus();
  } catch (e) {
    $('heroStats').innerHTML = '<span class="pill">⚠️ ' + esc(tr('net_err')) + '</span>';
    $('statusCard').innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(tr('net_err')) + '</div>';
  }
}

/* ============================ wireguard ============================ */
function renderEngineNote() {
  $('engineNote').innerHTML = tr(S.wg.engine === 'warp' ? 'warp_note' : 'awg_note');
  $('segEngine').querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', (i === 0) === (S.wg.engine === 'warp')));
  $('modeWrap').style.display = S.wg.engine === 'warp' ? '' : 'none';
}
function renderModeNote() {
  const note = $('modeNote');
  if (note) note.innerHTML = tr(S.wg.mode === 'ipv4' ? 'mode_note_4' : 'mode_note_6');
  const seg = $('segMode');
  if (seg) seg.querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', (i === 0) === (S.wg.mode === 'ipv4')));
}
function pickEngine(e) { S.wg.engine = e; renderEngineNote(); haptic(); }
function pickPlat(p) {
  S.wg.platform = p;
  $('segPlat').querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', ['android', 'ios', 'windows'][i] === p));
  haptic();
}
function pickMode(m) { S.wg.mode = m; renderModeNote(); haptic(); }
function haptic() { if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged(); }

function appsText(platform, engine) {
  if (engine === 'awg') return tr('apps_' + platform + '_awg');
  return tr('apps_' + platform);
}

function dlBlob(name, text) {
  try {
    const blob = new Blob([text], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return true;
  } catch (e) { return false; }
}

async function generateWG() {
  if (S.wg.busy) return;
  const btn = $('btnGen');
  S.wg.busy = true;
  btn.disabled = true; btn.textContent = tr('gen_busy');
  try {
    let res;
    if (S.wg.engine === 'warp') {
      res = await api('/warp/generate', { method: 'POST', body: { ip_mode: S.wg.mode, platform: S.wg.platform } });
    } else {
      res = await api('/awg/generate', { method: 'POST', body: { platform: S.wg.platform } });
    }
    renderWGResult(res);
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } catch (e) {
    toast(e.message && e.message.length < 120 ? e.message : tr('generic_err'));
  } finally {
    S.wg.busy = false; btn.disabled = false; btn.textContent = tr('btn_gen');
  }
}

function renderWGResult(res) {
  const box = $('wgResult');
  const ping = res.ping_ms ? Math.round(res.ping_ms) + ' ms' : '—';
  const link = res.wireguard_uri || '';
  const conf = res.conf || res.amnezia_conf || '';
  const fname = res.filename || res.amnezia_filename || 'config.conf';
  const dns = res.dns || '1.1.1.1';
  box.innerHTML = '<div class="card">'
    + '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px"><span class="badge b-ok"><span class="dot"></span>' + esc(tr('r_ready')) + '</span><span class="badge b-acc">' + esc(S.wg.engine === 'awg' ? 'AmneziaWG 🛡' : 'WARP 🌐') + '</span><span class="badge b-warn">⚡ ' + esc(ping) + '</span></div>'
    + '<div class="epbox"><div class="e">' + esc(res.endpoint || '') + '</div><button class="iconbtn" onclick="copyText(\'' + esc(res.endpoint || '').replace(/'/g, '') + '\')">📋</button></div>'
    + '<div class="kv"><span class="k">' + esc(tr('r_dns')) + '</span><span class="v"><code class="k">' + esc(dns) + '</code></span></div>'
    + (link ? '<div style="height:10px"></div><button class="btn primary" onclick="copyText(window.__wglb, undefined)">' + esc(tr('r_copy')) + '</button>' : '')
    + (conf ? '<div style="height:10px"></div><div class="btnrow"><button class="btn ghost" onclick="dlBlob(window.__wgf, window.__wgc) || toast(tr(\'copy_fail\'))">' + esc(tr('r_conf')) + '</button><button class="btn subtle" onclick="copyText(window.__wgc, undefined)">' + esc(tr('r_copyconf')) + '</button></div>' : '')
    + '<div class="divider"></div>'
    + '<div class="note blue">📱 ' + esc(appsText(S.wg.platform, S.wg.engine)) + '</div>'
    + '<div class="note">📚 ' + esc(tr(S.wg.engine === 'awg' ? 'guide_awg' : 'guide_import')) + '</div>'
    + '</div>';
  window.__wglb = link; window.__wgc = conf; window.__wgf = fname;
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function saveFile(u) {
  try { if (TG && TG.openLink) { TG.openLink(u); return; } } catch (e) {}
  const a = document.createElement('a');
  a.href = u; a.target = '_blank'; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
}

/* ============================ youtube ============================ */
async function ytFetch() {
  const url = $('ytUrl').value.trim();
  if (!url) { toast(tr('yt_hint').replace(/<[^>]+>/g, '')); return; }
  const btn = $('ytFetchBtn');
  btn.disabled = true; btn.textContent = tr('yt_fetching');
  $('ytResult').innerHTML = '<div class="card"><div class="skel"></div><div class="skel" style="height:26px"></div><div class="skel" style="height:26px"></div></div>';
  try {
    const data = await api('/yt/info', { method: 'POST', body: { url } });
    S.yt.info = data; S.yt.jid = data.job_id; S.yt.fid = null; S.yt.lastState = null;
    renderYtInfo(data);
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } catch (e) {
    $('ytResult').innerHTML = '<div class="card"><div class="empty"><div class="e">😕</div>' + esc(e.message || tr('generic_err')) + '</div></div>';
  } finally {
    btn.disabled = false; btn.textContent = tr('yt_fetch');
  }
}

function thumbSrc(raw) {
  if (!raw) return '';
  return API + '/thumb?url=' + encodeURIComponent(raw);
}

function renderYtInfo(d) {
  const box = $('ytResult');
  let rows = '';
  const choices = d.choices || [];
  choices.forEach((c, i) => {
    const emo = c.kind === 'mp4' ? '🎬' : '🎵';
    const big = !c.tg_ok;
    rows += '<div class="qrow' + (i === 0 ? ' sel' : '') + '" onclick="pickQuality(\'' + c.id + '\',this)">'
      + '<div class="radio"></div><div class="ric ' + (c.kind === 'mp4' ? 'g-red' : 'g-orange') + '">' + emo + '</div>'
      + '<div class="rt"><b>' + esc(c.label) + '</b><span>' + (big ? esc(tr('yt_dl_big')) : 'Telegram ✓') + '</span></div>'
      + (big ? '<div class="rend badge b-warn">' + esc(tr('yt_big')) + '</div>' : '<div class="rend badge b-ok">TG</div>')
      + '</div>';
  });
  const tsrc = thumbSrc(d.thumbnail);
  box.innerHTML = '<div class="card">'
    + '<div class="ytcard">'
    + '<div class="ytthumb">' + (tsrc ? '<img src="' + esc(tsrc) + '" alt="" loading="lazy">' : '') + (d.duration ? '<span class="dur">' + fmtDur(d.duration) + '</span>' : '') + '</div>'
    + '<div class="ytmeta"><b>' + esc(d.title || '') + '</b><span>' + esc(d.channel || '') + '</span></div>'
    + '</div>'
    + '<div class="divider"></div><div class="sec" style="margin:6px 0">' + esc(tr('yt_pick')) + '</div>'
    + '<div class="rows">' + rows + '</div>'
    + '<div style="height:12px"></div><button class="btn primary" id="ytDlBtn" onclick="ytStart()">' + esc(tr('yt_dl')) + '</button>'
    + '</div><div id="ytProg"></div>';
  S.yt.fid = choices.length ? choices[0].id : null;
}

function pickQuality(fid, el) {
  S.yt.fid = fid;
  document.querySelectorAll('#ytResult .qrow').forEach((r) => r.classList.remove('sel'));
  el.classList.add('sel');
  haptic();
}

function fmtSpeed(bps) {
  if (!bps) return '—';
  const mb = bps / (1024 * 1024);
  return (mb >= 1 ? mb.toFixed(1) : (bps / 1024).toFixed(0) + 'K') + ' MB/s';
}
function fmtEta(sec) {
  if (!sec || sec < 0) return '—';
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return m ? m + 'm ' + s + 's' : s + 's';
}

async function ytStart() {
  if (!S.yt.jid || !S.yt.fid) return;
  const prog = $('ytProg');
  prog.innerHTML = '<div class="card">'
    + '<div style="font-weight:800;font-size:14px;margin-bottom:10px" id="ypTitle">⏳ ' + esc(tr('yt_dl')) + '</div>'
    + '<div class="prog"><i id="ypBar" style="width:2%"></i></div>'
    + '<div class="prostats"><span id="ypPct">2%</span><span id="ypSpd">—</span><span id="ypEta">—</span></div>'
    + '<div id="ypMsg" style="margin-top:10px;color:var(--sub);font-size:12px"></div></div>';
  prog.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  try { await api('/yt/start', { method: 'POST', body: { job_id: S.yt.jid, fid: S.yt.fid } }); } catch (e) {
    $('ypMsg').textContent = e.message || tr('generic_err');
    return;
  }
  if (S.yt.poll) clearInterval(S.yt.poll);
  S.yt.poll = setInterval(ytPoll, 1400);
  ytPoll();
}

async function ytPoll() {
  if (!S.yt.jid) { clearInterval(S.yt.poll); return; }
  let st;
  try { st = await api('/yt/status?jid=' + encodeURIComponent(S.yt.jid)); } catch (e) { return; }
  const bar = $('ypBar'), pct = $('ypPct'), spd = $('ypSpd'), eta = $('ypEta'), msg = $('ypMsg'), ttl = $('ypTitle');
  if (!bar) { clearInterval(S.yt.poll); return; }
  if (st.status === 'downloading') {
    bar.style.width = Math.max(2, st.pct) + '%';
    pct.textContent = Math.max(2, st.pct) + '%';
    spd.textContent = tr('yt_speed') + ': ' + fmtSpeed(st.speed);
    eta.textContent = tr('yt_eta') + ': ' + fmtEta(st.eta);
  } else if (st.status === 'processing') {
    ttl.textContent = '⚙️ ' + tr('yt_ready');
    bar.style.width = '97%';
    msg.textContent = '…';
  } else if (st.status === 'done') {
    clearInterval(S.yt.poll);
    bar.style.width = '100%'; pct.textContent = '100%';
    ttl.textContent = '✅ ' + tr('yt_ready');
    const fileUrl = API + '/yt/file?jid=' + encodeURIComponent(S.yt.jid) + '&fid=' + encodeURIComponent(S.yt.fid || '');
    msg.innerHTML = '<button class="btn primary" style="margin-top:8px" onclick="saveFile(\'' + esc(fileUrl) + '\')">' + esc(tr('yt_open_file')) + '</button>'
      + '<div style="margin-top:8px;font-size:11.5px">' + esc(tr('yt_dl_big')) + ' — 💡 ' + (S.lang === 'fa' ? 'اگر دانلود شروع نشد، لینک را کپی و در مرورگر (Safari/Chrome) باز کنید.' : 'If the download does not start, copy the link and open it in Safari/Chrome.') + '</div>';
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } else if (st.status === 'error') {
    clearInterval(S.yt.poll);
    ttl.textContent = '❌ ' + tr('yt_err');
    msg.textContent = st.error || tr('generic_err');
  }
}

/* ============================ instagram ============================ */
async function igFetch() {
  const url = $('igUrl').value.trim();
  if (!url) { toast(tr('ig_hint').replace(/<[^>]+>/g, '')); return; }
  const btn = $('igFetchBtn');
  btn.disabled = true; btn.textContent = tr('ig_fetching');
  $('igResult').innerHTML = '<div class="card"><div class="skel"></div><div class="skel" style="height:26px"></div><div class="skel" style="height:26px"></div></div>';
  try {
    const data = await api('/ig/info', { method: 'POST', body: { url } });
    S.ig.info = data; S.ig.jid = data.job_id; S.ig.fid = null;
    renderIgInfo(data);
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } catch (e) {
    $('igResult').innerHTML = '<div class="card"><div class="empty"><div class="e">😕</div>' + esc(e.message || tr('generic_err')) + '</div></div>';
  } finally {
    btn.disabled = false; btn.textContent = tr('ig_fetch');
  }
}

function renderIgInfo(d) {
  const box = $('igResult');
  let rows = '';
  const items = d.items || [];
  items.forEach((it, i) => {
    const emo = it.kind === 'video' ? '🎬' : '🖼';
    const sz = it.size_mb > 0 ? ' (~' + it.size_mb + 'MB)' : '';
    const lbl = (it.kind === 'video' ? tr('ig_video') : tr('ig_photo')) + ' #' + (i + 1) + sz;
    rows += '<div class="qrow' + (i === 0 ? ' sel' : '') + '" onclick="pickIgMedia(\'' + it.id + '\',this)">'
      + '<div class="radio"></div><div class="ric ' + (it.kind === 'video' ? 'g-red' : 'g-teal') + '">' + emo + '</div>'
      + '<div class="rt"><b>' + esc(lbl) + '</b><span>' + esc(d.owner || '') + '</span></div>'
      + (it.kind === 'video' ? '<div class="rend badge b-ok">MP4</div>' : '<div class="rend badge b-acc">JPG</div>')
      + '</div>';
  });
  const tsrc = thumbSrc(d.thumbnail);
  box.innerHTML = '<div class="card">'
    + '<div class="ytcard">'
    + '<div class="ytthumb">' + (tsrc ? '<img src="' + esc(tsrc) + '" alt="" loading="lazy">' : '') + (d.duration ? '<span class="dur">' + fmtDur(d.duration) + '</span>' : '') + '</div>'
    + '<div class="ytmeta"><b>@' + esc(d.owner || '') + '</b><span>' + esc((d.title || '').slice(0, 90)) + '</span></div>'
    + '</div>'
    + '<div class="divider"></div><div class="sec" style="margin:6px 0">' + esc(tr('ig_pick')) + '</div>'
    + '<div class="rows">' + rows + '</div>'
    + '<div style="height:12px"></div><button class="btn primary" onclick="igStart()">' + esc(tr('ig_dl')) + '</button>'
    + '</div><div id="igProg"></div>';
  S.ig.fid = items.length ? items[0].id : null;
}

function pickIgMedia(fid, el) {
  S.ig.fid = fid;
  document.querySelectorAll('#igResult .qrow').forEach((r) => r.classList.remove('sel'));
  el.classList.add('sel');
  haptic();
}

async function igStart() {
  if (!S.ig.jid || !S.ig.fid) return;
  const prog = $('igProg');
  prog.innerHTML = '<div class="card">'
    + '<div style="font-weight:800;font-size:14px;margin-bottom:10px" id="ipTitle">⏳ ' + esc(tr('ig_dl')) + '</div>'
    + '<div class="prog"><i id="ipBar" style="width:2%"></i></div>'
    + '<div class="prostats"><span id="ipPct">2%</span><span id="ipSpd">—</span><span id="ipEta">—</span></div>'
    + '<div id="ipMsg" style="margin-top:10px;color:var(--sub);font-size:12px"></div></div>';
  prog.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  try { await api('/ig/start', { method: 'POST', body: { job_id: S.ig.jid, fid: S.ig.fid } }); } catch (e) {
    $('ipMsg').textContent = e.message || tr('generic_err');
    return;
  }
  if (S.ig.poll) clearInterval(S.ig.poll);
  S.ig.poll = setInterval(igPoll, 1400);
  igPoll();
}

async function igPoll() {
  if (!S.ig.jid) { clearInterval(S.ig.poll); return; }
  let st;
  try { st = await api('/ig/status?jid=' + encodeURIComponent(S.ig.jid)); } catch (e) { return; }
  const bar = $('ipBar'), pct = $('ipPct'), spd = $('ipSpd'), eta = $('ipEta'), msg = $('ipMsg'), ttl = $('ipTitle');
  if (!bar) { clearInterval(S.ig.poll); return; }
  if (st.status === 'downloading') {
    bar.style.width = Math.max(2, st.pct) + '%';
    pct.textContent = Math.max(2, st.pct) + '%';
    spd.textContent = tr('yt_speed') + ': ' + fmtSpeed(st.speed);
    eta.textContent = tr('yt_eta') + ': ' + fmtEta(st.eta);
  } else if (st.status === 'done') {
    clearInterval(S.ig.poll);
    bar.style.width = '100%'; pct.textContent = '100%';
    ttl.textContent = '✅ ' + tr('ig_ready');
    const fileUrl = API + '/ig/file?jid=' + encodeURIComponent(S.ig.jid) + '&fid=' + encodeURIComponent(S.ig.fid || '');
    msg.innerHTML = '<button class="btn primary" style="margin-top:8px" onclick="saveFile(\'' + esc(fileUrl) + '\')">' + esc(tr('yt_open_file')) + '</button>'
      + '<div style="margin-top:8px;font-size:11.5px">💡 ' + (S.lang === 'fa' ? 'اگر دانلود شروع نشد، لینک را کپی و در مرورگر باز کنید.' : 'If the download does not start, copy the link and open it in a browser.') + '</div>';
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } else if (st.status === 'error') {
    clearInterval(S.ig.poll);
    ttl.textContent = '❌ ' + tr('yt_err');
    msg.textContent = st.error || tr('generic_err');
  }
}

/* ============================ tools ============================ */
async function loadMtproto() {
  const c = $('mtCard');
  try {
    const d = await api('/mtproto');
    if (!d.proxies || !d.proxies.length) { c.innerHTML = '<div class="empty"><div class="e">✈️</div>' + esc(tr('no_mt')) + '</div>'; return; }
    let rows = '';
    d.proxies.slice(0, 8).forEach((p) => {
      const link = p.tg_url || p.link || '';
      const ms = p.ping_ms || p.latency_ms;
      rows += '<div class="row tappable" onclick="copyText(\'' + esc(link).replace(/'/g, '') + '\')">'
        + '<div class="ric g-teal">✈️</div><div class="rt"><b>' + esc(p.server || p.host || 'proxy') + ' : ' + esc(p.port || '') + '</b><span>' + esc(p.description || p.country || '') + '</span></div>'
        + (ms ? '<div class="rend badge b-ok">⚡' + esc(Math.round(ms)) + 'ms</div>' : '<div class="rend badge b-acc">TG</div>')
        + '</div>';
    });
    c.innerHTML = '<div class="rows">' + rows + '</div><div style="padding:8px 4px;color:var(--faint);font-size:11px">' + (S.lang === 'fa' ? 'روی هر پروکسی بزنید تا لینکش کپی شود' : 'Tap any proxy to copy its link') + '</div>';
  } catch (e) {
    c.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(tr('net_err')) + '</div>';
  }
}

function pickOp(op) {
  S.op = op;
  $('segOp').querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', ['mci', 'mtn', 'mkh'][i] === op));
  loadIps(); haptic();
}
async function loadIps() {
  const c = $('ipRows');
  c.innerHTML = '<div class="skel"></div><div class="skel" style="height:26px"></div>';
  try {
    const d = await api('/ips?op=' + S.op);
    const ips = (d.ips || []).slice(0, 8);
    if (!ips.length) { c.innerHTML = '<div class="empty"><div class="e">📶</div>' + esc(tr('no_ips')) + '</div>'; return; }
    let rows = '';
    ips.forEach((x) => {
      const ms = x.latency_ms ? Math.round(x.latency_ms) + ' ms' : '—';
      rows += '<div class="row tappable" onclick="copyText(\'' + esc(x.ip) + '\')">'
        + '<div class="ric g-orange">🌐</div><div class="rt"><b dir="ltr">' + esc(x.ip) + '</b><span>' + esc(x.source || 'clean') + '</span></div><div class="rend">' + esc(ms) + '</div></div>';
    });
    c.innerHTML = '<div class="rows">' + rows + '</div>';
  } catch (e) {
    c.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(tr('net_err')) + '</div>';
  }
}

const APP_LINKS = {
  android: [
    ['v2rayNG', 'https://play.google.com/store/apps/details?id=com.v2ray.v2rayng'],
    ['MahsaNG', 'https://github.com/V2rayRoot/Mahsa-NG/releases'],
    ['Hiddify', 'https://hiddify.com'],
    ['AmneziaVPN', 'https://play.google.com/store/apps/details?id=org.amnezia.vpn'],
  ],
  ios: [
    ['Streisand', 'https://apps.apple.com/app/streisand/id637376913'],
    ['AmneziaVPN', 'https://apps.apple.com/app/amneziavpn/id6482760228'],
  ],
  windows: [
    ['AmneziaVPN', 'https://github.com/amnezia-vpn/client/releases'],
    ['Hiddify', 'https://hiddify.com'],
    ['WireSock', 'https://www.wiresock.net'],
  ],
};
function renderApps() {
  const c = $('appsCard');
  if (!c) return;
  const plat = S.wg.platform;
  const links = (APP_LINKS[plat] || APP_LINKS.android).map((a) =>
    '<div class="row tappable" onclick="window.open(\'' + a[1] + '\',\'_blank\')">'
    + '<div class="ric g-blue">⬇️</div><div class="rt"><b>' + esc(a[0]) + '</b></div><div class="rend">›</div></div>').join('');
  c.innerHTML = '<div class="rows">' + links + '</div>';
}
function renderGuide() {
  const c = $('guideCard');
  if (!c) return;
  c.innerHTML = '<div class="note" style="margin:0"><div>' + tr('guide_body') + '</div></div>';
}

function openSupport() {
  const url = (S.bs && S.bs.support_url) || '';
  if (url) window.open(url, '_blank');
  else toast(S.lang === 'fa' ? 'پشتیبانی تنظیم نشده' : 'Support not set');
}

async function ticketFlow() {
  const txt = prompt(tr('ticket_body'));
  if (!txt || !txt.trim()) return;
  try {
    await api('/support/ticket', { method: 'POST', body: { text: txt.trim().slice(0, 1500) } });
    toast(tr('ticket_ok'));
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } catch (e) { toast(tr('generic_err')); }
}

/* ============================ boot ============================ */
document.addEventListener('DOMContentLoaded', () => {
  applyTheme();
  boot();
  if (window.matchMedia) {
    try { window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme()); } catch (e) {}
  }
});
</script>
</body>
</html>
'''
