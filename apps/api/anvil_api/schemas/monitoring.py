"""Monitor and alert schemas (plan/evaluation.md §6)."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator

from ..services.dataset_import import check_json

# Kept in sync with `anvil_worker/alerter.py`.
Metric = Literal["error_rate", "cost", "latency_p95", "eval_score"]
Comparison = Literal["gt", "lt", "gte", "lte"]
DriftMode = Literal["threshold", "e_process"]


class GraderSpec(BaseModel):
    name: str
    config: dict = Field(default_factory=dict)


class MonitorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    # 0 is allowed and means "sample nothing" — a way to pause a monitor
    # without losing its configuration.
    sample_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    schedule_cron: str = Field(default="*/10 * * * *", max_length=64)
    graders: list[GraderSpec] = Field(default_factory=list)
    enabled: bool = True
    anchor_dataset_id: uuid.UUID | None = None
    anchor_cadence_minutes: int | None = Field(default=None, ge=1, le=10080)
    drift_mode: DriftMode = "threshold"


class MonitorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    schedule_cron: str | None = Field(default=None, max_length=64)
    graders: list[GraderSpec] | None = None
    enabled: bool | None = None
    anchor_dataset_id: uuid.UUID | None = None
    anchor_cadence_minutes: int | None = Field(default=None, ge=1, le=10080)
    drift_mode: DriftMode | None = None

    @field_validator("drift_mode", mode="before")
    @classmethod
    def _drift_mode_cannot_be_null(cls, value):
        if value is None:
            raise ValueError("drift_mode must be 'threshold' or 'e_process'")
        return value


class MonitorOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    sample_rate: float
    schedule_cron: str
    grader_config: dict | None
    enabled: bool
    last_run_at: datetime | None
    created_at: datetime
    anchor_dataset_id: uuid.UUID | None
    anchor_cadence_minutes: int | None
    drift_mode: DriftMode

    model_config = {"from_attributes": True}


class MonitorScoreOut(BaseModel):
    id: uuid.UUID
    monitor_id: uuid.UUID
    trace_id: uuid.UUID
    scores: dict | None
    created_at: datetime

    model_config = {"from_attributes": True}


class GraderScoreBucket(BaseModel):
    mean_score: float | None
    sample_count: int
    error_count: int


class ScoreBucket(BaseModel):
    bucket: datetime
    mean_score: float | None
    # Legacy alias for sample_count, kept so existing drift-chart clients keep working.
    samples: int
    sample_count: int
    error_count: int
    graders: dict[str, GraderScoreBucket]


class MonitorScoreSeries(BaseModel):
    buckets: list[ScoreBucket]
    graders: list[str]


class AlertRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    metric: Metric
    comparison: Comparison
    threshold: float
    window_minutes: int = Field(default=15, ge=1, le=10_080)
    enabled: bool = True


class AlertRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    metric: Metric | None = None
    comparison: Comparison | None = None
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=10_080)
    enabled: bool | None = None


class AlertRuleOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    metric: str
    comparison: str
    threshold: float
    window_minutes: int
    enabled: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class AlertEventOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str | None = None
    metric: str | None = None
    fired_at: datetime
    value: float
    resolved_at: datetime | None
    # False means the alert fired but a channel could not be reached — a
    # degraded state worth showing, not a silent success.
    notified: bool

    model_config = {"from_attributes": True}


class AlertDeliveryOut(BaseModel):
    id: uuid.UUID
    channel: str
    kind: str
    attempt: int
    ok: bool
    status_code: int | None
    error: str | None
    attempted_at: datetime

    model_config = {"from_attributes": True}


class WebhookUpdate(BaseModel):
    alert_webhook_url: str | None = None


# `alert_deliveries.channel` holds 64 characters.
ChannelName = Annotated[str, Field(min_length=1, max_length=64)]
MAX_CHANNELS_JSON = 16_384


class AlertChannels(BaseModel):
    """Plugin channel name -> the config its `send` receives."""

    alert_channels: dict[ChannelName, dict[str, Any]] = Field(max_length=20)

    # Messages here must not quote the config: it holds tokens.
    @field_validator("alert_channels")
    @classmethod
    def _storable(cls, channels: dict) -> dict:
        if "webhook" in channels:
            raise ValueError("'webhook' is the built-in channel; set it with alert-webhook")
        # If Postgres refused the value instead, the error it logs would hold the config.
        check_json(channels)
        if len(json.dumps(channels)) > MAX_CHANNELS_JSON:
            raise ValueError(f"channel configs are limited to {MAX_CHANNELS_JSON} characters")
        return channels


class ChannelTestResult(BaseModel):
    delivered: bool
    status_code: int | None
    error: str | None
    # What was sent, so the dashboard can show it.
    payload: dict
