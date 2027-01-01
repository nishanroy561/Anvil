"""Anvil Python SDK — trace instrumentation for LLM apps.

Prime directive (ADR-0013): never blocks or crashes the host app. Traces are
queued in memory and shipped by a background thread; when full, the queue sheds
its oldest entries and counts them (`anvil.stats()`).

Wire format: packages/shared/trace-schema.json.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from ._client import AnvilClient
from ._tracer import (
    current_span,
    current_trace,
    observe,
    span,
    start_span,
    start_trace,
    trace,
)
from ._wire import MAX_FIELD_BYTES, Span, Trace

__version__ = "0.1.0"
__all__ = [
    "init",
    "trace",
    "span",
    "observe",
    "start_trace",
    "start_span",
    "current_trace",
    "current_span",
    "feedback",
    "flush",
    "shutdown",
    "stats",
    "get_client",
    "set_client",
    "AnvilClient",
    "Trace",
    "Span",
    "MAX_FIELD_BYTES",
]

log = logging.getLogger("anvil_sdk")

_client: AnvilClient | None = None


def init(
    api_key: str,
    base_url: str = "http://localhost:8000",
    flush_interval: float = 2.0,
    max_queue: int = 1000,
    redact: Callable[[Any], Any] | None = None,
    timeout: float = 5.0,
    before_send: Callable[[dict], dict | None] | None = None,
    redact_keys: Iterable[str] | None = None,
    **kwargs: Any,
) -> AnvilClient | None:
    """Configure the global client.

    `redact` runs over every trace and span before shipping; return the object
    to keep it or `None` to drop it. If `redact` raises, the object is dropped
    rather than shipped un-scrubbed.

    `redact_keys` masks the values of matching keys (case-insensitive, any
    depth) in inputs, outputs, metadata and attributes.

    `before_send` gets the final trace as a dict, after `redact` and
    `redact_keys`. Return the dict to send it or `None` to drop the trace. If it
    raises, the trace is dropped.
    """
    global _client
    try:
        if _client is not None:
            _client.shutdown()
        _client = AnvilClient(
            api_key=api_key,
            base_url=base_url,
            flush_interval=flush_interval,
            max_queue=max_queue,
            redact=redact,
            timeout=timeout,
            before_send=before_send,
            redact_keys=redact_keys,
            **kwargs,
        )
        return _client
    except Exception:  # noqa: BLE001 - a broken init must not break the app
        log.warning("anvil: init failed; tracing disabled", exc_info=True)
        _client = None
        return None


def get_client() -> AnvilClient | None:
    return _client


def set_client(client: AnvilClient | None) -> None:
    """Point the module-level API at a specific client. Mainly for tests."""
    global _client
    _client = client


def feedback(
    trace_id: str,
    rating: int,
    comment: str | None = None,
    user_ref: str | None = None,
) -> None:
    """Attach an end-user thumbs up/down to a trace (-1 down, +1 up).

    Safe to call before the trace reaches Anvil; the server queues feedback
    until the trace arrives.
    """
    if _client is not None:
        _client.feedback(trace_id, rating, comment=comment, user_ref=user_ref)


def flush() -> None:
    """Best-effort synchronous send of everything queued."""
    if _client is not None:
        _client.flush()


def shutdown() -> None:
    global _client
    if _client is not None:
        _client.shutdown()
        _client = None


def stats() -> dict:
    """Queue/send/drop counters. `dropped` > 0 means the queue shed oldest entries."""
    return _client.stats.as_dict() if _client is not None else {}
