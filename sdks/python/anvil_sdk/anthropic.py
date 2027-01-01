"""Optional, keyless-compatible Anthropic client instrumentation."""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from ._tracer import _current_span, _current_trace, current_span, current_trace, span

__all__ = ["wrap_anthropic"]

log = logging.getLogger("anvil_sdk")
ClientT = TypeVar("ClientT")
SPAN_NAME = "anthropic.messages.create"
_WRAPPED_ATTR = "_anvil_anthropic_wrapped"
_WRAPPED_MARKER = object()


def _snapshot(value: Any) -> Any:
    """Capture independent data without consuming arbitrary iterables."""
    if isinstance(value, dict):
        return {key: _snapshot(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_snapshot(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return None


def _model(value: Any) -> str | None:
    return value[:256] if isinstance(value, str) and value else None


def _tokens(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _is_async(fn: Any) -> bool:
    return any(
        inspect.iscoroutinefunction(target) or inspect.iscoroutinefunction(inspect.unwrap(target))
        for target in (fn, inspect.getattr_static(fn, "__call__", None))
    )


def _restore_context(previous: tuple[Any, Any]) -> None:
    trace, active_span = previous
    try:
        if current_trace() is not trace:
            _current_trace.set(trace)
        if current_span() is not active_span:
            _current_span.set(active_span)
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to restore Anthropic tracing context")


def _record_response(
    active: Any,
    trace: Any,
    response: Any,
    request_model: str | None,
    trace_had_model: bool,
) -> None:
    try:
        model = _model(getattr(response, "model", None)) or request_model
        if model is not None:
            active.attributes["model"] = model
            if trace is not None and not trace_had_model:
                trace.model = model
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to capture Anthropic model")

    try:
        content = getattr(response, "content", None)
        if isinstance(content, (list, tuple)):
            parts = [
                block.text
                for block in content
                if getattr(block, "type", None) == "text"
                and isinstance(getattr(block, "text", None), str)
            ]
            active.output = "".join(parts) if parts else None
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to capture Anthropic output")

    try:
        usage = getattr(response, "usage", None)
        active.tokens_in = _tokens(getattr(usage, "input_tokens", None))
        active.tokens_out = _tokens(getattr(usage, "output_tokens", None))
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to capture Anthropic usage")


def _noop(_response: Any) -> None:
    return


@contextmanager
def _llm_span(kwargs: dict[str, Any]) -> Iterator[Callable[[Any], None]]:
    previous = None
    manager = None
    try:
        previous = current_trace(), current_span()
        request_model = _model(kwargs.get("model"))
        trace_had_model = previous[0] is not None and previous[0].model is not None
        captured_input = {
            key: _snapshot(kwargs[key])
            for key in ("system", "messages")
            if key in kwargs and isinstance(kwargs[key], (str, list, tuple, dict))
        }
        candidate = span(
            SPAN_NAME,
            type="llm",
            input=captured_input,
            attributes={"model": request_model} if request_model else {},
        )
        active = candidate.__enter__()
        manager = candidate
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to start Anthropic span")
        if previous is not None:
            _restore_context(previous)

    if manager is None:
        yield _noop
        return

    active_trace = None
    try:
        active_trace = current_trace()
        if active_trace is not None and active_trace.model is None:
            active_trace.model = request_model
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to set Anthropic trace model")

    def record(response: Any) -> None:
        try:
            _record_response(active, active_trace, response, request_model, trace_had_model)
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to record Anthropic span metadata")

    provider_error = None
    try:
        yield record
    except BaseException as exc:
        provider_error = exc
        raise
    finally:
        try:
            if provider_error is None:
                manager.__exit__(None, None, None)
            else:
                if previous[0] is None and active_trace is not None:
                    active_trace.status = "error"
                manager.__exit__(type(provider_error), provider_error, provider_error.__traceback__)
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to finish Anthropic span")
        finally:
            _restore_context(previous)


def wrap_anthropic(client: ClientT) -> ClientT:
    """Wrap synchronous non-streaming Messages API calls on one client.

    Async clients and streaming calls pass through unchanged. Repeated wrapping
    is idempotent, and Anthropic is never a required dependency.
    """
    try:
        messages = getattr(client, "messages", None)
        original = getattr(messages, "create", None)
        if not callable(original) or _is_async(original):
            return client
        if getattr(original, _WRAPPED_ATTR, None) is _WRAPPED_MARKER:
            return client

        @functools.wraps(original)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("stream") is True:
                return original(*args, **kwargs)

            with _llm_span(kwargs) as record:
                response = original(*args, **kwargs)
                record(response)
            return response

        setattr(wrapped, _WRAPPED_ATTR, _WRAPPED_MARKER)
        messages.create = wrapped
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to wrap Anthropic client")
    return client
