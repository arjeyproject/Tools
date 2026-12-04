"""AI Studio configuration — FREE-ONLY policy (zero-cost enforcement).

Environment variables (all optional):
    AI_PAID_MODE=false            # hard flag: never allow paid providers
    AI_FREE_ONLY=true             # reject any provider not flagged free_verified
    AI_ALLOW_UNVERIFIED_PROVIDERS=false
    AI_STUDIO_ENABLED=true
    # Provider credentials (optional; features activate when verified):
    AI_POLLINATIONS_TOKEN=        # optional, raises anonymous rate limits
    AI_OPENROUTER_API_KEY=
    AI_GEMINI_API_KEY=
    AI_GROQ_API_KEY=
    AI_HUGGINGFACE_TOKEN=
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass
class AIConfig:
    # ---- zero-cost policy (hard defaults) ----
    paid_mode: bool = field(default_factory=lambda: _env_bool("AI_PAID_MODE", False))
    free_only: bool = field(default_factory=lambda: _env_bool("AI_FREE_ONLY", True))
    allow_unverified: bool = field(default_factory=lambda: _env_bool("AI_ALLOW_UNVERIFIED_PROVIDERS", False))
    studio_enabled: bool = field(default_factory=lambda: _env_bool("AI_STUDIO_ENABLED", True))

    # ---- provider credentials (placeholders; empty = provider disabled) ----
    pollinations_token: str = field(default_factory=lambda: os.getenv("AI_POLLINATIONS_TOKEN", "").strip())
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("AI_OPENROUTER_API_KEY", "").strip())
    gemini_api_key: str = field(default_factory=lambda: os.getenv("AI_GEMINI_API_KEY", "").strip())
    groq_api_key: str = field(default_factory=lambda: os.getenv("AI_GROQ_API_KEY", "").strip())
    huggingface_token: str = field(default_factory=lambda: os.getenv("AI_HUGGINGFACE_TOKEN", "").strip())

    # ---- request limits ----
    request_timeout: float = field(default_factory=lambda: _env_float("AI_REQUEST_TIMEOUT", 90.0))
    image_timeout: float = field(default_factory=lambda: _env_float("AI_IMAGE_TIMEOUT", 180.0))
    video_timeout: float = field(default_factory=lambda: _env_float("AI_VIDEO_TIMEOUT", 900.0))
    max_prompt_chars: int = 4000
    max_upload_bytes: int = 20 * 1024 * 1024  # 20 MB
    max_audio_seconds: int = 600              # STT input cap
    max_image_side: int = 1536

    # ---- job queue ----
    video_queue_limit: int = 3
    video_enabled: bool = field(default_factory=lambda: _env_bool("AI_VIDEO_ENABLED", False))
    # Video stays disabled until a *verified* free route exists (per FREE-ONLY policy).

    # ---- default daily quotas (admin-configurable at runtime) ----
    default_daily_limits: dict[str, int] = field(default_factory=lambda: {
        "text": 20,
        "code": 5,
        "vision": 3,
        "image": 2,
        "stt": 3,          # transcription jobs
        "tts": 3,          # speech jobs
        "audio_seconds": 180,   # 3 minutes of STT processing per day
        "video": 0,        # disabled until verified free route
    })

    def as_masked(self) -> dict[str, Any]:
        """Admin-panel view — never reveals secrets."""
        def masked(v: str) -> str:
            if not v:
                return "—"
            return f"set ({len(v)} chars)"
        return {
            "AI_PAID_MODE": self.paid_mode,
            "AI_FREE_ONLY": self.free_only,
            "AI_ALLOW_UNVERIFIED_PROVIDERS": self.allow_unverified,
            "AI_STUDIO_ENABLED": self.studio_enabled,
            "AI_VIDEO_ENABLED": self.video_enabled,
            "pollinations_token": masked(self.pollinations_token),
            "openrouter_api_key": masked(self.openrouter_api_key),
            "gemini_api_key": masked(self.gemini_api_key),
            "groq_api_key": masked(self.groq_api_key),
            "huggingface_token": masked(self.huggingface_token),
            "timeouts": {
                "request": self.request_timeout,
                "image": self.image_timeout,
                "video": self.video_timeout,
            },
        }


_config: AIConfig | None = None


def get_ai_config() -> AIConfig:
    global _config
    if _config is None:
        _config = AIConfig()
    return _config


def reload_ai_config() -> AIConfig:
    global _config
    _config = AIConfig()
    return _config
