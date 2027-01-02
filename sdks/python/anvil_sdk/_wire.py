"""Trace/span objects and serialization to `packages/shared/trace-schema.json`.

Ingest validates with `additionalProperties: false`, so `to_wire()` must emit
only schema-defined fields.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

SPAN_TYPES = ("llm", "retrieval", "tool", "embedding", "chain", "custom")

# Degrade oversized fields to previews so batches stay under the 5 MB server body cap.
MAX_FIELD_BYTES = 100_000
PREVIEW_CHARS = 2048

TRUNCATED_FLAG = "anvil_truncated"
ORIGINAL_BYTES = "original_bytes"

REDACTED = "[REDACTED]"


def new_id() -> str:
    """Client-generated UUIDs make retried batch ingestion idempotent."""
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _json_default(value: Any) -> str:
    return repr(value)


def truncate_field(value: Any) -> Any:
    if value is None:
        return None
    try:
        encoded = json.dumps(value, default=_json_default)
    except (TypeError, ValueError):
        encoded = repr(value)
    size = len(encoded.encode("utf-8"))
    if size <= MAX_FIELD_BYTES:
        return value
    return {TRUNCATED_FLAG: True, ORIGINAL_BYTES: size, "preview": encoded[:PREVIEW_CHARS]}


def _coerce(value: Any) -> Any:
    """Make a value JSON-encodable without ever raising into host code."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        pass
    if isinstance(value, dict):
        return {str(k): _coerce(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_coerce(v) for v in value]
    for attr in ("model_dump", "dict", "to_dict"):
        method = getattr(value, attr, None)
        if callable(method):
            try:
                return _coerce(method())
            except Exception:  # noqa: BLE001 - never break the host app
                break
    return repr(value)


def normalize_keys(keys: Iterable[str] | None) -> frozenset[str]:
    if keys is None:
        return frozenset()
    if isinstance(keys, str):
        # A bare "password" would otherwise be read as the keys p, a, s, ...
        keys = (keys,)
    return frozenset(str(k).lower() for k in keys)


def mask_keys(value: Any, keys: frozenset[str]) -> Any:
    """Return a copy of `value` with everything stored under `keys` masked."""
    if isinstance(value, dict):
        return {
            k: REDACTED if str(k).lower() in keys else mask_keys(v, keys)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask_keys(v, keys) for v in value]
    return value


def _clean(value: Any, redact_keys: frozenset[str]) -> Any:
    value = _coerce(value)
    return mask_keys(value, redact_keys) if redact_keys else value


@dataclass
class Span:
    name: str
    type: str = "custom"
    id: str = field(default_factory=new_id)
    parent_span_id: str | None = None
    status: str = "in_progress"
    input: Any = None
    output: Any = None
    attributes: dict = field(default_factory=dict)
    tokens_in: int | None = None
    tokens_out: int | None = None
    error: str | None = None
    started_at: datetime = field(default_factory=utcnow)
    ended_at: datetime | None = None

    # Used by start_span() to close the contextvar scope on .end().
    _on_end: Any = field(default=None, repr=False, compare=False)

    def end(
        self,
        output: Any = None,
        status: str | None = None,
        error: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        **attributes: Any,
    ) -> Span:
        if output is not None:
            self.output = output
        if error is not None:
            self.error = error
        if tokens_in is not None:
            self.tokens_in = tokens_in
        if tokens_out is not None:
            self.tokens_out = tokens_out
        if attributes:
            self.attributes.update(attributes)
        self.status = status or ("error" if self.error else "ok")
        if self.ended_at is None:
            self.ended_at = utcnow()
        if self._on_end is not None:
            hook, self._on_end = self._on_end, None
            hook(self)
        return self

    def to_wire(self, redact_keys: frozenset[str] = frozenset()) -> dict:
        # Mask before truncating: a preview is plain text with no keys to match.
        return {
            "id": self.id,
            "parent_span_id": self.parent_span_id,
            "name": str(self.name)[:512],
            "type": self.type if self.type in SPAN_TYPES else "custom",
            "status": self.status,
            "input": truncate_field(_clean(self.input, redact_keys)),
            "output": truncate_field(_clean(self.output, redact_keys)),
            "attributes": _clean(self.attributes, redact_keys) or {},
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "error": self.error,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(self.ended_at),
        }


@dataclass
class Trace:
    name: str
    id: str = field(default_factory=new_id)
    status: str = "in_progress"
    input: Any = None
    output: Any = None
    metadata: dict = field(default_factory=dict)
    model: str | None = None
    session_id: str | None = None
    user_ref: str | None = None
    started_at: datetime = field(default_factory=utcnow)
    ended_at: datetime | None = None
    spans: list = field(default_factory=list)

    _on_end: Any = field(default=None, repr=False, compare=False)

    def end(
        self,
        output: Any = None,
        status: str | None = None,
        **metadata: Any,
    ) -> Trace:
        if output is not None:
            self.output = output
        if metadata:
            self.metadata.update(metadata)
        self.status = status or "ok"
        if self.ended_at is None:
            self.ended_at = utcnow()
        if self._on_end is not None:
            hook, self._on_end = self._on_end, None
            hook(self)
        return self

    def to_wire(self, redact_keys: frozenset[str] = frozenset()) -> dict:
        return {
            "id": self.id,
            "name": str(self.name)[:512],
            "status": self.status,
            "input": truncate_field(_clean(self.input, redact_keys)),
            "output": truncate_field(_clean(self.output, redact_keys)),
            "metadata": _clean(self.metadata, redact_keys) or {},
            "model": self.model,
            "session_id": self.session_id,
            "user_ref": self.user_ref,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(self.ended_at),
            # Schema caps spans at 1000; drop overflow to avoid rejecting the whole trace.
            "spans": [s.to_wire(redact_keys) for s in self.spans[:1000]],
        }


def apply_redact(trace: Trace, redact: Callable[[Any], Any] | None) -> bool:
    """Run `redact` over the trace and each span; return False to drop the trace.

    If `redact` raises, drop the object rather than shipping un-scrubbed data
    or crashing the host app.
    """
    if redact is None:
        return True
    try:
        result = redact(trace)
    except Exception:  # noqa: BLE001
        return False
    if result is None:
        return False
    kept = []
    for span in result.spans:
        try:
            scrubbed = redact(span)
        except Exception:  # noqa: BLE001
            continue
        if scrubbed is not None:
            kept.append(scrubbed)
    result.spans = kept
    return True
