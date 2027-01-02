"""On-demand failure diagnosis for `POST /v1/traces/{id}/diagnose`.

The API puts a request on `diagnose:jobs` and waits for the answer on a Redis list.
Judges run here because only the worker has the provider SDKs and keys. Nothing is
stored. A request waiting in the stream is dropped once its caller has left or its time
is up, so a backlog never spends judge tokens on answers nobody reads.
"""

import asyncio
import json
import logging
import time
import uuid
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from .db import transaction
from .graders import GradeContext, run_grader
from .providers import default_provider, load_env
from .streams import (
    DIAGNOSE_JOBS_STREAM,
    DIAGNOSE_REPLY_PREFIX,
    DIAGNOSERS_GROUP,
    StreamGroup,
    make_consumer_name,
)
from .tables import traces
from .trace_spans import load_spans

log = logging.getLogger(__name__)

MAX_CONCURRENT = 4
BLOCK_MS = 1000
REPLY_TTL_S = 60


def _error(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


async def diagnose(project_id: uuid.UUID, trace_id: uuid.UUID, model_factory: Any = None) -> dict:
    """The diagnosis of one trace, or `{"error": {"code", "message"}}`."""
    if model_factory is None:
        load_env()
        if default_provider() is None:
            return _error(
                "judge_unavailable",
                "No judge API key is configured. Set ANTHROPIC_API_KEY, GOOGLE_API_KEY or "
                "GROQ_API_KEY for the worker.",
            )

    async with transaction() as conn:
        row = (
            await conn.execute(
                select(traces).where(traces.c.id == trace_id, traces.c.project_id == project_id)
            )
        ).mappings().one_or_none()
    spans_by_trace = await load_spans(project_id, [trace_id])
    if row is None or trace_id not in spans_by_trace:
        return _error("not_found", "Not found")
    spans = spans_by_trace[trace_id]
    if spans is None:
        return _error("trace_too_large", "This trace has too much span data to diagnose.")
    if not spans:
        return _error("trace_without_spans", "This trace has no spans to diagnose.")

    context = GradeContext(
        input=row["input"], metadata=row["metadata"], model_factory=model_factory, spans=spans
    )
    (mast, mast_error), (trail, trail_error) = await asyncio.gather(
        run_grader("mast_failure_classifier", row["output"], context, {}),
        run_grader("trail_issue_localizer", row["output"], context, {}),
    )
    if mast is None or trail is None:
        # `run_grader` has logged it. Provider errors can hold details the caller must not see.
        log.warning("no diagnosis of trace %s: %s", trace_id, mast_error or trail_error)
        return _error("diagnosis_failed", "A judge failed. The worker log has the details.")
    return {
        "failure_category": mast.detail["category"],
        "failure_mode": mast.detail["failure_mode"],
        "root_cause_span_id": trail.detail["root_cause_span_id"],
        "error_class": trail.detail["error_class"],
        "reasoning": f"Failure mode: {mast.reasoning}\n\nRoot cause: {trail.reasoning}",
    }


class Diagnoser:
    """Consumes `diagnose:jobs`, a few at a time."""

    def __init__(self, redis: Redis, model_factory: Any = None) -> None:
        self.redis = redis
        self.model_factory = model_factory
        self._consumer = make_consumer_name()
        self._group = StreamGroup(
            redis, DIAGNOSE_JOBS_STREAM, DIAGNOSERS_GROUP, self._consumer
        )
        self._active: set[asyncio.Task] = set()
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    async def run(self) -> None:
        await self._group.ensure_group()
        while not self._stop:
            free = MAX_CONCURRENT - len(self._active)
            if free == 0:
                await asyncio.wait(
                    self._active, timeout=BLOCK_MS / 1000, return_when=asyncio.FIRST_COMPLETED
                )
                continue
            try:
                # No acknowledgements, so a request is never run twice: after a crash a retry
                # would pay for the judges again.
                batch = await self.redis.xreadgroup(
                    DIAGNOSERS_GROUP,
                    self._consumer,
                    {DIAGNOSE_JOBS_STREAM: ">"},
                    count=free,
                    block=BLOCK_MS,
                    noack=True,
                )
                jobs = [job for _stream, entries in batch or [] for job in entries]
                for _message_id, fields in jobs:
                    task = asyncio.create_task(self.handle(fields))
                    self._active.add(task)
                    task.add_done_callback(self._active.discard)
                if jobs:
                    await self.redis.xdel(DIAGNOSE_JOBS_STREAM, *(job[0] for job in jobs))
            except RedisError:
                log.exception("diagnosis job read failed; backing off")
                await asyncio.sleep(1)
        if self._active:
            await asyncio.wait(self._active)

    async def handle(self, fields: dict) -> None:
        """Answer one request. Never raises."""
        try:
            job_id = uuid.UUID(fields["id"])
            project_id = uuid.UUID(fields["project_id"])
            trace_id = uuid.UUID(fields["trace_id"])
            remaining = float(fields["expires_at"]) - time.time()
        except (KeyError, ValueError):
            log.warning("dropping a malformed diagnosis request")
            return
        if remaining <= 0:
            log.info("dropping an expired diagnosis request for trace %s", trace_id)
            return

        try:
            reply = await asyncio.wait_for(
                diagnose(project_id, trace_id, self.model_factory), timeout=remaining
            )
        except TimeoutError:
            log.warning("diagnosis of trace %s ran out of time", trace_id)
            return
        except Exception:
            log.exception("diagnosis of trace %s failed", trace_id)
            reply = _error("diagnosis_failed", "The worker could not diagnose this trace.")

        key = f"{DIAGNOSE_REPLY_PREFIX}{job_id}"
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.rpush(key, json.dumps(reply))
                pipe.expire(key, REPLY_TTL_S)
                await pipe.execute()
        except RedisError:
            log.exception("could not deliver the diagnosis of trace %s", trace_id)
