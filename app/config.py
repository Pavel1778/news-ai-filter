from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _database_url(value: str) -> str:
    if value.startswith("postgresql://"):
        return value.replace("postgresql://", "postgresql+psycopg://", 1)
    return value


@dataclass
class Settings:
    database_url: str = _database_url(os.getenv("DATABASE_URL", "sqlite:///./data/news_ai_filter.db"))
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    secret_key: str = os.getenv("SECRET_KEY", "")
    backend_url: str = os.getenv("BACKEND_URL", "http://localhost:8000")
    frontend_url: str = os.getenv("FRONTEND_URL", "http://localhost:3000")

    telegram_api_id: int | None = (
        int(os.getenv("TELEGRAM_API_ID")) if os.getenv("TELEGRAM_API_ID") else None
    )
    telegram_api_hash: str | None = os.getenv("TELEGRAM_API_HASH") or None
    telegram_phone: str | None = os.getenv("TELEGRAM_PHONE") or None
    telegram_password: str | None = os.getenv("TELEGRAM_PASSWORD") or None
    telegram_session_name: str = os.getenv("TELEGRAM_SESSION_NAME", "news_ai_filter")
    telegram_session_string: str | None = os.getenv("TELEGRAM_SESSION_STRING") or None
    telegram_proxy: str | None = os.getenv("TELEGRAM_PROXY") or None

    media_storage_path: Path = Path(os.getenv("MEDIA_STORAGE_PATH", "data/processed/media"))
    parser_limit_per_source: int = _int_env("PARSER_LIMIT_PER_SOURCE", 80)
    telegram_recommendation_backfill_limit: int = _int_env("TELEGRAM_RECOMMENDATION_BACKFILL_LIMIT", 80)
    parser_default_period: str = os.getenv("PARSER_DEFAULT_PERIOD", "last_24h")
    parser_schedule_minutes: int = _int_env("PARSER_SCHEDULE_MINUTES", 15)
    parser_engine: str = os.getenv("PARSER_ENGINE", "httpx_selectolax")
    app_timezone: str = os.getenv("APP_TIMEZONE", "Europe/Moscow")
    min_image_width: int = _int_env("MIN_IMAGE_WIDTH", 400)
    min_image_height: int = _int_env("MIN_IMAGE_HEIGHT", 250)
    max_media_file_size_mb: int = _int_env("MAX_MEDIA_SIZE_MB", _int_env("MAX_MEDIA_FILE_SIZE_MB", 8))
    max_telegram_video_file_size_mb: int = _int_env("MAX_TELEGRAM_VIDEO_SIZE_MB", 64)
    max_telegram_video_downloads_per_run: int = _int_env("MAX_TELEGRAM_VIDEO_DOWNLOADS_PER_RUN", 1)
    parser_run_min_interval_seconds: int = _int_env("PARSER_RUN_MIN_INTERVAL_SECONDS", 10)
    parser_run_timeout_seconds: int = _int_env("PARSER_RUN_TIMEOUT_SECONDS", 240)
    captcha_provider: str = os.getenv("CAPTCHA_PROVIDER", "local")
    turnstile_site_key: str = os.getenv("TURNSTILE_SITE_KEY", "1x00000000000000000000AA")
    turnstile_secret_key: str = os.getenv("TURNSTILE_SECRET_KEY", "1x0000000000000000000000000000000AA")
    sqlite_busy_timeout_ms: int = _int_env("SQLITE_BUSY_TIMEOUT_MS", 2500)
    background_ingest_enabled: bool = _bool_env("BACKGROUND_INGEST_ENABLED", False)
    background_ingest_interval_seconds: int = _int_env("BACKGROUND_INGEST_INTERVAL_SECONDS", 60)
    background_process_enabled: bool = _bool_env("BACKGROUND_PROCESS_ENABLED", False)
    background_process_interval_seconds: int = _int_env("BACKGROUND_PROCESS_INTERVAL_SECONDS", 10)
    background_process_batch_size: int = _int_env("BACKGROUND_PROCESS_BATCH_SIZE", 50)
    ai_filter_provider: str = os.getenv("AI_FILTER_PROVIDER", "rule_based")
    ai_filter_api_key: str | None = os.getenv("AI_FILTER_API_KEY") or None
    ai_filter_base_url: str = os.getenv("AI_FILTER_BASE_URL", "http://127.0.0.1:11434")
    ai_filter_model: str = os.getenv("AI_FILTER_MODEL", "llama3.1")
    ai_filter_timeout_seconds: int = _int_env("AI_FILTER_TIMEOUT_SECONDS", 8)
    ai_personalization_enabled: bool = _bool_env("AI_PERSONALIZATION_ENABLED", False)
    ai_personalization_batch_size: int = _int_env("AI_PERSONALIZATION_BATCH_SIZE", 30)
    ai_post_editor_enabled: bool = _bool_env("AI_POST_EDITOR_ENABLED", False)
    ai_post_editor_background_enabled: bool = _bool_env("AI_POST_EDITOR_BACKGROUND_ENABLED", False)
    ai_post_editor_background_interval_seconds: int = _int_env("AI_POST_EDITOR_BACKGROUND_INTERVAL_SECONDS", 60)
    ai_post_editor_background_batch_size: int = _int_env("AI_POST_EDITOR_BACKGROUND_BATCH_SIZE", 5)
    ai_post_editor_summary_sizes: str = os.getenv("AI_POST_EDITOR_SUMMARY_SIZES", "short")
    translation_enabled: bool = _bool_env("TRANSLATION_ENABLED", True)
    translation_on_ingest_enabled: bool = _bool_env("TRANSLATION_ON_INGEST_ENABLED", True)
    translation_provider: str = os.getenv("TRANSLATION_PROVIDER", "google")
    translation_timeout_seconds: int = _int_env("TRANSLATION_TIMEOUT_SECONDS", 8)
    translation_on_read_enabled: bool = _bool_env("TRANSLATION_ON_READ_ENABLED", False)
    cache_services_enabled: bool = _bool_env("CACHE_SERVICES_ENABLED", False)
    feed_cache_url: str = os.getenv("FEED_CACHE_URL", "http://127.0.0.1:8011")
    user_cache_url: str = os.getenv("USER_CACHE_URL", "http://127.0.0.1:8012")
    fanout_service_url: str = os.getenv("FANOUT_SERVICE_URL", "http://127.0.0.1:8013")
    service_cache_ttl_seconds: int = _int_env("SERVICE_CACHE_TTL_SECONDS", 180)
    queue_dir: Path = Path(os.getenv("QUEUE_DIR", "data/queues"))
    load_balancer_backends: str = os.getenv("LOAD_BALANCER_BACKENDS", "http://127.0.0.1:8001")
    service_request_timeout_seconds: int = _int_env("SERVICE_REQUEST_TIMEOUT_SECONDS", 3)

    @property
    def telegram_ready(self) -> bool:
        return bool(self.telegram_api_id and self.telegram_api_hash and self.telegram_phone)

    @property
    def masked_phone(self) -> str | None:
        if not self.telegram_phone:
            return None
        digits = self.telegram_phone
        if len(digits) <= 4:
            return "***"
        return f"{digits[:2]}***{digits[-2:]}"

    @property
    def max_media_file_size_bytes(self) -> int:
        return self.max_media_file_size_mb * 1024 * 1024

    @property
    def max_telegram_video_file_size_bytes(self) -> int:
        return self.max_telegram_video_file_size_mb * 1024 * 1024

    @property
    def ai_post_editor_summary_size_list(self) -> list[str]:
        allowed = {"short", "medium", "detailed"}
        sizes = [
            item.strip()
            for item in self.ai_post_editor_summary_sizes.split(",")
            if item.strip() in allowed
        ]
        return sizes or ["short"]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.media_storage_path.mkdir(parents=True, exist_ok=True)
    settings.queue_dir.mkdir(parents=True, exist_ok=True)
    return settings
