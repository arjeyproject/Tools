"""Instagram downloader service (anonymous, no login required).

Strategy (tested working, Dec 2026): Instagram still serves public posts on
the /embed/captioned/ page WITHOUT authentication, and that page embeds a
`contextJSON` blob containing the full GraphQL media object (video_url,
display_url/thumbnail, duration, owner, carousel children).

Falls back to a raw `video_url` scrape if the blob shape ever changes.
Supports Reels, posts, IGTV and carousels (multi-media) for PUBLIC posts.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

IG_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?instagram\.com/(?:share(?:/p|/reel)?/|(?P<kind>reel|reels|p|tv)/)(?P<code>[A-Za-z0-9_-]{5,})",
)

EMBED_URLS = [
    "https://www.instagram.com/{kind}/{code}/embed/captioned/",
    "https://www.instagram.com/{kind}/{code}/embed/",
]

_UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0",
]

_DL_UA = _UAS[0]

MAX_TG_MB = 45  # Telegram Bot API safe cap (same convention as yt_service.MAX_MB)


def parse_url(text: str) -> str | None:
    """Return the canonical post URL if `text` holds an Instagram link."""
    m = IG_URL_RE.search(text or "")
    if not m:
        return None
    code = m.group("code")
    kind = m.group("kind") or "p"
    if kind == "reels":
        kind = "reel"
    return f"https://www.instagram.com/{kind}/{code}/"


def shortcode(url: str) -> str:
    m = IG_URL_RE.search(url or "")
    return m.group("code") if m else ""


def _unwrap(raw: str) -> str:
    """Unescape \\u0026 style sequences and \\/ produced by instagram HTML."""
    return raw.replace("\\/", "/").replace("\\u0026", "&")


def _extract_context_json(html: str) -> dict[str, Any] | None:
    m = re.search(r'"contextJSON":"((?:[^"\\]|\\.)*)"', html)
    if not m:
        return None
    try:
        inner = json.loads('"' + m.group(1) + '"')  # decode the JSON-escaped string
        data = json.loads(inner)
        if isinstance(data, dict):
            return data
    except Exception:
        logger.warning("contextJSON parse failed")
    return None


def _node_to_item(node: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    if node.get("is_video") or node.get("__typename") == "GraphVideo":
        vurl = node.get("video_url")
        if not vurl:
            return None
        return {
            "kind": "video",
            "url": _unwrap(str(vurl)),
            "thumb": _unwrap(str(node.get("display_url") or "")),
            "width": (node.get("dimensions") or {}).get("width"),
            "height": (node.get("dimensions") or {}).get("height"),
            "duration": float(node.get("video_duration") or 0),
        }
    img = node.get("display_url")
    if img:
        return {
            "kind": "photo",
            "url": _unwrap(str(img)),
            "thumb": _unwrap(str(node.get("display_url") or "")),
            "width": (node.get("dimensions") or {}).get("width"),
            "height": (node.get("dimensions") or {}).get("height"),
            "duration": 0,
        }
    return None


def _extract_fallback(html: str) -> dict[str, Any] | None:
    """Last-resort scrape: find the escaped video_url directly in the HTML."""
    m = re.search(r'\\"video_url\\":\\"((?:[^"\\]|\\.)+?)\\"', html) or re.search(
        r'"video_url":"((?:[^"\\]|\\.)+?)"', html
    )
    if not m:
        return None
    vurl = _unwrap(m.group(1).encode().decode("unicode_escape"))
    t = re.search(r'\\"display_url\\":\\"((?:[^"\\]|\\.)+?)\\"', html) or re.search(
        r'"display_url":"((?:[^"\\]|\\.)+?)"', html
    )
    thumb = _unwrap(t.group(1).encode().decode("unicode_escape")) if t else ""
    return {"kind": "video", "url": vurl, "thumb": thumb, "duration": 0}


def _friendly(exc: Exception) -> str:
    s = str(exc).lower()
    if "not found" in s or "unavailable" in s:
        return "این پست وجود ندارد یا خصوصی است (فقط پست‌های عمومی قابل دانلود هستند)."
    if "rate" in s or "429" in s:
        return "اینستاگرام موقتاً درخواست‌ها را محدود کرده — چند دقیقه بعد امتحان کنید."
    return str(exc)[:200]


def extract_media(url: str, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch the embed page and return metadata + direct media URLs.

    Returns {"ok": True, "shortcode", "title", "owner", "duration",
             "thumbnail", "items": [{kind,url,thumb,width,height,duration}]}
    Raises RuntimeError with a friendly message when nothing works.
    """
    code = shortcode(url)
    if not code:
        raise RuntimeError("Invalid Instagram URL")
    last_err: Exception | None = None
    for attempt, tpl in enumerate(EMBED_URLS):
        ua = _UAS[attempt % len(_UAS)]
        link = tpl.format(kind=("reel" if "/reel/" in url else ("tv" if "/tv/" in url else "p")), code=code)
        try:
            r = httpx.get(
                link,
                headers={"User-Agent": ua, "Accept-Language": "en"},
                timeout=timeout,
                follow_redirects=True,
            )
            if r.status_code != 200 or "Page Not Found" in r.text:
                last_err = RuntimeError("post unavailable (private or deleted)")
                continue
            html = r.text
            ctx = _extract_context_json(html)
            media = (ctx or {}).get("gql_data", {}).get("shortcode_media") or {}
            if media.get("copyright_blocked"):
                raise RuntimeError("این پست به دلیل نقض کپی‌رایت مسدود شده است.")
            owner = ((media.get("owner") or {}).get("username")) or ""
            try:
                caption = media["edge_media_to_caption"]["edges"][0]["node"]["text"]
            except Exception:
                caption = ""
            items: list[dict[str, Any]] = []
            if media.get("__typename") == "GraphSidecar" and media.get("edge_sidecar_to_children"):
                for edge in media["edge_sidecar_to_children"]["edges"]:
                    it = _node_to_item(edge.get("node") or {})
                    if it:
                        items.append(it)
            else:
                it = _node_to_item(media)
                if it:
                    items.append(it)
            if not items:
                fb = _extract_fallback(html)
                if fb:
                    items.append(fb)
            if items:
                return {
                    "ok": True,
                    "shortcode": code,
                    "title": (caption or f"instagram_{code}").strip()[:160],
                    "owner": owner,
                    "duration": float(media.get("video_duration") or items[0].get("duration") or 0),
                    "thumbnail": _unwrap(str(media.get("display_url") or items[0].get("thumb") or "")),
                    "items": items,
                }
            last_err = RuntimeError("no media found on the embed page")
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.warning("IG embed attempt %s failed: %s", attempt + 1, str(exc)[:120])
    raise RuntimeError(_friendly(last_err or Exception("unknown error")))


def probe_size(url: str, timeout: float = 10.0) -> int:
    """Best-effort Content-Length probe (0 when unknown)."""
    try:
        r = httpx.head(
            url,
            headers={"User-Agent": _DL_UA, "Referer": "https://www.instagram.com/"},
            timeout=timeout,
            follow_redirects=True,
        )
        n = int(r.headers.get("Content-Length") or 0)
        if n > 0:
            return n
        if r.status_code == 405:  # HEAD not allowed — do a ranged GET
            r2 = httpx.get(
                url,
                headers={"User-Agent": _DL_UA, "Referer": "https://www.instagram.com/", "Range": "bytes=0-0"},
                timeout=timeout,
                follow_redirects=True,
            )
            cr = r2.headers.get("Content-Range") or ""
            m = re.search(r"/(\d+)$", cr)
            return int(m.group(1)) if m else 0
        return 0
    except Exception:
        return 0


def download(item: dict[str, Any], dest_dir: str, progress_cb: Callable[[dict], None] | None = None,
             base_name: str = "") -> str:
    """Stream an IG media URL to dest_dir; returns the local file path."""
    os.makedirs(dest_dir, exist_ok=True)
    url = item["url"]
    ext = "mp4" if item.get("kind") == "video" else "jpg"
    name = re.sub(r"[^\w\u0600-\u06FF\- ]+", "", base_name or "instagram").strip()[:40] or "instagram"
    path = os.path.join(dest_dir, f"{name}.{ext}")
    partial = path + ".part"
    headers = {"User-Agent": _DL_UA, "Referer": "https://www.instagram.com/", "Accept": "*/*"}

    def _tick(read: int, total: int) -> None:
        if progress_cb:
            try:
                progress_cb({
                    "stage": "downloading",
                    "pct": min(95, int(read * 100 / total)) if total else 0,
                    "downloaded": read, "total": total,
                })
            except Exception:  # noqa: BLE001
                pass

    with httpx.stream("GET", url, headers=headers, timeout=90.0, follow_redirects=True) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(partial, "wb") as fh:
            for chunk in r.iter_bytes(chunk_size=1 << 16):
                fh.write(chunk)
                done += len(chunk)
                _tick(done, total)
    os.replace(partial, path)
    return path


def safe_filename(title: str, ext: str) -> str:
    base = re.sub(r"[^\w\u0600-\u06FF\- ]+", "", title or "instagram").strip()[:40] or "instagram"
    return f"{base}.{ext}"
