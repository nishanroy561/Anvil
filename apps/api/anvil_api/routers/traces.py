"""Trace query and metrics APIs (plan/ingestion.md §5). Keyset pagination + search_text trigram GIN (ADR-0005)."""

import base64
import binascii
import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Caller, current_caller, current_user
from ..config import Settings, get_settings
from ..db import get_session
from ..deps import NOT_FOUND, owned_project
from ..models import Feedback, Span, Trace, User
from ..redis_client import get_redis
from ..schemas.traces import (
    MAX_TRACE_DELETE,
    FeedbackCounts,
    MetricsOverview,
    SessionListPage,
    SessionReplay,
    SessionSummary,
    SessionTurn,
    TimeBucket,
    TraceDeleteRequest,
    TraceDeleteResult,
    TraceDetail,
    TraceDiagnosis,
    TraceListPage,
    TraceSummary,
)
from ..services.diagnosis import request_diagnosis
from ..services.rate_limit import enforce_rate_limit

router = APIRouter(prefix="/v1", tags=["traces"])

METADATA_PREFIX = "metadata."
# `traces.latency_ms` is an int4; a larger bound would fail in the driver as a 500.
MAX_LATENCY_MS = 2**31 - 1


def _encode_cursor(started_at: datetime, trace_id: uuid.UUID) -> str:
    raw = f"{started_at.isoformat()}|{trace_id}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, trace_id = raw.split("|", 1)
        return datetime.fromisoformat(ts), uuid.UUID(trace_id)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(
            400, detail={"code": "invalid_cursor", "message": "Malformed pagination cursor"}
        ) from exc


def _feedback_exists(negative: bool | None = None):
    """Correlated EXISTS so multi-vote traces don't duplicate rows in keyset pagination."""
    clauses = [Feedback.trace_id == Trace.id]
    if negative is True:
        clauses.append(Feedback.rating < 0)
    elif negative is False:
        clauses.append(Feedback.rating > 0)
    return select(Feedback.id).where(*clauses).exists()


async def feedback_counts(
    session: AsyncSession, trace_ids: list[uuid.UUID]
) -> dict[uuid.UUID, FeedbackCounts]:
    """Batch feedback tally for the current page to preserve the main query's keyset plan."""
    if not trace_ids:
        return {}
    rows = await session.execute(
        select(
            Feedback.trace_id,
            func.count().filter(Feedback.rating < 0).label("negative"),
            func.count().filter(Feedback.rating > 0).label("positive"),
        )
        .where(Feedback.trace_id.in_(trace_ids))
        .group_by(Feedback.trace_id)
    )
    return {
        row.trace_id: FeedbackCounts(negative=row.negative, positive=row.positive)
        for row in rows
    }


def _metadata_filters(request: Request) -> list:
    """`?metadata.user_tier=pro` → a JSONB containment match.

    Containment (`@>`) hits `ix_traces_metadata_gin`; comparing extracted text
    would not.
    """
    clauses = []
    for param, value in request.query_params.multi_items():
        if param.startswith(METADATA_PREFIX) and len(param) > len(METADATA_PREFIX):
            clauses.append(Trace.meta.contains({param[len(METADATA_PREFIX):]: value}))
    return clauses


def _metadata_value_filters(values: list[str] | None) -> list:
    """`?metadata=env:prod` (repeatable) → JSONB containment matches, AND-combined."""
    clauses = []
    for value in values or []:
        key, sep, val = value.partition(":")
        if not sep or not key or not val:
            raise HTTPException(
                422,
                detail={
                    "code": "invalid_metadata_filter",
                    "message": "Metadata filters must look like key:value",
                },
            )
        clauses.append(Trace.meta.contains({key: val}))
    return clauses


_EXPORT_BATCH_SIZE = 500
_CSV_COLUMNS = (
    "id",
    "project_id",
    "name",
    "status",
    "model",
    "latency_ms",
    "total_tokens_in",
    "total_tokens_out",
    "total_cost_usd",
    "session_id",
    "user_ref",
    "metadata",
    "started_at",
    "ended_at",
    "feedback_negative",
    "feedback_positive",
)


def _build_trace_filters(
    project_id: uuid.UUID,
    request: Request,
    settings: Settings,
    *,
    q: str | None = None,
    status: str | None = None,
    name: str | None = None,
    model: str | None = None,
    metadata: list[str] | None = None,
    feedback: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    min_latency_ms: int | None = None,
) -> list:
    filters = [Trace.project_id == project_id]

    # Free text is the expensive path, so it is fenced: a trigram floor plus a
    # server-enforced time bound keep cost capped when selectivity is poor.
    if q is not None:
        if len(q.strip()) < settings.search_min_chars:
            raise HTTPException(
                400,
                detail={
                    "code": "query_too_short",
                    "message": f"Search needs at least {settings.search_min_chars} characters",
                },
            )
        window_start = since or datetime.now(UTC) - timedelta(
            days=settings.search_default_days
        )
        oldest_allowed = datetime.now(UTC) - timedelta(days=settings.search_max_days)
        if window_start < oldest_allowed:
            window_start = oldest_allowed
        filters.append(Trace.started_at >= window_start)
        filters.append(Trace.search_text.ilike(f"%{q.strip().lower()}%"))
    elif since is not None:
        filters.append(Trace.started_at >= since)

    if until is not None:
        filters.append(Trace.started_at <= until)
    if min_latency_ms is not None:
        filters.append(Trace.latency_ms >= min_latency_ms)
    if status is not None:
        filters.append(Trace.status == status)
    if name is not None:
        filters.append(Trace.name == name)
    if model is not None:
        filters.append(Trace.model == model)
    if feedback == "negative":
        filters.append(_feedback_exists(negative=True))
    elif feedback == "positive":
        filters.append(_feedback_exists(negative=False))
    elif feedback == "any":
        filters.append(_feedback_exists())
    elif feedback == "none":
        filters.append(~_feedback_exists())
    filters.extend(_metadata_filters(request))
    filters.extend(_metadata_value_filters(metadata))
    return filters


def _csv_line(values: list | tuple) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerow(values)
    return buf.getvalue()


def _trace_csv_values(trace: Trace, counts: FeedbackCounts | None) -> list:
    fc = counts or FeedbackCounts()
    return [
        str(trace.id),
        str(trace.project_id),
        trace.name,
        trace.status,
        trace.model if trace.model is not None else "",
        trace.latency_ms if trace.latency_ms is not None else "",
        trace.total_tokens_in if trace.total_tokens_in is not None else "",
        trace.total_tokens_out if trace.total_tokens_out is not None else "",
        float(trace.total_cost_usd) if trace.total_cost_usd is not None else "",
        trace.session_id if trace.session_id is not None else "",
        trace.user_ref if trace.user_ref is not None else "",
        json.dumps(trace.meta, separators=(",", ":")) if trace.meta is not None else "",
        trace.started_at.isoformat(),
        trace.ended_at.isoformat() if trace.ended_at is not None else "",
        fc.negative,
        fc.positive,
    ]


@router.get("/projects/{project_id}/traces", response_model=TraceListPage)
async def list_traces(
    project_id: uuid.UUID,
    request: Request,
    q: str | None = Query(None, description="Free text over trace name + root input/output"),
    status: str | None = None,
    name: str | None = None,
    model: str | None = None,
    metadata: list[str] | None = Query(
        None, description="Repeatable key:value metadata filter, e.g. metadata=env:prod"
    ),
    feedback: str | None = Query(
        None,
        pattern="^(negative|positive|any|none)$",
        description="Filter by end-user feedback attached to the trace",
    ),
    since: datetime | None = None,
    until: datetime | None = None,
    min_latency_ms: int | None = Query(
        None,
        ge=0,
        le=MAX_LATENCY_MS,
        description="Only traces that took at least this long; unfinished traces never match",
    ),
    limit: int = Query(50, ge=1),
    cursor: str | None = None,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    project = await owned_project(project_id, user, session)
    limit = min(limit, settings.traces_page_size_max)

    filters = _build_trace_filters(
        project.id,
        request,
        settings,
        q=q,
        status=status,
        name=name,
        model=model,
        metadata=metadata,
        feedback=feedback,
        since=since,
        until=until,
        min_latency_ms=min_latency_ms,
    )

    if cursor is not None:
        cursor_ts, cursor_id = _decode_cursor(cursor)
        filters.append(
            tuple_(Trace.started_at, Trace.id) < tuple_(cursor_ts, cursor_id)
        )

    rows = await session.execute(
        select(Trace)
        .where(and_(*filters))
        .order_by(Trace.started_at.desc(), Trace.id.desc())
        .limit(limit + 1)
    )
    traces = list(rows.scalars())

    next_cursor = None
    if len(traces) > limit:
        traces = traces[:limit]
        next_cursor = _encode_cursor(traces[-1].started_at, traces[-1].id)

    counts = await feedback_counts(session, [t.id for t in traces])
    return TraceListPage(
        items=[_summary(t, counts.get(t.id)) for t in traces],
        next_cursor=next_cursor,
    )


@router.get("/projects/{project_id}/traces/export")
async def export_traces(
    project_id: uuid.UUID,
    request: Request,
    q: str | None = Query(None, description="Free text over trace name + root input/output"),
    status: str | None = None,
    name: str | None = None,
    model: str | None = None,
    metadata: list[str] | None = Query(
        None, description="Repeatable key:value metadata filter, e.g. metadata=env:prod"
    ),
    feedback: str | None = Query(
        None,
        pattern="^(negative|positive|any|none)$",
        description="Filter by end-user feedback attached to the trace",
    ),
    since: datetime | None = None,
    until: datetime | None = None,
    min_latency_ms: int | None = Query(
        None,
        ge=0,
        le=MAX_LATENCY_MS,
        description="Only traces that took at least this long; unfinished traces never match",
    ),
    format: Literal["jsonl", "csv"] = Query(
        "jsonl",
        description="Export format: jsonl or csv",
    ),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Stream filtered traces as JSONL or CSV, bounded by `traces_export_max_rows`."""
    settings = get_settings()
    project = await owned_project(project_id, user, session)
    filters = _build_trace_filters(
        project.id,
        request,
        settings,
        q=q,
        status=status,
        name=name,
        model=model,
        feedback=feedback,
        since=since,
        until=until,
        min_latency_ms=min_latency_ms,
    )

    async def _stream_export():
        if format == "csv":
            yield _csv_line(_CSV_COLUMNS)

        remaining = settings.traces_export_max_rows
        cursor_ts: datetime | None = None
        cursor_id: uuid.UUID | None = None

        while remaining > 0:
            batch_filters = list(filters)
            if cursor_ts is not None and cursor_id is not None:
                batch_filters.append(
                    tuple_(Trace.started_at, Trace.id) < tuple_(cursor_ts, cursor_id)
                )
            batch_limit = min(_EXPORT_BATCH_SIZE, remaining)
            rows = await session.execute(
                select(Trace)
                .where(and_(*batch_filters))
                .order_by(Trace.started_at.desc(), Trace.id.desc())
                .limit(batch_limit)
            )
            batch = list(rows.scalars())
            if not batch:
                break

            counts = await feedback_counts(session, [t.id for t in batch])
            if format == "csv":
                for trace in batch:
                    yield _csv_line(_trace_csv_values(trace, counts.get(trace.id)))
            else:
                for trace in batch:
                    yield (
                        json.dumps(
                            _summary(trace, counts.get(trace.id)).model_dump(mode="json"),
                            separators=(",", ":"),
                        )
                        + "\n"
                    )

            remaining -= len(batch)
            if len(batch) < batch_limit:
                break
            cursor_ts = batch[-1].started_at
            cursor_id = batch[-1].id

    media_type = (
        "text/csv; charset=utf-8"
        if format == "csv"
        else "application/x-ndjson; charset=utf-8"
    )
    return StreamingResponse(
        _stream_export(),
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="traces-{project.id}.{format}"'
        },
    )


@router.post("/projects/{project_id}/traces/delete", response_model=TraceDeleteResult)
async def delete_traces(
    project_id: uuid.UUID,
    body: TraceDeleteRequest,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Permanently delete traces by id, or up to 500 of one user's traces.

    Spans, feedback and monitor scores are deleted with them. Dataset items
    made from a trace keep their own copy of its data (ADR-0025).
    """
    project = await owned_project(project_id, user, session)
    if body.trace_ids is not None:
        selector = Trace.id.in_(body.trace_ids)
    else:
        selector = Trace.user_ref == body.user_ref

    # Lock in id order, as the ingest worker does, so the two can't deadlock.
    rows = await session.execute(
        select(Trace.id)
        .where(Trace.project_id == project.id, selector)
        .order_by(Trace.id)
        .limit(MAX_TRACE_DELETE + 1)
        .with_for_update()
    )
    found = list(rows.scalars())
    batch = found[:MAX_TRACE_DELETE]
    await session.execute(delete(Trace).where(Trace.id.in_(batch)))
    await session.commit()
    return TraceDeleteResult(deleted=len(batch), has_more=len(found) > len(batch))


def _summary(trace: Trace, counts: FeedbackCounts | None = None) -> TraceSummary:
    return TraceSummary(
        id=trace.id,
        project_id=trace.project_id,
        name=trace.name,
        status=trace.status,
        model=trace.model,
        latency_ms=trace.latency_ms,
        total_tokens_in=trace.total_tokens_in,
        total_tokens_out=trace.total_tokens_out,
        total_cost_usd=float(trace.total_cost_usd) if trace.total_cost_usd is not None else None,
        session_id=trace.session_id,
        user_ref=trace.user_ref,
        metadata=trace.meta,
        started_at=trace.started_at,
        ended_at=trace.ended_at,
        feedback=counts or FeedbackCounts(),
    )


def summary_with_feedback(trace: Trace, negative: int, positive: int) -> TraceSummary:
    return _summary(trace, FeedbackCounts(negative=negative, positive=positive))


@router.get("/traces/{trace_id}", response_model=TraceDetail)
async def get_trace(
    trace_id: uuid.UUID,
    # Session or API key so `anvil traces get` works from a terminal (ADR-0026).
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    trace = await session.get(Trace, trace_id)
    if trace is None:
        raise NOT_FOUND
    await owned_project(trace.project_id, caller, session)

    rows = await session.execute(
        select(Span).where(Span.trace_id == trace.id).order_by(Span.started_at, Span.id)
    )
    events = list(
        (
            await session.execute(
                select(Feedback)
                .where(Feedback.trace_id == trace.id)
                .order_by(Feedback.created_at.desc())
            )
        ).scalars()
    )
    counts = FeedbackCounts(
        negative=sum(1 for e in events if e.rating < 0),
        positive=sum(1 for e in events if e.rating > 0),
    )
    detail = _summary(trace, counts).model_dump()
    detail["input"] = trace.input
    detail["output"] = trace.output
    detail["spans"] = list(rows.scalars())
    detail["feedback_events"] = [
        {
            "id": e.id,
            "trace_id": e.trace_id,
            "rating": e.rating,
            "comment": e.comment,
            "user_ref": e.user_ref,
            "created_at": e.created_at,
        }
        for e in events
    ]
    return TraceDetail.model_validate(detail)


@router.post("/traces/{trace_id}/diagnose", response_model=TraceDiagnosis)
async def diagnose_trace(
    trace_id: uuid.UUID,
    request: Request,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Find out why a trace failed and where: a MAST failure mode and a TRAIL root cause.

    Runs two LLM judges in the worker and answers when both are done. Nothing is stored.
    """
    trace = await session.get(Trace, trace_id)
    if trace is None:
        raise NOT_FOUND
    project_id = trace.project_id
    await owned_project(project_id, caller, session)
    # The judges can take a minute; don't hold a database connection meanwhile.
    await session.close()

    settings = get_settings()
    redis = get_redis()
    await enforce_rate_limit(redis, "diagnose", str(project_id), settings.diagnose_rate_limit_pm)
    return TraceDiagnosis(
        **await request_diagnosis(
            redis,
            project_id,
            trace_id,
            settings.diagnose_timeout_s,
            caller_left=request.is_disconnected,
        )
    )


def _session_aggregates(project_id: uuid.UUID, session_id: str | None = None):
    """Aggregate complete sessions before filtering or pagination.

    UUID breaks timestamp ties consistently with the replay's chronological order.
    """
    filters = [Trace.project_id == project_id, Trace.session_id.is_not(None)]
    if session_id is not None:
        filters.append(Trace.session_id == session_id)
    turns = (
        select(
            Trace.session_id,
            Trace.status,
            Trace.started_at,
            Trace.ended_at,
            Trace.total_cost_usd,
            Trace.total_tokens_in,
            Trace.total_tokens_out,
            Trace.latency_ms,
            func.lag(Trace.status)
            .over(partition_by=Trace.session_id, order_by=(Trace.started_at, Trace.id))
            .label("previous_status"),
        )
        .where(*filters)
        .subquery()
    )
    count = func.count()
    tokens_in = func.coalesce(func.sum(turns.c.total_tokens_in), 0)
    tokens_out = func.coalesce(func.sum(turns.c.total_tokens_out), 0)
    return (
        select(
            turns.c.session_id,
            count.label("turn_count"),
            func.count().filter(turns.c.status == "error").label("error_count"),
            func.coalesce(
                func.bool_or(
                    and_(turns.c.status == "error", turns.c.previous_status == "error")
                ),
                False,
            ).label("error_cascade"),
            func.coalesce(func.sum(turns.c.total_cost_usd), 0).label("total_cost_usd"),
            func.coalesce(func.sum(turns.c.latency_ms), 0).label("total_latency_ms"),
            tokens_in.label("total_tokens_in"),
            tokens_out.label("total_tokens_out"),
            (tokens_in + tokens_out).label("total_tokens"),
            (count == 1).label("single_turn"),
            func.min(turns.c.started_at).label("started_at"),
            func.max(func.coalesce(turns.c.ended_at, turns.c.started_at)).label("ended_at"),
            func.max(turns.c.started_at).label("latest_started_at"),
        )
        .group_by(turns.c.session_id)
        .subquery()
    )


def _encode_session_cursor(started_at: datetime, session_id: str) -> str:
    # JSON avoids delimiter collisions in user-supplied session IDs.
    return base64.urlsafe_b64encode(
        json.dumps([started_at.isoformat(), session_id]).encode()
    ).decode()


def _decode_session_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if (
            not isinstance(raw, list)
            or len(raw) != 2
            or not all(isinstance(v, str) for v in raw)
            or len(raw[1]) > 256
        ):
            raise ValueError("invalid cursor values")
        started_at = datetime.fromisoformat(raw[0])
        if started_at.utcoffset() is None:
            raise ValueError("cursor timestamp must include timezone")
        return started_at, raw[1]
    except (ValueError, TypeError, binascii.Error, UnicodeError) as exc:
        raise HTTPException(
            400, detail={"code": "invalid_cursor", "message": "Malformed pagination cursor"}
        ) from exc


@router.get("/projects/{project_id}/sessions", response_model=SessionListPage)
async def list_sessions(
    project_id: uuid.UUID,
    has_errors: bool | None = None,
    min_turns: int | None = Query(None, ge=1, le=MAX_LATENCY_MS),
    limit: int = Query(50, ge=1),
    cursor: str | None = None,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """List session health summaries by most recent turn, with keyset pagination."""
    project = await owned_project(project_id, user, session)
    limit = min(limit, get_settings().traces_page_size_max)
    stats = _session_aggregates(project.id)
    stmt = select(stats)
    if has_errors is not None:
        stmt = stmt.where(stats.c.error_count > 0 if has_errors else stats.c.error_count == 0)
    if min_turns is not None:
        stmt = stmt.where(stats.c.turn_count >= min_turns)
    if cursor is not None:
        cursor_ts, cursor_id = _decode_session_cursor(cursor)
        stmt = stmt.where(
            tuple_(stats.c.latest_started_at, stats.c.session_id) < tuple_(cursor_ts, cursor_id)
        )
    rows = (
        await session.execute(
            stmt.order_by(stats.c.latest_started_at.desc(), stats.c.session_id.desc())
            .limit(limit + 1)
        )
    ).all()
    page = rows[:limit]
    next_cursor = (
        _encode_session_cursor(page[-1].latest_started_at, page[-1].session_id)
        if len(rows) > limit
        else None
    )
    return SessionListPage(
        items=[
            SessionSummary.model_validate({"project_id": project.id, **row._mapping})
            for row in page
        ],
        next_cursor=next_cursor,
    )


@router.get("/projects/{project_id}/sessions/{session_id}", response_model=SessionReplay)
async def get_session_replay(
    project_id: uuid.UUID,
    session_id: str,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Return all traces for `session_id` in chronological order (started_at ASC)."""
    project = await owned_project(project_id, user, session)
    rows = await session.execute(
        select(Trace)
        .where(Trace.project_id == project.id, Trace.session_id == session_id)
        .order_by(Trace.started_at.asc(), Trace.id.asc())
        .limit(500)
    )
    traces = list(rows.scalars())
    counts = await feedback_counts(session, [t.id for t in traces])

    turns = []
    for trace in traces:
        turn_data = _summary(trace, counts.get(trace.id)).model_dump()
        turn_data["input"] = trace.input
        turn_data["output"] = trace.output
        turns.append(SessionTurn.model_validate(turn_data))

    # Replay payloads stay bounded to 500 turns; health metrics cover the full session.
    stats = (await session.execute(select(_session_aggregates(project.id, session_id)))).one_or_none()
    summary = (
        SessionSummary.model_validate({"project_id": project.id, **stats._mapping})
        if stats is not None
        else SessionSummary(
            project_id=project.id,
            session_id=session_id,
            turn_count=0,
            error_count=0,
            error_cascade=False,
            total_cost_usd=0,
            total_latency_ms=0,
            total_tokens_in=0,
            total_tokens_out=0,
            total_tokens=0,
            single_turn=False,
        )
    )
    negative = sum(c.negative for c in counts.values())
    positive = sum(c.positive for c in counts.values())
    if summary.turn_count > len(turns):
        feedback = (
            await session.execute(
                select(
                    func.count().filter(Feedback.rating < 0).label("negative"),
                    func.count().filter(Feedback.rating > 0).label("positive"),
                )
                .join(Trace, Trace.id == Feedback.trace_id)
                .where(Trace.project_id == project.id, Trace.session_id == session_id)
            )
        ).one()
        negative, positive = feedback.negative, feedback.positive

    return SessionReplay(
        **summary.model_dump(),
        feedback_negative=negative,
        feedback_positive=positive,
        turns=turns,
    )


@router.get("/projects/{project_id}/metrics/overview", response_model=MetricsOverview)
async def metrics_overview(
    project_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    interval: str = Query("hour", pattern="^(hour|day)$"),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Aggregate metrics over a time window, bucketed in UTC."""
    project = await owned_project(project_id, user, session)
    window_start = since or datetime.now(UTC) - timedelta(days=7)
    filters = [Trace.project_id == project.id, Trace.started_at >= window_start]
    if until is not None:
        filters.append(Trace.started_at <= until)

    is_error = func.count().filter(Trace.status == "error")
    totals = (
        await session.execute(
            select(
                func.count().label("total"),
                is_error.label("errors"),
                func.percentile_cont(0.5)
                .within_group(Trace.latency_ms.asc())
                .label("p50"),
                func.percentile_cont(0.95)
                .within_group(Trace.latency_ms.asc())
                .label("p95"),
                func.coalesce(func.sum(Trace.total_cost_usd), 0).label("cost"),
                func.coalesce(func.sum(Trace.total_tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(Trace.total_tokens_out), 0).label("tokens_out"),
            ).where(and_(*filters))
        )
    ).one()

    bucket = func.date_trunc(interval, Trace.started_at).label("bucket")
    bucket_rows = (
        await session.execute(
            select(
                bucket,
                func.count().label("traces"),
                is_error.label("errors"),
                func.coalesce(func.sum(Trace.total_cost_usd), 0).label("cost"),
                func.coalesce(func.sum(Trace.total_tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(Trace.total_tokens_out), 0).label("tokens_out"),
            )
            .where(and_(*filters))
            .group_by(bucket)
            .order_by(bucket)
        )
    ).all()

    # Separate query to avoid multiplying trace aggregates by vote count.
    feedback_rows = (
        await session.execute(
            select(
                bucket,
                func.count().filter(Feedback.rating < 0).label("negative"),
                func.count().filter(Feedback.rating > 0).label("positive"),
            )
            .select_from(Feedback)
            .join(Trace, Trace.id == Feedback.trace_id)
            .where(and_(*filters))
            .group_by(bucket)
        )
    ).all()
    votes = {r.bucket: r for r in feedback_rows}

    return MetricsOverview(
        total_traces=totals.total,
        error_rate=(totals.errors / totals.total) if totals.total else 0.0,
        p50_latency_ms=float(totals.p50) if totals.p50 is not None else None,
        p95_latency_ms=float(totals.p95) if totals.p95 is not None else None,
        total_cost_usd=float(totals.cost),
        total_tokens_in=int(totals.tokens_in),
        total_tokens_out=int(totals.tokens_out),
        total_feedback_negative=sum(r.negative for r in feedback_rows),
        total_feedback_positive=sum(r.positive for r in feedback_rows),
        interval=interval,
        buckets=[
            TimeBucket(
                bucket=r.bucket,
                traces=r.traces,
                errors=r.errors,
                cost_usd=float(r.cost),
                tokens_in=int(r.tokens_in),
                tokens_out=int(r.tokens_out),
                feedback_negative=votes[r.bucket].negative if r.bucket in votes else 0,
                feedback_positive=votes[r.bucket].positive if r.bucket in votes else 0,
            )
            for r in bucket_rows
        ],
    )
