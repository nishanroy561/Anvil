"""Monitor and alert schemas (plan/evaluation.md §6)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Kept in sync with `anvil_worker/alerter.py`.
Metric = Literal["error_rate", "cost", "latency_p95", "eval_score"]
Comparison = Literal["gt", "lt", "gte", "lte"]
DriftMode = Literal["threshold", "e_process"]
MonitorScope = Literal["trace", "session"]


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
    scope: MonitorScope = "trace"


class MonitorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    sample_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    schedule_cron: str | None = Field(default=None, max_length=64)
    graders: list[GraderSpec] | None = None
    enabled: bool | None = None
    anchor_dataset_id: uuid.UUID | None = None
    anchor_cadence_minutes: int | None = Field(default=None, ge=1, le=10080)
    drift_mode: DriftMode | None = None
    scope: MonitorScope | None = None

    @field_validator("drift_mode", mode="before")
    @classmethod
    def _drift_mode_cannot_be_null(cls, value):
        if value is None:
            raise ValueError("drift_mode must be 'threshold' or 'e_process'")
        return value

    @field_validator("scope", mode="before")
    @classmethod
    def _scope_cannot_be_null(cls, value):
        if value is None:
            raise ValueError("scope must be 'trace' or 'session'")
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
    scope: MonitorScope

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


class ThresholdCalibrationRequest(BaseModel):
    # The share of healthy scores that may fall below the threshold. 0.0001 already
    # needs 9,999 scores.
    target_fpr: float = Field(default=0.05, ge=0.0001, lt=1.0)
    days: int = Field(default=14, ge=1, le=90)
    # Unset uses the scores of every grader, like the `eval_score` alert metric.
    grader: str | None = Field(default=None, min_length=1)


class ThresholdCalibrationOut(BaseModel):
    recommended_threshold: float
    sample_count: int
    target_fpr: float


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


class ChannelTestResult(BaseModel):
    delivered: bool
    status_code: int | None
    error: str | None
    # What was sent, so the dashboard can show it.
    payload: dict
