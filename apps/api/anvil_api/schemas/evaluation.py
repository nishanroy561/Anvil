import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

HumanVerdict = Literal["pass", "fail"]
HumanScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str | None = None


class DatasetClone(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)


class DatasetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None


class DatasetOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    item_count: int = 0
    last_run_at: datetime | None = None

    model_config = {"from_attributes": True}


class DatasetItemIn(BaseModel):
    input: Any | None = None
    expected_output: Any | None = None
    metadata: dict | None = None
    human_verdict: HumanVerdict | None = None
    human_score: HumanScore | None = None


class DatasetItemsCreate(BaseModel):
    items: list[DatasetItemIn] = Field(min_length=1, max_length=1000)


class DatasetImportRowError(BaseModel):
    row: int
    message: str


class DatasetImportResult(BaseModel):
    imported: int
    duplicates: int
    errors: list[DatasetImportRowError]


class DatasetItemUpdate(BaseModel):
    input: Any | None = None
    expected_output: Any | None = None
    metadata: dict | None = None
    human_verdict: HumanVerdict | None = None
    human_score: HumanScore | None = None


class DatasetItemOut(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    input: Any | None
    expected_output: Any | None
    metadata: dict | None = None
    source_trace_id: uuid.UUID | None
    human_verdict: HumanVerdict | None = None
    human_score: float | None = None

    model_config = {"from_attributes": True}


class DatasetItemPage(BaseModel):
    items: list[DatasetItemOut]
    total: int


class DatasetSnapshotOut(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    version: int
    created_at: datetime
    item_count: int


class PromoteRequest(BaseModel):
    trace_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class PromoteResult(BaseModel):
    promoted: int
    skipped: int  # traces not found in this project, or already promoted here


class SessionPromoteRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=256)
    expected_output: Any | None = None


# Shared with `schemas/prompts.py`, so a saved prompt always fits an eval target.
Temperature = Annotated[float, Field(ge=0, le=2)]
MaxTokens = Annotated[int, Field(ge=1, le=32_000)]


class TargetConfig(BaseModel):
    """How to produce the output being graded (`rescore` grades existing item output)."""

    mode: Literal["generate", "rescore"] = "generate"
    model: str | None = None
    prompt: str | None = None  # supports {{variable}} filled from item input
    temperature: Temperature | None = None
    max_tokens: MaxTokens | None = None


class GraderConfig(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    config: dict = Field(default_factory=dict)


class EvalRunCreate(BaseModel):
    dataset_id: uuid.UUID
    snapshot_id: uuid.UUID | None = None
    prompt_version_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=256)
    target: TargetConfig = Field(default_factory=TargetConfig)
    graders: list[GraderConfig] = Field(min_length=1, max_length=20)
    # Reuse earlier replies to the same generation and judge calls in this project.
    use_cache: bool = True

    @model_validator(mode="after")
    def _prompt_version_is_the_only_prompt(self):
        if self.prompt_version_id is not None:
            if self.target.mode == "rescore":
                raise ValueError("prompt_version_id can't be used in rescore mode, which sends no prompt")
            if self.target.prompt is not None:
                raise ValueError("set only one of prompt_version_id or target.prompt")
        return self


class PromptVersionRef(BaseModel):
    """Names the prompt version a run used. `name` is the prompt's current name."""

    id: uuid.UUID
    template_id: uuid.UUID
    name: str
    version: int

    model_config = {"from_attributes": True}


class ReadinessDimension(BaseModel):
    value: float | None
    budget: float | None
    score: float | None  # None when it was not measured or has no budget
    weight: float  # the share it really had, after leaving out unscored dimensions
    over_budget: bool


class ReadinessOut(BaseModel):
    score: float | None
    dimensions: dict[Literal["quality", "latency", "cost", "reliability"], ReadinessDimension]


class EvalRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    snapshot_id: uuid.UUID | None
    prompt_version_id: uuid.UUID | None
    prompt_version: PromptVersionRef | None = None  # not a column: `run_outs` looks it up
    name: str
    status: str
    target_config: dict | None
    grader_config: dict | None
    progress: int
    total: int
    summary: dict | None
    readiness: ReadinessOut | None = None  # not a column: only the detail endpoint computes it
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None

    model_config = {"from_attributes": True}


class EvalScheduleCreate(BaseModel):
    dataset_id: uuid.UUID
    # Shorter than a run name: the worker appends the trigger time to it.
    name: str = Field(min_length=1, max_length=200)
    target: TargetConfig = Field(default_factory=TargetConfig)
    graders: list[GraderConfig] = Field(min_length=1, max_length=20)
    schedule_cron: str | None = Field(default=None, max_length=64)  # evaluated in UTC
    interval_hours: int | None = Field(default=None, ge=1, le=8760)
    enabled: bool = True

    @model_validator(mode="after")
    def _exactly_one_cadence(self):
        if (self.schedule_cron is None) == (self.interval_hours is None):
            raise ValueError("set exactly one of schedule_cron or interval_hours")
        return self


class EvalScheduleUpdate(BaseModel):
    """Omitted or null fields are left alone; setting one cadence replaces the other."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    target: TargetConfig | None = None
    graders: list[GraderConfig] | None = Field(default=None, min_length=1, max_length=20)
    schedule_cron: str | None = Field(default=None, max_length=64)
    interval_hours: int | None = Field(default=None, ge=1, le=8760)
    enabled: bool | None = None

    @model_validator(mode="after")
    def _at_most_one_cadence(self):
        if self.schedule_cron is not None and self.interval_hours is not None:
            raise ValueError("set only one of schedule_cron or interval_hours")
        return self


class EvalScheduleOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    name: str
    target_config: dict | None
    grader_config: dict | None
    schedule_cron: str | None
    interval_hours: int | None
    enabled: bool
    next_run_at: datetime | None
    last_run_id: uuid.UUID | None
    last_error: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class EvalResultOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    item_id: uuid.UUID
    output: Any | None
    scores: dict | None
    judge_reasoning: dict | None
    latency_ms: int | None
    cost_usd: float | None
    error: str | None

    model_config = {"from_attributes": True}


class EvalResultPage(BaseModel):
    items: list[EvalResultOut]
    total: int


class GraderInfo(BaseModel):
    """Grader metadata for the UI picker (ADR-0023)."""

    name: str
    kind: Literal["deterministic", "judge"]
    description: str
    config_schema: dict
    source: Literal["builtin", "plugin"] = "builtin"
    available: bool = True
    unavailable_reason: str | None = None


class GraderComparison(BaseModel):
    """Paired comparison stats for one grader."""

    grader: str
    n: int
    cluster_count: int | None = None
    mean_a: float | None
    mean_b: float | None
    delta: float | None
    ci: list[float] | None
    p_value: float | None
    p_adjusted_holm: float | None = None
    p_adjusted_bh: float | None = None
    significant: bool
    verdict: Literal["improved", "regressed", "inconclusive"]
    reason: str | None
    tautological_pairs: int
    mde_80: float | None = None
    required_n: int | None = None
    resolution_ratio: float | None = None


class RunRef(BaseModel):
    id: str
    name: str | None
    total_items: int


class LatencyComparison(BaseModel):
    a: float | None
    b: float | None
    delta: float | None
    p95_a: float | None
    p95_b: float | None
    p95_delta: float | None


class CostComparison(BaseModel):
    a: float
    b: float
    delta: float | None
    mean_a: float | None
    mean_b: float | None


class RunWarning(BaseModel):
    code: str
    grader: str
    message: str
    run_id: uuid.UUID


class RunComparison(BaseModel):
    run_a: RunRef
    run_b: RunRef
    compared_items: int
    partial: bool
    graders: list[GraderComparison]
    multiple_testing: str | None = None
    latency: LatencyComparison
    cost: CostComparison
    warnings: list[RunWarning] = Field(default_factory=list)


class PowerEstimateOut(BaseModel):
    """Stateless sample-size estimate for detecting a target quality shift."""

    required_n: int
    mode: Literal["paired", "unpaired"]
    mde: float
    baseline_std: float
    alpha: float
    power: float
    correlation: float | None = None
    note: str


class ParetoRunOut(BaseModel):
    """Completed eval run annotated with Pareto optimality on quality, latency, and cost."""

    id: uuid.UUID
    name: str | None
    quality: float | None
    p95_latency_ms: float | None
    mean_cost_usd: float | None
    is_pareto_optimal: bool
