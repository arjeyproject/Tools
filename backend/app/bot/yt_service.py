"""YouTube downloader service shared by the Telegram bot and the Mini App.

Uses yt-dlp (imported lazily so the app still boots if it is missing).
Delivery is capped at a Telegram-Bot-API-safe size (45 MB).
"""
from __future__ import annotations

import os
import re
from typing import Any

YT_URL_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:[^#&]*&)*v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_\-]{6,})"
)

MAX_MB = 45  # keep below the 50 MB Bot API upload limit

# rough average bitrate estimates (bytes/second) for size guessing when
# YouTube does not report exact file sizes
_VIDEO_BPS = {1080: 300_000, 720: 170_000, 480: 95_000, 360: 62_000}
_AUDIO_BPS = 16_000  # ~128 kbps


def parse_url(text: str) -> str | None:
    """Return the canonical https watch URL if `text` holds a YouTube link."""
    m = YT_URL_RE.search(text or "")
    if not m:
        return None
    return f"https://www.youtube.com/watch?v={m.group(1)}"


def _base_opts() -> dict[str, Any]:
    """Common yt-dlp options.

    - Routes all YouTube traffic through the local WARP SOCKS5 tunnel
      (sing-box wireproxy on the host, port 25345) so datacenter IPs pass
      YouTube's bot-check without cookies. Override via YT_SOCKS_PROXY env.
    - Also uses the local bgutil PO-token provider (compose service `yt_pot`)
      as a belt-and-suspenders measure for the direct path.
    """
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 25,
        "proxy": os.environ.get("YT_SOCKS_PROXY", "socks5://host.docker.internal:25345"),
        "extractor_args": {
            "youtubepot-bgutilhttp": {"base_url": ["http://yt_pot:4416"]},
        },
    }


def extract_info(url: str) -> dict[str, Any]:
    """Synchronous yt-dlp metadata extraction — run via asyncio.to_thread."""
    import yt_dlp  # lazy: optional dependency

    opts = _base_opts()
    opts["skip_download"] = True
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
    """
    import yt_dlp  # lazy: optional dependency

    os.makedirs(dest_dir, exist_ok=True)
    outtmpl = os.path.join(dest_dir, "%(id)s.%(ext)s")
    if choice["kind"] == "mp4":
        h = choice["height"]
        fmt = (
            f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        )
        opts: dict[str, Any] = _base_opts()
        opts.update({
            "format": fmt,
            "outtmpl": outtmpl,
            "merge_output_format": "mp4",
        })
    else:
        opts = _base_opts()
        opts.update({
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}
            ],
        })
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
