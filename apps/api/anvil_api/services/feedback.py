"""Feedback write path: validate -> XADD (plan/evaluation.md §7, checklist row 12)."""

import json
import logging
import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis

from ..metrics import FEEDBACK_ACCEPTED, FEEDBACK_REJECTED
from ..streams import FEEDBACK_STREAM

log = logging.getLogger(__name__)


async def publish_feedback(
    redis: Redis,
    feedback_id: uuid.UUID,
    trace_id: uuid.UUID,
    project_id: uuid.UUID,
    rating: int,
    comment: str | None,
    user_ref: str | None,
    maxlen: int,
) -> None:
    """Append one feedback event to the stream.

    `enqueued_at` is stamped here (not in the worker) so redeliveries don't reset the retry window.
    """
    event = {
        "id": str(feedback_id),
        "project_id": str(project_id),
        "trace_id": str(trace_id),
        "rating": rating,
        "comment": comment,
        "user_ref": user_ref,
        "enqueued_at": datetime.now(UTC).isoformat(),
    }
    await redis.xadd(
        FEEDBACK_STREAM,
        {"payload": json.dumps(event)},
        maxlen=maxlen,
        approximate=True,
    )
    FEEDBACK_ACCEPTED.labels(project=str(project_id)).inc()


def count_rejection(cause: str) -> None:
    FEEDBACK_REJECTED.labels(cause=cause).inc()
