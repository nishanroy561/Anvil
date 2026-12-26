"""`ingest:feedback` -> Postgres (plan/evaluation.md §7).

Defers rows whose trace has not landed yet into a Redis sorted set (scored by
next-attempt timestamp), upserts by `(trace_id, user_ref)`, and enforces tenant
ownership before persisting.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import get_settings
from .db import transaction
from .derive import parse_ts, parse_uuid
from .metrics import (
    FEEDBACK_DEFERRED,
    FEEDBACK_DEFERRED_DEPTH,
    FEEDBACK_DROPPED,
    FEEDBACK_PERSISTED,
)
from .streams import (
    DLQ_STREAM,
    FEEDBACK_DEFERRED_KEY,
    FEEDBACK_GROUP,
    FEEDBACK_STREAM,
    StreamGroup,
    make_consumer_name,
)
from .tables import feedback as feedback_table
from .tables import traces as traces_table

log = logging.getLogger(__name__)


class FeedbackEvent:
    """One validated submission plus the clock that bounds its retries."""

    __slots__ = ("id", "project_id", "trace_id", "rating", "comment", "user_ref", "enqueued_at")

    def __init__(
        self,
        id: uuid.UUID,
        project_id: uuid.UUID,
        trace_id: uuid.UUID,
        rating: int,
        comment: str | None,
        user_ref: str | None,
        enqueued_at: datetime,
    ) -> None:
        self.id = id
        self.project_id = project_id
        self.trace_id = trace_id
        self.rating = rating
        self.comment = comment
        self.user_ref = user_ref
        self.enqueued_at = enqueued_at

    @classmethod
    def parse(cls, payload: dict) -> "FeedbackEvent | None":
        """Parse feedback payload, or return None if invalid (routed to DLQ)."""
        event_id = parse_uuid(payload.get("id"))
        project_id = parse_uuid(payload.get("project_id"))
        trace_id = parse_uuid(payload.get("trace_id"))
        enqueued_at = parse_ts(payload.get("enqueued_at"))
        rating = payload.get("rating")
        if None in (event_id, project_id, trace_id) or rating not in (-1, 1):
            return None
        if enqueued_at is not None and enqueued_at.tzinfo is None:
            # Assume UTC for naive timestamps.
            enqueued_at = enqueued_at.replace(tzinfo=UTC)
        return cls(
            id=event_id,
            project_id=project_id,
            trace_id=trace_id,
            rating=int(rating),
            comment=payload.get("comment"),
            user_ref=payload.get("user_ref"),
            # Treat missing timestamp as now so clock-format bugs don't expire feedback.
            enqueued_at=enqueued_at or datetime.now(UTC),
        )

    def to_payload(self) -> dict:
        return {
            "id": str(self.id),
            "project_id": str(self.project_id),
            "trace_id": str(self.trace_id),
            "rating": self.rating,
            "comment": self.comment,
            "user_ref": self.user_ref,
            "enqueued_at": self.enqueued_at.isoformat(),
        }

    def member(self) -> str:
        """Deterministic JSON so ZADD updates score instead of duplicating members."""
        return json.dumps(self.to_payload(), sort_keys=True)

    def age_s(self, now: datetime) -> float:
        return (now - self.enqueued_at).total_seconds()

    def row(self) -> dict:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "trace_id": self.trace_id,
            "rating": self.rating,
            "comment": self.comment,
            "user_ref": self.user_ref,
        }


def _dedupe(events: list[FeedbackEvent]) -> list[FeedbackEvent]:
    """Collapse batch duplicates because Postgres rejects two updates to the same row in one INSERT."""
    by_key: dict[tuple, FeedbackEvent] = {}
    for event in events:
        key = (
            (event.trace_id, event.user_ref)
            if event.user_ref is not None
            else (event.id,)
        )
        by_key[key] = event
    return list(by_key.values())


async def persist_feedback(events: list[FeedbackEvent]) -> tuple[int, list[FeedbackEvent]]:
    """Persist writable feedback rows; return (persisted_count, needs_retry).

    Rows whose trace belongs to another project are dropped and counted.
    """
    if not events:
        return 0, []

    events = _dedupe(events)
    trace_ids = {event.trace_id for event in events}

    async with transaction() as conn:
        owners = {
            row.id: row.project_id
            for row in (
                await conn.execute(
                    select(traces_table.c.id, traces_table.c.project_id).where(
                        traces_table.c.id.in_(list(trace_ids))
                    )
                )
            ).all()
        }

        writable, retry = [], []
        for event in events:
            owner = owners.get(event.trace_id)
            if owner is None:
                retry.append(event)
                continue
            if owner != event.project_id:
                FEEDBACK_DROPPED.labels(cause="tenant_mismatch").inc()
                log.warning(
                    "feedback for trace %s claimed by project %s, owned by project %s "
                    "— dropped",
                    event.trace_id, event.project_id, owner,
                )
                continue
            writable.append(event)

        # Separate INSERTs for distinct conflict targets: partial unique index vs PK.
        identified = [e.row() for e in writable if e.user_ref is not None]
        anonymous = [e.row() for e in writable if e.user_ref is None]

        if identified:
            stmt = pg_insert(feedback_table).values(identified)
            await conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[feedback_table.c.trace_id, feedback_table.c.user_ref],
                    index_where=feedback_table.c.user_ref.isnot(None),
                    set_={
                        "rating": stmt.excluded.rating,
                        "comment": stmt.excluded.comment,
                    },
                )
            )
        if anonymous:
            stmt = pg_insert(feedback_table).values(anonymous)
            await conn.execute(
                stmt.on_conflict_do_nothing(index_elements=[feedback_table.c.id])
            )

    if writable:
        FEEDBACK_PERSISTED.inc(len(writable))
    return len(writable), retry


class FeedbackConsumer:
    def __init__(self, redis: Redis, consumer_name: str | None = None):
        self.redis = redis
        self.settings = get_settings()
        self.name = consumer_name or make_consumer_name()
        self._group = StreamGroup(
            redis,
            FEEDBACK_STREAM,
            FEEDBACK_GROUP,
            self.name,
            dlq_stream=DLQ_STREAM,
            on_dead_letter=lambda reason: FEEDBACK_DROPPED.labels(cause=reason).inc(),
            dlq_extra_fields=lambda _message_id: {"stream": FEEDBACK_STREAM},
        )
        self._running = False

    async def ensure_group(self) -> None:
        await self._group.ensure_group()

    async def read_batch(self) -> list[tuple[str, dict]]:
        return await self._group.read_batch(
            self.settings.feedback_batch_size, self.settings.consumer_block_ms
        )

    async def reclaim_pending(self) -> list[tuple[str, dict]]:
        return await self._group.reclaim_pending(
            self.settings.feedback_batch_size,
            self.settings.reclaim_idle_ms,
            self.settings.max_deliveries,
            self.settings.dlq_maxlen,
        )

    async def _dead_letter(self, payload: str, reason: str) -> None:
        await self.redis.xadd(
            DLQ_STREAM,
            {"payload": payload, "reason": reason, "stream": FEEDBACK_STREAM},
            maxlen=self.settings.dlq_maxlen,
            approximate=True,
        )
        FEEDBACK_DROPPED.labels(cause=reason).inc()

    async def _dead_letter_message(self, message_id: str, reason: str) -> None:
        await self._group.dead_letter_message(message_id, reason, self.settings.dlq_maxlen)

    def _next_delay_s(self, age_s: float) -> float:
        """Age-based backoff keeps member JSON byte-identical across retries for ZADD dedup."""
        return min(self.settings.feedback_retry_max_delay_s, max(1.0, age_s))

    async def defer(self, events: list[FeedbackEvent]) -> set[str]:
        """Schedule retries; return rescheduled members so process_deferred can clear expired ones."""
        if not events:
            return set()
        now = datetime.now(UTC)
        depth = int(await self.redis.zcard(FEEDBACK_DEFERRED_KEY) or 0)

        mapping: dict[str, float] = {}
        for event in events:
            age = event.age_s(now)
            if age > self.settings.feedback_retry_window_s:
                await self._dead_letter(
                    json.dumps(event.to_payload()), "retry_window_expired"
                )
                continue
            if depth + len(mapping) >= self.settings.feedback_deferred_max:
                await self._dead_letter(
                    json.dumps(event.to_payload()), "deferred_overflow"
                )
                continue
            mapping[event.member()] = time.time() + self._next_delay_s(age)

        if mapping:
            await self.redis.zadd(FEEDBACK_DEFERRED_KEY, mapping)
            FEEDBACK_DEFERRED.inc(len(mapping))
        return set(mapping)

    async def due_deferred(self) -> list[tuple[str, FeedbackEvent | None]]:
        """Members whose next-attempt time has passed, paired with their parsed
        event (None where the stored JSON is unusable)."""
        members = await self.redis.zrangebyscore(
            FEEDBACK_DEFERRED_KEY,
            min=0,
            max=time.time(),
            start=0,
            num=self.settings.feedback_batch_size,
        )
        out = []
        for member in members:
            try:
                out.append((member, FeedbackEvent.parse(json.loads(member))))
            except (json.JSONDecodeError, TypeError):
                out.append((member, None))
        return out

    async def refresh_deferred_depth(self) -> None:
        with contextlib.suppress(RedisError):
            FEEDBACK_DEFERRED_DEPTH.set(
                int(await self.redis.zcard(FEEDBACK_DEFERRED_KEY) or 0)
            )

    async def process_stream(self, entries: list[tuple[str, dict]]) -> int:
        """Handle a batch of fresh submissions. Returns rows persisted."""
        if not entries:
            return 0

        events, message_ids, undecodable = [], [], []
        for message_id, fields in entries:
            try:
                payload = json.loads(fields["payload"])
            except (KeyError, json.JSONDecodeError):
                undecodable.append((message_id, ""))
                continue
            event = FeedbackEvent.parse(payload)
            if event is None:
                undecodable.append((message_id, fields.get("payload", "")))
                continue
            events.append(event)
            message_ids.append(message_id)

        for message_id, payload in undecodable:
            await self._dead_letter(payload, "undecodable_payload")
            await self.redis.xack(FEEDBACK_STREAM, FEEDBACK_GROUP, message_id)
            await self.redis.xdel(FEEDBACK_STREAM, message_id)

        if not events:
            return 0

        persisted, retry = await persist_feedback(events)
        # Defer before acking so a crash replays idempotently instead of losing rows.
        await self.defer(retry)
        await self.redis.xack(FEEDBACK_STREAM, FEEDBACK_GROUP, *message_ids)
        await self.redis.xdel(FEEDBACK_STREAM, *message_ids)

        if retry:
            log.info(
                "persisted %d feedback rows, deferred %d awaiting their trace",
                persisted, len(retry),
            )
        return persisted

    async def process_deferred(self) -> int:
        """Retry rows whose trace was missing last time. Returns rows persisted."""
        due = await self.due_deferred()
        if not due:
            return 0

        events, members = [], []
        for member, event in due:
            if event is None:
                await self._dead_letter(member, "undecodable_payload")
                await self.redis.zrem(FEEDBACK_DEFERRED_KEY, member)
                continue
            events.append(event)
            members.append(member)

        if not events:
            return 0

        persisted, retry = await persist_feedback(events)
        # ZADD before ZREM so a crash retries instead of stranding or losing rows.
        rescheduled = await self.defer(retry)
        settled = [m for m in members if m not in rescheduled]
        if settled:
            await self.redis.zrem(FEEDBACK_DEFERRED_KEY, *settled)
        if persisted:
            log.info("persisted %d deferred feedback rows after their trace landed", persisted)
        return persisted

    async def run(self) -> None:
        await self.ensure_group()
        # Non-fatal: pending entries stay in the stream for periodic reclaim and DLQ.
        try:
            await self.process_stream(await self.reclaim_pending())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(
                "startup reclaim failed; entering the read loop anyway "
                "(the entries stay pending and will be retried, then dead-lettered)"
            )

        self._running = True
        last_reclaim = time.monotonic()
        log.info("feedback consumer %s reading %s", self.name, FEEDBACK_STREAM)

        while self._running:
            try:
                await self.process_stream(await self.read_batch())
                await self.process_deferred()
                await self.refresh_deferred_depth()

                if time.monotonic() - last_reclaim > self.settings.reclaim_interval_s:
                    await self.process_stream(await self.reclaim_pending())
                    last_reclaim = time.monotonic()
            except asyncio.CancelledError:
                raise
            except RedisError:
                log.exception("redis error in feedback loop; backing off")
                await asyncio.sleep(1)
            except Exception:
                log.exception("unexpected error in feedback loop")
                await asyncio.sleep(1)

    def stop(self) -> None:
        self._running = False
