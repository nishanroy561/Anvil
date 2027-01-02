"""Google Gemini client instrumentation for Anvil.

The Google GenAI package is optional; this module uses only the client's
duck-typed API so importing it does not require ``google-genai``.
"""

from __future__ import annotations

import inspect
import logging
import math
from typing import Any

from ._stream import Delta, StreamSpan, TracedAsyncStream, TracedStream, clean_tokens
from ._tracer import current_trace, span

log = logging.getLogger("anvil_sdk")


def _argument(args: tuple, kwargs: dict, name: str, position: int) -> Any:
    if name in kwargs:
        return kwargs[name]
    return args[position] if len(args) > position else None


def _span_context(model: Any, contents: Any) -> tuple[str | None, Any]:
    model_name = model if isinstance(model, str) else None
    context = span(
        model_name or "gemini.generate_content",
        type="llm",
        input=contents,
        attributes={"model": model_name} if model_name else None,
    )
    return model_name, context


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


def _gemini_confidence(response: Any) -> dict[str, float] | None:
    try:
        candidates = getattr(response, "candidates", None)
        if not candidates:
            return None
        candidate = candidates[0]
        if candidate is None:
            return None
        return _confidence_payload(getattr(candidate, "avg_logprobs", None))
    except Exception:  # noqa: BLE001
        log.debug("anvil: failed to extract Gemini logprobs", exc_info=True)
        return None


def _record(active: Any, model: Any, response: Any) -> None:
    confidence = _gemini_confidence(response)
    if confidence is not None:
        active.attributes["llm.confidence"] = confidence

    model_name = model if isinstance(model, str) else None
    usage = getattr(response, "usage_metadata", None)
    active.output = getattr(response, "text", None)
    if usage is not None:
        active.tokens_in = getattr(usage, "prompt_token_count", None)
        active.tokens_out = getattr(usage, "candidates_token_count", None)

    trace = current_trace()
    if trace is not None and trace.model is None and model_name:
        trace.model = model_name


def _record_safely(active: Any, model: Any, response: Any) -> None:
    try:
        _record(active, model, response)
    except Exception:  # noqa: BLE001 - instrumentation must not affect host code
        log.debug("anvil: Gemini instrumentation failed", exc_info=True)


def _stream_delta(chunk: Any) -> Delta:
    try:
        text = getattr(chunk, "text", None)
    except ValueError:  # some google-genai versions raise on non-text parts
        text = None
    text = text if isinstance(text, str) else None
    # Usage on Gemini chunks is cumulative, so the latest value wins.
    usage = getattr(chunk, "usage_metadata", None)
    return Delta(
        text=text,
        started=bool(text or getattr(chunk, "function_calls", None)),
        tokens_in=clean_tokens(getattr(usage, "prompt_token_count", None)),
        tokens_out=clean_tokens(getattr(usage, "candidates_token_count", None)),
    )


def _start_stream(model: Any, contents: Any) -> StreamSpan | None:
    try:
        model_name = model if isinstance(model, str) else None
        if isinstance(contents, list):
            contents = list(contents)  # the caller may append the reply to it
        name = model_name or "gemini.generate_content_stream"
        return StreamSpan(name, _stream_delta, contents, model_name)
    except Exception:  # noqa: BLE001 - instrumentation must not affect host code
        log.debug("anvil: Gemini instrumentation failed", exc_info=True)
        return None


class _ModelsProxy:
    def __init__(self, models: Any, is_async: bool = False) -> None:
        self._models = models
        self._is_async = is_async

    def __getattr__(self, name: str) -> Any:
        return getattr(self._models, name)

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        model = _argument(args, kwargs, "model", 0)
        contents = _argument(args, kwargs, "contents", 1)
        generate_content = self._models.generate_content

        if self._is_async or inspect.iscoroutinefunction(generate_content):
            async def await_and_record() -> Any:
                model_name, context = _span_context(model, contents)
                with context as active:
                    response = await generate_content(*args, **kwargs)
                    _record_safely(active, model_name, response)
                    return response

            return await_and_record()

        model_name, context = _span_context(model, contents)
        with context as active:
            response = generate_content(*args, **kwargs)
            _record_safely(active, model_name, response)
            return response


    def generate_content_stream(self, *args: Any, **kwargs: Any) -> Any:
        model = _argument(args, kwargs, "model", 0)
        contents = _argument(args, kwargs, "contents", 1)
        generate_stream = self._models.generate_content_stream

        if self._is_async or inspect.iscoroutinefunction(generate_stream):

            async def await_stream() -> Any:
                recorder = _start_stream(model, contents)
                try:
                    stream = await generate_stream(*args, **kwargs)
                except BaseException as exc:
                    if recorder is not None:
                        recorder.finish(exc)
                    raise
                return stream if recorder is None else TracedAsyncStream(stream, recorder)

            return await_stream()

        recorder = _start_stream(model, contents)
        try:
            stream = generate_stream(*args, **kwargs)
        except BaseException as exc:
            if recorder is not None:
                recorder.finish(exc)
            raise
        return stream if recorder is None else TracedStream(stream, recorder)


class _ClientProxy:
    def __init__(self, client: Any, is_async: bool = False) -> None:
        self._client = client
        self._is_async = is_async

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._client, name)
        if name == "models":
            return _ModelsProxy(value, is_async=self._is_async)
        if name == "aio":
            return _ClientProxy(value, is_async=True)
        return value


def wrap_gemini(client: Any) -> Any:
    """Return a delegating Gemini client that records generation calls.

    Covers ``generate_content`` and ``generate_content_stream`` on both
    ``client.models`` and ``client.aio.models``. Non-streaming results are
    returned unchanged; streams are wrapped and yield the provider's chunks.
    """
    return _ClientProxy(client)
