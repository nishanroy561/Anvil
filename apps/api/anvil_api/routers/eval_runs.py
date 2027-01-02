"""Eval run APIs and job-queue producer (plan/evaluation.md §3)."""

import asyncio
import logging
import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.exceptions import RedisError
from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller
from ..config import get_settings
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import (
    Dataset,
    DatasetItem,
    DatasetSnapshot,
    DatasetSnapshotItem,
    EvalResult,
    EvalRun,
    Project,
    PromptTemplate,
    PromptVersion,
    Trace,
)
from ..redis_client import get_redis
from ..schemas.evaluation import (
    EvalResultOut,
    EvalResultPage,
    EvalRunCreate,
    EvalRunOut,
    GraderConfig,
    GraderInfo,
    ParetoRunOut,
    PowerEstimateOut,
    PromptVersionRef,
    ReadinessOut,
    RunComparison,
    TargetConfig,
)
from ..services.analysis import (
    READINESS_WEIGHTS,
    ClusterBy,
    add_grader_cis,
    compare_runs,
    compute_pareto_frontier,
    estimate_required_n,
    run_readiness,
    self_enhancement_warnings,
)
from ..services.graders_catalog import (
    announced_judges_available,
    announced_plugins,
    builtin_graders,
    builtin_judge_names,
    builtin_names,
    validate_grader_config,
)
from ..streams import EVAL_JOBS_STREAM
from .prompts import owned_prompt

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["evals"])

ACTIVE_STATUSES = ("queued", "running")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")


@router.get("/graders", response_model=list[GraderInfo])
async def list_graders(caller: Caller = Depends(current_caller)):
    """Return built-in graders plus worker-announced plugins from Redis (ADR-0023)."""
    redis = get_redis()
    judges_ok = await announced_judges_available(redis)
    unavailable_reason = (
        "Rebuild worker with WORKER_EXTRAS=[judges,otel] to enable LLM judges."
        if judges_ok is False
        else None
    )
    graders = [
        GraderInfo(
            **g,
            source="builtin",
            available=not (judges_ok is False and g.get("kind") == "judge"),
            unavailable_reason=(
                unavailable_reason if judges_ok is False and g.get("kind") == "judge" else None
            ),
        )
        for g in builtin_graders()
    ]
    graders.extend(GraderInfo(**g) for g in await announced_plugins(redis))
    return graders


async def owned_run(run_id: uuid.UUID, caller: Caller, session: AsyncSession) -> EvalRun:
    run = await session.get(EvalRun, run_id)
    if run is None:
        raise NOT_FOUND
    await owned_project(run.project_id, caller, session)
    return run


async def run_outs(runs: list[EvalRun], session: AsyncSession) -> list[EvalRunOut]:
    """Serializes runs, naming the prompt version of each in one query."""
    outs = [EvalRunOut.model_validate(run) for run in runs]
    ids = {out.prompt_version_id for out in outs if out.prompt_version_id is not None}
    if ids:
        rows = await session.execute(
            select(
                PromptVersion.id,
                PromptVersion.template_id,
                PromptVersion.version,
                PromptTemplate.name,
            )
            .join(PromptTemplate, PromptTemplate.id == PromptVersion.template_id)
            .where(PromptVersion.id.in_(ids))
        )
        refs = {row.id: PromptVersionRef.model_validate(row) for row in rows}
        for out in outs:
            out.prompt_version = refs.get(out.prompt_version_id)
    return outs


async def run_out(run: EvalRun, session: AsyncSession) -> EvalRunOut:
    return (await run_outs([run], session))[0]


async def usable_prompt_version(
    version_id: uuid.UUID, project: Project, caller: Caller, session: AsyncSession
) -> PromptVersion:
    """The version, if a new run in `project` may use it."""
    version = await session.get(PromptVersion, version_id)
    if version is None:
        raise NOT_FOUND
    template = await owned_prompt(version.template_id, caller, session)
    if template.project_id != project.id:
        raise HTTPException(
            400,
            detail={
                "code": "prompt_project_mismatch",
                "message": "The prompt version does not belong to the dataset's project.",
            },
        )
    if template.archived_at is not None:
        raise HTTPException(
            409,
            detail={
                "code": "prompt_archived",
                "message": "This prompt is archived, so it can't be used for a new run.",
            },
        )
    return version


def merge_prompt_version(target: TargetConfig, version: PromptVersion) -> TargetConfig:
    """The saved text and config, with any config value the request sets taking priority."""
    overrides = target.model_dump(exclude_none=True)
    return TargetConfig(**{**version.config, "prompt": version.user_template, **overrides})


async def require_free_run_slot(project_id: uuid.UUID, session: AsyncSession) -> None:
    limit = get_settings().max_concurrent_runs
    active = await session.scalar(
        select(func.count())
        .select_from(EvalRun)
        .where(EvalRun.project_id == project_id, EvalRun.status.in_(ACTIVE_STATUSES))
    ) or 0
    if active >= limit:
        raise HTTPException(
            429,
            detail={
                "code": "too_many_runs",
                "message": (
                    f"{active} runs are already queued or running (limit "
                    f"{limit}). Wait for one to finish."
                ),
            },
        )


async def enqueue(run_id: uuid.UUID) -> None:
    try:
        await get_redis().xadd(EVAL_JOBS_STREAM, {"run_id": str(run_id)})
    except RedisError:
        # The row exists and is queued; a runner sweep will pick it up even if
        # the enqueue was lost, so this is degraded-but-correct, not a failure.
        log.exception("failed to enqueue eval run %s; leaving it queued for sweep", run_id)


async def runnable_item_count(
    dataset: Dataset, session: AsyncSession, snapshot: DatasetSnapshot | None = None
) -> int:
    """Item count of a dataset a run may cover; 400 when it is empty or over the limit."""
    settings = get_settings()
    if snapshot is None:
        item_count_query = select(func.count()).select_from(DatasetItem).where(
            DatasetItem.dataset_id == dataset.id
        )
    else:
        item_count_query = select(func.count()).select_from(DatasetSnapshotItem).where(
            DatasetSnapshotItem.snapshot_id == snapshot.id
        )
    item_count = await session.scalar(item_count_query) or 0
    if item_count == 0:
        raise HTTPException(
            400,
            detail={"code": "empty_dataset", "message": "This dataset has no items to score."},
        )
    if item_count > settings.max_eval_items:
        raise HTTPException(
            400,
            detail={
                "code": "dataset_too_large",
                "message": (
                    f"This dataset has {item_count} items; the limit per run is "
                    f"{settings.max_eval_items}."
                ),
            },
        )
    return item_count


def validate_run_config(target: TargetConfig, graders: list[GraderConfig]) -> None:
    """Checks shared by manual runs and schedules, so a bad config fails at save time."""
    unknown = [g.name for g in graders if g.name not in builtin_names()]
    if unknown:
        # Not an error: the worker may have plugins the API can't see.
        log.info("eval run requests non-builtin graders %s (plugin?)", unknown)

    # Validate built-in grader configs upfront so missing keys (e.g. empty contains) don't silently pass.
    for grader in graders:
        problem = validate_grader_config(grader.name, grader.config)
        if problem:
            raise HTTPException(
                400,
                detail={
                    "code": "invalid_grader_config",
                    "message": f"Config for grader '{grader.name}' is invalid — {problem}",
                },
            )

    if target.mode == "generate" and not target.model:
        raise HTTPException(
            400,
            detail={
                "code": "target_model_required",
                "message": "Generate mode needs a target model. Use rescore mode to grade existing outputs.",
            },
        )


@router.post("/eval-runs", response_model=EvalRunOut, status_code=201)
async def create_eval_run(
    body: EvalRunCreate,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    dataset = await session.get(Dataset, body.dataset_id)
    if dataset is None:
        raise NOT_FOUND
    project = await owned_project(dataset.project_id, caller, session)

    snapshot = None
    if body.snapshot_id is not None:
        snapshot = await session.get(DatasetSnapshot, body.snapshot_id)
        if snapshot is None:
            raise NOT_FOUND
        snapshot_dataset = await session.get(Dataset, snapshot.dataset_id)
        if snapshot_dataset is None:
            raise NOT_FOUND
        await owned_project(snapshot_dataset.project_id, caller, session)
        if snapshot.dataset_id != dataset.id:
            raise HTTPException(
                400,
                detail={
                    "code": "snapshot_dataset_mismatch",
                    "message": "The snapshot does not belong to the requested dataset.",
                },
            )

    target = body.target
    version = None
    if body.prompt_version_id is not None:
        version = await usable_prompt_version(body.prompt_version_id, project, caller, session)
        target = merge_prompt_version(target, version)

    item_count = await runnable_item_count(dataset, session, snapshot)

    await require_free_run_slot(project.id, session)

    validate_run_config(target, body.graders)

    # Neither of these is a `TargetConfig` field: schedules would get them too.
    target_config = {**target.model_dump(), "use_cache": body.use_cache}
    if version is not None:
        target_config["system"] = version.system_template

    run = EvalRun(
        project_id=project.id,
        dataset_id=dataset.id,
        snapshot_id=body.snapshot_id,
        prompt_version_id=body.prompt_version_id,
        name=body.name,
        status="queued",
        target_config=target_config,
        grader_config={"graders": [g.model_dump() for g in body.graders]},
        progress=0,
        total=item_count,
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    await enqueue(run.id)

    return await run_out(run, session)


async def matrix_grader_means(
    run_ids: list[uuid.UUID], session: AsyncSession
) -> dict[uuid.UUID, float]:
    """Equal-weight mean of per-grader means, excluding unusable item scores."""
    if not run_ids:
        return {}
    # Stream one project-scoped batch rather than loading all result rows or
    # making a request/query for each cell.
    totals: dict[uuid.UUID, dict[str, tuple[float, int]]] = defaultdict(dict)
    rows = await session.stream(
        select(EvalResult.run_id, EvalResult.scores)
        .where(EvalResult.run_id.in_(run_ids))
        .execution_options(yield_per=500)
    )
    try:
        async for run_id, scores in rows:
            for name, entry in (scores or {}).items():
                if not isinstance(entry, dict) or "error" in entry or entry.get("tautological"):
                    continue
                score = entry.get("score")
                if type(score) not in (int, float) or not math.isfinite(score):
                    continue
                total, count = totals[run_id].get(name, (0.0, 0))
                totals[run_id][name] = (total + score, count + 1)
    finally:
        await rows.close()
    return {
        run_id: sum(total / count for total, count in graders.values()) / len(graders)
        for run_id, graders in totals.items()
    }


@router.get("/projects/{project_id}/eval-runs", response_model=list[EvalRunOut])
async def list_eval_runs(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    completed_only: bool = Query(False),
    include_readiness: bool = Query(False),
    include_grader_mean: bool = Query(False),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    filters = [EvalRun.project_id == project.id]
    if dataset_id is not None:
        filters.append(EvalRun.dataset_id == dataset_id)
    if completed_only:
        filters.append(EvalRun.status == "completed")
    ordering = (
        (func.coalesce(EvalRun.completed_at, EvalRun.created_at).desc(), EvalRun.id.asc())
        if completed_only
        else (EvalRun.created_at.desc(),)
    )
    rows = await session.execute(
        select(EvalRun).where(*filters).order_by(*ordering).limit(limit)
    )
    outs = await run_outs(list(rows.scalars()), session)
    if include_grader_mean:
        means = await matrix_grader_means(
            [out.id for out in outs if out.status == "completed"], session
        )
        for out in outs:
            out.grader_mean = means.get(out.id)
    if include_readiness:
        # The default readiness score depends only on the stored summary.
        # Avoid per-item CI computation and a detail request for every matrix cell.
        for out in outs:
            if out.status == "completed" and out.summary:
                out.readiness = ReadinessOut(**run_readiness(out.summary))
    return outs


@router.get("/projects/{project_id}/evals/pareto", response_model=list[ParetoRunOut])
async def get_eval_pareto_frontier(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID = Query(...),
    grader: str | None = Query(default=None),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Return completed runs for `dataset_id` tagged with `is_pareto_optimal`."""
    project = await owned_project(project_id, caller, session)
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None or dataset.project_id != project.id:
        raise NOT_FOUND

    stmt = (
        select(EvalRun.id, EvalRun.name, EvalRun.summary)
        .where(
            EvalRun.project_id == project.id,
            EvalRun.dataset_id == dataset.id,
            EvalRun.status == "completed",
        )
        .order_by(EvalRun.created_at.desc())
        .execution_options(yield_per=200)
    )
    runs: list[dict] = []
    stream = await session.stream(stmt)
    async for partition in stream.partitions(200):
        for run_id, name, summary in partition:
            runs.append({"id": run_id, "name": name, "summary": summary})

    frontier = await asyncio.to_thread(compute_pareto_frontier, runs, grader=grader)
    return [ParetoRunOut(**entry) for entry in frontier]


@router.get("/projects/{project_id}/evals/power-estimate", response_model=PowerEstimateOut)
async def estimate_eval_power(
    project_id: uuid.UUID,
    mde: float = Query(gt=0, le=1),
    baseline_std: float | None = Query(default=None, gt=0),
    baseline_rate: float | None = Query(default=None, gt=0, lt=1),
    alpha: float = Query(default=0.05, gt=0, lt=1),
    power: float = Query(default=0.8, gt=0, lt=1),
    correlation: float | None = Query(default=None, ge=-1, le=1),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """How many items a dataset needs to detect an `mde` shift at the given power."""
    await owned_project(project_id, caller, session)

    def invalid(message: str) -> HTTPException:
        return HTTPException(
            422, detail={"code": "invalid_power_params", "message": message}
        )

    numbers = [mde, alpha, power]
    if baseline_std is not None:
        numbers.append(baseline_std)
    if baseline_rate is not None:
        numbers.append(baseline_rate)
    if correlation is not None:
        numbers.append(correlation)
    if not all(math.isfinite(value) for value in numbers):
        raise invalid("Power-estimate parameters must be finite numbers")
    if (baseline_std is None) == (baseline_rate is None):
        raise invalid("Provide exactly one of baseline_std or baseline_rate")
    if correlation is not None and correlation >= 1:
        raise invalid("correlation must be less than 1 for a paired estimate")

    std = (
        baseline_std
        if baseline_std is not None
        else math.sqrt(baseline_rate * (1 - baseline_rate))
    )
    paired = correlation is not None
    note = (
        "Paired estimate: required_n is the number of paired items, using the "
        "assumed correlation between paired scores."
        if paired
        else "Unpaired estimate: required_n is the sample size per group for two "
        "independent sets of items."
    )
    return PowerEstimateOut(
        required_n=estimate_required_n(
            mde=mde,
            baseline_std=std,
            alpha=alpha,
            power=power,
            correlation=correlation,
        ),
        mode="paired" if paired else "unpaired",
        mde=mde,
        baseline_std=std,
        alpha=alpha,
        power=power,
        correlation=correlation,
        note=note,
    )


@router.delete("/projects/{project_id}/eval-runs/{run_id}", status_code=204)
async def delete_eval_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    project = await owned_project(project_id, caller, session)
    run = await session.scalar(
        select(EvalRun)
        .where(EvalRun.id == run_id, EvalRun.project_id == project.id)
        .with_for_update()
    )
    if run is None:
        raise NOT_FOUND
    if run.status in ACTIVE_STATUSES:
        raise HTTPException(
            409,
            detail={
                "code": "run_active",
                "message": "Cancel the queued or running eval run before deleting it.",
            },
        )

    await session.execute(delete(EvalResult).where(EvalResult.run_id == run.id))
    await session.delete(run)
    await session.commit()


@router.get("/eval-runs/compare", response_model=RunComparison, response_model_exclude_unset=True)
async def compare_eval_runs(
    a: uuid.UUID = Query(..., description="Baseline run"),
    b: uuid.UUID = Query(..., description="Run being judged against the baseline"),
    cluster_by: ClusterBy | None = Query(
        None, description="Resample source sessions or dataset metadata.cluster_id as blocks."
    ),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Paired comparison of two runs over the same dataset (ADR-0008).

    Use cluster_by=session_id for source trace sessions or cluster_by=cluster_id
    for dataset item metadata. Missing keys form single-item groups. The baseline
    key takes precedence when both snapshots provide a key. Each grader reports
    its usable group count and requires at least 30 groups for a verdict.

    Declared before `/eval-runs/{run_id}` so FastAPI does not match "compare" as a run_id.
    """
    run_a = await owned_run(a, caller, session)
    run_b = await owned_run(b, caller, session)

    if run_a.dataset_id != run_b.dataset_id:
        raise HTTPException(
            400,
            detail={
                "code": "datasets_differ",
                "message": (
                    "These runs scored different datasets, so their items can't be "
                    "paired. Compare runs over the same dataset."
                ),
            },
        )

    async def _rows(run: EvalRun) -> list[dict]:
        stmt = select(
            EvalResult.item_id, EvalResult.scores, EvalResult.latency_ms, EvalResult.cost_usd
        ).where(EvalResult.run_id == run.id)
        if cluster_by:
            # Snapshot results retain the source item ID, even after the live item is gone.
            if run.snapshot_id is not None:
                item = DatasetSnapshotItem
                match = and_(
                    item.snapshot_id == run.snapshot_id, item.source_item_id == EvalResult.item_id
                )
            else:
                item = DatasetItem
                match = and_(item.dataset_id == run.dataset_id, item.id == EvalResult.item_id)
            stmt = stmt.outerjoin(item, match)
            if cluster_by == "session_id":
                stmt = stmt.outerjoin(
                    Trace, and_(Trace.id == item.source_trace_id, Trace.project_id == run.project_id)
                ).add_columns(Trace.session_id)
            else:
                stmt = stmt.add_columns(item.meta.label("metadata"))
        return [dict(row) for row in (await session.execute(stmt)).mappings()]

    rows_a, rows_b = await _rows(run_a), await _rows(run_b)

    comparison = compare_runs(
        {
            "id": run_a.id,
            "name": run_a.name,
            "item_ids": run_a.item_ids,
            "grader_config": run_a.grader_config,
        },
        {
            "id": run_b.id,
            "name": run_b.name,
            "item_ids": run_b.item_ids,
            "grader_config": run_b.grader_config,
        },
        rows_a,
        rows_b,
        cluster_by=cluster_by,
    )
    warnings = [
        {**warning, "run_id": run.id}
        for run in (run_a, run_b)
        for warning in self_enhancement_warnings(
            run.target_config, run.grader_config, builtin_judge_names()
        )
    ]
    return RunComparison(**comparison, warnings=warnings)


@router.get("/eval-runs/{run_id}", response_model=EvalRunOut)
async def get_eval_run(
    run_id: uuid.UUID,
    weight_quality: float = Query(READINESS_WEIGHTS["quality"], gt=0, le=1000),
    weight_latency: float = Query(READINESS_WEIGHTS["latency"], ge=0, le=1000),
    weight_cost: float = Query(READINESS_WEIGHTS["cost"], ge=0, le=1000),
    weight_reliability: float = Query(READINESS_WEIGHTS["reliability"], ge=0, le=1000),
    budget_p95_latency_ms: float | None = Query(None, gt=0, allow_inf_nan=False),
    budget_mean_cost_usd: float | None = Query(None, gt=0, allow_inf_nan=False),
    budget_error_rate: float = Query(0.0, ge=0, lt=1),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """One run. A completed one has a `readiness` score in `[0, 1]`.

    Readiness weighs quality against latency, cost and reliability. The weights
    are relative. Latency and cost are only scored with a budget, and a run over
    a budget loses score in proportion. See `compute_readiness_score`.
    """
    out = await run_out(await owned_run(run_id, caller, session), session)
    if out.status == "completed" and out.summary:
        # Computed on read, so runs finished before this existed have it too.
        rows = await session.scalars(
            select(EvalResult.scores)
            .where(EvalResult.run_id == out.id)
            .order_by(EvalResult.created_at, EvalResult.id)
        )
        out.summary = add_grader_cis(out.summary, list(rows))
        out.readiness = ReadinessOut(
            **run_readiness(
                out.summary,
                weights={
                    "quality": weight_quality,
                    "latency": weight_latency,
                    "cost": weight_cost,
                    "reliability": weight_reliability,
                },
                budgets={
                    "latency": budget_p95_latency_ms,
                    "cost": budget_mean_cost_usd,
                    "reliability": budget_error_rate,
                },
            )
        )
    warnings = self_enhancement_warnings(
        out.target_config, out.grader_config, builtin_judge_names()
    )
    if warnings and out.summary is not None:
        out.summary = {**out.summary, "warnings": warnings}
    return out


@router.get("/eval-runs/{run_id}/results", response_model=EvalResultPage)
async def get_eval_results(
    run_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    run = await owned_run(run_id, caller, session)
    total = await session.scalar(
        select(func.count()).select_from(EvalResult).where(EvalResult.run_id == run.id)
    )
    rows = await session.execute(
        select(EvalResult)
        .where(EvalResult.run_id == run.id)
        .order_by(EvalResult.created_at, EvalResult.id)
        .limit(limit)
        .offset(offset)
    )
    return EvalResultPage(
        items=[EvalResultOut.model_validate(r) for r in rows.scalars()],
        total=total or 0,
    )


async def cancel_run(run: EvalRun, session: AsyncSession) -> EvalRunOut:
    # Re-read under a row lock: without it, a cancel racing the worker's
    # completion could overwrite a finished run with "cancelled".
    await session.refresh(run, with_for_update=True)
    if run.status in TERMINAL_STATUSES:
        raise HTTPException(
            409,
            detail={
                "code": "run_not_cancellable",
                "message": f"This run already {run.status}.",
            },
        )
    run.status = "cancelled"
    run.completed_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(run)
    return await run_out(run, session)


@router.post("/eval-runs/{run_id}/cancel", response_model=EvalRunOut)
async def cancel_eval_run(
    run_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Cooperative cancellation: the runner checks status between item batches,
    so calls already in flight finish and their results are kept."""
    return await cancel_run(await owned_run(run_id, caller, session), session)


@router.post("/projects/{project_id}/eval-runs/{run_id}/cancel", response_model=EvalRunOut)
async def cancel_project_eval_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Project-scoped form of `POST /eval-runs/{run_id}/cancel`."""
    project = await owned_project(project_id, caller, session)
    run = await session.get(EvalRun, run_id)
    if run is None or run.project_id != project.id:
        raise NOT_FOUND
    return await cancel_run(run, session)


@router.post("/projects/{project_id}/eval-runs/{run_id}/retry-errors", response_model=EvalRunOut)
async def retry_eval_errors(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Queues a finished run again for only what failed.

    An item whose target call failed loses its row and is run again. An item with
    a failed grader keeps its output and loses just that grader's entry. The
    worker fills in whatever is missing, so successful results are not touched.
    """
    project = await owned_project(project_id, caller, session)
    # Locked so that two retries at once cannot both queue the run.
    run = await session.get(EvalRun, run_id, with_for_update=True)
    if run is None or run.project_id != project.id:
        raise NOT_FOUND
    if run.status not in ("completed", "failed"):
        raise HTTPException(
            409,
            detail={
                "code": "run_not_retryable",
                "message": f"Only a finished run can be retried; this one is {run.status}.",
            },
        )

    rows = (
        await session.execute(select(EvalResult).where(EvalResult.run_id == run.id))
    ).scalars().all()
    failed_items = [r for r in rows if r.error is not None]
    failed_grades = [
        r
        for r in rows
        if r.error is None and any("error" in entry for entry in (r.scores or {}).values())
    ]
    if not failed_items and not failed_grades:
        raise HTTPException(
            409,
            detail={"code": "nothing_to_retry", "message": "This run has no errors to retry."},
        )
    await require_free_run_slot(project.id, session)

    for row in failed_items:
        await session.delete(row)
    for row in failed_grades:
        row.scores = {name: e for name, e in row.scores.items() if "error" not in e}

    run.status = "queued"
    run.progress = len(rows) - len(failed_items)
    run.summary = None
    run.completed_at = None
    await session.commit()
    await session.refresh(run)
    await enqueue(run.id)
    return await run_out(run, session)
