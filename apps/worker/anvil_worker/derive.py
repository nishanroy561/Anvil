"""Derived trace fields computed once at persist time (plan/ingestion.md §4)."""

import json
import uuid
from datetime import datetime
from typing import Any

from .registry import resolve_price

SEARCH_TEXT_MAX = 4096
TOKENS_PER_MILLION = 1_000_000

# Set by the API when a span's parent is missing from its payload (services/normalize.py).
ORPHANED_FLAG = "anvil_orphaned"
ORPHANED_PARENT_KEY = "anvil_orphaned_parent_id"


def parse_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def span_cost_usd(
    model: str | None, tokens_in: int | None, tokens_out: int | None
) -> float | None:
    """Return USD cost for a span, or None if model pricing is unknown."""
    price = resolve_price(model)
    if price is None:
        return None
    price_in, price_out = price
    return round(
        (tokens_in or 0) * price_in / TOKENS_PER_MILLION
        + (tokens_out or 0) * price_out / TOKENS_PER_MILLION,
        6,
    )


def span_model(span: dict, trace_model: str | None) -> str | None:
    """Resolve span model from span attributes, falling back to trace_model."""
    attributes = span.get("attributes")
    if isinstance(attributes, dict):
        model = attributes.get("model")
        if isinstance(model, str) and model:
            return model
    return trace_model


def _flatten_text(value: Any, budget: int) -> str:
    if value is None or budget <= 0:
        return ""
    if isinstance(value, str):
        return value[:budget]
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if budget <= 0:
                break
            chunk = _flatten_text(item, budget)
            if chunk:
                parts.append(f"{key} {chunk}")
                budget -= len(chunk)
        return " ".join(parts)
    if isinstance(value, list):
        parts = []
        for item in value:
            if budget <= 0:
                break
            chunk = _flatten_text(item, budget)
            if chunk:
                parts.append(chunk)
                budget -= len(chunk)
        return " ".join(parts)
    return json.dumps(value, default=str)[:budget]


def build_search_text(trace: dict) -> str:
    """Trace name + root input/output, lowercased and capped.

    Span payloads are excluded (ADR-0004/0005) to avoid multiplying index size.
    """
    parts = [
        str(trace.get("name") or ""),
        _flatten_text(trace.get("input"), SEARCH_TEXT_MAX),
        _flatten_text(trace.get("output"), SEARCH_TEXT_MAX),
    ]
    return " ".join(p for p in parts if p).lower()[:SEARCH_TEXT_MAX]


def derive_trace_fields(trace: dict) -> dict:
    """Roll up span tokens/costs and compute latency and search_text."""
    spans = trace.get("spans") or []
    trace_model = trace.get("model")

    total_in = total_out = 0
    total_cost = 0.0
    saw_tokens = saw_cost = False

    for span in spans:
        tokens_in, tokens_out = span.get("tokens_in"), span.get("tokens_out")
        if tokens_in or tokens_out:
            saw_tokens = True
            total_in += tokens_in or 0
            total_out += tokens_out or 0

        # A span already priced by an earlier batch keeps its stored cost.
        cost = span.get("cost_usd")
        if cost is None and span.get("type") == "llm":
            cost = span_cost_usd(span_model(span, trace_model), tokens_in, tokens_out)
        span["cost_usd"] = cost
        if cost is not None:
            saw_cost = True
            total_cost += float(cost)

    started_at = parse_ts(trace.get("started_at"))
    ended_at = parse_ts(trace.get("ended_at"))
    latency_ms = None
    if started_at and ended_at:
        latency_ms = max(0, int((ended_at - started_at).total_seconds() * 1000))

    trace["total_tokens_in"] = total_in if saw_tokens else None
    trace["total_tokens_out"] = total_out if saw_tokens else None
    trace["total_cost_usd"] = round(total_cost, 6) if saw_cost else None
    trace["latency_ms"] = latency_ms
    trace["search_text"] = build_search_text(trace)
    return trace


def _reaches(spans: dict[uuid.UUID, dict], start: uuid.UUID, target: uuid.UUID) -> bool:
    """Whether walking up the parent links from `start` arrives at `target`."""
    seen = set()
    cursor: uuid.UUID | None = start
    while cursor in spans and cursor not in seen:
        if cursor == target:
            return True
        seen.add(cursor)
        cursor = spans[cursor]["parent_span_id"]
    return False


def merge_spans(rows: list[dict]) -> list[dict]:
    """Collapse span rows by id, then restore parent links the API had to null.

    An ended span is final; an open one is replaced by whatever arrives next.
    """
    spans: dict[uuid.UUID, dict] = {}
    for row in rows:
        kept = spans.get(row["id"])
        if kept is None or kept["ended_at"] is None:
            spans[row["id"]] = row

    for span in spans.values():
        attributes = span["attributes"]
        if span["parent_span_id"] is not None or not isinstance(attributes, dict):
            continue
        parent = parse_uuid(attributes.get(ORPHANED_PARENT_KEY))
        if parent not in spans or _reaches(spans, parent, span["id"]):
            continue
        span["parent_span_id"] = parent
        span["attributes"] = {
            key: value
            for key, value in attributes.items()
            if key not in (ORPHANED_FLAG, ORPHANED_PARENT_KEY)
        }
    return list(spans.values())


def merge_traces(old: dict, new: dict) -> dict:
    """Combine two partial views of one trace (rows carrying their `spans`).

    The completed view is authoritative and the other only fills its gaps, so
    the result does not depend on which of them arrived first. Totals, latency
    and search_text are left for `derive_trace_fields` to recompute.
    """
    old_done, new_done = old["ended_at"] is not None, new["ended_at"] is not None
    if old_done != new_done:
        head, rest = (old, new) if old_done else (new, old)
    elif not new_done and old["started_at"] < new["started_at"]:
        head, rest = old, new
    else:
        head, rest = new, old

    merged = {key: rest[key] if value is None else value for key, value in head.items()}
    merged["spans"] = merge_spans([*old["spans"], *new["spans"]])

    if old_done == new_done:
        merged["started_at"] = min(old["started_at"], new["started_at"])
        if new_done:
            merged["ended_at"] = max(old["ended_at"], new["ended_at"])
        else:
            # New spans revive a trace the reaper had marked abandoned.
            merged["status"] = new["status"]

    # The completed view's status already accounts for the spans it carried (an
    # SDK trace can be ok with a handled span error), but not for any others.
    judged = {span["id"] for span in head["spans"]}
    unjudged_error = old_done != new_done and any(
        span["status"] == "error" and span["id"] not in judged for span in rest["spans"]
    )
    if unjudged_error or "error" in (old["status"], new["status"]):
        merged["status"] = "error"
    return merged
