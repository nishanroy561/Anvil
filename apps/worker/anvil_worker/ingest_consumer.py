"""Redis Stream -> Postgres batch writer (plan/ingestion.md §3, ADR-0002/0003).

At-least-once delivery with tenant and monotonic guards on upserts, pending
entry reclamation, and DLQ routing for poison messages.
"""

import asyncio
import json
import logging
import time
import uuid

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import and_, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import tracing
from .config import get_settings
from .db import transaction
from .derive import derive_trace_fields, parse_ts, parse_uuid
from .metrics import (
    ABANDONED_TRACES,
    CONSUMER_LAG,
    DLQ_MESSAGES,
    PERSIST_BATCH_SECONDS,
    SPANS_PERSISTED,
    TENANT_GUARD_BLOCKS,
    TRACES_PERSISTED,
)
from .streams import (
    DLQ_STREAM,
    PERSISTERS_GROUP,
    TRACES_STREAM,
    StreamGroup,
    make_consumer_name,
)
from .tables import spans as spans_table
from .tables import traces as traces_table

log = logging.getLogger(__name__)

# Postgres caps a single statement at 32,767 bind parameters; multi-row inserts
# are chunked to stay under this limit within the same transaction.
MAX_BIND_PARAMS = 32_767


def _chunked(rows: list[dict], columns: int):
    size = max(1, (MAX_BIND_PARAMS // max(columns, 1)) - 1)
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


# Excludes id and project_id so updates never rewrite identity or tenancy.
_TRACE_UPDATE_COLUMNS = (
    "name", "status", "input", "output", "metadata", "search_text", "model",
    "total_tokens_in", "total_tokens_out", "total_cost_usd", "latency_ms",
    "session_id", "user_ref", "started_at", "ended_at",
)


def _trace_row(trace: dict) -> dict | None:
    """Convert trace payload to row dict, or None if invalid (routed to DLQ)."""
    trace_id = parse_uuid(trace.get("id"))
    project_id = parse_uuid(trace.get("project_id"))
    started_at = parse_ts(trace.get("started_at"))
    if trace_id is None or project_id is None or started_at is None:
        return None

    return {
        "id": trace_id,
        "project_id": project_id,
        "name": str(trace.get("name") or "")[:512],
        "status": trace.get("status") or ("ok" if trace.get("ended_at") else "in_progress"),
        "input": trace.get("input"),
        "output": trace.get("output"),
        "metadata": trace.get("metadata"),
        "search_text": trace.get("search_text"),
        "model": trace.get("model"),
        "total_tokens_in": trace.get("total_tokens_in"),
        "total_tokens_out": trace.get("total_tokens_out"),
        "total_cost_usd": trace.get("total_cost_usd"),
        "latency_ms": trace.get("latency_ms"),
        "session_id": trace.get("session_id"),
        "user_ref": trace.get("user_ref"),
        "started_at": started_at,
        "ended_at": parse_ts(trace.get("ended_at")),
    }


def _span_row(span: dict, trace_id: uuid.UUID, project_id: uuid.UUID) -> dict | None:
    span_id = parse_uuid(span.get("id"))
    started_at = parse_ts(span.get("started_at"))
    if span_id is None or started_at is None:
        return None
    return {
        "id": span_id,
        "trace_id": trace_id,
        "parent_span_id": parse_uuid(span.get("parent_span_id")),
        "project_id": project_id,
        "name": str(span.get("name") or "")[:512],
        "type": span.get("type") or "custom",
        "input": span.get("input"),
        "output": span.get("output"),
        "attributes": span.get("attributes"),
        "tokens_in": span.get("tokens_in"),
        "tokens_out": span.get("tokens_out"),
        "cost_usd": span.get("cost_usd"),
        "status": span.get("status") or "ok",
        "error": span.get("error"),
        "started_at": started_at,
        "ended_at": parse_ts(span.get("ended_at")),
    }


def _merge_duplicate_traces(rows: list[dict]) -> list[dict]:
    """Collapse batch duplicates (Postgres forbids touching one row twice per INSERT); completion wins."""
    merged: dict[uuid.UUID, dict] = {}
    for row in rows:
        existing = merged.get(row["id"])
        if existing is None:
            merged[row["id"]] = row
            continue
        if existing.get("ended_at") is not None and row.get("ended_at") is None:
            continue
        merged[row["id"]] = row
    return list(merged.values())


class IngestConsumer:
    def __init__(self, redis: Redis, consumer_name: str | None = None):
        self.redis = redis
        self.settings = get_settings()
        self.name = consumer_name or make_consumer_name()
        self._group = StreamGroup(
            redis,
            TRACES_STREAM,
            PERSISTERS_GROUP,
            self.name,
            dlq_stream=DLQ_STREAM,
            on_dead_letter=lambda _reason: DLQ_MESSAGES.inc(),
            dlq_extra_fields=lambda message_id: {"original_id": message_id},
        )
        self._running = False

    async def ensure_group(self) -> None:
        await self._group.ensure_group()

    async def read_batch(self) -> list[tuple[str, dict]]:
        return await self._group.read_batch(
            self.settings.consumer_batch_size, self.settings.consumer_block_ms
        )

    async def reclaim_pending(self) -> list[tuple[str, dict]]:
        return await self._group.reclaim_pending(
            self.settings.consumer_batch_size,
            self.settings.reclaim_idle_ms,
            self.settings.max_deliveries,
            self.settings.dlq_maxlen,
        )

    async def _dead_letter(self, message_id: str, reason: str) -> None:
        await self._group.dead_letter_message(message_id, reason, self.settings.dlq_maxlen)

    async def persist(self, traces: list[dict]) -> tuple[int, int]:
        """Guarded upsert of traces + spans in one transaction.

        Returns (traces_written, spans_written).
        """
        trace_rows, span_rows_by_trace = [], {}

        for trace in traces:
            derive_trace_fields(trace)
            row = _trace_row(trace)
            if row is None:
                continue
            trace_rows.append(row)
            span_rows = []
            for span in trace.get("spans") or []:
                span_row = _span_row(span, row["id"], row["project_id"])
                if span_row is not None:
                    span_rows.append(span_row)
            if span_rows:
                span_rows_by_trace.setdefault(row["id"], []).extend(span_rows)

        if not trace_rows:
            return 0, 0

        trace_rows = _merge_duplicate_traces(trace_rows)
        submitted = {row["id"]: row["project_id"] for row in trace_rows}

        async with transaction() as conn:
            for chunk in _chunked(trace_rows, len(traces_table.c)):
                stmt = pg_insert(traces_table).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[traces_table.c.id],
                    set_={col: stmt.excluded[col] for col in _TRACE_UPDATE_COLUMNS},
                    where=and_(
                        # Tenant guard: prevent cross-project overwrite via guessed trace ID.
                        traces_table.c.project_id == stmt.excluded.project_id,
                        # Monotonic guard: a completed trace never regresses to in_progress.
                        or_(
                            stmt.excluded.ended_at.isnot(None),
                            traces_table.c.ended_at.is_(None),
                        ),
                    ),
                )
                await conn.execute(stmt)

            owner_rows = (
                await conn.execute(
                    select(traces_table.c.id, traces_table.c.project_id).where(
                        traces_table.c.id.in_(list(submitted))
                    )
                )
            ).all()
            owners = {row.id: row.project_id for row in owner_rows}

            allowed_trace_ids = set()
            for trace_id, project_id in submitted.items():
                owner = owners.get(trace_id)
                if owner is None:
                    continue
                if owner != project_id:
                    TENANT_GUARD_BLOCKS.labels(project=str(project_id)).inc()
                    log.warning(
                        "tenant guard blocked write to trace %s: claimed by project %s, "
                        "owned by project %s",
                        trace_id, project_id, owner,
                    )
                    continue
                allowed_trace_ids.add(trace_id)

            span_rows = [
                row
                for trace_id, rows in span_rows_by_trace.items()
                if trace_id in allowed_trace_ids
                for row in rows
            ]
            span_rows = list({row["id"]: row for row in span_rows}.values())

            spans_written = 0
            for chunk in _chunked(span_rows, len(spans_table.c)):
                span_stmt = pg_insert(spans_table).values(chunk)
                span_stmt = span_stmt.on_conflict_do_nothing(
                    index_elements=[spans_table.c.id]
                )
                result = await conn.execute(span_stmt)
                spans_written += result.rowcount or 0

        traces_written = len(allowed_trace_ids)
        TRACES_PERSISTED.inc(traces_written)
        SPANS_PERSISTED.inc(spans_written)
        return traces_written, spans_written

    async def process(self, entries: list[tuple[str, dict]]) -> None:
        if not entries:
            return

        started = time.perf_counter()
        traces, message_ids, undecodable = [], [], []
        # W3C traceparent headers injected by the API (empty when OTel is off).
        traceparents: list[str] = []

        for message_id, fields in entries:
            try:
                traces.append(json.loads(fields["payload"]))
                message_ids.append(message_id)
                if parent := fields.get("traceparent"):
                    traceparents.append(parent)
            except (KeyError, json.JSONDecodeError):
                undecodable.append(message_id)

        for message_id in undecodable:
            await self._dead_letter(message_id, reason="undecodable_payload")

        if traces:
            with tracing.persist_span("ingest.persist", traceparents, len(traces)):
                written, spans_written = await self.persist(traces)
            # Ack after commit so crashes replay pending entries instead of losing data.
            await self.redis.xack(TRACES_STREAM, PERSISTERS_GROUP, *message_ids)
            await self.redis.xdel(TRACES_STREAM, *message_ids)
            log.info(
                "persisted %d traces / %d spans from %d messages",
                written, spans_written, len(message_ids),
            )

        PERSIST_BATCH_SECONDS.observe(time.perf_counter() - started)

    async def refresh_lag(self) -> None:
        try:
            summary = await self.redis.xpending(TRACES_STREAM, PERSISTERS_GROUP)
            CONSUMER_LAG.set(summary["pending"] if summary else 0)
        except (RedisError, KeyError, TypeError):
            pass

    async def run(self) -> None:
        await self.ensure_group()
        # Non-fatal: pending entries stay in the stream for periodic reclaim and DLQ.
        try:
            await self.process(await self.reclaim_pending())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(
                "startup reclaim failed; entering the read loop anyway "
                "(the entries stay pending and will be retried, then dead-lettered)"
            )

        self._running = True
        last_reclaim = time.monotonic()
        log.info("ingest consumer %s reading %s", self.name, TRACES_STREAM)

        while self._running:
            try:
                await self.process(await self.read_batch())

                if time.monotonic() - last_reclaim > self.settings.reclaim_interval_s:
                    await self.process(await self.reclaim_pending())
                    await self.refresh_lag()
                    last_reclaim = time.monotonic()
            except asyncio.CancelledError:
                raise
            except RedisError:
                log.exception("redis error in consumer loop; backing off")
                await asyncio.sleep(1)
            except Exception:
                log.exception("unexpected error in consumer loop")
                await asyncio.sleep(1)

    def stop(self) -> None:
        self._running = False


async def reap_stale_traces() -> int:
    """Mark stale `in_progress` traces as `abandoned` (leaves `ended_at` null so late completions still win)."""
    settings = get_settings()
    async with transaction() as conn:
        result = await conn.execute(
            text(
                "UPDATE traces SET status = 'abandoned' "
                "WHERE status = 'in_progress' "
                "AND started_at < now() - make_interval(mins => :minutes)"
            ),
            {"minutes": settings.stale_trace_minutes},
        )
        count = result.rowcount or 0
    if count:
        ABANDONED_TRACES.inc(count)
        log.info("reaper marked %d stale traces abandoned", count)
    return count


async def run_reaper() -> None:
    settings = get_settings()
    while True:
        await asyncio.sleep(settings.reaper_interval_s)
        try:
            await reap_stale_traces()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("stale-trace reaper failed; will retry next cycle")
