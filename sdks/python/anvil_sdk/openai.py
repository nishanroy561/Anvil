"""Optional OpenAI Python client instrumentation helper.

Wraps `client.chat.completions.create` on a single synchronous client instance
without importing `openai` or modifying the class globally.

Per ADR-0013 and ADR-0015, instrumentation failures never change the host app's
observable OpenAI behavior and never retry the underlying request.
"""

from __future__ import annotations

import functools
import inspect
import logging
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from ._stream import Delta, StreamSpan, TracedAsyncStream, TracedStream
from ._tracer import _current_span, _current_trace, current_span, current_trace, span

__all__ = ["wrap_openai"]

log = logging.getLogger("anvil_sdk")

ClientT = TypeVar("ClientT")

SPAN_NAME = "openai.chat.completions.create"
_WRAPPED_ATTR = "_anvil_openai_wrapped"
_WRAPPED_MARKER = object()
_MAX_MODEL_LEN = 256


def _is_async_callable(fn: Any) -> bool:
    for target in (fn, inspect.getattr_static(fn, "__call__", None)):
        if inspect.iscoroutinefunction(target) or inspect.iscoroutinefunction(
            inspect.unwrap(target)
        ):
            return True
    return False


def _clean_model(value: Any) -> str | None:
    return value[:_MAX_MODEL_LEN] if isinstance(value, str) and value else None


def _clean_tokens(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _confidence_payload(mean_logprob: Any) -> dict[str, float] | None:
    mean = _finite_number(mean_logprob)
    if mean is None or mean > 0:
        return None
    try:
        confidence = math.exp(mean)
    except OverflowError:
        return None
    if not math.isfinite(confidence):
        return None
    return {"mean_logprob": mean, "mean_confidence": confidence}


def _openai_confidence(response: Any) -> dict[str, float] | None:
    try:
        choices = getattr(response, "choices", None)
        if not choices:
            return None
        logprobs = getattr(choices[0], "logprobs", None)
        content = getattr(logprobs, "content", None) if logprobs is not None else None
        if not content:
            return None
        values = []
        for token in content:
            logprob = _finite_number(getattr(token, "logprob", None))
            if logprob is None or logprob > 0 or logprob == -9999.0:
                continue
            values.append(logprob)
        if not values:
            return None
        return _confidence_payload(sum(values) / len(values))
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to extract OpenAI logprobs", exc_info=True)
        return None


def _snapshot(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _snapshot(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_snapshot(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_snapshot(v) for v in value)
    return value


def _snapshot_messages(messages: Any) -> Any:
    if isinstance(messages, Iterator):
        return None
    if isinstance(messages, (list, tuple, dict, str)):
        return _snapshot(messages)
    return None


def _noop_recorder(_response: Any) -> None:
    return


def _restore_context(prev_trace: Any, prev_span: Any) -> None:
    # Private ContextVars are touched solely as a fallback: if Span.end() or a
    # broken __exit__ raises inside _tracer.span() before implicit.__exit__()
    # runs, current_trace() would otherwise stay pinned to the leaked trace.
    try:
        if _current_trace.get() is not prev_trace:
            _current_trace.set(prev_trace)
        if _current_span.get() is not prev_span:
            _current_span.set(prev_span)
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to restore tracing context", exc_info=True)


def _record_response(
    active_span: Any,
    active_trace: Any,
    response: Any,
    req_model: str | None,
    trace_had_model: bool,
) -> None:
    resp_model: str | None = None
    try:
        resp_model = _clean_model(getattr(response, "model", None))
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to extract OpenAI response model", exc_info=True)

    resolved_model = resp_model or req_model
    if resolved_model is not None:
        active_span.attributes["model"] = resolved_model
        if active_trace is not None and not trace_had_model:
            active_trace.model = resolved_model

    try:
        choices = getattr(response, "choices", None)
        message = getattr(choices[0], "message", None) if choices else None
        content = getattr(message, "content", None) if message is not None else None
        active_span.output = content if isinstance(content, str) else None
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to extract OpenAI response output", exc_info=True)

    try:
        usage = getattr(response, "usage", None)
        if usage is not None:
            active_span.tokens_in = _clean_tokens(getattr(usage, "prompt_tokens", None))
            active_span.tokens_out = _clean_tokens(getattr(usage, "completion_tokens", None))
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to extract OpenAI response usage", exc_info=True)

    confidence = _openai_confidence(response)
    if confidence is not None:
        active_span.attributes["llm.confidence"] = confidence


@contextmanager
def _llm_span(raw_model: Any, raw_messages: Any) -> Iterator[Callable[[Any], None]]:
    # Capture the parent before entering the span so a failed setup or cleanup
    # cannot leave an implicit trace active.
    previous = None
    cm = None
    try:
        previous = current_trace(), current_span()
        prev_trace, prev_span = previous
        trace_had_model = prev_trace is not None and prev_trace.model is not None
        req_model = _clean_model(raw_model)
        attrs = {"model": req_model} if req_model is not None else {}
        candidate = span(
            SPAN_NAME, type="llm", input=_snapshot_messages(raw_messages), attributes=attrs
        )
        active_span = candidate.__enter__()
        cm = candidate
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to start OpenAI span", exc_info=True)
        if previous is not None:
            _restore_context(*previous)

    if cm is None:
        yield _noop_recorder
        return

    active_trace = None
    try:
        active_trace = current_trace()
        if active_trace is not None and active_trace.model is None:
            active_trace.model = req_model
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to set OpenAI trace model", exc_info=True)

    def record_response(response: Any) -> None:
        try:
            _record_response(active_span, active_trace, response, req_model, trace_had_model)
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to record OpenAI span metadata", exc_info=True)

    provider_exc: BaseException | None = None
    try:
        yield record_response
    except BaseException as exc:
        provider_exc = exc
        raise
    finally:
        try:
            if provider_exc is None:
                cm.__exit__(None, None, None)
            else:
                # Implicit traces otherwise finish successfully even when their span fails.
                if prev_trace is None and active_trace is not None:
                    active_trace.status = "error"
                    active_trace.metadata.setdefault(
                        "error", f"{type(provider_exc).__name__}: {provider_exc}"[:2000]
                    )
                cm.__exit__(type(provider_exc), provider_exc, provider_exc.__traceback__)
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to finish OpenAI span", exc_info=True)
        finally:
            _restore_context(prev_trace, prev_span)


def _stream_delta(chunk: Any) -> Delta:
    text, started = None, False
    for choice in getattr(chunk, "choices", None) or []:
        if getattr(choice, "index", 0) != 0:
            continue
        delta = getattr(choice, "delta", None)
        content = getattr(delta, "content", None)
        if not isinstance(content, str):
            content = getattr(delta, "refusal", None)
        text = content if isinstance(content, str) else None
        started = bool(text or getattr(delta, "tool_calls", None))
    # Usage arrives in a last chunk, only with stream_options={"include_usage": True}.
    usage = getattr(chunk, "usage", None)
    return Delta(
        text=text,
        started=started,
        model=_clean_model(getattr(chunk, "model", None)),
        tokens_in=_clean_tokens(getattr(usage, "prompt_tokens", None)),
        tokens_out=_clean_tokens(getattr(usage, "completion_tokens", None)),
    )


def _start_stream(kwargs: dict) -> StreamSpan | None:
    try:
        return StreamSpan(
            SPAN_NAME,
            _stream_delta,
            _snapshot_messages(kwargs.get("messages")),
            _clean_model(kwargs.get("model")),
        )
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to start OpenAI stream span", exc_info=True)
        return None


def _traced(result: Any, recorder: StreamSpan | None) -> Any:
    if recorder is None:
        return result
    # `with_raw_response` also passes stream=True but returns a response object.
    if hasattr(type(result), "__aiter__"):
        return TracedAsyncStream(result, recorder)
    if hasattr(type(result), "__iter__"):
        return TracedStream(result, recorder)
    recorder.discard()
    return result


def wrap_openai(client: ClientT) -> ClientT:
    """Instrument an OpenAI-compatible client instance in place.

    Wraps `client.chat.completions.create` and returns the same client instance.
    Repeated calls are idempotent. Synchronous calls are traced, streaming or
    not. On async clients only `stream=True` is traced; other calls and
    unsupported shapes pass through.
    """
    try:
        completions = getattr(getattr(client, "chat", None), "completions", None)
        if completions is None:
            return client
        original_create = getattr(completions, "create", None)
        if not callable(original_create):
            return client
        if getattr(original_create, _WRAPPED_ATTR, None) is _WRAPPED_MARKER:
            return client

        if _is_async_callable(original_create):

            @functools.wraps(original_create)
            async def wrapped(*args: Any, **kwargs: Any) -> Any:
                if kwargs.get("stream") is not True:
                    return await original_create(*args, **kwargs)
                recorder = _start_stream(kwargs)
                try:
                    result = await original_create(*args, **kwargs)
                except BaseException as exc:
                    if recorder is not None:
                        recorder.finish(exc)
                    raise
                return _traced(result, recorder)

        else:

            @functools.wraps(original_create)
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                if kwargs.get("stream") is True:
                    recorder = _start_stream(kwargs)
                    try:
                        result = original_create(*args, **kwargs)
                    except BaseException as exc:
                        if recorder is not None:
                            recorder.finish(exc)
                        raise
                    return _traced(result, recorder)

                with _llm_span(kwargs.get("model"), kwargs.get("messages")) as record_response:
                    response = original_create(*args, **kwargs)
                    record_response(response)
                return response

        setattr(wrapped, _WRAPPED_ATTR, _WRAPPED_MARKER)
        completions.create = wrapped
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to wrap OpenAI client", exc_info=True)
    return client
