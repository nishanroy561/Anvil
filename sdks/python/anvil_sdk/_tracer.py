"""Trace/span context managers and the @observe decorator.

Nesting rides on `contextvars` across threads and asyncio tasks. Instrumentation
failures are swallowed, while host-code exceptions are recorded and re-raised.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any

from ._wire import Span, Trace

log = logging.getLogger("anvil_sdk")

_current_trace: ContextVar[Trace | None] = ContextVar("anvil_trace", default=None)
_current_span: ContextVar[Span | None] = ContextVar("anvil_span", default=None)


def current_trace() -> Trace | None:
    return _current_trace.get()


def current_span() -> Span | None:
    return _current_span.get()


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:2000]


def _capture_otel_metadata(obj: Trace) -> None:
    """Correlate the finishing trace with the caller's active OTel span, if any."""
    try:
        if "otel" in obj.metadata:
            return

        from opentelemetry.trace import get_current_span

        context = get_current_span().get_span_context()
        if context.is_valid:
            obj.metadata = {
                **obj.metadata,
                "otel": {
                    "trace_id": f"{context.trace_id:032x}",
                    "span_id": f"{context.span_id:016x}",
                },
            }
    except Exception:  # noqa: BLE001 - optional OTel failures must not interrupt tracing.
        pass


def _remember_target(obj: Trace, target: Any) -> None:
    """So a stream that finishes late re-sends the trace to the same client."""
    # A function, not the client itself: a redact hook may deepcopy the trace,
    # and the client's lock can't be copied.
    obj._resend = lambda finished: target.submit(finished)


@contextmanager
def trace(
    name: str,
    input: Any = None,
    metadata: dict | None = None,
    model: str | None = None,
    session_id: str | None = None,
    user_ref: str | None = None,
    client: Any = None,
) -> Iterator[Trace]:
    """Root of a unit of work. `trace.id` is a client-generated UUID, exposed so
    callers can round-trip it to their frontend for feedback later."""
    from . import get_client

    obj = Trace(
        name=name,
        input=input,
        metadata=dict(metadata or {}),
        model=model,
        session_id=session_id,
        user_ref=user_ref,
    )
    token = _current_trace.set(obj)
    span_token = _current_span.set(None)
    try:
        yield obj
    except BaseException as exc:
        obj.status = "error"
        obj.metadata.setdefault("error", _describe(exc))
        raise
    finally:
        _current_trace.reset(token)
        _current_span.reset(span_token)
        try:
            if obj.ended_at is None:
                obj.end(status=obj.status if obj.status == "error" else "ok")
            _capture_otel_metadata(obj)
            target = client or get_client()
            if target is not None:
                target.submit(obj)
                _remember_target(obj, target)
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to submit trace", exc_info=True)


@contextmanager
def span(
    name: str,
    type: str = "custom",
    input: Any = None,
    attributes: dict | None = None,
) -> Iterator[Span]:
    """A step inside a trace, nesting under any active span.

    With no active trace, creates a single-span trace so standalone calls are
    still recorded.
    """
    parent = _current_span.get()
    owner = _current_trace.get()

    implicit: Any | None = None
    if owner is None:
        implicit = trace(name, input=input)
        owner = implicit.__enter__()

    obj = Span(
        name=name,
        type=type,
        input=input,
        attributes=dict(attributes or {}),
        parent_span_id=parent.id if parent else None,
    )
    owner.spans.append(obj)
    token = _current_span.set(obj)
    try:
        yield obj
    except BaseException as exc:
        obj.error = _describe(exc)
        obj.status = "error"
        raise
    finally:
        _current_span.reset(token)
        if obj.ended_at is None:
            obj.end(status="error" if obj.error else "ok")
        if implicit is not None:
            owner.output = obj.output
            implicit.__exit__(None, None, None)


def start_trace(name: str, **kwargs: Any) -> Trace:
    """Manual API for code that can't use a `with` block (request middleware,
    callbacks). Call `.end(output=…)` to close and submit it."""
    from . import get_client

    obj = Trace(name=name, **kwargs)
    token = _current_trace.set(obj)
    span_token = _current_span.set(None)

    def finish(_: Trace) -> None:
        try:
            _current_trace.reset(token)
            _current_span.reset(span_token)
        except ValueError:
            # Ended in a different context; contextvar will go out of scope, still submit.
            pass
        _capture_otel_metadata(obj)
        target = get_client()
        if target is not None:
            target.submit(obj)
            _remember_target(obj, target)

    obj._on_end = finish
    return obj


def start_span(name: str, type: str = "custom", **kwargs: Any) -> Span | None:
    """Manual counterpart to `span()`. Returns None if no trace is active."""
    owner = _current_trace.get()
    if owner is None:
        return None
    parent = _current_span.get()
    obj = Span(
        name=name, type=type, parent_span_id=parent.id if parent else None, **kwargs
    )
    owner.spans.append(obj)
    token = _current_span.set(obj)

    def finish(_: Span) -> None:
        with suppress(ValueError):
            _current_span.reset(token)

    obj._on_end = finish
    return obj


def _capture_args(func: Callable, args: tuple, kwargs: dict) -> Any:
    """Bind call arguments for span input, dropping `self`/`cls` (noise and often unserializable)."""
    try:
        bound = inspect.signature(func).bind_partial(*args, **kwargs)
        bound.apply_defaults()
        captured = dict(bound.arguments)
        captured.pop("self", None)
        captured.pop("cls", None)
        return captured or None
    except Exception:  # noqa: BLE001
        return None


def observe(
    _func: Callable | None = None,
    *,
    name: str | None = None,
    type: str = "custom",
    capture_input: bool = True,
    capture_output: bool = True,
):
    """Decorator that wraps sync or async functions in a span."""

    def decorate(func: Callable) -> Callable:
        span_name = name or getattr(func, "__name__", "anonymous")

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                payload = _capture_args(func, args, kwargs) if capture_input else None
                with span(span_name, type=type, input=payload) as active:
                    result = await func(*args, **kwargs)
                    if capture_output:
                        active.output = result
                    return result

            return async_wrapper

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            payload = _capture_args(func, args, kwargs) if capture_input else None
            with span(span_name, type=type, input=payload) as active:
                result = func(*args, **kwargs)
                if capture_output:
                    active.output = result
                return result

        return wrapper

    return decorate(_func) if callable(_func) else decorate
