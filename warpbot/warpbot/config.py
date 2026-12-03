"""Settings loader — reads .env from the project root (no extra dependency)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env parser: KEY=VALUE lines, '#' comments, no shell expansion."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]


@dataclass
class Settings:
    # paths
    base_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    db_path: str = "data/warpbot.db"

    # telegram
    telegram_bot_token: str = ""
    owner_ids: list[int] = field(default_factory=list)

    # account pool
    account_pool_target: int = 80
    account_pool_min: int = 40
    register_jitter_min: float = 3.0
    register_jitter_max: float = 12.0
    register_backoff_base: float = 30.0
    register_backoff_max: float = 1800.0
    register_timeout: float = 15.0
    warp_api_versions: list[str] = field(default_factory=lambda: ["v0a2483", "v0a2158"])
    allow_sync_fallback: bool = True

    # scanner
    scan_interval: int = 300
    scan_batch: int = 512
    probe_concurrency: int = 200
    probe_timeout: float = 2.0
    probe_attempts: int = 3
    clean_max_loss: float = 0.0
    keep_top: int = 25
    min_pool_swap: int = 15
    health_interval: int = 3600
    health_loss_kick: float = 20.0
    enable_ipv6: str = "auto"  # auto | yes | no
    endpoint_sources: list[str] = field(default_factory=list)
    source_interval: int = 900
    # server-side hourly maintenance: an endpoint the Iran gate has not
    # re-confirmed within this window is dead to Iranian users — drop it.
    stale_kick_hours: int = 26

    # delivery
    config_count: int = 6
    v4_count: int = 4
    v6_count: int = 2
    top_pool_for_pick: int = 20
    user_hourly_limit: int = 10
    mtu: int = 1280
    brand: str = "WARP"

    # webapi
    api_host: str = "127.0.0.1"
    api_port: int = 8899
    api_agent_token: str = ""
    api_user_token: str = ""

    def __post_init__(self) -> None:
        self.db_path = str(Path(self.db_path))
        if not os.path.isabs(self.db_path):
            self.db_path = str(self.base_dir / self.db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        (self.base_dir / "logs").mkdir(exist_ok=True)
        tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.telegram_bot_token = tok
        try:
            self.owner_ids = [int(x) for x in os.environ.get("OWNER_TELEGRAM_IDS", "").split(",") if x.strip()]
        except ValueError:
            self.owner_ids = []
        self.db_path = os.environ.get("DB_PATH", self.db_path)
        if not os.path.isabs(self.db_path):
            self.db_path = str(self.base_dir / self.db_path)
        self.account_pool_target = _env_int("ACCOUNT_POOL_TARGET", self.account_pool_target)
        self.account_pool_min = _env_int("ACCOUNT_POOL_MIN", self.account_pool_min)
        self.register_jitter_min = _env_float("REGISTER_JITTER_MIN", self.register_jitter_min)
        self.register_jitter_max = _env_float("REGISTER_JITTER_MAX", self.register_jitter_max)
        self.register_backoff_base = _env_float("REGISTER_BACKOFF_BASE", self.register_backoff_base)
        self.register_backoff_max = _env_float("REGISTER_BACKOFF_MAX", self.register_backoff_max)
        self.register_timeout = _env_float("REGISTER_TIMEOUT", self.register_timeout)
        self.warp_api_versions = _env_list("WARP_API_VERSIONS", "v0a2483,v0a2158")
        self.allow_sync_fallback = _env_bool("ALLOW_SYNC_FALLBACK", self.allow_sync_fallback)

        self.scan_interval = _env_int("SCAN_INTERVAL", self.scan_interval)
        self.scan_batch = _env_int("SCAN_BATCH", self.scan_batch)
        self.probe_concurrency = _env_int("PROBE_CONCURRENCY", self.probe_concurrency)
        self.probe_timeout = _env_float("PROBE_TIMEOUT", self.probe_timeout)
        self.probe_attempts = _env_int("PROBE_ATTEMPTS", self.probe_attempts)
        self.clean_max_loss = _env_float("CLEAN_MAX_LOSS", self.clean_max_loss)
        self.keep_top = _env_int("KEEP_TOP", self.keep_top)
        self.min_pool_swap = _env_int("MIN_POOL_SWAP", self.min_pool_swap)
        self.health_interval = _env_int("HEALTH_INTERVAL", self.health_interval)
        self.health_loss_kick = _env_float("HEALTH_LOSS_KICK", self.health_loss_kick)
        self.enable_ipv6 = os.environ.get("ENABLE_IPV6", self.enable_ipv6).strip().lower()
        self.endpoint_sources = _env_list("ENDPOINT_SOURCES", "")
        self.source_interval = _env_int("SOURCE_INTERVAL", self.source_interval)
        self.stale_kick_hours = _env_int("STALE_KICK_HOURS", self.stale_kick_hours)

        self.config_count = _env_int("CONFIG_COUNT", self.config_count)
        self.v4_count = _env_int("V4_COUNT", self.v4_count)
        self.v6_count = _env_int("V6_COUNT", self.v6_count)
        self.top_pool_for_pick = _env_int("TOP_POOL_FOR_PICK", self.top_pool_for_pick)
        self.user_hourly_limit = _env_int("USER_HOURLY_LIMIT", self.user_hourly_limit)
        self.mtu = _env_int("MTU", self.mtu)
        self.brand = os.environ.get("BRAND", self.brand).strip() or self.brand

        self.api_host = os.environ.get("API_HOST", self.api_host)
        self.api_port = _env_int("API_PORT", self.api_port)
        self.api_agent_token = os.environ.get("API_AGENT_TOKEN", "")
        self.api_user_token = os.environ.get("API_USER_TOKEN", "")


def load_settings() -> Settings:
    """Load .env from CWD and the package base dir, then build Settings."""
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"):
        _load_dotenv(candidate)
    return Settings()
