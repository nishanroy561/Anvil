"""The steps behind an output, as graders see them in `GradeContext.spans`.

`None` means the steps are unknown and `[]` means there were none. Anything that
cannot be given in full is `None`: a shortened list could make a grader that
looks for a forbidden step pass.
"""

import logging
import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Text, and_, cast, func, select

from .db import transaction
from .tables import spans, traces

log = logging.getLogger(__name__)

# A trace can arrive in many payloads, so nothing at ingest bounds its total size.
MAX_SPANS_PER_TRACE = 5_000
MAX_SPAN_BYTES_PER_TRACE = 10 * 1024 * 1024

SPAN_KEYS = (
    "id",
    "parent_span_id",
    "name",
    "type",
    "status",
    "input",
    "output",
    "attributes",
    "tokens_in",
    "tokens_out",
    "cost_usd",
    "error",
    "started_at",
    "ended_at",
)


def _json_safe(value: Any) -> Any:
    """Graders may copy any span value into `detail`, which is stored as JSON."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


async def load_spans(
    project_id: uuid.UUID, trace_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[dict] | None]:
    """Ordered spans for each trace, in one query.

    A trace that is gone or belongs to another project has no entry. A trace over
    either limit maps to `None`, and its spans never leave Postgres.
    """
    if not trace_ids:
        return {}

    size = sum(
        func.coalesce(func.octet_length(cast(column, Text)), 0)
        for column in (spans.c.input, spans.c.output, spans.c.attributes, spans.c.error)
    )
    sizes = (
        select(
            spans.c.trace_id,
            func.count().label("span_count"),
            func.sum(size).label("span_bytes"),
        )
        .where(spans.c.trace_id.in_(trace_ids), spans.c.project_id == project_id)
        .group_by(spans.c.trace_id)
        .cte("sizes")
    )
    query = (
        select(
            traces.c.id.label("loaded_trace_id"),
            sizes.c.span_count,
            sizes.c.span_bytes,
            *(spans.c[key] for key in SPAN_KEYS),
        )
        .select_from(
            traces.outerjoin(sizes, sizes.c.trace_id == traces.c.id).outerjoin(
                spans,
                and_(
                    spans.c.trace_id == traces.c.id,
                    spans.c.project_id == traces.c.project_id,
                    sizes.c.span_count <= MAX_SPANS_PER_TRACE,
                    sizes.c.span_bytes <= MAX_SPAN_BYTES_PER_TRACE,
                ),
            )
        )
        .where(traces.c.id.in_(trace_ids), traces.c.project_id == project_id)
        # Same order as the trace detail API; the id keeps ties stable.
        .order_by(traces.c.id, spans.c.started_at, spans.c.id)
    )

    loaded: dict[uuid.UUID, list[dict] | None] = {}
    async with transaction() as conn:
        for row in (await conn.execute(query)).mappings():
            trace_id = row["loaded_trace_id"]
            if row["id"] is not None:
                loaded.setdefault(trace_id, []).append(
                    {key: _json_safe(row[key]) for key in SPAN_KEYS}
                )
            elif row["span_count"] is None:
                loaded[trace_id] = []
            else:
                log.warning(
                    "trace %s is too large to grade by its spans (%d spans, %d bytes)",
                    trace_id,
                    row["span_count"],
                    row["span_bytes"],
                )
                loaded[trace_id] = None
    return loaded


def spans_from_metadata(value: Any, item_id: Any) -> list[dict] | None:
    """Spans written by hand in an item's `metadata.spans`, in the order given.

    One bad entry makes the whole list unknown. Types are not checked against a
    list, so a type newer than this worker still works.
    """
    if value is None:
        return None
    if not isinstance(value, list) or not all(_is_span(entry) for entry in value):
        log.warning("item %s has a badly formed metadata.spans; ignoring it", item_id)
        return None
    return [{key: entry.get(key) for key in SPAN_KEYS} for entry in value]


def _is_span(entry: Any) -> bool:
    return isinstance(entry, dict) and all(
        isinstance(entry.get(key), str) and entry[key].strip() for key in ("name", "type")
    )


async def spans_for_items(
    project_id: uuid.UUID, items: list[dict]
) -> dict[uuid.UUID, list[dict] | None]:
    """Spans for a batch of dataset items, by item id.

    Promotion copies the customer's own trace metadata into the item, so its
    `spans` key may be theirs. It counts only for an item that never had a trace.
    """
    by_trace = await load_spans(
        project_id, {i["source_trace_id"] for i in items if i["source_trace_id"] is not None}
    )
    result: dict[uuid.UUID, list[dict] | None] = {}
    for item in items:
        meta = item.get("metadata") or {}
        if item["source_trace_id"] is not None:
            result[item["id"]] = by_trace.get(item["source_trace_id"])
        elif "promoted_from_trace" in meta:
            # Deleting a trace nulls the item's link; this key is what remains.
            result[item["id"]] = None
        else:
            result[item["id"]] = spans_from_metadata(meta.get("spans"), item["id"])
    return result
