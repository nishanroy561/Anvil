"""Google Gemini client instrumentation for Anvil.

The Google GenAI package is optional; this module uses only the client's
duck-typed API so importing it does not require ``google-genai``.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from ._tracer import current_trace, span

log = logging.getLogger("anvil_sdk")


def _argument(args: tuple, kwargs: dict, name: str, position: int) -> Any:
    if name in kwargs:
        return kwargs[name]
    return args[position] if len(args) > position else None


def _record(model: Any, contents: Any, response: Any) -> None:
    model_name = model if isinstance(model, str) else None
    usage = getattr(response, "usage_metadata", None)

    with span(
        model_name or "gemini.generate_content",
        type="llm",
        input=contents,
        attributes={"model": model_name} if model_name else None,
    ) as active:
        active.output = getattr(response, "text", None)
        if usage is not None:
            active.tokens_in = getattr(usage, "prompt_token_count", None)
            active.tokens_out = getattr(usage, "candidates_token_count", None)

        trace = current_trace()
        if trace is not None and trace.model is None and model_name:
            trace.model = model_name


def _record_safely(model: Any, contents: Any, response: Any) -> None:
    try:
        _record(model, contents, response)
    except Exception:  # noqa: BLE001 - instrumentation must not affect host code
        log.debug("anvil: Gemini instrumentation failed", exc_info=True)


class _ModelsProxy:
    def __init__(self, models: Any) -> None:
        self._models = models

    def __getattr__(self, name: str) -> Any:
        return getattr(self._models, name)

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        model = _argument(args, kwargs, "model", 0)
        contents = _argument(args, kwargs, "contents", 1)
        response = self._models.generate_content(*args, **kwargs)
        try:
            if inspect.isawaitable(response):

                async def await_and_record() -> Any:
                    result = await response
                    _record_safely(model, contents, result)
                    return result

                return await_and_record()
        except Exception:  # noqa: BLE001 - instrumentation must not affect host code
            log.debug("anvil: Gemini instrumentation failed", exc_info=True)
            return response

        _record_safely(model, contents, response)
        return response


class _ClientProxy:
    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._client, name)
        if name == "models":
            return _ModelsProxy(value)
        if name == "aio":
            return _ClientProxy(value)
        return value


def wrap_gemini(client: Any) -> Any:
    """Return a delegating Gemini client that records ``generate_content`` calls.

    The returned client supports both ``client.models.generate_content(...)``
    and the async ``client.aio.models.generate_content(...)`` API. Provider
    results are returned unchanged.
    """
    return _ClientProxy(client)
