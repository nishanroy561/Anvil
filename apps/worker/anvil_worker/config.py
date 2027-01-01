"""Worker settings; shares no code with anvil_api (ADR-0014)."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://anvil:anvil@localhost:5432/anvil"
    redis_url: str = "redis://localhost:6379/0"
    deployment_mode: str = "self_hosted"

    consumer_batch_size: int = 500
    consumer_block_ms: int = 200

    max_deliveries: int = 5
    reclaim_idle_ms: int = 60_000
    reclaim_interval_s: int = 30
    dlq_maxlen: int = 10_000

    reaper_interval_s: int = 300
    stale_trace_minutes: int = 30

    # Spend guards for scheduled runs; same env vars and defaults as the API's.
    max_eval_items: int = 500
    max_concurrent_runs: int = 3

    eval_item_concurrency: int = 5
    # Judges get a separate timeout because LLM calls routinely exceed grader_timeout_s.
    grader_timeout_s: int = 30
    judge_timeout_s: int = 120
    eval_heartbeat_s: int = 15
    eval_stale_run_s: int = 120
    eval_reclaim_interval_s: int = 60

    feedback_batch_size: int = 200
    feedback_retry_window_s: int = 600
    feedback_retry_max_delay_s: int = 30
    # Cap deferred set to prevent unbounded Redis growth on bogus trace_ids.
    feedback_deferred_max: int = 50_000

    # None = keep forever (opt-in deletion only).
    retention_days: int | None = None
    # Batched to avoid WAL bloat and long table locks.
    retention_batch_size: int = 5_000
    retention_batch_sleep_s: float = 0.5
    retention_interval_s: int = 24 * 3600

    # Inline JSON or a path to a JSON file, merged over the built-in price table.
    anvil_model_pricing_json: str | None = None

    metrics_port: int = 9101
    allow_private_webhooks: bool = False

    # Optional public dashboard origin used in Slack alert links.
    web_origin: str | None = None

    @field_validator("retention_days", "anvil_model_pricing_json", mode="before")
    @classmethod
    def _blank_means_unset(cls, value):
        """Treat empty settings values as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
