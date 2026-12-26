"""Stream names, group identity, and shared consumer-group plumbing.

Stream/group names are mirrored from `anvil_api/streams.py` (ADR-0014). These
names are wire protocol between the two services — change them in both places,
in the same commit.
"""

from __future__ import annotations

import logging
import socket
import uuid
from collections.abc import Callable

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError

from .metrics import RECLAIMED_MESSAGES

log = logging.getLogger(__name__)

TRACES_STREAM = "ingest:traces"
FEEDBACK_STREAM = "ingest:feedback"
DLQ_STREAM = "ingest:dlq"
EVAL_JOBS_STREAM = "eval:jobs"

PERSISTERS_GROUP = "persisters"
EVAL_RUNNERS_GROUP = "eval-runners"
FEEDBACK_GROUP = "feedback-persisters"

# Sorted set of feedback rows waiting for their trace to land, scored by the
# time of their next attempt (Phase 9, checklist row 12). A Redis key rather
# than a stream because a stream has no way to say "not before time T" — the
# consumer would have to spin through undue entries on every read.
FEEDBACK_DEFERRED_KEY = "feedback:deferred"


def make_consumer_name() -> str:
    return f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"


class StreamGroup:
    """Shared Redis Stream consumer-group read, reclaim, and DLQ mechanics."""

    def __init__(
        self,
        redis: Redis,
        stream: str,
        group: str,
        consumer: str,
        *,
        dlq_stream: str = DLQ_STREAM,
        on_dead_letter: Callable[[str], None] | None = None,
        dlq_extra_fields: Callable[[str], dict[str, str]] | None = None,
    ) -> None:
        self.redis = redis
        self.stream = stream
        self.group = group
        self.consumer = consumer
        self.dlq_stream = dlq_stream
        self._on_dead_letter = on_dead_letter
        self._dlq_extra_fields = dlq_extra_fields

    async def ensure_group(self) -> None:
        try:
            await self.redis.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def read_batch(self, count: int, block_ms: int) -> list[tuple[str, dict]]:
        response = await self.redis.xreadgroup(
            self.group,
            self.consumer,
            {self.stream: ">"},
            count=count,
            block=block_ms,
        )
        if not response:
            return []
        return [(msg_id, fields) for _stream, entries in response for msg_id, fields in entries]

    async def reclaim_pending(
        self, count: int, idle_ms: int, max_deliveries: int = 5, dlq_maxlen: int = 10_000
    ) -> list[tuple[str, dict]]:
        """Take over entries abandoned by a dead consumer, dead-lettering any
        that have already failed too many times."""
        try:
            pending = await self.redis.xpending_range(
                self.stream,
                self.group,
                min="-",
                max="+",
                count=count,
                idle=idle_ms,
            )
        except ResponseError:
            return []

        if not pending:
            return []

        poison_ids, retry_ids = [], []
        for entry in pending:
            if entry["times_delivered"] >= max_deliveries:
                poison_ids.append(entry["message_id"])
            else:
                retry_ids.append(entry["message_id"])

        for message_id in poison_ids:
            await self.dead_letter_message(
                message_id, reason="max_deliveries_exceeded", dlq_maxlen=dlq_maxlen
            )

        if not retry_ids:
            return []

        claimed = await self.redis.xclaim(
            self.stream,
            self.group,
            self.consumer,
            min_idle_time=idle_ms,
            message_ids=retry_ids,
        )
        if claimed:
            RECLAIMED_MESSAGES.inc(len(claimed))
            log.info("reclaimed %d pending entries from %s", len(claimed), self.stream)
        return [(msg_id, fields) for msg_id, fields in claimed]

    async def dead_letter_message(
        self, message_id: str, reason: str, dlq_maxlen: int = 10_000
    ) -> None:
        """Park a stream entry on the DLQ, preserving its payload, and ack/del
        the original so the group stops redelivering it."""
        payload = ""
        try:
            entries = await self.redis.xrange(self.stream, min=message_id, max=message_id)
            if entries:
                payload = entries[0][1].get("payload", "")
        except RedisError:
            log.warning("could not read poison message %s from %s for DLQ", message_id, self.stream)

        fields = {"payload": payload, "reason": reason}
        if self._dlq_extra_fields is not None:
            fields.update(self._dlq_extra_fields(message_id))

        await self.redis.xadd(
            self.dlq_stream,
            fields,
            maxlen=dlq_maxlen,
            approximate=True,
        )
        await self.redis.xack(self.stream, self.group, message_id)
        await self.redis.xdel(self.stream, message_id)
        if self._on_dead_letter is not None:
            self._on_dead_letter(reason)
        log.warning("dead-lettered message %s from %s (%s)", message_id, self.stream, reason)
