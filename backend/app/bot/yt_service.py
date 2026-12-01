"""YouTube downloader service shared by the Telegram bot and the Mini App.

Uses yt-dlp (imported lazily so the app still boots if it is missing).
Delivery is capped at a Telegram-Bot-API-safe size (45 MB).

Resilience (V4.1.2):
  - Two WARP SOCKS5 egress tunnels on the host (:25345, :25346) with different
    Cloudflare IPs; every job walks the tunnels in order, so a flagged IP no
    longer kills downloads ("Sign in to confirm you're not a bot").
  - Per tunnel: web client + bgutil POT provider (best quality), then the
    android client (login-free fallback), then tv_simply + POT.
  - Each attempt runs under a watchdog so a hanging client is abandoned and
    the chain continues.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any

logger = logging.getLogger(__name__)

YT_URL_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:[^#&]*&)*v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_\-]{6,})"
)

MAX_MB = 45  # keep below the 50 MB Bot API upload limit

# Two WARP tunnels (sing-box wireguard endpoints on the host). The primary is
# overridable via env; an empty env var must NOT disable it.
PROXY = os.environ.get("YT_SOCKS_PROXY") or "socks5://host.docker.internal:25345"
PROXY2 = os.environ.get("YT_SOCKS_PROXY2") or "socks5://host.docker.internal:25346"
POT_URL = "http://yt_pot:4416"

# rough average bitrate estimates (bytes/second) for size guessing when
# YouTube does not report exact file sizes
_VIDEO_BPS = {1080: 300_000, 720: 170_000, 480: 95_000, 360: 62_000}
_AUDIO_BPS = 16_000  # ~128 kbps

_ATTEMPT_TIMEOUT = int(os.environ.get("YT_ATTEMPT_TIMEOUT", "80"))  # seconds per attempt

_BOT_CHECK_MARKS = ("sign in to confirm", "not a bot", "cookies")


def parse_url(text: str) -> str | None:
    """Return the canonical https watch URL if `text` holds a YouTube link."""
    m = YT_URL_RE.search(text or "")
    if not m:
        return None
    return f"https://www.youtube.com/watch?v={m.group(1)}"


def _pot_args() -> dict[str, Any]:
    return {"youtubepot-bgutilhttp": {"base_url": [POT_URL]}}


def _attempts() -> list[dict[str, Any]]:
    """Ordered (proxy, extractor-args) combos tried until one succeeds."""
    pot = _pot_args()
    out: list[dict[str, Any]] = []
    for px in (PROXY, PROXY2):
        out.append({"proxy": px, "extractor_args": dict(pot)})  # web + POT: best quality
        out.append({"proxy": px, "extractor_args": {           # android: login-free fallback
            "youtube": {"player_client": ["android"]},
        }})
        out.append({"proxy": px, "extractor_args": {           # tv_simply + POT
            "youtube": {"player_client": ["tv_simply"]}, **pot,
        }})
    return out


def _base_opts(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 15,
        "retries": 2,               # keep failing clients fast, not minutes
        "extractor_retries": 1,
        "fragment_retries": 2,
    }
    if extra:
        opts.update(extra)
    return opts


def _run_with_timeout(fn, timeout_sec: int = _ATTEMPT_TIMEOUT):
    """Run fn in a daemon thread; abandon it on hang so the chain continues."""
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 — propagated below
            box["e"] = e

    th = threading.Thread(target=runner, daemon=True)
    th.start()
    th.join(timeout_sec)
    if "v" in box:
        return box["v"]
    if "e" in box:
        raise box["e"]
    raise TimeoutError(f"yt-dlp attempt timed out after {timeout_sec}s")


def friendly_error(exc: Exception) -> str:
    """Human-readable one-liner for common YouTube failures."""
    s = str(exc)
    low = s.lower()
    if any(m in low for m in _BOT_CHECK_MARKS):
        return "یوتیوب موقتاً این درخواست را محدود کرده — چند دقیقه بعد دوباره امتحان کنید."
    if "unavailable" in low:
        return "این ویدیو در دسترس نیست (حذف یا محدود شده)."
    return s[:200]


def extract_info(url: str) -> dict[str, Any]:
    """Resilient metadata extraction — run via asyncio.to_thread.

    Walks proxy/client fallbacks; raises the last (friendly) error if all fail.
    """
    import yt_dlp  # lazy: optional dependency

    last_err: Exception | None = None
    attempts = _attempts()
    for i, ex_args in enumerate(attempts):
        opts = _base_opts({"skip_download": True, **ex_args})
        try:
            info = _run_with_timeout(lambda: _extract_once(url, opts))
            return dict(info or {})
        except Exception as exc:  # noqa: BLE001 — try the next tunnel/client
            last_err = exc
            logger.warning("yt extract attempt %s/%s (%s) failed: %s",
                           i + 1, len(attempts), ex_args.get("proxy", "?"), str(exc)[:130])
    raise RuntimeError(friendly_error(last_err or Exception("unknown")))


def _extract_once(url: str, opts: dict[str, Any]) -> dict[str, Any]:
    import yt_dlp

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return dict(info or {})


def pick_choices(info: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build downloadable choices: MP4 (<=1080p) + MP3, size-capped.

    Returns {fid: {"kind": "mp4"|"mp3", "height": int|None, "size_bytes": int}}.
    """
    fmts = info.get("formats") or []
    duration = int(info.get("duration") or 0)

    audio_sizes = [
        int(f.get("filesize") or f.get("filesize_approx") or 0)
        for f in fmts
        if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")
    ]
    audio_sizes = [s for s in audio_sizes if s > 0]
    a_min = min(audio_sizes) if audio_sizes else (duration * _AUDIO_BPS or 0)

    heights = sorted(
        {int(f["height"]) for f in fmts if f.get("vcodec") not in (None, "none") and f.get("height")},
        reverse=True,
    )

    cap = MAX_MB * 1024 * 1024
    choices: dict[str, dict[str, Any]] = {}
    n = 0
    for h in (1080, 720, 480, 360):
        if h not in heights:
            continue
        if duration > 1800 and h > 480:
            continue  # long videos: skip the big qualities entirely
        v = max(
            (int(f.get("filesize") or f.get("filesize_approx") or 0)
             for f in fmts
             if f.get("height") == h and f.get("vcodec") not in (None, "none")),
            default=0,
        )
        if not v:
            v = duration * _VIDEO_BPS.get(h, 90_000)
        total = v + a_min
        if total <= 0 or total > cap:
            continue
        n += 1
        choices[f"v{n}"] = {"kind": "mp4", "height": h, "size_bytes": total}

    mp3_size = a_min if 0 < a_min <= cap else 0
    if mp3_size:
        n += 1
        choices[f"a{n}"] = {"kind": "mp3", "height": None, "size_bytes": mp3_size}
    return choices


def choice_label(choice: dict[str, Any]) -> str:
    """Human label like "MP4 720p (~23MB)" / "MP3 (~4MB)"."""
    mb = choice.get("size_bytes", 0) / (1024 * 1024)
    size = f" (~{mb:.0f}MB)" if mb >= 1 else ""
    if choice["kind"] == "mp4":
        return f"MP4 {choice.get('height')}p{size}"
    return f"MP3{size}"


def download(url: str, choice: dict[str, Any], dest_dir: str) -> str:
    """Synchronous download to `dest_dir`; returns the file path.

    MP4 qualities are merged (video+audio) to real .mp4 via ffmpeg;
    MP3 uses ffmpeg audio extraction at 128 kbps.
    Walks the same proxy/client fallback chain as extract_info.
    """
    os.makedirs(dest_dir, exist_ok=True)
    outtmpl = os.path.join(dest_dir, "%(id)s.%(ext)s")

    fmt_opts: dict[str, Any]
    if choice["kind"] == "mp4":
        h = choice["height"]
        fmt = (
            f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        )
        fmt_opts = {"format": fmt, "outtmpl": outtmpl, "merge_output_format": "mp4"}
    else:
        fmt_opts = {
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}
            ],
        }

    last_err: Exception | None = None
    attempts = _attempts()
    for i, ex_args in enumerate(attempts):
        opts = _base_opts({**fmt_opts, **ex_args})
        try:
            return _run_with_timeout(lambda: _download_once(url, opts, choice, dest_dir))
        except Exception as exc:  # noqa: BLE001 — try the next tunnel/client
            last_err = exc
            logger.warning("yt download attempt %s/%s (%s) failed: %s",
                           i + 1, len(attempts), ex_args.get("proxy", "?"), str(exc)[:130])
    raise RuntimeError(friendly_error(last_err or Exception("unknown")))


def _download_once(url: str, opts: dict[str, Any], choice: dict[str, Any], dest_dir: str) -> str:
    import yt_dlp

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    req = info.get("requested_downloads") or []
    if req and req[0].get("filepath"):
        return req[0]["filepath"]
    ext = "mp3" if choice["kind"] == "mp3" else "mp4"
    vid = str(info.get("id") or "")
    for fn in sorted(os.listdir(dest_dir)):
        if fn.startswith(vid) and fn.endswith(ext):
            return os.path.join(dest_dir, fn)
    raise RuntimeError("downloaded file not found")


def safe_filename(title: str, ext: str) -> str:
    base = re.sub(r"[^\w\u0600-\u06FF\- ]+", "", title or "video").strip()[:40] or "video"
    return f"{base}.{ext}"
