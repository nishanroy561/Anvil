"""Ask the worker to diagnose a trace, and wait for the answer.

The API has no provider SDKs or keys, so the judges run in the worker. Mirrors
`anvil_worker/diagnoser.py` (ADR-0014).
"""

import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import HTTPException
from redis.asyncio import Redis
from redis.exceptions import RedisError

from ..deps import NOT_FOUND
from ..streams import DIAGNOSE_JOBS_STREAM, DIAGNOSE_REPLY_PREFIX
from .graders_catalog import announced_judges_available

log = logging.getLogger(__name__)

# Abandoned requests only pile up while no worker is running.
STREAM_MAXLEN = 1_000
# One blocking read. Kept short to notice a caller that left, and so that no socket
# timeout can cut it off.
POLL_S = 2

_STATUS_BY_CODE = {
    "judge_unavailable": 503,
    "trace_too_large": 422,
    "trace_without_spans": 422,
}


async def request_diagnosis(
    redis: Redis,
    project_id: uuid.UUID,
    trace_id: uuid.UUID,
    timeout_s: float,
    caller_left: Callable[[], Awaitable[bool]],
) -> dict:
    """The worker's diagnosis. Raises `HTTPException` when there is none."""
    if await announced_judges_available(redis) is False:
        raise HTTPException(
            503,
            detail={
                "code": "judge_unavailable",
                "message": "Rebuild worker with WORKER_EXTRAS=[judges,otel] to enable LLM judges.",
            },
        )

    job_id = uuid.uuid4()
    deadline = time.monotonic() + timeout_s
    raw = None
    try:
        message_id = await redis.xadd(
            DIAGNOSE_JOBS_STREAM,
            {
                "id": str(job_id),
                "project_id": str(project_id),
                "trace_id": str(trace_id),
                "expires_at": str(time.time() + timeout_s),
            },
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        while raw is None and (remaining := deadline - time.monotonic()) > 0:
            if await caller_left():
                break
            # 0 would block forever.
            wait_s = max(0.05, min(POLL_S, remaining))
            raw = await redis.blpop([f"{DIAGNOSE_REPLY_PREFIX}{job_id}"], timeout=wait_s)
        if raw is None:
            # Nobody waits any more. This does nothing if a worker already took it.
            await redis.xdel(DIAGNOSE_JOBS_STREAM, message_id)
    except RedisError as exc:
        log.exception("diagnosis of trace %s needs Redis", trace_id)
        raise HTTPException(
            503,
            detail={
                "code": "diagnosis_unavailable",
                "message": "Diagnosis is not available right now. Try again shortly.",
            },
        ) from exc
    if raw is None:
        raise HTTPException(
            504,
            detail={
                "code": "diagnosis_timeout",
                "message": "The worker did not answer in time. Check that it is running.",
            },
        )

    reply = json.loads(raw[1])
    error = reply.get("error")
    if error is None:
        return reply
    if error["code"] == "not_found":  # Deleted while the request was waiting.
        raise NOT_FOUND
    raise HTTPException(_STATUS_BY_CODE.get(error["code"], 502), detail=error)
