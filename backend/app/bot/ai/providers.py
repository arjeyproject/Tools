"""Provider registry & adapters for AI Studio — FREE-ONLY.

Every adapter is strictly zero-cost:
- pollinations: anonymous free tier (VERIFIED live from this server: text 200 OK,
  image 200 OK). Anonymous text has a 1-reply-per-45s-per-IP budget; the adapter
  surfaces FreeLimitError(retry_after) instead of retrying blindly.
- openrouter / gemini / groq / huggingface: real free tiers, but they require an
  API key. They stay DISABLED until a key is configured AND a live probe
  (admin-triggered) succeeds — free_verified is earned, never assumed.

No adapter ever calls a paid model. No silent paid fallback exists.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from app.bot.ai.config import get_ai_config

logger = logging.getLogger("ai.providers")

TEXT_MODEL_OPENROUTER_FREE = [
    "qwen/qwen3-30b-a3b:free",
    "deepseek/deepseek-chat-v3-0324:free",
    "meta-llama/llama-3.3-70b-instruct:free",
]
VISION_MODEL_OPENROUTER_FREE = "qwen/qwen2.5-vl-7b-instruct:free"
CODE_MODEL_OPENROUTER_FREE = "qwen/qwen-2.5-coder-32b-instruct:free"
GEMINI_FREE_TEXT = "gemini-2.0-flash"
GEMINI_FREE_VISION = "gemini-2.0-flash"
GROQ_FREE_TEXT = "llama-3.3-70b-versatile"
GROQ_FREE_STT = "whisper-large-v3"


class ProviderError(Exception):
    def __init__(self, message: str, status: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class FreeLimitError(ProviderError):
    """Anonymous free-tier budget reached (e.g. pollinations 1 reply / 45 s / IP)."""


class AuthError(ProviderError):
    pass


class UnavailableError(ProviderError):
    pass


class UnsupportedError(ProviderError):
    pass


@dataclass
class Provider:
    pid: str
    label: str
    tasks: set[str]
    requires_key: bool
    free_verified: bool = False   # only True when live-tested / probed OK
    home: str = ""

    def key(self) -> str:
        cfg = get_ai_config()
        return {
            "pollinations": cfg.pollinations_token,
            "openrouter": cfg.openrouter_api_key,
            "gemini": cfg.gemini_api_key,
            "groq": cfg.groq_api_key,
            "huggingface": cfg.huggingface_token,
        }.get(self.pid, "")

    def key_ok(self) -> bool:
        return (not self.requires_key) or bool(self.key())

    def verified(self) -> bool:
        if self.pid == "pollinations" and self.free_verified:
            return True
        if not self.requires_key:
            return self.free_verified
        # key-required providers: verified only after a successful probe
        store_ai = _ai_state()
        return bool(store_ai.get("providers", {}).get(self.pid, {}).get("verified"))

    def enabled(self) -> bool:
        cfg = get_ai_config()
        if not cfg.studio_enabled:
            return False
        state = _ai_state().get("providers", {}).get(self.pid, {})
        return bool(state.get("enabled", True)) and self.key_ok()


def _ai_state() -> dict[str, Any]:
    from app.bot.ai.state import get_ai_state
    return get_ai_state()


PROVIDERS: dict[str, Provider] = {
    "pollinations": Provider(
        pid="pollinations", label="Pollinations (anonymous free tier)",
        tasks={"text", "image", "tts"}, requires_key=False,
        free_verified=True,  # live-verified: text 200 OK, image 200 OK (2026-12-04)
        home="https://pollinations.ai",
    ),
    "openrouter": Provider(
        pid="openrouter", label="OpenRouter (:free models)",
        tasks={"text", "vision", "code"}, requires_key=True,
        home="https://openrouter.ai",
    ),
    "gemini": Provider(
        pid="gemini", label="Google Gemini (free tier)",
        tasks={"text", "vision", "stt"}, requires_key=True,
        home="https://ai.google.dev/pricing",
    ),
    "groq": Provider(
        pid="groq", label="Groq (free tier: Llama / Whisper)",
        tasks={"text", "code", "stt"}, requires_key=True,
        home="https://console.groq.com",
    ),
    "huggingface": Provider(
        pid="huggingface", label="Hugging Face Inference Providers (free allowance)",
        tasks={"text"}, requires_key=True,
        home="https://huggingface.co/docs/inference-providers",
    ),
}

_http: httpx.AsyncClient | None = None


def http() -> httpx.AsyncClient:
    global _http
    if _http is None or _http.is_closed:
        _http = httpx.AsyncClient(
            timeout=httpx.Timeout(get_ai_config().request_timeout, connect=15.0),
            headers={"User-Agent": "MasterMuxBot-AI/1.0 (+https://t.me/MasterMuxBot)"},
            follow_redirects=True,
        )
    return _http


async def close_http() -> None:
    global _http
    if _http is not None and not _http.is_closed:
        await _http.aclose()
    _http = None


def _record_health(pid: str, ok: bool, detail: str = "") -> None:
    try:
        st = _ai_state().setdefault("health", {}).setdefault(pid, {"ok": 0, "fail": 0, "last_error": "", "ts": ""})
        st["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if ok:
            st["ok"] = int(st.get("ok", 0)) + 1
            st["last_error"] = ""
        else:
            st["fail"] = int(st.get("fail", 0)) + 1
            st["last_error"] = detail[:200]
    except Exception:
        pass


# ---------------------------------------------------------------- pollinations
_POLLINATIONS_TEXT_HOST = "https://text.pollinations.ai"
_POLLINATIONS_IMAGE_HOST = "https://image.pollinations.ai"
_FREE_LIMIT_RE = re.compile(r"(?:Retry after|wait)\s+(\d+)\s*seconds", re.I)


def _parse_free_limit(text: str) -> float:
    m = _FREE_LIMIT_RE.search(text)
    return float(m.group(1)) if m else 45.0


async def pollinations_text(messages: list[dict], model: str = "openai-fast", **kw) -> str:
    cfg = get_ai_config()
    token = PROVIDERS["pollinations"].key()
    body: dict[str, Any] = {"model": model, "messages": messages}
    params: dict[str, Any] = {"referrer": "mastermuxbot"}
    if token:
        params["key"] = token  # optional token only raises anonymous limits; still free tier
    try:
        r = await http().post(
            f"{_POLLINATIONS_TEXT_HOST}/openai", json=body, params=params,
            timeout=httpx.Timeout(cfg.request_timeout, connect=15.0),
        )
        if r.status_code in (402, 429):
            detail = r.text[:200]
            retry = _parse_free_limit(detail)
            try:
                retry = float(r.json().get("error", {}).get("message", "") and _parse_free_limit(r.text)) or retry
            except Exception:
                pass
            _record_health("pollinations", False, detail)
            raise FreeLimitError(f"free tier budget: {detail}", status=r.status_code, retry_after=retry)
        if r.status_code >= 500:
            _record_health("pollinations", False, r.text[:120])
            raise UnavailableError(f"pollinations {r.status_code}", status=r.status_code, retry_after=5)
        if r.status_code in (401, 403):
            _record_health("pollinations", False, r.text[:120])
            raise AuthError(f"pollinations auth {r.status_code}", status=r.status_code)
        r.raise_for_status()
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise UnavailableError("empty completion", retry_after=3)
        _record_health("pollinations", True)
        return content.strip()
    except (FreeLimitError, AuthError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        _record_health("pollinations", False, str(exc))
        raise UnavailableError("timeout", retry_after=5) from exc
    except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as exc:
        _record_health("pollinations", False, str(exc))
        raise UnavailableError(f"pollinations error: {exc}", retry_after=5) from exc


async def pollinations_image(prompt: str, width: int = 768, height: int = 768, model: str = "sana", seed: int | None = None) -> bytes:
    try:
        return await _pollinations_image_once(prompt, width, height, model, seed)
    except UnavailableError:
        if model == "sana":
            # verified live: sana sometimes 500s while flux serves the same request
            return await _pollinations_image_once(prompt, width, height, "flux", seed)
        raise


async def _pollinations_image_once(prompt: str, width: int, height: int, model: str, seed: int | None) -> bytes:
    cfg = get_ai_config()
    if seed is None:
        seed = random.randint(1, 10**9)
    params: dict[str, Any] = {
        "width": max(256, min(cfg.max_image_side, width)),
        "height": max(256, min(cfg.max_image_side, height)),
        "nologo": "true", "model": model, "seed": seed,
        "referrer": "mastermuxbot",
    }
    token = PROVIDERS["pollinations"].key()
    if token:
        params["key"] = token
    url = f"{_POLLINATIONS_IMAGE_HOST}/prompt/{httpx.QueryParams({'p': prompt[:900]})['p']}"
    try:
        r = await http().get(
            url, params=params,
            timeout=httpx.Timeout(cfg.image_timeout, connect=15.0),
        )
        ctype = r.headers.get("content-type", "")
        if r.status_code in (429, 402):
            raise FreeLimitError("image budget", status=r.status_code, retry_after=_parse_free_limit(r.text))
        if r.status_code >= 500:
            raise UnavailableError(f"image {r.status_code}", status=r.status_code, retry_after=8)
        if r.status_code >= 400:
            raise UnavailableError(f"image {r.status_code}", status=r.status_code, retry_after=8)
        if not ctype.startswith("image/") or len(r.content) < 1024:
            raise UnavailableError("not a valid image response", retry_after=8)
        _record_health("pollinations", True)
        return r.content
    except (FreeLimitError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        _record_health("pollinations", False, str(exc))
        raise UnavailableError("timeout", retry_after=8) from exc
    except httpx.HTTPError as exc:
        _record_health("pollinations", False, str(exc))
        raise UnavailableError(f"image error: {exc}", retry_after=8) from exc


async def pollinations_tts(text: str, voice: str = "nova") -> bytes:
    cfg = get_ai_config()
    body = {
        "model": "openai-audio",
        "voice": voice,
        "messages": [{"role": "user", "content": text[:1500]}],
    }
    params: dict[str, Any] = {"referrer": "mastermuxbot"}
    token = PROVIDERS["pollinations"].key()
    if token:
        params["key"] = token
    try:
        r = await http().post(
            f"{_POLLINATIONS_TEXT_HOST}/openai", json=body, params=params,
            timeout=httpx.Timeout(cfg.image_timeout, connect=15.0),
        )
        if r.status_code in (429, 402):
            raise FreeLimitError("tts budget", status=r.status_code, retry_after=_parse_free_limit(r.text))
        if r.status_code >= 400:
            _record_health("pollinations", False, r.text[:120])
            raise UnavailableError(f"tts {r.status_code}", status=r.status_code, retry_after=10)
        if not r.content or len(r.content) < 800 or r.headers.get("content-type", "").startswith("application/json"):
            # 503 + JSON body observed on anonymous tier when audio workers are busy
            raise UnavailableError("tts endpoint busy", status=r.status_code, retry_after=15)
        _record_health("pollinations", True)
        return r.content
    except (FreeLimitError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=10) from exc
    except httpx.HTTPError as exc:
        _record_health("pollinations", False, str(exc))
        raise UnavailableError(f"tts error: {exc}", retry_after=10) from exc


# ------------------------------------------------------------------- openrouter
async def openrouter_chat(messages: list[dict], model: str = TEXT_MODEL_OPENROUTER_FREE[0]) -> str:
    key = PROVIDERS["openrouter"].key()
    try:
        r = await http().post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": messages},
        )
        if r.status_code == 429:
            raise FreeLimitError("openrouter free model busy", status=429, retry_after=20)
        if r.status_code in (401, 403):
            raise AuthError(f"openrouter auth {r.status_code}", status=r.status_code)
        if r.status_code >= 402:
            raise ProviderError(f"openrouter {r.status_code}: {r.text[:120]}", status=r.status_code)
        if r.status_code >= 500:
            raise UnavailableError(f"openrouter {r.status_code}", status=r.status_code, retry_after=6)
        r.raise_for_status()
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        if not str(content or "").strip():
            raise UnavailableError("empty completion", retry_after=5)
        _record_health("openrouter", True)
        return str(content).strip()
    except (FreeLimitError, AuthError, ProviderError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=6) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        _record_health("openrouter", False, str(exc))
        raise UnavailableError(f"openrouter error: {exc}", retry_after=6) from exc


# ---------------------------------------------------------------------- gemini
async def _gemini_generate(payload: dict, model: str) -> str:
    key = PROVIDERS["gemini"].key()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        r = await http().post(url, params={"key": key}, json=payload)
        if r.status_code == 429:
            raise FreeLimitError("gemini free quota", status=429, retry_after=30)
        if r.status_code in (401, 403):
            raise AuthError(f"gemini auth {r.status_code}", status=r.status_code)
        if r.status_code >= 500:
            raise UnavailableError(f"gemini {r.status_code}", status=r.status_code, retry_after=6)
        if r.status_code >= 400:
            raise ProviderError(f"gemini {r.status_code}: {r.text[:120]}", status=r.status_code)
        data = r.json()
        parts = data["candidates"][0]["content"]["parts"]
        text_out = "".join(p.get("text", "") for p in parts)
        if not text_out.strip():
            raise UnavailableError("empty completion", retry_after=5)
        _record_health("gemini", True)
        return text_out.strip()
    except (FreeLimitError, AuthError, ProviderError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=6) from exc
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        _record_health("gemini", False, str(exc))
        raise UnavailableError(f"gemini error: {exc}", retry_after=6) from exc


async def gemini_chat(messages: list[dict], model: str = GEMINI_FREE_TEXT) -> str:
    contents, system_text = [], ""
    for m in messages:
        if m["role"] == "system":
            system_text = m["content"]
            continue
        contents.append({"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]})
    payload: dict[str, Any] = {"contents": contents}
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    return await _gemini_generate(payload, model)


async def gemini_vision(image_bytes: bytes, mime: str, question: str) -> str:
    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": question},
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(image_bytes).decode()}},
            ],
        }]
    }
    return await _gemini_generate(payload, GEMINI_FREE_VISION)


async def gemini_stt(audio_bytes: bytes, mime: str, lang_hint: str = "") -> str:
    parts: list[dict] = [{"text": "Transcribe this audio exactly. Reply with the transcript only."}]
    parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(audio_bytes).decode()}})
    payload = {"contents": [{"role": "user", "parts": parts}]}
    return await _gemini_generate(payload, GEMINI_FREE_TEXT)


# ------------------------------------------------------------------------ groq
async def groq_chat(messages: list[dict], model: str = GROQ_FREE_TEXT) -> str:
    key = PROVIDERS["groq"].key()
    try:
        r = await http().post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": messages},
        )
        if r.status_code == 429:
            raise FreeLimitError("groq free quota", status=429, retry_after=25)
        if r.status_code in (401, 403):
            raise AuthError(f"groq auth {r.status_code}", status=r.status_code)
        if r.status_code >= 500:
            raise UnavailableError(f"groq {r.status_code}", status=r.status_code, retry_after=6)
        if r.status_code >= 400:
            raise ProviderError(f"groq {r.status_code}: {r.text[:120]}", status=r.status_code)
        content = r.json()["choices"][0]["message"]["content"]
        if not str(content or "").strip():
            raise UnavailableError("empty completion", retry_after=5)
        _record_health("groq", True)
        return str(content).strip()
    except (FreeLimitError, AuthError, ProviderError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=6) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        _record_health("groq", False, str(exc))
        raise UnavailableError(f"groq error: {exc}", retry_after=6) from exc


async def groq_stt(audio_bytes: bytes, filename: str, mime: str, lang_hint: str = "") -> str:
    key = PROVIDERS["groq"].key()
    files = {"file": (filename, audio_bytes, mime)}
    data = {"model": GROQ_FREE_STT, "response_format": "json"}
    if lang_hint:
        data["language"] = lang_hint
    try:
        r = await http().post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"}, files=files, data=data,
        )
        if r.status_code == 429:
            raise FreeLimitError("groq stt quota", status=429, retry_after=25)
        if r.status_code in (401, 403):
            raise AuthError(f"groq auth {r.status_code}", status=r.status_code)
        if r.status_code >= 400:
            raise ProviderError(f"groq stt {r.status_code}: {r.text[:120]}", status=r.status_code)
        text_out = r.json().get("text", "")
        _record_health("groq", True)
        return str(text_out).strip()
    except (FreeLimitError, AuthError, ProviderError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=6) from exc
    except (httpx.HTTPError, ValueError) as exc:
        _record_health("groq", False, str(exc))
        raise UnavailableError(f"groq stt error: {exc}", retry_after=6) from exc


# ----------------------------------------------------------------- huggingface
async def huggingface_chat(messages: list[dict], model: str = "meta-llama/Llama-3.1-8B-Instruct") -> str:
    token = PROVIDERS["huggingface"].key()
    try:
        r = await http().post(
            "https://router.huggingface.co/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={"model": model, "messages": messages},
        )
        if r.status_code == 429:
            raise FreeLimitError("hf free allowance", status=429, retry_after=30)
        if r.status_code in (401, 403):
            raise AuthError(f"hf auth {r.status_code}", status=r.status_code)
        if r.status_code >= 400:
            raise ProviderError(f"hf {r.status_code}: {r.text[:120]}", status=r.status_code)
        content = r.json()["choices"][0]["message"]["content"]
        if not str(content or "").strip():
            raise UnavailableError("empty completion", retry_after=5)
        _record_health("huggingface", True)
        return str(content).strip()
    except (FreeLimitError, AuthError, ProviderError, UnavailableError):
        raise
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        raise UnavailableError("timeout", retry_after=6) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        _record_health("huggingface", False, str(exc))
        raise UnavailableError(f"hf error: {exc}", retry_after=6) from exc


# --------------------------------------------------------------- adapter table
CHAT_ADAPTERS: dict[str, Callable[..., Any]] = {
    "pollinations": pollinations_text,
    "openrouter": openrouter_chat,
    "gemini": gemini_chat,
    "groq": groq_chat,
    "huggingface": huggingface_chat,
}

IMAGE_ADAPTERS: dict[str, Callable[..., Any]] = {"pollinations": pollinations_image}
TTS_ADAPTERS: dict[str, Callable[..., Any]] = {"pollinations": pollinations_tts}
VISION_ADAPTERS: dict[str, Callable[..., Any]] = {
    "openrouter": lambda image_bytes, mime, question, model=VISION_MODEL_OPENROUTER_FREE: openrouter_chat(
        [{"role": "user", "content": [
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"}},
        ]}], model),
    "gemini": gemini_vision,
}
STT_ADAPTERS: dict[str, Callable[..., Any]] = {"gemini": gemini_stt, "groq": groq_stt}


async def probe_provider(pid: str) -> tuple[bool, str]:
    """Live zero-cost probe used by the admin panel to *earn* free_verified."""
    try:
        if pid == "pollinations":
            await pollinations_text([{"role": "user", "content": "ping"}], model="openai-fast")
            return True, "text ok"
        if pid == "openrouter":
            out = await openrouter_chat([{"role": "user", "content": "ping"}], TEXT_MODEL_OPENROUTER_FREE[0])
            return True, f"model ok: {out[:40]}"
        if pid == "gemini":
            out = await gemini_chat([{"role": "user", "content": "ping"}])
            return True, f"model ok: {out[:40]}"
        if pid == "groq":
            out = await groq_chat([{"role": "user", "content": "ping"}])
            return True, f"model ok: {out[:40]}"
        if pid == "huggingface":
            out = await huggingface_chat([{"role": "user", "content": "ping"}])
            return True, f"model ok: {out[:40]}"
        return False, "unknown provider"
    except ProviderError as exc:
        return False, f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # pragma: no cover
        return False, f"{type(exc).__name__}: {exc}"
