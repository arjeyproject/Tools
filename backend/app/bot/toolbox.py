"""V6.3 Toolbox — real file-format converter (60+ input formats).

Backends actually installed in the bot container:
  - ffmpeg 7.x    — audio / video / image decode+encode (60+ codecs)
  - Pillow 13     — pixel-perfect image targets (png/jpg/webp/bmp/tiff/ico/gif/pdf)
  - LibreOffice   — real document conversion (docx/pdf/xlsx/pptx/odt/rtf/txt/csv/html)
  - poppler-utils — real PDF extraction (pdf->txt via pdftotext, pdf->jpg/png via pdftoppm)

Public API:
  detect(filename, mime)      -> {"category", "ext", "cat_label", "ok"}
  targets_for(category, ext)  -> list[(fmt, label)]   # ordered, user-facing
  convert(src, fmt, on_stage) -> {"ok", "out_path", "out_name", "size", "elapsed", "error"}
  count_supported_formats()   -> int  (advertised "60+")
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# format registry
# ---------------------------------------------------------------------------

AUDIO_SRC = {"mp3", "m4a", "m4b", "m4r", "aac", "wav", "flac", "ogg", "oga", "opus",
             "amr", "wma", "aiff", "aif", "ac3", "dts", "mka", "ape", "wv", "au", "gsm", "ra"}
VIDEO_SRC = {"mp4", "m4v", "mkv", "webm", "avi", "mov", "wmv", "flv", "f4v", "3gp", "3g2",
             "mpg", "mpeg", "mpe", "m2v", "ts", "m2ts", "vob", "ogv", "asf", "dv"}
IMAGE_SRC = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "tiff", "tif", "ico", "cur",
             "heic", "heif", "avif", "jp2", "j2k", "tga", "ppm", "pgm", "pbm", "pnm", "psd"}
DOC_SRC = {"pdf", "docx", "doc", "odt", "rtf", "txt", "md", "csv", "xlsx", "xls",
           "pptx", "ppt", "html", "htm", "xml", "json"}

AUDIO_T = ["mp3", "m4a", "wav", "flac", "ogg", "opus", "aac", "amr", "wma", "aiff", "ac3", "mka", "m4r"]
VIDEO_T = ["mp4", "mkv", "webm", "avi", "mov", "3gp", "gif"]
IMAGE_T = ["jpg", "png", "webp", "bmp", "tiff", "ico", "gif", "pdf", "avif"]

CAT_LABEL = {"audio": "🎵 صوت", "video": "🎬 ویدیو", "image": "🖼 عکس", "doc": "📄 سند"}
CAT_LABEL_EN = {"audio": "🎵 Audio", "video": "🎬 Video", "image": "🖼 Image", "doc": "📄 Document"}

_DOC_IN_FILTERS = {"docx", "doc", "odt", "rtf", "txt", "md", "csv", "xlsx", "xls",
                   "pptx", "ppt", "html", "htm", "xml", "json"}
_DOC_DIRECT = {  # LibreOffice handles these without poppler
    "pdf": ["pdf"], "docx": ["docx"], "txt": ["txt:Text (encoded):UTF8"],
    "html": ["html"], "odt": ["odt"], "rtf": ["rtf"],
    "xlsx": ["xlsx:Calc MS Excel 2007 XML"], "ods": ["ods"],
    "csv": ["csv:Text - txt - csv (StarCalc):UTF8"],
    "pptx": ["pptx:Impress MS PowerPoint 2007 XML"],
}

_FFMPEG_AUDIO: dict[str, list[str]] = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
    "m4a": ["-c:a", "aac", "-b:a", "192k"],
    "m4r": ["-c:a", "aac", "-b:a", "192k", "-f", "ipod"],
    "aac": ["-c:a", "aac", "-b:a", "192k"],
    "wav": ["-c:a", "pcm_s16le"],
    "flac": ["-c:a", "flac"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "5"],
    "oga": ["-c:a", "libvorbis", "-q:a", "5"],
    "opus": ["-c:a", "libopus", "-b:a", "128k"],
    "amr": ["-c:a", "libopencore_amrnb", "-ar", "8000", "-ac", "1", "-b:a", "12.2k"],
    "wma": ["-c:a", "wmav2", "-b:a", "128k"],
    "aiff": ["-c:a", "pcm_s16be"],
    "ac3": ["-c:a", "ac3", "-b:a", "192k"],
    "mka": ["-c:a", "aac", "-b:a", "192k"],
}
_FFMPEG_VIDEO: dict[str, list[str]] = {
    "mp4": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"],
    "mkv": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k"],
    "mov": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "160k"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "36", "-b:v", "0", "-row-mt", "1",
             "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus"],
    "avi": ["-c:v", "mpeg4", "-vtag", "xvid", "-qscale:v", "5",
            "-c:a", "libmp3lame", "-b:a", "160k"],
    "3gp": ["-c:v", "h263", "-vf", "scale=176:144", "-c:a", "libopencore_amrnb",
            "-ar", "8000", "-ac", "1", "-b:a", "12.2k"],
    "gif": ["-vf", "fps=10,scale=480:-2:flags=lanczos", "-t", "20", "-loop", "0"],
}
# "amr" needs mono 8k source; m4r/mka fine as-is.


def count_supported_formats() -> int:
    return len(AUDIO_SRC | VIDEO_SRC | IMAGE_SRC | DOC_SRC)


def _ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower().strip() if "." in (name or "") else ""


def detect(filename: str, mime: str = "") -> dict:
    """Classify an upload into audio / video / image / doc (or ok=False)."""
    ext = _ext_of(filename)
    mime = (mime or "").lower()
    if ext in AUDIO_SRC or mime.startswith("audio/"):
        cat = "audio"
    elif ext in VIDEO_SRC or mime.startswith("video/"):
        cat = "video"
    elif ext in IMAGE_SRC or mime.startswith("image/"):
        cat = "image"
    elif ext in DOC_SRC or mime in ("application/pdf",) or mime.startswith("text/") \
            or "officedocument" in mime or "msword" in mime or "opendocument" in mime:
        cat = "doc"
    else:
        return {"ok": False, "category": "", "ext": ext, "cat_label": ""}
    return {"ok": True, "category": cat, "ext": ext,
            "cat_label": CAT_LABEL.get(cat, ""), "cat_label_en": CAT_LABEL_EN.get(cat, "")}


def targets_for(cat: str, ext: str) -> list[tuple[str, str]]:
    """Ordered [(fmt, emoji-label)] the user may pick for this source."""
    out: list[tuple[str, str]] = []
    if cat in ("audio", "video"):
        if cat == "video":
            out.append(("mp3", "🎵 استخراج صدا"))
        for f in AUDIO_T:
            if f not in {o[0] for o in out}:
                lbl = "🔔 زنگ گوشی" if f == "m4r" else f.upper()
                out.append((f, lbl))
    if cat == "video":
        for f in VIDEO_T:
            lbl = "🌀 انیمیشن" if f == "gif" else ("📱 موبایل" if f == "3gp" else f.upper())
            out.append((f, lbl))
    elif cat == "image":
        for f in IMAGE_T:
            lbl = {"gif": "🌀 GIF", "pdf": "📄 PDF", "ico": "favicon ico"}.get(f, f.upper())
            out.append((f, lbl))
    elif cat == "doc":
        e = ext or ""
        if e == "pdf":
            out.extend([("txt", "📝 متن خالص (TXT)"), ("png", "🖼 عکس صفحه (PNG)"), ("jpg", "🖼 عکس صفحه (JPG)")])
        elif e in ("csv",):
            out.extend([("xlsx", "📊 Excel (XLSX)"), ("pdf", "📄 PDF"), ("ods", "📊 ODS"), ("html", "🌐 HTML")])
        elif e in ("xlsx", "xls"):
            out.extend([("csv", "📊 CSV"), ("pdf", "📄 PDF"), ("html", "🌐 HTML"), ("ods", "📊 ODS")])
        elif e in ("pptx", "ppt"):
            out.extend([("pdf", "📄 PDF")])
        elif e in ("html", "htm", "xml", "json", "md"):
            out.extend([("pdf", "📄 PDF"), ("docx", "📝 Word (DOCX)"), ("txt", "📝 TXT")])
        else:  # txt, docx, doc, odt, rtf
            out.extend([("pdf", "📄 PDF"), ("docx", "📝 Word (DOCX)"), ("txt", "📝 TXT"),
                        ("odt", "🅾 ODT"), ("rtf", "📝 RTF"), ("html", "🌐 HTML")])
    return [(f, l) for f, l in out if f != (ext or "")]


# ---------------------------------------------------------------------------
# runners
# ---------------------------------------------------------------------------

async def _run_cmd(cmd: list[str], timeout: int, on_stage=None, stage: str = "") -> tuple[bool, str]:
    if on_stage:
        try:
            await on_stage(stage)
        except Exception:
            pass
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return False, f"engine not found: {cmd[0]}"
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return False, "timeout"
    if proc.returncode != 0:
        tail = (err or b"")[-400:].decode("utf-8", "ignore").replace("\n", " ")
        return False, tail or f"exit {proc.returncode}"
    return True, ""


async def _has_audio_stream(src: Path) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index", "-of", "csv=p=0", str(src),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
        return bool(out.strip())
    except Exception:
        return True  # assume yes on probe failure — ffmpeg will report otherwise


async def _ffmpeg(src: Path, dst: Path, target: str, cat: str, on_stage=None) -> tuple[bool, str]:
    if target in _FFMPEG_AUDIO:
        if cat == "video" and not await _has_audio_stream(src):
            return False, "این ویدیو ترک صوتی ندارد — برای GIF یا تبدیل ویدیویی اقدام کنید"
        args = ["-vn"] if cat == "video" else []
        if target == "amr":
            args += ["-ar", "8000", "-ac", "1"]
        extra = _FFMPEG_AUDIO[target]
        timeout = 300
    elif target in _FFMPEG_VIDEO:
        args, extra, timeout = [], _FFMPEG_VIDEO[target], 600
    elif target == "avif":
        args, extra, timeout = ["-frames:v", "1"], [], 90
    else:
        return False, f"unsupported ffmpeg target {target}"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), *args, *extra, str(dst)]
    return await _run_cmd(cmd, timeout, on_stage,
                          "🎬 در حال پردازش با موتور FFmpeg...")


async def _pillow(src: Path, dst: Path, target: str, on_stage=None) -> tuple[bool, str]:
    if on_stage:
        try:
            await on_stage("🖼 در حال پردازش تصویر...")
        except Exception:
            pass

    def _work() -> tuple[bool, str]:
        from PIL import Image
        try:
            with Image.open(src) as im:
                if target == "ico":
                    im.save(dst, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
                    return True, ""
                if target in ("jpg", "pdf"):
                    if im.mode in ("RGBA", "LA", "P"):
                        base = Image.new("RGB", im.size, (255, 255, 255))
                        rgba = im.convert("RGBA")
                        base.paste(rgba, mask=rgba.split()[-1])
                        im = base
                    else:
                        im = im.convert("RGB")
                    if target == "jpg":
                        im.save(dst, format="JPEG", quality=92, optimize=True)
                    else:
                        im.save(dst, format="PDF", resolution=150)
                    return True, ""
                if target == "gif" and im.mode not in ("P", "L"):
                    im = im.convert("P", palette=Image.ADAPTIVE, colors=256)
                kw = {"quality": 90, "method": 4} if target == "webp" else (
                    {"optimize": True} if target == "png" else
                    {"compression": "tiff_deflate"} if target == "tiff" else {})
                im.save(dst, format=target.upper(), **kw)
                return True, ""
        except Exception as exc:
            return False, str(exc)[:200]

    return await asyncio.to_thread(_work)


async def compress_image(src: str | Path, quality: int = 72, max_px: int = 1920,
                         on_stage=None) -> dict:
    """Real image compression: recompress to optimized progressive JPEG,
    downscale if the photo is larger than max_px. Returns convert()-shape dict."""
    t0 = time.monotonic()
    src = Path(src)
    if on_stage:
        try:
            await on_stage("🗜 در حال فشرده‌سازی تصویر...")
        except Exception:
            pass

    def _work() -> tuple[Path | None, str]:
        from PIL import Image
        try:
            stem = re.sub(r"^\d+_", "", src.stem) or src.stem
            with Image.open(src) as im:
                had_alpha = im.mode in ("RGBA", "LA", "P")
                if im.mode in ("RGBA", "LA", "P"):
                    base = Image.new("RGB", im.size, (255, 255, 255))
                    rgba = im.convert("RGBA")
                    base.paste(rgba, mask=rgba.split()[-1])
                    im = base
                else:
                    im = im.convert("RGB")
                w, h = im.size
                if max(w, h) > max_px:
                    scale = max_px / float(max(w, h))
                    im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
                out = src.parent / f"{stem}_compressed.jpg"
                im.save(out, format="JPEG", quality=quality, optimize=True, progressive=True)
                return out, ""
        except Exception as exc:
            return None, str(exc)[:200]

    out_path, err = await asyncio.to_thread(_work)
    if not out_path:
        return {"ok": False, "error": err or "compression failed",
                "elapsed": round(time.monotonic() - t0, 1)}
    return {"ok": True, "out_path": str(out_path), "out_name": out_path.name,
            "size": out_path.stat().st_size,
            "elapsed": round(time.monotonic() - t0, 1)}


async def trim_media(src: str | Path, keep_sec: int, on_stage=None) -> dict:
    """Keep the first `keep_sec` seconds of a video/audio file (fast stream copy)."""
    t0 = time.monotonic()
    src = Path(src)
    keep = max(2, min(600, int(keep_sec)))
    ext = src.suffix.lower() or ".mp4"
    stem = re.sub(r"^\d+_", "", src.stem) or src.stem
    out = src.parent / f"{stem}_cut{keep}{ext}"
    if on_stage:
        try:
            await on_stage("✂️ در حال برش فایل...")
        except Exception:
            pass
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-t", str(keep), "-c", "copy", str(out)]
    ok, err = await _run_cmd(cmd, 300, on_stage, "✂️ در حال برش با موتور FFmpeg...")
    if not ok:
        return {"ok": False, "error": err or "trim failed",
                "elapsed": round(time.monotonic() - t0, 1)}
    return {"ok": True, "out_path": str(out), "out_name": out.name,
            "size": out.stat().st_size,
            "elapsed": round(time.monotonic() - t0, 1)}


async def media_info(src: str | Path) -> dict:
    """ffprobe-based media info — no output file, returns an info dict."""
    src = Path(src)
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(src),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}
    if proc.returncode != 0:
        return {"ok": False, "error": "ffprobe failed"}
    try:
        raw = json.loads(out.decode("utf-8", "ignore"))
    except Exception:
        return {"ok": False, "error": "parse error"}
    fmt = raw.get("format", {}) or {}
    streams = raw.get("streams", []) or []
    try:
        dur = float(fmt.get("duration") or 0)
        mm, ss = divmod(int(dur), 60)
        hh, mm = divmod(mm, 60)
        dur_lbl = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
    except Exception:
        dur, dur_lbl = 0, ""
    v = a = None
    for s in streams:
        if s.get("codec_type") == "video" and v is None \
                and not s.get("disposition", {}).get("attached_pic"):
            fps = 0.0
            try:
                num, den = (s.get("r_frame_rate") or "0/1").split("/")
                fps = float(num) / float(den or 1)
            except Exception:
                pass
            v = {"codec": s.get("codec_name", ""), "w": s.get("width"),
                 "h": s.get("height"), "fps": round(fps) if fps else None}
        elif s.get("codec_type") == "audio" and a is None:
            a = {"codec": s.get("codec_name", ""), "rate": s.get("sample_rate"),
                 "ch": s.get("channels")}
    try:
        size = int(fmt.get("size") or src.stat().st_size)
    except Exception:
        size = 0
    try:
        br = int(fmt.get("bit_rate") or 0) // 1000
    except Exception:
        br = 0
    return {"ok": True, "info": {
        "name": src.name, "size": size, "format": fmt.get("format_name", ""),
        "duration": dur, "duration_label": dur_lbl, "bitrate_kbps": br,
        "video": v, "audio": a}}


_PWD_CHARS = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no lookalikes
_PWD_SYMBOLS = "!@#$%^&*()-_=+?"


def generate_password(length: int = 16, symbols: bool = True) -> str:
    """Strong random password via the OS CSPRNG (secrets)."""
    import secrets as _s
    length = max(8, min(32, int(length)))
    pool = _PWD_CHARS + (_PWD_SYMBOLS if symbols else "")
    while True:
        pw = "".join(_s.choice(pool) for _ in range(length))
        cls = [any(c.islower() for c in pw), any(c.isupper() for c in pw),
               any(c.isdigit() for c in pw), any(c in _PWD_SYMBOLS for c in pw)]
        if sum(cls) >= (4 if symbols else 3):
            return pw


async def _soffice(src: Path, out_dir: Path, target: str, on_stage=None) -> tuple[bool, str]:
    filt = _DOC_DIRECT.get(target)
    if not filt:
        return False, f"unsupported doc target {target}"
    prof = f"file:///tmp/lo_{secrets.token_hex(6)}"
    cmd = ["soffice", "--headless", "--norestore", "--nolockcheck", "--nofirststartwizard",
           f"-env:UserInstallation={prof}",
           "--convert-to", filt[0], "--outdir", str(out_dir), str(src)]
    return await _run_cmd(cmd, 150, on_stage, "📄 در حال تبدیل سند با LibreOffice...")


async def _poppler(src: Path, out_path: Path, target: str, on_stage=None) -> tuple[bool, str]:
    if target == "txt":
        cmd = ["pdftotext", "-layout", str(src), str(out_path)]
    elif target in ("png", "jpg"):
        flag = "-png" if target == "png" else "-jpeg"
        # pdftoppm appends the extension itself — pass the prefix only
        cmd = ["pdftoppm", flag, "-r", "150", "-f", "1", "-singlefile",
               str(src), str(out_path.with_suffix(""))]
    else:
        return False, f"unsupported poppler target {target}"
    return await _run_cmd(cmd, 90, on_stage, "📄 در حال استخراج از PDF...")


# ---------------------------------------------------------------------------
# public convert()
# ---------------------------------------------------------------------------

async def convert(src: str | Path, fmt: str, on_stage=None) -> dict:
    """Run one REAL conversion (async). Returns ok/out_path/out_name/size/elapsed/error."""
    t0 = time.monotonic()
    src = Path(src)
    d = detect(src.name)
    cat, err = d.get("category", ""), ""
    out_path: Path | None = None
    try:
        if not d.get("ok"):
            return {"ok": False, "error": "فرمت ورودی پشتیبانی نمی‌شود", "elapsed": 0}
        out_dir = src.parent
        stem = src.stem.rsplit(".", 1)[0] if "." in src.stem else src.stem
        tmp_out = out_dir / f"{stem}_{fmt}.{fmt}"

        if cat == "image" and fmt != "avif":
            ok, err = await _pillow(src, tmp_out, fmt, on_stage)
            if not ok and fmt in ("jpg", "png", "webp", "gif", "pdf"):
                ok, err = await _ffmpeg(src, tmp_out, fmt, "image", on_stage)
        elif cat == "doc":
            if d.get("ext") == "pdf" and fmt in ("txt", "png", "jpg"):
                ok, err = await _poppler(src, tmp_out, fmt, on_stage)
            else:
                ok, err = await _soffice(src, out_dir, fmt, on_stage)
        elif cat in ("audio", "video"):
            ok, err = await _ffmpeg(src, tmp_out, fmt, cat, on_stage)
        else:
            return {"ok": False, "error": "فرمت ورودی پشتیبانی نمی‌شود", "elapsed": 0}

        if not ok:
            return {"ok": False, "error": err[:200] or "conversion failed",
                    "elapsed": round(time.monotonic() - t0, 1)}
        # find produced file (some engines rename), prefer the exact tmp path
        out_path = tmp_out if tmp_out.exists() else None
        if out_path is None:
            cands = sorted(out_dir.glob(f"{stem}*.{fmt}"), key=lambda p: p.stat().st_mtime)
            out_path = cands[-1] if cands else None
        if not out_path or out_path.stat().st_size == 0:
            return {"ok": False, "error": "خروجی خالی بود — فرمت مقصد را عوض کنید",
                    "elapsed": round(time.monotonic() - t0, 1)}
        return {"ok": True, "out_path": str(out_path), "out_name": out_path.name,
                "size": out_path.stat().st_size,
                "elapsed": round(time.monotonic() - t0, 1)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200],
                "elapsed": round(time.monotonic() - t0, 1)}


def cleanup_file(path: str | Path, delay: int = 0) -> None:
    if delay:
        time.sleep(delay)
    try:
        Path(path).unlink(missing_ok=True)
    except Exception:
        pass
