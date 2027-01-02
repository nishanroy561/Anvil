from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://anvil:anvil@localhost:5432/anvil"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str = "dev-secret-change-me"
    deployment_mode: Literal["self_hosted", "cloud"] = "self_hosted"
    web_origin: str = "http://localhost:3000"
    session_max_age_s: int = 7 * 24 * 3600
    # Unset derives Secure from web_origin (https => True).
    session_cookie_secure: bool | None = None

    # Rate limits (fixed-window; ADR-0007). All per-minute.
    auth_ip_limit_pm: int = 10
    auth_email_limit_pm: int = 5
    # Per-session dashboard read limit per minute (0 disables).
    session_read_limit_pm: int = 240

    ingest_high_water: int = 80_000
    # Headroom above ingest_high_water so approximate XTRIM never drops unprocessed entries.
    ingest_stream_maxlen: int = 100_000
    ingest_rate_limit_rpm: int = 300
    ingest_rate_limit_traces_pm: int = 5_000
    ingest_max_body_bytes: int = 5 * 1024 * 1024
    ingest_max_field_bytes: int = 100 * 1024
    search_min_chars: int = 3
    search_default_days: int = 7
    search_max_days: int = 30
    traces_page_size_max: int = 200
    traces_export_max_rows: int = 5_000

    max_eval_items: int = 500
    max_concurrent_runs: int = 3

    # Each diagnosis is two judge calls, so it is limited per project.
    diagnose_rate_limit_pm: int = 10
    diagnose_timeout_s: int = 120

    feedback_rate_limit_pm: int = 600
    feedback_max_comment_chars: int = 4_000
    feedback_stream_maxlen: int = 100_000
    failure_inbox_page_size_max: int = 200

    # Informational only (worker owns deletion); unset keeps traces indefinitely.
    retention_days: int | None = None

    admin_api_key: str = ""
    allow_private_webhooks: bool = False

    @property
    def cookie_secure(self) -> bool:
        """Resolved `Secure` flag: explicit override, or True when `web_origin` is https://."""
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.web_origin.strip().lower().startswith("https://")

    @field_validator("session_cookie_secure", mode="before")
    @classmethod
    def _blank_bool_is_unset(cls, value):
        """`SESSION_COOKIE_SECURE=` means "derive it", not "False"."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("retention_days", mode="before")
    @classmethod
    def _blank_means_unset(cls, value):
        """Treat blank env values (e.g. compose `RETENTION_DAYS=`) as None."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
