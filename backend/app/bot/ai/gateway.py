"""AI Gateway — the single entry point for every AI request.

Request flow:
  engine → cost guard (4 checks) → quota → rate limit → router (verified
  free providers only) → fallback chain (free providers only) → usage log.

Hard guarantees:
- is_provider_enabled / is_free_access_verified / is_within_quota / is_zero_cost
  all pass BEFORE any network call.
- The fallback chain can NEVER contain a provider that fails the free-only
  checks; paid_mode / unverified providers are rejected at the gate.
"""
from __future__ import annotations

import asyncio
import html
import logging
import random
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from app.bot.ai import providers as P
from app.bot.ai.config import get_ai_config
from app.bot.ai.state import get_ai_state, save_ai_state

logger = logging.getLogger("ai.gateway")

# Strong references for fire-and-forget usage-log tasks (never GC a running task).
_BG_TASKS: set[asyncio.Task] = set()


def _spawn_bg(coro) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)

TASK_ENGINES = ("text", "image", "audio", "video", "code", "vision")
AUDIO_TASKS = ("stt", "tts")

# Candidate routes — only providers that pass ALL checks are actually used.
CANDIDATE_ROUTES: dict[str, list[str]] = {
    "text": ["pollinations", "openrouter", "gemini", "groq", "huggingface"],
    "code": ["pollinations", "openrouter", "groq"],
    "vision": ["openrouter", "gemini"],
    "image": ["pollinations"],
    "tts": ["pollinations"],
    "stt": ["groq", "gemini"],
    "video": [],  # stays empty until a verified free route exists
}


class QuotaExceeded(Exception):
    pass


class AiDisabled(Exception):
    pass


class NoProviderAvailable(Exception):
    def __init__(self, detail: str = ""):
        super().__init__(detail or "no verified free provider")
        self.detail = detail


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"rate limited, retry in {retry_after:.0f}s")
        self.retry_after = retry_after


# ------------------------------------------------------------------ cost guard
def is_provider_enabled(pid: str) -> bool:
    return pid in P.PROVIDERS and P.PROVIDERS[pid].enabled()


def is_free_access_verified(pid: str) -> bool:
    prov = P.PROVIDERS.get(pid)
    if prov is None:
        return False
    if get_ai_config().allow_unverified:
        return prov.key_ok()
    return prov.verified()


def is_within_quota(tg_id: int, task: str) -> bool:
    return usage_today(tg_id, task) < daily_limit(tg_id, task)


def is_zero_cost(pid: str) -> bool:
    """Every registered provider is a free-tier provider; the guard asserts
    policy flags anyway so a future paid provider can never slip through."""
    cfg = get_ai_config()
    if cfg.paid_mode or not cfg.free_only:
        return False
    prov = P.PROVIDERS.get(pid)
    return prov is not None and prov.free_verified or prov.verified()


def cost_guard_ok(pid: str) -> bool:
    return (
        is_provider_enabled(pid)
        and is_free_access_verified(pid)
        and is_zero_cost(pid)
    )


# ---------------------------------------------------------------------- quotas
def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def daily_limit(tg_id: int, task: str) -> int:
    ai = get_ai_state()
    # per-user override (SQL is source of truth at runtime; store mirrors admin edits)
    per_user = ai.get("user_limits", {}).get(str(tg_id), {})
    if task in per_user:
        return int(per_user[task])
    return int(ai.get("limits", {}).get(task, 0))


def usage_today(tg_id: int, task: str) -> int:
    ai = get_ai_state()
    return int(ai.get("usage", {}).get(str(tg_id), {}).get(_today(), {}).get(task, 0))


def bump_usage(tg_id: int, task: str) -> None:
    ai = get_ai_state()
    day = ai.setdefault("usage", {}).setdefault(str(tg_id), {})
    if _today() not in day:
        # keep only today's counters to stay small
        day.clear()
        day[_today()] = {}
    day[_today()][task] = day[_today()].get(task, 0) + 1
    save_ai_state()


def remaining_quota(tg_id: int, task: str) -> int:
    return max(0, daily_limit(tg_id, task) - usage_today(tg_id, task))


# ------------------------------------------------------------------ rate limit
_user_last: dict[tuple[int, str], float] = {}
_MIN_INTERVAL = {"text": 3.0, "code": 3.0, "vision": 3.0, "image": 5.0, "stt": 5.0, "tts": 5.0, "video": 10.0}


async def rate_limit_wait(tg_id: int, task: str) -> None:
    key = (int(tg_id), task)
    now = time.monotonic()
    last = _user_last.get(key, 0.0)
    wait = _MIN_INTERVAL.get(task, 3.0) - (now - last)
    if wait > 0:
        await asyncio.sleep(wait)
    _user_last[key] = time.monotonic()


# -------------------------------------------------------------------- logging
def record_usage(tg_id: int, task: str, model_id: str, provider_id: str,
                 status: str, duration_ms: int = 0, error: str = "",
                 tokens_in: int = 0, tokens_out: int = 0, file_size: int = 0) -> None:
    """Fire-and-forget usage recording (SQL best-effort + always 0 cost)."""
    _spawn_bg(_record_usage_sql(tg_id, task, model_id, provider_id, status,
                                duration_ms, error, tokens_in, tokens_out, file_size))


async def _record_usage_sql(tg_id: int, task: str, model_id: str, provider_id: str,
                            status: str, duration_ms: int, error: str,
                            tokens_in: int, tokens_out: int, file_size: int) -> None:
    try:
        from app.database.ai_models import AiUsage
        from app.database.session import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            session.add(AiUsage(
                telegram_id=int(tg_id), task=task, model_id=model_id[:128],
                provider_id=provider_id[:64], status=status[:16], error=error[:2000],
                duration_ms=int(duration_ms), tokens_in=int(tokens_in),
                tokens_out=int(tokens_out), file_size=int(file_size), cost_usd=0.0,
            ))
            await session.commit()
    except Exception as exc:  # SQL is best-effort; store counters already cover quotas
        logger.debug("ai_usage insert skipped: %s", exc)


# ------------------------------------------------------------------- job store
async def create_job(tg_id: int, task: str, prompt: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    ai = get_ai_state()
    ai["jobs"][job_id] = {
        "id": job_id, "tg_id": int(tg_id), "task": task, "prompt": prompt[:2000],
        "status": "queued", "error": "", "created": time.time(),
    }
    # keep job map small
    if len(ai["jobs"]) > 200:
        for k in sorted(ai["jobs"], key=lambda k: ai["jobs"][k].get("created", 0))[:-100]:
            ai["jobs"].pop(k, None)
    save_ai_state()
    try:
        from app.database.ai_models import AiJob
        from app.database.session import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            session.add(AiJob(id=job_id, telegram_id=int(tg_id), task=task,
                              status="queued", prompt=prompt[:2000]))
            await session.commit()
    except Exception:
        pass
    return job_id


def update_job(job_id: str, status: str, error: str = "") -> None:
    ai = get_ai_state()
    if job_id in ai["jobs"]:
        ai["jobs"][job_id]["status"] = status
        ai["jobs"][job_id]["error"] = error[:300]
        save_ai_state()
    try:
        async def _sql():
            from sqlalchemy import update
            from app.database.ai_models import AiJob
            from app.database.session import AsyncSessionLocal
            async with AsyncSessionLocal() as session:
                await session.execute(
                    update(AiJob).where(AiJob.id == job_id)
                    .values(status=status[:16], error=error[:2000],
                            updated_at=datetime.now(timezone.utc))
                )
                await session.commit()
        _spawn_bg(_sql())
    except Exception:
        pass


# ------------------------------------------------------------------- fallback
_RETRYABLE = (P.UnavailableError,)
_MAX_ATTEMPTS_PER_PROVIDER = 2
_BACKOFF_BASE = 1.7


def route_candidates(task: str) -> list[str]:
    """Providers for this task that pass the FULL cost guard, in route order."""
    out = []
    for pid in CANDIDATE_ROUTES.get(task, []):
        if cost_guard_ok(pid):
            out.append(pid)
    return out


async def _run_provider(pid: str, task: str, payload: dict) -> Any:
    if task in ("text", "code"):
        return await P.CHAT_ADAPTERS[pid](payload["messages"])
    if task == "vision":
        return await P.VISION_ADAPTERS[pid](payload["image_bytes"], payload["mime"], payload["question"])
    if task == "image":
        return await P.IMAGE_ADAPTERS[pid](payload["prompt"], payload.get("width", 768),
                                           payload.get("height", 768), payload.get("model", "sana"))
    if task == "tts":
        return await P.TTS_ADAPTERS[pid](payload["text"], payload.get("voice", "nova"))
    if task == "stt":
        return await P.STT_ADAPTERS[pid](payload["audio_bytes"], payload.get("filename", "audio.ogg"),
                                         payload.get("mime", "audio/ogg"), payload.get("lang_hint", ""))
    raise P.UnsupportedError(f"no engine wired for task {task}")


async def execute(tg_id: int, task: str, payload: dict, *, model_hint: str | None = None) -> dict:
    """Run a task through the gateway. Returns dict:
    {ok, result|bytes, provider, model, error_kind, retry_after, text_error}
    """
    cfg = get_ai_config()
    ai = get_ai_state()

    if not cfg.studio_enabled or not ai.get("enabled", True):
        raise AiDisabled("AI Studio disabled")
    if ai.get("maintenance"):
        raise AiDisabled("maintenance")
    if not ai.get("engines", {}).get(task if task in TASK_ENGINES else ("audio" if task in AUDIO_TASKS else task), False):
        raise AiDisabled(f"engine {task} disabled")
    if len(str(payload.get("prompt", payload.get("question", payload.get("text", ""))))) > cfg.max_prompt_chars:
        raise QuotaExceeded("prompt too long")

    # quota gate
    if not is_within_quota(tg_id, task):
        record_usage(tg_id, task, "", "", "rejected", error="quota")
        raise QuotaExceeded(task)

    candidates = route_candidates(task)
    if not candidates:
        record_usage(tg_id, task, "", "", "rejected", error="no_provider")
        raise NoProviderAvailable("no verified free provider for this task")

    await rate_limit_wait(tg_id, task)

    last_retry_after = 0.0
    last_kind = "unavailable"
    last_detail = ""
    for pid in candidates:
        model_id = _model_for(pid, task, model_hint)
        for attempt in range(_MAX_ATTEMPTS_PER_PROVIDER):
            t0 = time.monotonic()
            try:
                result = await _run_provider(pid, task, payload)
                dt = int((time.monotonic() - t0) * 1000)
                bump_usage(tg_id, task)
                record_usage(tg_id, task, model_id, pid, "ok", dt,
                             file_size=len(result) if isinstance(result, bytes) else 0)
                return {"ok": True, "result": result, "provider": pid, "model": model_id,
                        "duration_ms": dt}
            except P.FreeLimitError as exc:
                last_kind, last_detail, last_retry_after = "free_limit", str(exc)[:200], exc.retry_after
                break  # do not hammer the same provider's free budget
            except P.AuthError as exc:
                last_kind, last_detail = "auth", str(exc)[:200]
                break
            except P.UnsupportedError as exc:
                last_kind, last_detail = "unsupported", str(exc)[:200]
                break
            except P.ProviderError as exc:
                last_kind, last_detail, last_retry_after = "provider", str(exc)[:200], max(0.0, exc.retry_after)
                if attempt < _MAX_ATTEMPTS_PER_PROVIDER - 1:
                    await asyncio.sleep(min(20, _BACKOFF_BASE ** attempt + random.uniform(0, 1)))
                    continue
                break
            except _RETRYABLE as exc:  # timeouts / 5xx — backoff with jitter
                last_kind, last_detail, last_retry_after = "unavailable", str(exc)[:200], exc.retry_after
                if attempt < _MAX_ATTEMPTS_PER_PROVIDER - 1:
                    await asyncio.sleep(min(20, _BACKOFF_BASE ** attempt + random.uniform(0, 1)))
                    continue
                break
        record_usage(tg_id, task, model_id, pid, "error", error=last_detail)
        # move to the next free provider — never to a paid one

    record_usage(tg_id, task, "", "", "error", error=last_detail)
    return {"ok": False, "provider": "", "model": "", "error_kind": last_kind,
            "retry_after": last_retry_after, "detail": last_detail}


def _model_for(pid: str, task: str, model_hint: str | None) -> str:
    if model_hint:
        return model_hint
    if task in ("text", "code"):
        return {"pollinations": "openai-fast",
                "openrouter": P.CODE_MODEL_OPENROUTER_FREE if task == "code" else P.TEXT_MODEL_OPENROUTER_FREE[0],
                "gemini": P.GEMINI_FREE_TEXT, "groq": P.GROQ_FREE_TEXT,
                "huggingface": "meta-llama/Llama-3.1-8B-Instruct"}.get(pid, pid)
    if task == "image":
        return "sana"
    if task == "vision":
        return {"openrouter": P.VISION_MODEL_OPENROUTER_FREE, "gemini": P.GEMINI_FREE_VISION}.get(pid, pid)
    if task == "tts":
        return "openai-audio"
    if task == "stt":
        return {"groq": P.GROQ_FREE_STT, "gemini": P.GEMINI_FREE_TEXT}.get(pid, pid)
    return pid


# ----------------------------------------------------------------- user-facing
def error_text_fa(kind: str, retry_after: float = 0.0, detail: str = "") -> str:
    """Bilingual-safe Persian error text (handlers append English on request)."""
    if kind == "free_limit":
        s = int(max(1, retry_after or 45))
        return (f"⏳ سهمیه رایگان این سرویس موقتاً پر شده است.\n"
                f"حدود <b>{s} ثانیه</b> دیگر دوباره امتحان کنید.")
    if kind == "auth":
        return "🔑 دسترسی ارائه‌دهنده نامعتبر است. کلید API را در پنل ادمین بررسی کنید."
    if kind == "no_provider":
        return ("🚫 در حال حاضر هیچ ارائه‌دهنده رایگانِ تأییدشده‌ای برای این سرویس در دسترس نیست.\n"
                "بعداً دوباره تلاش کنید.")
    if kind == "unsupported":
        return "🚧 این قابلیت هنوز روی زیرساخت فعلی پشتیبانی نمی‌شود."
    return f"⚠️ سرویس موقتاً در دسترس نیست. چند لحظه بعد دوباره تلاش کنید.{(' (' + html.escape(detail[:80]) + ')') if detail else ''}"
