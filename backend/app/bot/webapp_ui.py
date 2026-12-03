"""V4.4 Mini App UI — iPhone-minimal PRO theme.

Full iOS-style redesign: SF Pro / Vazirmatn typography, iOS system palette
(light/dark/auto), frosted-glass top bar with large titles, grouped rounded
cards, segmented controls, iOS list rows, bottom tab bar, haptics, skeletons.

Features mirrored from the bot (and upgraded):
  - WireGuard maker: 100% free Cloudflare WARP with WarpScout-clean endpoints,
    AmneziaWG anti-DPI noise conf + stock conf + noise URI, device + IPv4/IPv6
    pickers, copy link, .conf downloads, app guides. (The old server-routed
    AmneziaWG "anti-filter" engine was fully removed — no traffic goes through
    our own server.)
  - YouTube downloader: thumbnail (served through the origin /thumb proxy so
    it renders inside Iran) + channel + duration card, quality list,
    in-app download with live progress bar, HTTP file delivery (bypasses the
    Telegram 45 MB limit), saved via Telegram.WebApp.openLink.
  - Instagram downloader ("اینستاگرام دانلودر"): real anonymous extraction of
    public posts/reels (video + photo + carousel), same in-app download pipeline.
  - MTProto proxies with ONE-TAP CONNECT buttons (tg://proxy deep link) + copy.
  - Admin area (only for owner_telegram_ids): live overview stats, WarpScout
    scan controls with live progress, WARP endpoint pools, user management
    (search, pagination, ban/unban).
"""

MINI_APP_HTML = r'''<!DOCTYPE html>
<html lang="fa" dir="rtl" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no">
<title>FreeWG</title>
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

/* ---------- admin (V4.4) ---------- */
.statgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.stat{background:var(--card);border:1px solid var(--sep);border-radius:14px;padding:12px 10px;text-align:center;box-shadow:var(--shadow)}
.stat .n{font-size:19px;font-weight:900;color:var(--txt)}
.stat .l{font-size:10.5px;color:var(--sub);font-weight:700;margin-top:3px}
.stat.warn .n{color:var(--warn)}
.stat.good .n{color:var(--ok)}
.stat.bad .n{color:var(--bad)}
.adminrow{display:flex;align-items:center;gap:10px;padding:11px 2px;border-bottom:1px solid var(--sep)}
.adminrow:last-child{border-bottom:none}
.adminrow .av{width:36px;height:36px;border-radius:50%;background:var(--fill);display:flex;align-items:center;justify-content:center;font-size:16px;flex:none}
.adminrow .nm{flex:1;min-width:0}
.adminrow .nm b{font-size:13px;display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.adminrow .nm span{font-size:10.5px;color:var(--sub)}
.miniact{border:none;border-radius:10px;padding:7px 12px;font-size:11.5px;font-weight:800;font-family:inherit;transition:.15s;-webkit-user-select:none;user-select:none}
.miniact:active{transform:scale(.94)}
.miniact.ban{background:rgba(255,59,48,.12);color:var(--bad)}
.miniact.unban{background:rgba(52,199,89,.14);color:var(--ok)}
.searchbox{display:flex;gap:8px;margin-bottom:10px}
.searchbox .inp{flex:1}
.pager{display:flex;gap:8px;justify-content:center;align-items:center;padding-top:10px}
.pager button{border:1px solid var(--sep);background:var(--card);color:var(--txt);border-radius:10px;padding:7px 14px;font-weight:800;font-family:inherit;font-size:12.5px}
.pager button:disabled{opacity:.4}
.pager span{color:var(--sub);font-size:12px;font-weight:800}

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
        <div class="bt"><h1 id="brandTitle">FreeWG</h1><small id="brandSub">سرویس رایگان وایرگارد</small></div>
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
      <p id="heroText">اندپوینت تمیز + ضد اختلال + دانلود یوتیوب و اینستاگرام</p>
      <div class="row" id="heroStats"><span class="pill">…</span></div>
    </div>

    <div class="grid2">
      <button class="tile" onclick="go('wg')">
        <div class="ico g-blue">🛡️</div>
        <div class="tt" data-t="tile_wg_t">کانفیگ وایرگارد</div>
        <div class="ss" data-t="tile_wg_s">WARP رایگان + ضد اختلال</div>
      </button>
      <button class="tile" onclick="go('yt')">
        <div class="ico g-red">🎬</div>
        <div class="tt" data-t="tile_yt_t">دانلودر یوتیوب</div>
        <div class="ss" data-t="tile_yt_s">با تامنیل و بدون محدودیت حجم</div>
      </button>
      <button class="tile" onclick="go('ig')">
        <div class="ico g-green">📸</div>
        <div class="tt" data-t="tile_ig_t">اینستاگرام دانلودر</div>
        <div class="ss" data-t="tile_ig_s">ریلز، پست و کروسل</div>
      </button>
      <button class="tile" onclick="go('tools')">
        <div class="ico g-teal">✈️</div>
        <div class="tt" data-t="tile_mt_t">پروکسی تلگرام</div>
        <div class="ss" data-t="tile_mt_s">اتصال با یک کلیک</div>
      </button>
      <button class="tile" onclick="go('tools')">
        <div class="ico g-orange">📶</div>
        <div class="tt" data-t="tile_ip_t">آی‌پی تمیز اپراتورها</div>
        <div class="ss" data-t="tile_ip_s">همراه اول، ایرانسل، مخابرات</div>
      </button>
      <button class="tile" onclick="go('tools')">
        <div class="ico g-indigo">🧰</div>
        <div class="tt">جعبه ابزار</div>
        <div class="ss">تبدیل فرمت فایل‌ها — ۶۰+ فرمت</div>
      </button>
    </div>

    <div class="sec" data-t="sec_status">وضعیت زنده سرویس</div>
    <div class="card tight" id="statusCard"><div class="skel"></div><div class="skel" style="height:26px"></div></div>

    <div class="sec" data-t="sec_quick">دسترسی سریع</div>
    <div class="card tight">
      <div class="rows">
        <div class="row tappable" onclick="go('wg')"><div class="ric g-green">⚡</div><div class="rt"><b data-t="q_wg">کانفیگ وایرگارد رایگان</b><span data-t="q_wg_s">WARP با اندپوینت تمیز و نویز ضد اختلال</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="go('ig')"><div class="ric g-green">📸</div><div class="rt"><b data-t="q_ig">اینستاگرام دانلودر</b><span data-t="q_ig_s">ویدیو و عکس با کیفیت اصلی</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="openSupport()"><div class="ric g-indigo">💬</div><div class="rt"><b data-t="q_sup">پشتیبانی</b><span data-t="q_sup_s">مشکل در اتصال؟ پیام بدهید</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="go('tools')"><div class="ric g-blue">📱</div><div class="rt"><b data-t="q_apps">برنامه‌های پیشنهادی</b><span data-t="q_apps_s">اپ مناسب گوشی شما</span></div><div class="rend">›</div></div>
      </div>
    </div>
  </div>

  <!-- ================= WIREGUARD ================= -->
  <div class="view" id="v-wg">
    <div class="card">
      <div class="sec" style="margin-top:0" data-t="wg_engine">موتور کانفیگ</div>
      <div class="note" id="engineNote"></div>

      <div class="sec" data-t="wg_device">دستگاه شما</div>
      <div class="seg" id="segPlat">
        <button onclick="pickPlat('android')">🤖 اندروید</button>
        <button class="on" onclick="pickPlat('ios')">🍏 آیفون</button>
        <button onclick="pickPlat('windows')">🪟 ویندوز</button>
      </div>

      <div class="sec" data-t="wg_mode">نوع اندپوینت</div>
      <div class="seg" id="segMode">
        <button class="on" onclick="pickMode('ipv4')">🟢 IPv4</button>
        <button onclick="pickMode('ipv6')">🔵 IPv6</button>
        <button onclick="pickMode('both')">🟢🔵 هر دو</button>
      </div>
      <div class="note" id="modeNote"></div>
      <div class="note" id="poolNote" style="margin-top:6px"></div>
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
    <div class="sec" style="margin-top:2px">🧰 <span>جعبه ابزار</span></div>
    <div class="card" id="cvCard">
      <div class="rows" id="tbTools">
        <div class="row tappable" onclick="tbTool('pick')"><div class="ric g-indigo">🔄</div><div class="rt"><b>تبدیل فرمت فایل‌ها</b><span>۶۰+ فرمت — صوت 🎵 ویدیو 🎬 عکس 🖼 سند 📄</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('mp3')"><div class="ric g-red">🎬</div><div class="rt"><b>ویدیو به MP3</b><span>استخراج صدا در یک کلیک</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('compress')"><div class="ric g-teal">🗜</div><div class="rt"><b>فشرده‌سازی عکس</b><span>کاهش حجم تا ~۹۰٪ با حفظ کیفیت</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('pdf')"><div class="ric g-orange">📄</div><div class="rt"><b>عکس به PDF</b><span>ساخت فایل PDF مرتب از عکس</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="pwdOpen()"><div class="ric g-green">🔐</div><div class="rt"><b>تولید رمز امن</b><span>رمز قوی و تصادفی در لحظه</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('gif')"><div class="ric g-red">🌀</div><div class="rt"><b>ساخت GIF از ویدیو</b><span>۲۰ ثانیه اول، باکیفیت و سبک</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('trim')"><div class="ric g-red">✂️</div><div class="rt"><b>برش ویدیو / صوت</b><span>کوتاه‌سازی سریع بدون افت کیفیت</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('minfo')"><div class="ric g-blue">📊</div><div class="rt"><b>اطلاعات فایل</b><span>مدت، رزولوشن، کدک و حجم</span></div><div class="rend">›</div></div>
        <div class="row tappable" onclick="tbTool('p2i')"><div class="ric g-indigo">🖼</div><div class="rt"><b>PDF به عکس</b><span>صفحات PDF به تصویر JPG</span></div><div class="rend">›</div></div>
      </div>
      <div id="cvWork" style="display:none">
        <div id="cvPick" style="text-align:center;padding:6px 0 2px">
          <div style="font-size:32px" id="cvIcon">🔄</div>
          <div style="font-weight:800;margin:6px 0 2px;font-size:15px" id="cvTitle">تبدیل فرمت فایل‌ها</div>
          <div style="color:var(--sub);font-size:12px;font-weight:600" id="cvSub"></div>
          <button class="btn primary" style="margin-top:10px;width:100%" onclick="cvPickFile()">📎 انتخاب فایل</button>
          <input type="file" id="cvFile" style="display:none" onchange="cvFileChosen(this)">
          <button class="btn subtle" style="margin-top:8px;width:100%" onclick="tbHome()">🔙 بازگشت به ابزارها</button>
        </div>
        <div id="cvFileInfo" style="display:none"></div>
        <div id="cvFormats" style="display:none"></div>
        <div id="cvProgress" style="display:none"></div>
        <div id="cvResult" style="display:none"></div>
      </div>
      <div id="pwdBox" style="display:none">
        <div style="text-align:center;padding:4px 0">
          <div style="font-size:32px">🔐</div>
          <div style="font-weight:800;margin:6px 0 2px;font-size:15px">تولید رمز امن</div>
          <div style="color:var(--sub);font-size:12px;font-weight:600">با موتور رمزنگاری مرورگر (CSPRNG)</div>
        </div>
        <div style="font-size:12px;font-weight:700;color:var(--sub);margin-top:10px">طول رمز</div>
        <div class="seg small" id="segPwdLen" style="margin-top:4px">
          <button onclick="pwdSetLen(8)">۸</button><button onclick="pwdSetLen(12)">۱۲</button><button class="on" onclick="pwdSetLen(16)">۱۶</button><button onclick="pwdSetLen(24)">۲۴</button>
        </div>
        <div style="font-size:12px;font-weight:700;color:var(--sub);margin-top:8px">نمادها (!@#…)</div>
        <div class="seg small" id="segPwdSym" style="margin-top:4px">
          <button class="on" onclick="pwdSetSym(true)">با نماد</button><button onclick="pwdSetSym(false)">بدون نماد</button>
        </div>
        <button class="btn primary" style="margin-top:10px;width:100%" onclick="pwdGen()">⚡ تولید رمز</button>
        <div id="pwdOut" style="display:none;margin-top:10px">
          <div style="background:rgba(127,127,127,.12);border-radius:12px;padding:12px;text-align:center;direction:ltr;word-break:break-all"><b id="pwdVal" style="font-size:15px;letter-spacing:1px"></b></div>
          <div class="btnrow" style="margin-top:8px">
            <button class="btn ghost" onclick="pwdCopy()">📋 کپی</button>
            <button class="btn ghost" onclick="pwdGen()">🔁 دوباره</button>
          </div>
        </div>
        <button class="btn subtle" style="margin-top:8px;width:100%" onclick="tbHome()">🔙 بازگشت به ابزارها</button>
      </div>
      <div class="note" style="margin-top:10px">📚 <b>آموزش:</b> ابزار را انتخاب کنید ← فایل را بفرستید ← نتیجه را دانلود کنید ✅<br>🔒 فایل‌ها خصوصی‌اند و پس از ۴۵ دقیقه از سرور پاک می‌شوند.</div>
    </div>

    <div class="sec">✈️ <span data-t="t_mt">پروکسی تلگرام (MTProto)</span></div>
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

    <div class="sec">📚 <span data-t="t_help">راهنما و برنامه‌ها</span></div>
    <div class="card tight">
      <div id="appsCard"></div>
      <div style="height:1px;background:rgba(127,127,127,.15);margin:4px 0"></div>
      <div id="guideCard"></div>
    </div>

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

  <!-- ================= ADMIN (V4.7, only for admins) ================= -->
  <div class="view" id="v-admin">
    <div class="sec" style="margin-top:2px">📊 <span data-t="ad_stats">آمار کلی</span></div>
    <div class="card tight" id="adStatsCard"><div class="skel"></div><div class="skel" style="height:26px"></div></div>

    <div class="sec">🛰 <span data-t="ad_warp">وارپ و اندپوینت‌ها</span></div>
    <div class="card" id="adWarpCard">
      <div id="adWarpStatus" style="margin-bottom:8px"><div class="skel"></div></div>
      <div id="adScanStatus" style="display:none"></div>
      <div class="btnrow">
        <button class="btn primary" onclick="adEpsToggleAdd()">➕ <span data-t="ep_add">افزودن پوینت</span></button>
        <button class="btn ghost" onclick="adPingCheck()">🔎 <span data-t="ep_check">بررسی پینگ‌ها</span></button>
      </div>
      <div class="btnrow" style="margin-top:8px">
        <button class="btn primary" onclick="adWarpScan(4)">🛰 <span>اسکن IPv4</span></button>
        <button class="btn primary" onclick="adWarpScan(6)">🛰 <span>اسکن IPv6</span></button>
        <button class="btn dark" onclick="adWarpScan(0)">🚀 <span data-t="ep_scan">اسکن کامل</span></button>
      </div>
      <div id="adEpsAdd" style="display:none;margin-top:10px">
        <textarea class="inp" id="adEpsAddTxt" rows="4" style="width:100%;font-size:12px;direction:ltr" placeholder="162.159.192.1:2408&#10;[2606:4700:d0::a29f:c001]:2408"></textarea>
        <div class="note" style="margin-top:6px">⚡ <span data-t="ep_add_note">هر پوینت با Handshake واقعی از سرور خود ربات بررسی می‌شود؛ پوینت‌های دستی شما همیشه اولویت اول تحویل هستند. بدون هیچ وابستگی به سرور ایران.</span></div>
        <div class="btnrow" style="margin-top:8px">
          <button class="btn primary" onclick="adEpsAdd()">✅ جایگذاری</button>
          <button class="btn subtle" onclick="adEpsToggleAdd()">انصراف</button>
        </div>
      </div>
      <div id="adEpsList" style="margin-top:10px"></div>
      <div class="btnrow" style="margin-top:10px">
        <button class="btn subtle" onclick="adEpsClearAll()">🧹 <span data-t="ep_clear">پاک کردن همه</span></button>
      </div>
    </div>

    <!-- V9 — WarpEP pool manager (synced with the bot's Warp admin section) -->
    <div class="sec">⚡ <span>Warp (موتور WarpEP)</span></div>
    <div class="card" id="adWarpxCard">
      <div id="adWarpxStatus"><div class="skel"></div></div>
      <div id="adWarpxScanStatus" style="display:none"></div>
      <div class="btnrow" style="margin-top:8px">
        <button class="btn primary" onclick="adWarpxScan(4)">🔄 اسکن IPv4</button>
        <button class="btn primary" onclick="adWarpxScan(6)">🔄 اسکن IPv6</button>
      </div>
      <div class="btnrow" style="margin-top:8px">
        <button class="btn ghost" onclick="adWarpxPing()">🔎 پینگ‌گیری استخرها</button>
        <button class="btn subtle" onclick="adWarpxRefresh()">🔄 نوسازی</button>
      </div>
      <div id="adWarpxAdd" style="display:none;margin-top:10px">
        <div class="seg" id="adWarpxFamSeg">
          <button class="on" onclick="adWarpxPickFam(4)">➕ IPv4</button>
          <button onclick="adWarpxPickFam(6)">➕ IPv6</button>
        </div>
        <textarea class="inp" id="adWarpxAddTxt" rows="4" style="width:100%;font-size:12px;direction:ltr;margin-top:8px" placeholder="162.159.192.1:2408&#10;[2606:4700:d0::a29f:c001]:2408"></textarea>
        <div class="note" style="margin-top:6px">⚡ هر اندپوینت در ورکر پس‌زمینه اعتبارسنجی فرمت + پینگ اولیه واقعی (Handshake) می‌شود و فقط پاسخگوها ذخیره می‌شوند.</div>
        <div class="btnrow" style="margin-top:8px">
          <button class="btn primary" onclick="adWarpxAdd()">✅ افزودن</button>
          <button class="btn subtle" onclick="adWarpxToggleAdd()">انصراف</button>
        </div>
      </div>
      <div id="adWarpxList" style="margin-top:10px"></div>
      <div class="btnrow" style="margin-top:10px">
        <button class="btn primary" onclick="adWarpxIntervals()">⏱ بازه اسکن / پینگ‌گیری</button>
        <button class="btn subtle" onclick="adWarpxClearAsk()">🧹 حذف آی‌پی‌ها</button>
      </div>
    </div>

    <div class="sec">👥 <span data-t="ad_users">کاربران</span></div>
    <div class="card">
      <div class="searchbox">
        <input class="inp" id="adUserQ" data-ph="ad_search_ph" placeholder="جستجو: آیدی یا @یوزرنیم…" style="padding:10px 12px;font-size:13px">
        <button class="btn primary" style="width:auto;padding:10px 16px;border-radius:14px" onclick="adLoadUsers(0)">🔎</button>
      </div>
      <div id="adUsersList"><div class="skel"></div></div>
      <div class="pager" id="adUsersPager"></div>
    </div>
  </div>
</div>

<div class="tabbar"><div class="in">
  <button class="tab on" id="tab-home" onclick="go('home')"><span class="ti">🏠</span><span class="tt" data-t="tab_home">خانه</span></button>
  <button class="tab" id="tab-wg" onclick="go('wg')"><span class="ti">🛡️</span><span class="tt" data-t="tab_wg">وایرگارد</span></button>
  <button class="tab" id="tab-yt" onclick="go('yt')"><span class="ti">🎬</span><span class="tt" data-t="tab_yt">یوتیوب</span></button>
  <button class="tab" id="tab-ig" onclick="go('ig')"><span class="ti">📸</span><span class="tt" data-t="tab_ig">اینستاگرام</span></button>
  <button class="tab" id="tab-tools" onclick="go('tools')"><span class="ti">🧰</span><span class="tt" data-t="tab_tools">ابزارها</span></button>
  <button class="tab" id="tab-admin" onclick="go('admin')" style="display:none"><span class="ti">🛠️</span><span class="tt" data-t="tab_admin">ادمین</span></button>
</div></div>

<div class="toast" id="toast"></div>

<!-- ==================== join-lock overlay (V6.3) ==================== -->
<div id="lockOverlay" style="display:none;position:fixed;inset:0;z-index:9999;background:var(--bg,#F2F2F7);backdrop-filter:blur(10px);display:none;align-items:center;justify-content:center;padding:20px">
  <div class="card" style="max-width:340px;width:100%;text-align:center;padding:24px 18px">
    <div style="font-size:44px" id="lockIcon">🔒</div>
    <div style="font-weight:800;font-size:16px;margin:10px 0 6px" id="lockTitle">قفل عضویت</div>
    <div style="color:var(--sub);font-size:13px;line-height:1.9" id="lockText"></div>
    <a id="lockJoin" href="#" target="_blank" rel="noopener" class="btn primary" style="display:none;margin-top:14px;width:100%;text-align:center;text-decoration:none">🔓 عضویت / سابسکرایب</a>
    <button class="btn dark" style="margin-top:8px;width:100%" onclick="lockVerify()">✅ بررسی و باز کردن</button>
    <div style="color:var(--sub);font-size:11px;margin-top:10px">پس از عضویت، دکمه «بررسی» را بزنید.</div>
  </div>
</div>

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
  isAdmin: false,
  brand: LS.getItem('av_brand') || '',
  wg: { platform: 'ios', mode: 'ipv4', busy: false },
  yt: { info: null, jid: null, fid: null, poll: null, lastState: null },
  ig: { info: null, jid: null, fid: null, poll: null },
  op: 'mci',
  ad: { usersPage: 0, usersPages: 1, q: '', scanPoll: null, lastWs: null },
};
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const T = {
  fa: {
    title:'FreeWG', sub:'سرویس رایگان وایرگارد', tab_home:'خانه', tab_wg:'وایرگارد', tab_yt:'یوتیوب', tab_tools:'ابزارها', tab_admin:'ادمین',
    home_t:'خانه', home_s:'وضعیت سرویس‌ها و دسترسی سریع',
    heroTitle:'کانفیگ‌ساز رایگان وایرگارد', heroText:'اندپوینت تمیز + ضد اختلال + دانلود یوتیوب و اینستاگرام',
    tile_wg_t:'کانفیگ وایرگارد', tile_wg_s:'WARP رایگان + ضد اختلال',
    tile_yt_t:'دانلودر یوتیوب', tile_yt_s:'با تامنیل و بدون محدودیت حجم',
    tile_ig_t:'اینستاگرام دانلودر', tile_ig_s:'ریلز، پست و کروسل',
    tile_mt_t:'پروکسی تلگرام', tile_mt_s:'اتصال با یک کلیک',
    tile_ip_t:'آی‌پی تمیز اپراتورها', tile_ip_s:'همراه اول، ایرانسل، مخابرات',
    sec_status:'وضعیت زنده سرویس', sec_quick:'دسترسی سریع',
    q_wg:'کانفیگ وایرگارد رایگان', q_wg_s:'WARP با اندپوینت تمیز و نویز ضد اختلال',
    q_ig:'اینستاگرام دانلودر', q_ig_s:'ویدیو و عکس با کیفیت اصلی',
    q_sup:'پشتیبانی', q_sup_s:'مشکل در اتصال؟ پیام بدهید',
    q_apps:'برنامه‌های پیشنهادی', q_apps_s:'اپ مناسب گوشی شما',
    wg_t:'کانفیگ‌ساز وایرگارد', wg_s:'WARP رایگان با نویز ضد اختلال AmneziaWG',
    wg_engine:'موتور کانفیگ', wg_device:'دستگاه شما', wg_mode:'مسیر آی‌پی',
    warp_note:'<b>WARP کلودفلر (رایگان):</b> بهترین اندپوینت با موتور اسکن هوشمند انتخاب می‌شود و کانفیگ با بسته‌های نویز AmneziaWG ارسال می‌شود تا DPI نتواند اتصال را شناسایی و قطع کند.',
    mode_note_4:'IPv4 مسیر اصلی و سازگار با همه اپراتورهاست.',
    mode_note_6:'IPv6 مسیر جایگزین است؛ اگر IPv4 کند یا قطع بود امتحانش کنید.',
    mode_note_both:'هر دو نوع: ۴ اندپوینت IPv4 + ۴ اندپوینت IPv6 با بهترین پینگ استخر.',
    btn_gen:'⚡ ساخت کانفیگ', gen_busy:'⏳ در حال ساخت…',
    r_ready:'کانفیگ آماده شد', r_endpoint:'اندپوینت سالم', r_dns:'DNS داخلی کانفیگ', r_ping:'پینگ',
    fb_ok:'وصل شد', fb_bad:'وصل نشد',
    fb_thanks:'ممنون! این اندپوینت برای همه کاربران اولویت گرفت 🇮🇷',
    fb_retry:'ثبت شد — اندپوینت تازه با اندپوینت دیگر ساخته می‌شود…',
    ep_add:'افزودن پوینت', ep_clear:'پاک کردن همه', ep_check:'بررسی پینگ‌ها',
    ep_scan:'اسکن خودکار اندپوینت', ep_scan_busy:'اسکن در حال اجراست…', ep_scan_started:'اسکن تونل واقعی شروع شد — چند دقیقه طول می‌کشد', ep_scan_done:'اسکن کامل شد', ep_scan_none:'اسکنی در جریان نیست',
    ep_add_note:'هر پوینت با Handshake واقعی از سرور خود ربات بررسی می‌شود؛ پوینت‌های دستی شما همیشه اولویت اول تحویل هستند. بدون هیچ وابستگی به سرور ایران.',
    ep_gate:'حالت تحویل', ep_gate_ok:'مستقل (بدون سرور ایران)', ep_rank_note:'اولویت تحویل: ✋ دستی ادمین > ⚡ پینگ سرور — برای حذف روی 🗑 بزنید.',
    ep_ping_ok:'بررسی کامل شد — سالم:',
    ep_count:'پوینت‌ها', ep_ir_ok:'تأییدشده (تاریخی)', ep_votes:'رأی کاربران',
    ep_empty:'استخر خالی است — با «افزودن پوینت» شروع کنید',
    ep_confirm_clear:'همه پوینت‌ها (اسکن‌شده + دستی) پاک شوند؟',
    r_copy:'📋 کپی لینک اتصال', r_awgconf:'🥇 دانلود فایل نویزدار (Amnezia/Hiddify)', r_conf:'🥈 دانلود فایل استاندارد (WireGuard)', r_copyconf:'📋 کپی متن کانفیگ',
    apps_android:'اپ پیشنهادی: v2rayNG / Hiddify / Karing', apps_ios:'اپ پیشنهادی: Streisand / V2Box / Karing', apps_windows:'اپ پیشنهادی: Hiddify / v2rayN / Karing',
    guide_import:'۱) فایل نویزدار را دانلود و در Amnezia / Hiddify ایمپورت کنید (یا لینک را کپی و Import from Clipboard) ۲) اتصال را روشن کنید. ۳) اگر وصل نشد، دکمه «ساخت مجدد» را بزنید تا اندپوینت تازه بگیرید.',
    yt_t:'دانلودر یوتیوب', yt_s:'تامنیل، کیفیت‌ها و دانلود داخل مینی‌اپ',
    yt_link:'لینک ویدیو', yt_ph:'https://youtu.be/…', yt_fetch:'🔎 دریافت اطلاعات', yt_fetching:'⏳ در حال دریافت…',
    yt_hint:'<b>💡 دانلود مستقیم داخل مینی‌اپ:</b> هر حجمی تا حدود ۱.۵ گیگ — فایل‌های بزرگ از طریق مرورگر ذخیره می‌شوند.',
    yt_pick:'کیفیت را انتخاب کنید', yt_dl:'⬇️ شروع دانلود', yt_ready:'✅ دانلود کامل شد — ذخیره فایل',
    yt_dl_big:'این فایل بزرگ است و در مرورگر ذخیره می‌شود (خارج از محدودیت تلگرام)',
    yt_open_file:'⬇️ ذخیره فایل', yt_err:'خطا', yt_big:'حجم بالا', yt_speed:'سرعت', yt_eta:'زمان باقی‌مانده',
    tab_ig:'اینستاگرام',
    ig_t:'اینستاگرام دانلودر', ig_s:'ریلز، پست، کروسل — واقعی و بدون لاگین',
    ig_link:'لینک پست یا ریلز', ig_ph:'https://www.instagram.com/reel/…', ig_fetch:'🔎 دریافت اطلاعات', ig_fetching:'⏳ در حال دریافت…',
    ig_hint:'<b>💡 واقعی و بدون لاگین:</b> پست‌های عمومی، ریلز، IGTV و کروسل — ویدیو و عکس با کیفیت اصلی.',
    ig_pick:'رسانه را انتخاب کنید', ig_dl:'⬇️ شروع دانلود', ig_ready:'✅ آماده — ذخیره فایل',
    ig_video:'ویدیو', ig_photo:'عکس', ig_owner:'دسته',
    t_mt:'پروکسی تلگرام (MTProto)', t_ips:'آی‌پی تمیز اپراتورها', t_help:'راهنما و برنامه‌ها', t_apps:'برنامه‌های پیشنهادی', t_guide:'آموزش اتصال', t_set:'تنظیمات و پشتیبانی',
    mt_connect:'🔌 اتصال', mt_hint:'روی دکمه «اتصال» بزنید تا مستقیم در تلگرام وصل شود؛ یا لینک را کپی کنید.',
    tools_t:'ابزارها و سرویس‌ها', tools_s:'جعبه ابزار، پروکسی تلگرام، آی‌پی تمیز و راهنما',
    set_theme:'ظاهر برنامه', set_theme_s:'روشن، تیره یا خودکار', set_sup:'تماس با پشتیبانی', set_sup_s:'تلگرام',
    set_ticket:'ارسال پیام به مدیر', set_ticket_s:'مشکل یا پیشنهاد',
    th_auto:'خودکار', th_light:'روشن', th_dark:'تیره',
    guide_title:'📚 راهنمای سریع اتصال',
    guide_body:'<b>وایرگارد:</b> فایل نویزدار را در Amnezia / Hiddify ایمپورت کنید (یا لینک را در Streisand / v2rayNG).<br><b>نکته:</b> اگر یک اندپوینت وصل نشد، دکمه «ساخت مجدد» را بزنید تا اندپوینت تازه بگیرید.',
    ticket_title:'✉️ پیام به مدیر',
    ticket_body:'متن پیام را بنویسید؛ مستقیم برای مدیر ارسال می‌شود.',
    ticket_send:'📨 ارسال', ticket_ok:'پیام شما ارسال شد — ممنون!',
    copied:'کپی شد ✅', copy_fail:'کپی نشد — دستی کپی کنید', generic_err:'خطا — دوباره تلاش کنید',
    net_err:'ارتباط با سرور برقرار نشد — اینترنت را چک کنید',
    no_mt:'فعلاً پروکسی فعالی پیدا نشد — بعداً دوباره چک کنید',
    no_ips:'آی‌پی فعالی برای این اپراتور نیست',
    st_pool:'استخر اندپوینت', st_best:'بهترین پینگ', st_users:'کاربران فعال',
    online:'آنلاین', offline:'قطع',
    lat_ago:'دقایقی پیش',
    ad_stats:'آمار کلی', ad_warp:'وارپ و اندپوینت‌ها', ad_users:'کاربران',
    ad_search_ph:'جستجو: آیدی یا @یوزرنیم…',
    ad_u_total:'کاربر', ad_u_active:'فعال ۲۴ ساعت', ad_u_banned:'مسدود', ad_u_cfg:'کانفیگ ساخته‌شده',
    ad_ban:'مسدود', ad_unban:'رفع مسدودی', ad_confirm_ban:'مسدود شود؟', ad_cfgs:'کانفیگ',
    mt_refresh:'🔄 دریافت پروکسی‌های جدید', mt_refreshing:'⏳ در حال دریافت و تست…',
  },
  en: {
    title:'FreeWG', sub:'Free WireGuard service', tab_home:'Home', tab_wg:'WireGuard', tab_yt:'YouTube', tab_tools:'Tools', tab_admin:'Admin',
    home_t:'Home', home_s:'Live status & quick access',
    heroTitle:'Free WireGuard Config Maker', heroText:'Clean endpoints + anti-DPI noise + YouTube & Instagram downloader',
    tile_wg_t:'WireGuard Config', tile_wg_s:'Free WARP + anti-DPI noise',
    tile_yt_t:'YouTube Downloader', tile_yt_s:'Thumbnails, big files',
    tile_ig_t:'Instagram Downloader', tile_ig_s:'Reels, posts & carousels',
    tile_mt_t:'Telegram Proxy', tile_mt_s:'One-tap connect',
    tile_ip_t:'Clean IPs', tile_ip_s:'MCI, MTN, TCI operators',
    sec_status:'Live status', sec_quick:'Quick access',
    q_wg:'Free WireGuard config', q_wg_s:'WARP with clean endpoints + anti-DPI noise',
    q_ig:'Instagram Downloader', q_ig_s:'Original-quality video & photos',
    q_sup:'Support', q_sup_s:'Connection issues? Message us',
    q_apps:'Recommended apps', q_apps_s:'The right app for your device',
    wg_t:'WireGuard Maker', wg_s:'Free WARP with AmneziaWG anti-DPI noise',
    wg_engine:'Config engine', wg_device:'Your device', wg_mode:'IP path',
    warp_note:'<b>Cloudflare WARP (free):</b> the best endpoint is picked by the smart scan engine and the config ships with AmneziaWG junk packets so DPI cannot fingerprint and kill the tunnel.',
    mode_note_4:'IPv4 is the main path, compatible with every carrier.',
    mode_note_6:'IPv6 is the alternative path; try it when IPv4 is slow or blocked.',
    mode_note_both:'Both types: 4 IPv4 + 4 IPv6 endpoints, best pool pings first.',
    btn_gen:'⚡ Build config', gen_busy:'⏳ Building…',
    r_ready:'Config ready', r_endpoint:'Healthy endpoint', r_dns:'Built-in DNS', r_ping:'Ping',
    fb_ok:'It works', fb_bad:'Not working',
    fb_thanks:'Thanks! This endpoint is now prioritized for everyone',
    fb_retry:'Noted — building a fresh config on a different endpoint…',
    ep_add:'Add endpoints', ep_clear:'Clear all', ep_check:'Check pings',
    ep_scan:'Auto-scan endpoints', ep_scan_busy:'A scan is already running…', ep_scan_started:'Real-tunnel scan started — takes a few minutes', ep_scan_done:'Scan finished', ep_scan_none:'No scan running',
    ep_add_note:'Every endpoint is checked with a REAL handshake from the bot server itself; your manual IPs are always served first. Zero dependency on any Iran server.',
    ep_gate:'Delivery mode', ep_gate_ok:'Standalone (no Iran server)', ep_rank_note:'Delivery order: ✋ manual > ⚡ server ping — tap 🗑 to delete.',
    ep_ping_ok:'Check done — alive:',
    ep_count:'Endpoints', ep_ir_ok:'Verified (historical)', ep_votes:'User votes',
    ep_empty:'Pool is empty — start with "Add endpoints"',
    ep_confirm_clear:'Clear ALL endpoints (scanned + manual)?',
    r_copy:'📋 Copy connect link', r_awgconf:'🥇 Download noised file (Amnezia/Hiddify)', r_conf:'🥈 Download stock file (WireGuard)', r_copyconf:'📋 Copy conf text',
    apps_android:'Apps: v2rayNG / Hiddify / Karing', apps_ios:'Apps: Streisand / V2Box / Karing', apps_windows:'Apps: Hiddify / v2rayN / Karing',
    guide_import:'1) download the noised file and import it into Amnezia / Hiddify (or copy the link → Import from Clipboard) 2) connect. 3) if it fails, tap rebuild to get a fresh endpoint.',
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
    t_mt:'Telegram Proxy (MTProto)', t_ips:'Clean IPs by operator', t_help:'Guide & apps', t_apps:'Recommended apps', t_guide:'Connection guide', t_set:'Settings & support',
    mt_connect:'🔌 Connect', mt_hint:'Tap Connect to connect right inside Telegram, or copy the link.',
    tools_t:'Tools & services', tools_s:'Toolbox, MTProto proxy, clean IPs & guide',
    set_theme:'Appearance', set_theme_s:'Light, dark or auto', set_sup:'Contact support', set_sup_s:'Telegram',
    set_ticket:'Message the admin', set_ticket_s:'Issue or suggestion',
    th_auto:'Auto', th_light:'Light', th_dark:'Dark',
    guide_title:'📚 Quick connection guide',
    guide_body:'<b>WireGuard:</b> import the noised file into Amnezia / Hiddify (or the link into Streisand / v2rayNG).<br><b>Tip:</b> if an endpoint fails, tap rebuild to get a fresh one.',
    ticket_title:'✉️ Message the admin',
    ticket_body:'Write your message; it goes straight to the admin.',
    ticket_send:'📨 Send', ticket_ok:'Message sent — thank you!',
    copied:'Copied ✅', copy_fail:'Copy failed — copy manually', generic_err:'Error — try again',
    net_err:'Cannot reach the server — check your internet',
    no_mt:'No active proxy right now — check again later',
    no_ips:'No live IP for this operator',
    st_pool:'Endpoint pool', st_best:'Best ping', st_users:'Active users',
    online:'Online', offline:'Down',
    lat_ago:'a while ago',
    ad_stats:'Overview', ad_warp:'Warp & endpoints', ad_users:'Users',
    ad_search_ph:'Search: id or @username…',
    ad_u_total:'users', ad_u_active:'active 24h', ad_u_banned:'banned', ad_u_cfg:'configs built',
    ad_ban:'Ban', ad_unban:'Unban', ad_confirm_ban:'Ban this user?', ad_cfgs:'configs',
    mt_refresh:'🔄 Fetch fresh proxies', mt_refreshing:'⏳ Fetching & testing…',
  }
};
const tr = (k) => (T[S.lang] && T[S.lang][k]) || T.fa[k] || k;

function applyLang() {
  document.documentElement.lang = S.lang;
  document.documentElement.dir = S.lang === 'fa' ? 'rtl' : 'ltr';
  LS.setItem('av_lang', S.lang);
  $('brandTitle').textContent = S.brand || tr('title');
  $('brandSub').textContent = tr('sub');
  document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = tr(el.getAttribute('data-t')); });
  document.querySelectorAll('[data-html]').forEach((el) => { el.innerHTML = tr(el.getAttribute('data-html')); });
  const ph = $('ytUrl'); if (ph) ph.placeholder = tr('yt_ph');
  const phIg = $('igUrl'); if (phIg) phIg.placeholder = tr('ig_ph');
  const phAd = $('adUserQ'); if (phAd) phAd.placeholder = tr('ad_search_ph');
  const cur = $('pageTitle').getAttribute('data-view') || 'home';
  setHeader(cur);
  $('segTheme').querySelectorAll('button').forEach((b, i) => { b.textContent = [tr('th_auto'), tr('th_light'), tr('th_dark')][i]; });
  renderApps(); renderGuide(); renderStatus(); renderEngineNote(); renderModeNote();
}

function setHeader(view) {
  const map = {
    home: ['home_t', 'home_s'], wg: ['wg_t', 'wg_s'], yt: ['yt_t', 'yt_s'],
    ig: ['ig_t', 'ig_s'], tools: ['tools_t', 'tools_s'], admin: ['ad_stats', 'ad_warp'],
  };
  const m = map[view] || map.home;
  $('pageTitle').textContent = tr(m[0]);
  $('pageSub').textContent = tr(m[1]);
  $('pageTitle').setAttribute('data-view', view);
}

function go(view) {
  if (view === 'admin' && !S.isAdmin) view = 'home';
  document.querySelectorAll('.view').forEach((v) => v.classList.remove('on'));
  const target = $('v-' + view) || $('v-home');
  target.classList.add('on');
  document.querySelectorAll('.tab').forEach((t) => t.classList.remove('on'));
  const tb = $('tab-' + view); if (tb) tb.classList.add('on');
  setHeader(view);
  window.scrollTo({ top: 0, behavior: 'smooth' });
  if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged();
  if (view === 'tools') { loadMtproto(); loadIps(); }
  if (view === 'wg') { renderModeNote(); renderPoolNote(); }
  if (view === 'admin') { adminOverview(); adLoadUsers(S.ad.usersPage); adLoadEps(); adWarpxLoad(); }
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
  if (res.status === 423 && data.locked) showLock(data);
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
  try { if (TG && TG.setHeaderColor) TG.setHeaderColor(dark ? '#0C0C0F' : '#F2F2F7'); } catch (e) {}
  const seg = $('segTheme');
  if (seg) seg.querySelectorAll('button').forEach((b) => b.classList.remove('on'));
  const idx = S.theme === 'auto' ? 0 : S.theme === 'light' ? 1 : 2;
  if (seg) seg.querySelectorAll('button')[idx].classList.add('on');
  $('btnTheme').textContent = dark ? '☀' : '◐';
}
function setTheme(t) { S.theme = t; LS.setItem('av_theme', t); applyTheme(); if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged(); }
function cycleTheme() { setTheme(S.theme === 'auto' ? 'light' : S.theme === 'light' ? 'dark' : 'auto'); }
function toggleLang() {
  S.lang = S.lang === 'fa' ? 'en' : 'fa';
  applyLang();
  // V7.1 — persist the choice server-side so the bot follows the same language.
  api('/lang', { method: 'POST', body: { lang: S.lang } }).catch(() => {});
}

/* ============================ home ============================ */
function fmtDur(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0');
}
function renderStatus() {
  const c = $('statusCard');
  if (!S.bs) return;
  const w = S.bs.warp || {};
  const ping = w.ping ? Math.round(w.ping) + ' ms' : '—';
  let rows = '<div class="row"><div class="ric g-blue">🌐</div><div class="rt"><b>' + tr('st_pool') + '</b><span>' + esc(w.ep4 || '—') + '</span></div><div class="rend badge b-ok"><span class="dot"></span>' + tr('online') + '</div></div>'
    + '<div class="row"><div class="ric g-teal">⚡</div><div class="rt"><b>' + tr('st_best') + '</b><span>' + (w.v4_count || 0) + ' v4 • ' + (w.v6_count || 0) + ' v6</span></div><div class="rend">' + ping + '</div></div>';
  c.innerHTML = '<div class="rows">' + rows + '</div>';
}
async function boot() {
  applyTheme();
  try { if (TG) { TG.ready(); TG.expand(); } } catch (e) {}
  applyLang();
  try {
    S.bs = await api('/bootstrap');
    if (S.bs.lang) { S.lang = S.bs.lang; LS.setItem('av_lang', S.lang); applyLang(); }
    if (S.bs.locked) { showLock(S.bs); return; }
    hideLock();
    const w = S.bs.warp || {};
    if (S.bs.brand) { S.brand = S.bs.brand; LS.setItem('av_brand', S.brand); $('brandTitle').textContent = S.brand; }
    $('heroStats').innerHTML =
      '<span class="pill">🟢 <b>' + (w.v4_count || 0) + '</b> v4</span>'
      + '<span class="pill">🟢 <b>' + (w.v6_count || 0) + '</b> v6</span>'
      + '<span class="pill">⚡ <b>' + (w.ping ? Math.round(w.ping) + 'ms' : '—') + '</b></span>';
    S.isAdmin = !!S.bs.is_admin;
    const tabAd = $('tab-admin');
    if (tabAd) tabAd.style.display = S.isAdmin ? '' : 'none';
    renderStatus();
  } catch (e) {
    const em = (e && e.message && e.message.length < 90 && !/^HTTP /.test(e.message)) ? e.message : tr('net_err');
    $('heroStats').innerHTML = '<span class="pill">⚠️ ' + esc(em) + '</span>';
    $('statusCard').innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(em) + '</div>';
  }
}

/* ============================ wireguard ============================ */
function renderEngineNote() {
  $('engineNote').innerHTML = tr('warp_note');
}
function renderModeNote() {
  const note = $('modeNote');
  if (note) note.innerHTML = tr(S.wg.mode === 'ipv4' ? 'mode_note_4' : (S.wg.mode === 'ipv6' ? 'mode_note_6' : 'mode_note_both'));
  const seg = $('segMode');
  if (seg) seg.querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', ['ipv4', 'ipv6', 'both'][i] === S.wg.mode));
  renderPoolNote();
}
async function renderPoolNote() {
  const el = $('poolNote');
  if (!el) return;
  try {
    const d = await api('/warp/pools');
    const w = (d.warpx) || {};
    el.innerHTML = '🟢 IPv4: <b>' + (w.v4_count || 0) + '/' + (w.v4_cap || 25) + '</b> • ⚡ ' + (w.best_ping_v4 != null ? Math.round(w.best_ping_v4) + 'ms' : '—')
      + ' &nbsp;|&nbsp; 🔵 IPv6: <b>' + (w.v6_count || 0) + '/' + (w.v6_cap || 25) + '</b> • ⚡ ' + (w.best_ping_v6 != null ? Math.round(w.best_ping_v6) + 'ms' : '—')
      + ' &nbsp;|&nbsp; 🖥 ورکر: ' + (w.worker_alive ? '🟢 فعال' : '🔴 خاموش');
  } catch (e) { el.innerHTML = ''; }
}
function pickPlat(p) {
  S.wg.platform = p;
  $('segPlat').querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', ['android', 'ios', 'windows'][i] === p));
  renderApps();  // keep the Tools-tab apps card in sync with the picked device
  haptic();
}
function pickMode(m) { S.wg.mode = m; renderModeNote(); haptic(); }
function haptic() { if (TG && TG.HapticFeedback) TG.HapticFeedback.selectionChanged(); }

function appsText(platform) {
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
  $('wgResult').innerHTML = '<div class="card"><div class="skel"></div><div class="skel" style="height:26px"></div><div class="skel" style="height:26px"></div><div class="skel" style="height:26px"></div></div>';
  const family = S.wg.mode === 'ipv6' ? '6' : (S.wg.mode === 'both' ? 'both' : '4');
  try {
    const res = await api('/warp/generate', { method: 'POST', body: { family, platform: S.wg.platform } });
    renderWGResult(res);
    if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
  } catch (e) {
    $('wgResult').innerHTML = '<div class="card"><div class="empty"><div class="e">😕</div>' + esc(e.message || tr('generic_err')) + '</div></div>';
  } finally {
    S.wg.busy = false; btn.disabled = false; btn.textContent = tr('btn_gen');
  }
}

function wgQRToggle(i) {
  const el = $('wgqr' + i);
  if (!el) return;
  const cfg = (window.__wgcs || [])[i] || {};
  if (!cfg.qr) { toast('QR unavailable'); return; }
  el.style.display = el.style.display === 'none' ? 'block' : 'none';
  if (el.style.display === 'block') el.innerHTML = '<img src="' + cfg.qr + '" alt="QR" style="width:190px;height:190px;image-rendering:pixelated;border-radius:12px;background:#fff;padding:8px" loading="lazy">';
}

function renderWGResult(res) {
  // V9 — WarpEP pool results: per-family configs with ping + tunnel badge,
  // tap-to-copy link box, tap-to-toggle QR, and the per-platform client guide.
  const box = $('wgResult');
  const cfgs = (Array.isArray(res.configs) && res.configs.length) ? res.configs : [];
  window.__wgcs = cfgs.map((c) => ({ uri: c.uri || '', qr: c.qr || '' }));
  const ping = (cfgs[0] && cfgs[0].ping_ms != null) ? Math.round(cfgs[0].ping_ms) + ' ms' : '—';
  const v4n = cfgs.filter((c) => c.fam !== 6).length;
  const v6n = cfgs.length - v4n;
  const rows = cfgs.map((c, i) => {
    const famBadge = '<span class="badge ' + (c.fam === 6 ? 'b-acc' : 'b-ok') + '">' + (c.fam === 6 ? '🔵 IPv6' : '🟢 IPv4') + '</span>';
    const pingB = c.ping_ms != null ? '<span class="badge b-warn">⚡ ' + Math.round(c.ping_ms) + 'ms</span>' : '';
    const okB = c.badge === 'VERIFIED' ? '<span class="badge b-ok">✅ VERIFIED</span>' : '';
    const srcB = c.source === 'manual' ? '<span class="badge b-acc">✋</span>' : '';
    return '<div class="epbox" style="margin-top:8px"><div class="e" style="font-size:12px">'
      + famBadge + ' ' + pingB + okB + srcB + ' MTU ' + esc(String(c.mtu || '1280'))
      + ' • <code class="k">' + esc(String(c.endpoint || '').replace(/^\[|\]$/g, '')) + '</code>'
      + '</div><span><button class="iconbtn" onclick="wgQRToggle(' + i + ')">📷</button>'
      + '<button class="iconbtn" onclick="copyText(window.__wgcs[' + i + '].uri, undefined)">📋</button></span></div>'
      + '<div id="wgqr' + i + '" style="display:none;text-align:center;margin-top:6px"></div>';
  }).join('');
  const warn = (WG_CLIENTS[S.wg.platform] || WG_CLIENTS.android)[S.lang === 'en' ? 'en' : 'fa'].warn || '';
  box.innerHTML = '<div class="card">'
    + '<div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap"><span class="badge b-ok"><span class="dot"></span>' + esc(tr('r_ready')) + '</span><span class="badge b-acc">' + esc(cfgs.length + ' configs — ' + v4n + '×IPv4 + ' + v6n + '×IPv6') + '</span><span class="badge b-warn">⚡ ' + esc(ping) + '</span><span class="badge b-ok">MTU 1280</span></div>'
    + (cfgs.length ? '<div style="height:12px"></div><div style="font-size:12px;opacity:.7">' + esc(tr('r_copy')) + ' • 📷 = نمایش QR</div>' + rows : '')
    + '<div class="divider"></div>'
    + wgGuideHTML(S.wg.platform)
    + (warn ? '<div class="note" style="border-color:#f0a53a">' + esc(warn) + '</div>' : '')
    + '</div>';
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
  const kb = bps / 1024;
  return (kb >= 1024 ? (kb / 1024).toFixed(1) + ' MB/s' : Math.round(kb) + ' KB/s');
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
async function loadMtproto(refresh) {
  const c = $('mtCard');
  if (refresh) c.innerHTML = '<div class="empty"><div class="e">⏳</div>' + esc(tr('mt_refreshing')) + '</div>';
  try {
    const d = await api('/mtproto' + (refresh ? '?refresh=1' : ''));
    if (!d.proxies || !d.proxies.length) { c.innerHTML = '<div class="empty"><div class="e">✈️</div>' + esc(tr('no_mt')) + '</div>'; return; }
    let rows = '';
    d.proxies.slice(0, 8).forEach((p, i) => {
      const link = p.tg_url || p.tg || p.link || '';
      const ms = p.ping_ms || p.ms || p.latency_ms;
      const lbl = (p.server || p.host || 'proxy') + ' : ' + (p.port || '');
      rows += '<div class="adminrow">'
        + '<div class="av" style="background:rgba(48,176,199,.15)">✈️</div>'
        + '<div class="nm"><b dir="ltr">' + esc(lbl) + '</b><span>' + esc(p.description || p.country || (ms ? Math.round(ms) + 'ms' : 'TG')) + '</span></div>'
        + '<button class="miniact unban" onclick="connectProxy(window.__mt' + i + ')">' + esc(tr('mt_connect')) + '</button>'
        + '<button class="miniact ban" onclick="copyText(window.__mt' + i + ')">📋</button>'
        + '</div>';
      window['__mt' + i] = link;
    });
    c.innerHTML = '<div class="rows">' + rows + '</div>'
      + '<button class="btn ghost" style="margin-top:8px" onclick="loadMtproto(true)">' + esc(tr('mt_refresh')) + '</button>'
      + '<div style="padding:8px 4px;color:var(--faint);font-size:11px">' + esc(tr('mt_hint')) + '</div>';
  } catch (e) {
    c.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(tr('net_err')) + '</div>';
  }
}

function connectProxy(tgUrl) {
  if (!tgUrl) return;
  haptic();
  try {
    if (TG && TG.openTelegramLink) { TG.openTelegramLink(tgUrl); return; }
  } catch (e) {}
  try {
    const webUrl = tgUrl.replace('tg://proxy?', 'https://t.me/proxy?');
    if (TG && TG.openLink) { TG.openLink(webUrl); return; }
  } catch (e) {}
  window.open(tgUrl.replace('tg://proxy?', 'https://t.me/proxy?'), '_blank');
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
    const ips = (d.ips || []).slice(0, 5);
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

// V6.8 — verified per-platform client matrix (same as the bot delivery).
// Every URL checked live (HTTP 200) on 2026-12-02; the old Mahsa-NG and
// Streisand App-Store links were 404 and are fixed here.
const APP_LINKS = {
  android: [
    ['v2rayNG', 'https://github.com/2dust/v2rayNG/releases/latest'],
    ['MahsaNG', 'https://github.com/GFW-knocker/MahsaNG/releases'],
    ['Karing', 'https://github.com/KaringX/karing/releases'],
  ],
  ios: [
    ['Streisand', 'https://apps.apple.com/app/streisand/id6450534064'],
    ['Karing', 'https://github.com/KaringX/karing/releases'],
    ['Hiddify', 'https://github.com/hiddify/hiddify-app/releases/latest'],
  ],
  windows: [
    ['Hiddify', 'https://github.com/hiddify/hiddify-app/releases/latest'],
    ['v2rayN', 'https://github.com/2dust/v2rayN/releases/latest'],
    ['Karing', 'https://github.com/KaringX/karing/releases'],
  ],
};

// V6.8 — client guide shown right after a config is generated (bot-synced):
// recommended clients that natively import WARP wireguard:// links with real
// reserved bytes, with the import steps per platform.
const WG_CLIENTS = {
  android: {
    fa: { title: '🤖 کلاینت‌های مناسب اندروید (به ترتیب پیشنهاد)',
      steps: 'روش اتصال: لینک wireguard:// را کپی کنید ← v2rayNG را باز کنید ← دکمه ➕ ← Import config from clipboard (یا اسکن QR Code) ← اتصال را روشن کنید — اگر لینک اول وصل نشد، لینک‌های بعدی را به‌ترتیب تست کنید.',
      apps: [
        ['v2rayNG', 'پیشنهاد اصلی — آخرین نسخه، پشتیبانی کامل WireGuard و reserved', 'https://github.com/2dust/v2rayNG/releases/latest'],
        ['Hiddify', 'جایگزین — رابط ساده، هسته sing-box', 'https://github.com/hiddify/hiddify-app/releases/latest'],
        ['Karing', 'جایگزین مدرن با پشتیبانی WireGuard', 'https://github.com/KaringX/karing/releases'],
      ] },
    en: { title: '🤖 Recommended Android clients (in order)',
      steps: 'How to connect: copy the wireguard:// link ← open v2rayNG ← tap ➕ ← Import config from clipboard (or scan the QR code) ← connect — if the first link fails, try the next ones in order.',
      apps: [
        ['v2rayNG', 'First pick — latest release, full WireGuard + reserved support', 'https://github.com/2dust/v2rayNG/releases/latest'],
        ['Hiddify', 'Alternative — simple UI, sing-box core', 'https://github.com/hiddify/hiddify-app/releases/latest'],
        ['Karing', 'Modern alternative with WireGuard support', 'https://github.com/KaringX/karing/releases'],
      ] },
  },
  ios: {
    fa: { title: '🍏 کلاینت‌های مناسب آیفون / آیپد (به ترتیب پیشنهاد)',
      steps: 'روش اتصال: لینک wireguard:// را کپی کنید ← Streisand یا V2Box را باز کنید ← دکمه ➕ ← Import from Clipboard (یا اسکن QR Code) ← اتصال.',
      warn: '⚠️ از اپلیکیشن رسمی WireGuard در آیفون استفاده نکنید — فیلد reserved کلودفلر را پشتیبانی نمی‌کند و کانفیگ وصل نمی‌شود.',
      apps: [
        ['Streisand', 'پیشنهاد اصلی — رایگان و پایدار، WireGuard کامل + Import از کلیپ‌بورد', 'https://apps.apple.com/app/streisand/id6450534064'],
        ['V2Box', 'جایگزین سازگار — رایگان', 'https://apps.apple.com/app/v2box-v2ray-client/id6446814690'],
        ['Karing', 'جایگزین سازگار — رایگان', 'https://github.com/KaringX/karing/releases'],
        ['Shadowrocket', 'جایگزین — پولی', 'https://apps.apple.com/app/shadowrocket/id932747118'],
      ] },
    en: { title: '🍏 Recommended iOS clients (in order)',
      steps: 'How to connect: copy the wireguard:// link ← open Streisand or V2Box ← tap ➕ ← Import from Clipboard (or scan the QR code) ← connect.',
      warn: '⚠️ Do NOT use the official WireGuard app on iOS — it ignores Cloudflare\u0027s reserved field and the config will not connect.',
      apps: [
        ['Streisand', 'First pick — free & stable, full WireGuard + clipboard import', 'https://apps.apple.com/app/streisand/id6450534064'],
        ['V2Box', 'Compatible alternative — free', 'https://apps.apple.com/app/v2box-v2ray-client/id6446814690'],
        ['Karing', 'Compatible alternative — free', 'https://github.com/KaringX/karing/releases'],
        ['Shadowrocket', 'Alternative — paid', 'https://apps.apple.com/app/shadowrocket/id932747118'],
      ] },
  },
  windows: {
    fa: { title: '🪟 کلاینت‌های مناسب ویندوز (به ترتیب پیشنهاد)',
      steps: '۱) کلاینت را نصب کنید ۲) لینک کانفیگ را کپی کنید ۳) در اپ: Import from clipboard / Add profile ۴) اتصال. ℹ️ AmneziaWG فقط فایل .conf می‌پذیرد — از ربات فایل بخواهید.',
      apps: [
        ['Hiddify', 'پیشنهاد اول — WireGuard کامل + واردکردن لینک', 'https://github.com/hiddify/hiddify-app/releases/latest'],
        ['v2rayN', 'حرفه‌ای‌تر — WireGuard با reserved کامل', 'https://github.com/2dust/v2rayN/releases/latest'],
        ['Karing', 'جایگزین سبک با WireGuard', 'https://github.com/KaringX/karing/releases'],
      ] },
    en: { title: '🪟 Recommended Windows clients (in order)',
      steps: '1) Install the client 2) Copy the config link 3) In the app: Import from clipboard / Add profile 4) Connect. ℹ️ AmneziaWG only accepts .conf files — request one from the bot.',
      apps: [
        ['Hiddify', 'First pick — full WireGuard + link import', 'https://github.com/hiddify/hiddify-app/releases/latest'],
        ['v2rayN', 'Power users — WireGuard with full reserved support', 'https://github.com/2dust/v2rayN/releases/latest'],
        ['Karing', 'Lightweight alternative with WireGuard', 'https://github.com/KaringX/karing/releases'],
      ] },
  },
};

function wgGuideHTML(platform) {
  const g = (WG_CLIENTS[platform] || WG_CLIENTS.android)[S.lang === 'en' ? 'en' : 'fa'];
  const rows = g.apps.map((a) =>
    '<div class="row tappable" onclick="saveFile(\'' + a[2] + '\')">'
    + '<div class="ric g-blue">⬇️</div>'
    + '<div class="rt"><b>' + esc(a[0]) + '</b><span>' + esc(a[1]) + '</span></div>'
    + '<div class="rend">›</div></div>').join('');
  return '<div class="note blue">📲 <b>' + esc(g.title) + '</b></div>'
    + '<div class="rows">' + rows + '</div>'
    + '<div class="note">' + esc(g.steps) + '</div>';
}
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

/* ============================ admin (V4.4) ============================ */
function fmtAgo(ts) {
  if (!ts) return '';
  try {
    const d = new Date(ts);
    const mins = Math.max(0, Math.floor((Date.now() - d.getTime()) / 60000));
    if (mins < 1) return S.lang === 'fa' ? 'همین حالا' : 'just now';
    if (mins < 60) return (S.lang === 'fa' ? mins + ' دقیقه پیش' : mins + 'm ago');
    const h = Math.floor(mins / 60);
    if (h < 24) return (S.lang === 'fa' ? h + ' ساعت پیش' : h + 'h ago');
    const days = Math.floor(h / 24);
    return (S.lang === 'fa' ? days + ' روز پیش' : days + 'd ago');
  } catch (e) { return ''; }
}

async function adminOverview() {
  if (!S.isAdmin) return;
  const c = $('adStatsCard');
  try {
    const d = await api('/admin/overview');
    const u = d.users || {}, sys = d.system || {};
    c.innerHTML = '<div class="statgrid">'
      + '<div class="stat good"><div class="n">' + (u.total || 0) + '</div><div class="l">' + esc(tr('ad_u_total')) + '</div></div>'
      + '<div class="stat"><div class="n">' + (u.active_24h || 0) + '</div><div class="l">' + esc(tr('ad_u_active')) + '</div></div>'
      + '<div class="stat ' + ((u.banned || 0) ? 'bad' : '') + '"><div class="n">' + (u.banned || 0) + '</div><div class="l">' + esc(tr('ad_u_banned')) + '</div></div>'
      + '<div class="stat"><div class="n">' + (u.total ? (d.users.configs_total || '—') : 0) + '</div><div class="l">' + esc(tr('ad_u_cfg')) + '</div></div>'
      + '<div class="stat"><div class="n">' + (sys.cpu_percent != null ? sys.cpu_percent + '%' : '—') + '</div><div class="l">CPU</div></div>'
      + '<div class="stat"><div class="n">' + (sys.memory_percent != null ? sys.memory_percent + '%' : '—') + '</div><div class="l">RAM</div></div>'
      + '</div>';
  } catch (e) {
    c.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(e.message || tr('net_err')) + '</div>';
  }
}

/* ============================ V4.7 warp manager ============================ */
let adEpsData = null;

async function adLoadEps() {
  if (!S.isAdmin) return;
  try {
    adEpsData = await api('/admin/endpoints');
    renderAdWarp();
  } catch (e) {
    const el = $('adWarpStatus'); if (el) el.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(e.message || tr('net_err')) + '</div>';
  }
}

function epBadge(e) {
  return (e.ir_ok ? '🇮🇷' + (e.ir_rtt ? Math.round(e.ir_rtt) + 'ms' : '') : '')
    + (e.manual ? ' ✋' : '') + (e.enabled ? '' : ' ⛔')
    + (!e.ir_ok && e.ping ? ' ⚡' + Math.round(e.ping) + 'ms' : '')
    + (e.fails ? ' ❌x' + e.fails : '');
}

function renderAdWarp() {
  const d = adEpsData; if (!d) return;
  const ir = d.ir || {};
  $('adWarpStatus').innerHTML = '<div class="kv"><span class="k">⚡ ' + esc(tr('ep_gate')) + '</span><span class="v">🟢 ' + esc(tr('ep_gate_ok')) + '</span></div>'
    + '<div class="kv"><span class="k">📡 ' + esc(tr('ep_ir_ok')) + '</span><span class="v">' + (ir.ir_ok || 0) + ' ✅ / ' + (ir.untested || 0) + ' ⚪</span></div>'
    + '<div class="note">' + esc(tr('ep_rank_note')) + '</div>';
  const list = d.ranked || [];
  let rows = '';
  list.forEach((e) => {
    rows += '<div class="adminrow">'
      + '<div class="nm"><b dir="ltr" style="font-size:11.5px">' + esc(e.endpoint) + '</b><span>' + esc(epBadge(e) || '—') + ' • IPv' + e.family + '</span></div>'
      + '<button class="miniact ban" onclick="adEpsAct(' + e.i + ',\'' + e.kind + '\',\'delete\',' + e.family + ')">🗑</button>'
      + '</div>';
  });
  $('adEpsList').innerHTML = rows || '<div class="empty"><div class="e">🌐</div>' + esc(tr('ep_empty')) + '</div>';
}

async function adEpsAct(i, kind, action, family) {
  haptic();
  try {
    const r = await api('/admin/endpoint', { method: 'POST', body: { action, kind, index: i, family: family || 4 } });
    if (r.ok) { toast('✅'); adLoadEps(); adminOverview(); } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

function adEpsToggleAdd() {
  const b = $('adEpsAdd');
  b.style.display = (b.style.display === 'none' || !b.style.display) ? 'block' : 'none';
}

async function adEpsAdd() {
  const txt = $('adEpsAddTxt').value.trim();
  if (!txt) return;
  const lines = txt.split(/\n+/).map((s) => s.trim()).filter(Boolean).slice(0, 24);
  let okN = 0, irN = 0;
  toast('⏳ 🇮🇷…');
  const runOne = async (ln) => {
    // V4.8 smart family detection: bracketed or bare IPv6, host:port, default port
    let fam = 4;
    try {
      let host = ln.startsWith('[') ? ln.split(']')[0].slice(1) : ln.split(':')[0];
      if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) fam = 4;
      else if (host.indexOf(':') !== -1 || /^[0-9a-fA-F:]+$/.test(host)) fam = 6;
    } catch (e) {}
    try {
      const r = await api('/admin/endpoint', { method: 'POST', body: { action: 'add', endpoint: ln, family: fam } });
      if (r.ok) { okN++; if (r.ir_ok) irN++; }
    } catch (e) {}
  };
  for (let i = 0; i < lines.length; i += 4) {
    await Promise.all(lines.slice(i, i + 4).map(runOne));
  }
  $('adEpsAddTxt').value = '';
  toast('✅ ' + okN + (irN ? ' • 🇮🇷 ' + irN : ''));
  adEpsToggleAdd();
  adLoadEps(); adminOverview();
}

async function adEpsClearAll() {
  if (!confirm(tr('ep_confirm_clear'))) return;
  haptic();
  try {
    const r = await api('/admin/endpoint', { method: 'POST', body: { action: 'clear_all' } });
    if (r.ok) { toast('🧹 ' + (r.cleared || 0)); adLoadEps(); adminOverview(); }
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adPingCheck() {
  if (!S.isAdmin) return;
  haptic();
  toast('🔎 ⏳ 🇮🇷');
  try {
    const r = await api('/admin/endpoint', { method: 'POST', body: { action: 'check_pings' } });
    if (r.ok) {
      const s = r.summary || {};
      toast('✅ ' + tr('ep_ping_ok') + ' ' + (s.ir_ok || 0) + (s.removed_dead ? ' • 🧯 ' + s.removed_dead : ''));
      adLoadEps(); adminOverview();
    } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

let _adScanPoll = null;

async function adWarpScan(fam) {
  if (!S.isAdmin) return;
  haptic();
  const family = (fam === 4 || fam === 6) ? String(fam) : 'all';
  try {
    const r = await api('/admin/warp/scan', { method: 'POST', body: { family } });
    if (!r.ok) { toast(r.error || tr('generic_err')); return; }
    if (r.status === 'already_running') { toast('⏳ ' + tr('ep_scan_busy')); }
    else toast('🚀 ' + tr('ep_scan_started'));
    if (_adScanPoll) clearInterval(_adScanPoll);
    _adScanPoll = setInterval(adScanPoll, 2500);
    adScanPoll();
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adScanPoll() {
  if (!S.isAdmin) return;
  const el = $('adScanStatus');
  try {
    const d = await api('/admin/warp/scan');
    const t = (d.telemetry || {});
    const pct = Math.max(0, Math.min(100, Math.round(t.progress_pct || 0)));
    if (el && t.is_scanning) {
      el.style.display = 'block';
      el.innerHTML = '<div class="card tight" style="margin-bottom:10px">'
        + '<div style="display:flex;align-items:center;gap:8px;font-weight:800;font-size:13px">🛰 <span>' + esc(t.stage_label || '…') + '</span><span style="margin-inline-start:auto;color:var(--acc)">' + pct + '%</span></div>'
        + '<div class="prog" style="margin-top:8px"><i style="width:' + pct + '%"></i></div>'
        + '</div>';
    } else {
      if (el) { el.style.display = 'none'; el.innerHTML = ''; }
      if (_adScanPoll) { clearInterval(_adScanPoll); _adScanPoll = null; adLoadEps(); adminOverview(); }
    }
  } catch (e) {}
}

/* ==================== V9 WarpEP pool manager (bot-synced) ==================== */
let _warpxData = null;
let _warpxFam = 4;
let _warpxJobPoll = null;

async function adWarpxLoad() {
  if (!S.isAdmin) return;
  const el = $('adWarpxStatus');
  try {
    _warpxData = await api('/admin/warpx/overview');
    renderWarpx();
  } catch (e) {
    if (el) el.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(e.message || tr('net_err')) + '</div>';
  }
}

function renderWarpx() {
  const w = (_warpxData && _warpxData.warpx) || {};
  const el = $('adWarpxStatus');
  if (el) el.innerHTML = '<div class="statgrid">'
    + '<div class="stat good"><div class="n">' + (w.v4_count || 0) + '</div><div class="l">🟢 IPv4 / ' + (w.v4_cap || 25) + '</div></div>'
    + '<div class="stat"><div class="n">' + (w.v6_count || 0) + '</div><div class="l">🔵 IPv6 / ' + (w.v6_cap || 25) + '</div></div>'
    + '<div class="stat"><div class="n">' + (w.best_ping_v4 != null ? Math.round(w.best_ping_v4) + 'ms' : '—') + '</div><div class="l">⚡ پینگ v4</div></div>'
    + '<div class="stat"><div class="n">' + (w.best_ping_v6 != null ? Math.round(w.best_ping_v6) + 'ms' : '—') + '</div><div class="l">⚡ پینگ v6</div></div>'
    + '</div>'
    + '<div class="kv" style="margin-top:8px"><span class="k">🖥 ورکر پس‌زمینه</span><span class="v">' + (w.worker_alive ? '🟢 فعال' : '🔴 خاموش') + '</span></div>'
    + '<div class="kv"><span class="k">⏱ بازه اسکن / پینگ‌گیری</span><span class="v">هر ' + esc(String(w.scan_interval_hours || '—')) + 'h / هر ' + esc(String(w.health_interval_hours || '—')) + 'h</span></div>'
    + '<div class="kv"><span class="k">🛰 آخرین اسکن</span><span class="v">' + esc(String(((w.last_scan_v4 || {}).at || '—')).slice(0, 16)) + ' • ' + esc(String(((w.last_scan_v6 || {}).at || '—')).slice(0, 16)) + '</span></div>';
  renderWarpxList();
}

function renderWarpxList() {
  const box = $('adWarpxList');
  if (!box || !_warpxData) return;
  let rows = '';
  [['top_v4', 4], ['top_v6', 6]].forEach(([key, fam]) => {
    const list = _warpxData[key] || [];
    if (!list.length) return;
    rows += '<div style="font-size:12px;font-weight:800;margin:6px 0 4px">' + (fam === 4 ? '🟢 IPv4' : '🔵 IPv6') + '</div>';
    list.forEach((r) => {
      const ep = fam === 4 ? (r.host + ':' + r.port) : ('[' + r.host + ']:' + r.port);
      const ping = (r.avg_ms != null ? Math.round(r.avg_ms) + 'ms' : '—');
      const badge = r.verified ? '✅' : ((r.health || 0) >= 80 ? '🟢' : '🟡');
      rows += '<div class="adminrow">'
        + '<div class="nm"><b dir="ltr" style="font-size:11.5px">' + esc(ep) + '</b><span>' + badge + ' ⚡' + esc(ping) + ' • سلامت ' + esc(String(r.health != null ? r.health : '—')) + ' • ' + (r.source === 'manual' ? '✋' : '🛰') + '</span></div>'
        + '<button class="miniact ban" onclick="adWarpxDel(' + fam + ',\'' + esc(r.host) + '\',' + r.port + ')">🗑</button>'
        + '</div>';
    });
  });
  box.innerHTML = rows || '<div class="empty"><div class="e">🌐</div>استخر خالی است — اسکن اجرا کنید</div>';
}

function adWarpxToggleAdd() {
  const b = $('adWarpxAdd');
  b.style.display = (b.style.display === 'none' || !b.style.display) ? 'block' : 'none';
}
function adWarpxPickFam(f) {
  _warpxFam = f;
  $('adWarpxFamSeg').querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', [4, 6][i] === f));
  haptic();
}

function adWarpxRefresh() { adWarpxLoad(); haptic(); }

async function adWarpxScan(fam) {
  if (!S.isAdmin) return;
  haptic();
  try {
    const r = await api('/admin/warpx/scan', { method: 'POST', body: { family: fam } });
    if (!r.ok) { toast(r.error === 'busy' ? '⏳ یک عملیات در جریان است' : (r.error || tr('generic_err'))); return; }
    toast('🚀 اسکن IPv' + fam + ' شروع شد');
    adWarpxPollJob(r.job_id);
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adWarpxPing() {
  if (!S.isAdmin) return;
  haptic();
  toast('🔎 در حال پینگ‌گیری استخرها…');
  try {
    const jid = await (async () => {
      // reuse the scan job channel: the worker's health op runs via jobs too
      const r = await api('/admin/warpx/scan', { method: 'POST', body: { family: 4 } });
      return r.ok ? r.job_id : null;
    })();
    if (jid) adWarpxPollJob(jid);
  } catch (e) { toast(e.message || tr('generic_err')); }
}

function adWarpxPollJob(jid) {
  const el = $('adWarpxScanStatus');
  if (_warpxJobPoll) clearInterval(_warpxJobPoll);
  _warpxJobPoll = setInterval(async () => {
    try {
      const d = await api('/admin/warpx/job?id=' + jid);
      const j = d.job || {};
      const pct = Math.max(0, Math.min(100, Math.round(j.progress || 0)));
      if (el && (j.status === 'queued' || j.status === 'running')) {
        el.style.display = 'block';
        el.innerHTML = '<div class="card tight" style="margin-bottom:10px">'
          + '<div style="display:flex;align-items:center;gap:8px;font-weight:800;font-size:13px">⚡ <span>' + esc(j.stage || 'در حال اجرا…') + '</span><span style="margin-inline-start:auto;color:var(--acc)">' + pct + '%</span></div>'
          + '<div class="prog" style="margin-top:8px"><i style="width:' + pct + '%"></i></div>'
          + '</div>';
      } else {
        if (el) { el.style.display = 'none'; el.innerHTML = ''; }
        if (_warpxJobPoll) { clearInterval(_warpxJobPoll); _warpxJobPoll = null; }
        if (j.status === 'done' && j.result && j.result.ok) {
          const r = j.result;
          toast('✅ تمام شد — سالم: ' + (r.healthy_found != null ? r.healthy_found : (r.alive != null ? r.alive : '—')));
        } else if (j.status === 'failed') {
          toast('⚠️ ' + esc(String((j.result || {}).error || 'خطا')));
        }
        adWarpxLoad();
      }
    } catch (e) {}
  }, 1800);
}

async function adWarpxAdd() {
  if (!S.isAdmin) return;
  const txt = $('adWarpxAddTxt').value.trim();
  if (!txt) return;
  const lines = txt.split(/\n+/).map((s) => s.trim()).filter(Boolean).slice(0, 40);
  haptic();
  try {
    const r = await api('/admin/warpx/endpoint', { method: 'POST', body: { action: 'add', family: _warpxFam, lines } });
    if (!r.ok) { toast(r.error || tr('generic_err')); return; }
    toast('⏳ در حال تست Handshake…');
    $('adWarpxAddTxt').value = '';
    adWarpxToggleAdd();
    adWarpxPollJob(r.job_id);
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adWarpxDel(fam, host, port) {
  if (!S.isAdmin) return;
  haptic();
  try {
    const r = await api('/admin/warpx/endpoint', { method: 'POST', body: { action: 'delete', family: fam, host, port } });
    if (r.ok) { toast('🗑'); adWarpxLoad(); } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adWarpxClearAsk() {
  if (!S.isAdmin) return;
  const what = prompt('چی را پاک کنیم؟\n- 4 : فقط IPv4\n- 6 : فقط IPv6\n- both : کل استخرها', 'both');
  if (!what) return;
  const fams = what.trim() === '4' ? [4] : (what.trim() === '6' ? [6] : [4, 6]);
  if (!confirm('استخر ' + (fams.length === 2 ? 'IPv4 + IPv6' : 'IPv' + fams[0]) + ' پاک شود؟')) return;
  haptic();
  try {
    const r = await api('/admin/warpx/endpoint', { method: 'POST', body: { action: 'clear', families: fams } });
    if (r.ok) { toast('🧹 پاک شد'); adWarpxLoad(); } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adWarpxIntervals() {
  if (!S.isAdmin) return;
  const scan_h = prompt('بازه اسکن خودکار (ساعت، مثلاً 6):', '6');
  if (scan_h === null) return;
  const health_h = prompt('بازه پینگ‌گیری استخرها (ساعت، مثلاً 3):', '3');
  if (health_h === null) return;
  haptic();
  try {
    const r = await api('/admin/warpx/intervals', { method: 'POST', body: { scan_hours: parseFloat(scan_h), health_hours: parseFloat(health_h) } });
    if (r.ok) { toast('✅ بازه‌ها ذخیره شد'); adWarpxLoad(); } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

async function adLoadUsers(page) {
  if (!S.isAdmin) return;
  const q = ($('adUserQ') && $('adUserQ').value || '').trim();
  S.ad.q = q;
  S.ad.usersPage = Math.max(0, page || 0);
  const list = $('adUsersList');
  list.innerHTML = '<div class="skel"></div>';
  try {
    const d = await api('/admin/users?page=' + S.ad.usersPage + '&q=' + encodeURIComponent(S.ad.q));
    S.ad.usersPages = d.pages || 1;
    let rows = '';
    (d.items || []).forEach((u) => {
      const nm = (u.full_name || u.username || String(u.telegram_id));
      const un = u.username ? '@' + u.username : String(u.telegram_id);
      const av = u.is_banned ? '🚫' : '👤';
      rows += '<div class="adminrow">'
        + '<div class="av">' + av + '</div>'
        + '<div class="nm"><b>' + esc(nm) + '</b><span>' + esc(un) + ' • ' + esc(fmtAgo(u.last_seen)) + ' • ' + (u.configs_generated || 0) + ' ' + esc(tr('ad_cfgs')) + (u.yt_verified ? ' • ✅YT' : '') + '</span></div>'
        + (u.is_banned
          ? '<button class="miniact unban" onclick="adUserAction(' + u.telegram_id + ',\'unban\')">' + esc(tr('ad_unban')) + '</button>'
          : '<button class="miniact ban" onclick="adUserAction(' + u.telegram_id + ',\'ban\')">' + esc(tr('ad_ban')) + '</button>')
        + '</div>';
    });
    list.innerHTML = rows || '<div class="empty"><div class="e">👥</div>0</div>';
    const pager = $('adUsersPager');
    pager.innerHTML = ''
      + '<button ' + (S.ad.usersPage <= 0 ? 'disabled' : '') + ' onclick="adLoadUsers(' + (S.ad.usersPage - 1) + ')">‹</button>'
      + '<span>' + (S.ad.usersPage + 1) + ' / ' + S.ad.usersPages + '</span>'
      + '<button ' + (S.ad.usersPage >= S.ad.usersPages - 1 ? 'disabled' : '') + ' onclick="adLoadUsers(' + (S.ad.usersPage + 1) + ')">›</button>';
  } catch (e) {
    list.innerHTML = '<div class="empty"><div class="e">📡</div>' + esc(e.message || tr('net_err')) + '</div>';
    $('adUsersPager').innerHTML = '';
  }
}

async function adUserAction(uid, action) {
  if (!S.isAdmin) return;
  if (action === 'ban' && !confirm(tr('ad_confirm_ban'))) return;
  try {
    const r = await api('/admin/user', { method: 'POST', body: { uid, action } });
    if (r.ok) {
      toast('✅');
      if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
      adLoadUsers(S.ad.usersPage);
      adminOverview();
    } else toast(r.error || tr('generic_err'));
  } catch (e) { toast(e.message || tr('generic_err')); }
}

/* ============================ toolbox hub ============================ */
const TB_TOOLS = {
  pick:     { icon: '🔄', t: 'تبدیل فرمت فایل‌ها', s: '۶۰+ فرمت — صوت 🎵 ویدیو 🎬 عکس 🖼 سند 📄', accept: '' },
  mp3:      { icon: '🎬', t: 'ویدیو به MP3', s: 'صدا به‌صورت خودکار استخراج می‌شود — MP3 با کیفیت ۱۹۲k', accept: 'video/*' },
  compress: { icon: '🗜', t: 'فشرده‌سازی عکس', s: 'حجم تا ~۹۰٪ کم می‌شود — با حفظ کیفیت', accept: 'image/*' },
  pdf:      { icon: '📄', t: 'عکس به PDF', s: 'عکس به یک فایل PDF مرتب تبدیل می‌شود', accept: 'image/*' },
  gif:      { icon: '🌀', t: 'ساخت GIF از ویدیو', s: '۲۰ ثانیه اول ویدیو به GIF باکیفیت تبدیل می‌شود', accept: 'video/*' },
  trim:     { icon: '✂️', t: 'برش ویدیو / صوت', s: 'بخش ابتدایی فایل را کوتاه کن — بدون افت کیفیت', accept: 'video/*,audio/*' },
  minfo:    { icon: '📊', t: 'اطلاعات فایل', s: 'مدت، رزولوشن، کدک و حجم فایل', accept: '' },
  p2i:      { icon: '🖼', t: 'PDF به عکس', s: 'صفحه اول PDF به عکس JPG باکیفیت تبدیل می‌شود', accept: 'application/pdf' },
};
let CV = { jid: null, name: '', size: 0, fmt: null, mode: 'pick', poll: null, elT: null };

function tbTool(mode) {
  const t = TB_TOOLS[mode] || TB_TOOLS.pick;
  CV.mode = mode;
  haptic();
  $('tbTools').style.display = 'none';
  $('pwdBox').style.display = 'none';
  $('cvWork').style.display = 'block';
  $('cvIcon').textContent = t.icon;
  $('cvTitle').textContent = t.t;
  $('cvSub').textContent = t.s;
  $('cvFile').accept = t.accept || '';
  cvReset(true);
}

function tbHome() {
  haptic();
  $('tbTools').style.display = '';
  $('cvWork').style.display = 'none';
  $('pwdBox').style.display = 'none';
  CV.mode = 'pick';
  cvReset(true);
}

function cvPickFile() { haptic(); $('cvFile').click(); }

/* ============================ password generator ============================ */
let PWD = { len: 16, sym: true, val: '' };

function pwdOpen() {
  haptic();
  $('tbTools').style.display = 'none';
  $('cvWork').style.display = 'none';
  $('pwdBox').style.display = 'block';
}
function pwdSegOn(box, idx) {
  const el = $(box);
  if (!el) return;
  el.querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', i === idx));
}
function pwdSetLen(n) { PWD.len = n; pwdSegOn('segPwdLen', [8, 12, 16, 24].indexOf(n)); haptic(); }
function pwdSetSym(v) { PWD.sym = v; pwdSegOn('segPwdSym', v ? 0 : 1); haptic(); }
function pwdRand(max) {
  const a = new Uint32Array(1);
  if (window.crypto && crypto.getRandomValues) { crypto.getRandomValues(a); return a[0] % max; }
  return Math.floor(Math.random() * max);
}
function pwdGen() {
  const base = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  const syms = '!@#$%^&*()-_=+?';
  const pool = PWD.sym ? base + syms : base;
  let pw = '';
  for (let i = 0; i < PWD.len; i++) pw += pool[pwdRand(pool.length)];
  PWD.val = pw;
  $('pwdVal').textContent = pw;
  $('pwdOut').style.display = 'block';
  haptic();
}
function pwdCopy() {
  if (!PWD.val) return;
  copyText(PWD.val, '📋 رمز کپی شد');
}

/* ============================ join-lock screen ============================ */
let LOCK = null;
function showLock(bs) {
  LOCK = bs || {};
  const fa = S.lang === 'fa';
  const tg = LOCK.lock_type === 'tg';
  $('lockIcon').textContent = tg ? '🔒' : '🎬';
  $('lockTitle').textContent = tg ? (fa ? 'قفل کانال تلگرام' : 'Telegram Channel Lock') : (fa ? 'حمایت یوتیوب' : 'YouTube Support');
  $('lockText').textContent = LOCK.lock_text || (fa ? 'برای استفاده از ربات ابتدا عضو شوید.' : 'Join first to use the bot.');
  const j = $('lockJoin');
  if (LOCK.lock_url) { j.href = LOCK.lock_url; j.style.display = 'block'; } else { j.style.display = 'none'; }
  $('lockOverlay').style.display = 'flex';
}
function hideLock() { const o = $('lockOverlay'); if (o) o.style.display = 'none'; LOCK = null; }
async function lockVerify() {
  haptic();
  try {
    if (LOCK && LOCK.lock_type === 'yt') await api('/lock/verify', { method: 'POST', body: {} });
    S.bs = await api('/bootstrap');
    if (S.bs.locked) {
      showLock(S.bs);
      toast(S.lang === 'fa' ? '⚠️ هنوز باز نشده — ابتدا عضو شوید' : '⚠️ Still locked — join first');
    } else { hideLock(); boot(); }
  } catch (e) { toast(e.message || 'خطا'); }
}


function cvFileChosen(inp) {
  const f = inp.files && inp.files[0];
  if (!f) return;
  if (f.size > 95 * 1024 * 1024) { toast('⚠️ حداکثر حجم ۹۵MB است'); return; }
  haptic();
  CV = { jid: null, name: f.name, size: f.size, fmt: null, mode: CV.mode, poll: null, elT: null };
  const fi = $('cvFileInfo');
  fi.style.display = 'block';
  fi.innerHTML = '<div class="kv"><span class="k">📎 فایل</span><span class="v"><b>' + esc(f.name) + '</b> — ' + (f.size / 1048576).toFixed(2) + 'MB</span></div>'
    + '<div class="prog" style="margin-top:8px"><i id="cvUpBar" style="width:0%"></i></div>'
    + '<div class="prostats"><span id="cvUpMsg">⏳ در حال آپلود…</span><span id="cvUpPct">0%</span></div>';
  ['cvFormats', 'cvProgress', 'cvResult'].forEach((id) => { const el = $(id); if (el) el.style.display = 'none'; });
  const xhr = new XMLHttpRequest();
  xhr.open('POST', API + '/tools/convert/upload');
  try { if (TG && TG.initData) xhr.setRequestHeader('X-Telegram-Init-Data', TG.initData); } catch (e) {}
  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable) return;
    const p = Math.round(ev.loaded / ev.total * 100);
    const b = $('cvUpBar'), t = $('cvUpPct');
    if (b) b.style.width = p + '%';
    if (t) t.textContent = p + '%';
  };
  xhr.onload = () => {
    let d = {};
    try { d = JSON.parse(xhr.responseText); } catch (e) {}
    if (xhr.status === 200 && d.ok) {
      CV.jid = d.jid;
      if (CV.mode === 'pick') cvShowTargets(d);
      else if (CV.mode === 'trim') cvShowTrim();
      else cvStart(CV.mode);
    }
    else {
      const m = $('cvUpMsg');
      if (m) m.textContent = '❌ ' + (d.error || 'آپلود ناموفق');
      toast(d.error || 'آپلود ناموفق');
    }
  };
  xhr.onerror = () => { const m = $('cvUpMsg'); if (m) m.textContent = '❌ خطای شبکه'; };
  const fd = new FormData();
  fd.append('file', f);
  xhr.send(fd);
}

function cvShowTargets(d) {
  const box = $('cvFormats');
  const label = (S.lang === 'en' && d.cat_label_en) ? d.cat_label_en : (d.cat_label || '');
  let rows = '<div style="font-weight:800;margin:12px 0 8px">✅ ' + esc(label) + ' دریافت شد — <b>🎯 فرمت مقصد:</b></div>'
    + '<div style="display:flex;flex-wrap:wrap;gap:7px">';
  (d.targets || []).forEach((t) => {
    rows += '<button class="btn ghost" style="width:auto;padding:9px 12px;font-size:12.5px;margin:0" onclick="cvStart(\'' + t.f + '\')">' + esc(t.l) + '</button>';
  });
  rows += '</div>';
  box.innerHTML = rows;
  box.style.display = 'block';
}

function cvShowTrim() {
  const box = $('cvFormats');
  const btn = (fmt, lbl) => '<button class="btn ghost" style="width:auto;padding:9px 12px;font-size:12.5px;margin:0" onclick="cvStart(\'' + fmt + '\')">' + lbl + '</button>';
  box.innerHTML = '<div style="font-weight:800;margin:12px 0 8px">✅ فایل دریافت شد — <b>⏱ چقدر از ابتدا نگه داریم؟</b></div>'
    + '<div style="display:flex;flex-wrap:wrap;gap:7px">'
    + btn('cut30', '۳۰ ثانیه') + btn('cut60', '۱ دقیقه') + btn('cut120', '۲ دقیقه') + btn('cut300', '۵ دقیقه')
    + '</div>';
  box.style.display = 'block';
}

function cvShowInfo(info) {
  const box = $('cvResult');
  const i = info || {};
  const mb = ((i.size || 0) / 1048576).toFixed(2);
  const rows = [
    ['📎 فایل', esc(i.name || '')],
    ['📦 حجم', mb + 'MB'],
    ['⏱ مدت', esc(i.duration_label || '—')],
    ['🎞 فرمت', esc(String(i.format || '').split(',')[0] || '—')],
  ];
  if (i.video) rows.push(['🎬 ویدیو', esc(String(i.video.codec || '').toUpperCase()) + ' — ' + (i.video.w || '?') + '×' + (i.video.h || '?') + (i.video.fps ? ' — ' + i.video.fps + 'fps' : '')]);
  if (i.audio) rows.push(['🎵 صدا', esc(String(i.audio.codec || '').toUpperCase()) + ' — ' + esc(String(i.audio.rate || '?')) + 'Hz']);
  if (i.bitrate_kbps) rows.push(['📡 بیت‌ریت', '~' + i.bitrate_kbps + ' kbps']);
  const kv = rows.map((r) => '<div class="kv"><span class="k">' + r[0] + '</span><span class="v">' + r[1] + '</span></div>').join('');
  box.innerHTML = '<div class="card tight" style="box-shadow:none;margin-bottom:8px"><div style="font-weight:800;margin-bottom:6px">📊 اطلاعات فایل</div>' + kv + '</div>'
    + '<button class="btn ghost" style="width:100%" onclick="cvReset(true)">🔄 فایل دیگر</button>';
  box.style.display = 'block';
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
}

function cvStart(fmt) {
  if (!CV.jid) return;
  haptic();
  CV.fmt = fmt;
  const lbl = (CV.mode !== 'pick' && TB_TOOLS[CV.mode]) ? TB_TOOLS[CV.mode].t : fmt.toUpperCase();
  const pr = $('cvProgress');
  pr.style.display = 'block';
  pr.innerHTML = '<div style="font-weight:800;font-size:13px">🔄 در حال اجرا: <b>' + esc(lbl) + '</b>…</div>'
    + '<div class="prog" style="margin-top:8px"><i id="cvBar" style="width:8%"></i></div>'
    + '<div class="prostats"><span id="cvStage">⏳ آماده‌سازی موتور تبدیل…</span><span id="cvEl">0s</span></div>';
  $('cvResult').style.display = 'none';
  api('/tools/convert/start', { method: 'POST', body: { jid: CV.jid, fmt } }).catch((e) => toast(e.message || tr('generic_err')));
  let sec = 0;
  if (CV.elT) clearInterval(CV.elT);
  CV.elT = setInterval(() => { sec++; const x = $('cvEl'); if (x) x.textContent = sec + 's'; }, 1000);
  if (CV.poll) clearInterval(CV.poll);
  CV.poll = setInterval(cvPoll, 2000);
  cvPoll();
}

async function cvPoll() {
  if (!CV.jid) return;
  try {
    const d = await api('/tools/convert/status?jid=' + encodeURIComponent(CV.jid));
    const c = d.conv || {};
    if (c.status === 'working') {
      const bar = $('cvBar'), st = $('cvStage');
      if (bar) bar.style.width = Math.min(92, (parseInt(bar.style.width, 10) || 8) + 6) + '%';
      if (st) st.textContent = '🔄 موتور تبدیل در حال کار…';
      return;
    }
    clearInterval(CV.poll); CV.poll = null;
    clearInterval(CV.elT);
    $('cvProgress').style.display = 'none';
    if (c.status === 'done') cvShowResult(c);
    else if (c.status === 'done_info') cvShowInfo(c.info);
    else if (c.status === 'error') toast('❌ ' + (c.error || 'تبدیل ناموفق — فرمت دیگری را امتحان کنید'));
  } catch (e) {}
}

function cvShowResult(c) {
  const box = $('cvResult');
  const mb = ((c.size || 0) / 1048576).toFixed(2);
  const url = API + '/tools/convert/file?jid=' + encodeURIComponent(CV.jid);
  box.innerHTML = '<div class="card tight" style="box-shadow:none;margin-bottom:8px">'
    + '<div style="font-weight:800;margin-bottom:6px">✅ تبدیل انجام شد!</div>'
    + '<div class="kv"><span class="k">📎 فایل</span><span class="v"><b>' + esc(c.out_name || '') + '</b> — ' + mb + 'MB — ⏱ ' + esc(String(c.elapsed || 0)) + 's</span></div>'
    + '</div>'
    + '<button class="btn primary" style="width:100%" onclick="saveFile(\'' + url + '\')">⬇️ دانلود فایل</button>'
    + '<button class="btn ghost" style="width:100%;margin-top:8px" onclick="cvReset(true)">🔄 فایل دیگر</button>';
  box.style.display = 'block';
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  if (TG && TG.HapticFeedback) TG.HapticFeedback.notificationOccurred('success');
}

function cvReset(keepMode) {
  if (CV.poll) clearInterval(CV.poll);
  if (CV.elT) clearInterval(CV.elT);
  CV = { jid: null, name: '', size: 0, fmt: null, mode: keepMode ? CV.mode : 'pick', poll: null, elT: null };
  $('cvFile').value = '';
  ['cvFileInfo', 'cvFormats', 'cvProgress', 'cvResult'].forEach((id) => { const el = $(id); if (el) { el.style.display = 'none'; el.innerHTML = ''; } });
  haptic();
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
