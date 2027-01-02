"""Record a streamed LLM response while handing each chunk straight to the caller.

A stream is consumed after the call that created it returns, possibly after the
surrounding trace has ended. So the span is attached to its trace up front and
completed later, without ever touching the tracing context variables.

Per ADR-0013 recording failures are swallowed; provider errors pass through.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, NamedTuple

from ._tracer import _describe, current_span, current_trace
from ._wire import Span, Trace

log = logging.getLogger("anvil_sdk")


class Delta(NamedTuple):
    """What one chunk contributes. `started` marks the first real token."""

    text: str | None = None
    started: bool = False
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None


def clean_tokens(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class StreamSpan:
    def __init__(
        self, name: str, extract: Callable[[Any], Delta], input: Any, model: str | None
    ) -> None:
        self._extract = extract
        self._parts: list[str] = []
        self._done = False
        parent = current_span()
        owner = current_trace()
        self._implicit = owner is None
        self._trace = owner if owner is not None else Trace(name=name, input=input, model=model)
        # Only replace the trace's model if this call is what set it.
        self._owns_model = owner is None or owner.model is None
        if owner is not None and owner.model is None:
            owner.model = model
        self._span = Span(
            name=name,
            type="llm",
            input=input,
            attributes={"model": model} if model else {},
            parent_span_id=parent.id if parent and owner is not None else None,
        )
        self._trace.spans.append(self._span)
        self._start = time.perf_counter()

    def chunk(self, chunk: Any) -> None:
        if self._done:
            return
        try:
            delta = self._extract(chunk)
            if delta.started and "ttft_ms" not in self._span.attributes:
                elapsed = (time.perf_counter() - self._start) * 1000
                self._span.attributes["ttft_ms"] = round(elapsed, 3)
            if delta.text:
                self._parts.append(delta.text)
            if delta.model:
                self._span.attributes["model"] = delta.model
                if self._owns_model:
                    self._trace.model = delta.model
            if delta.tokens_in is not None:
                self._span.tokens_in = delta.tokens_in
            if delta.tokens_out is not None:
                self._span.tokens_out = delta.tokens_out
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to read stream chunk", exc_info=True)

    def finish(self, error: BaseException | None = None, *, completed: bool = False) -> None:
        if self._done:
            return
        self._done = True
        try:
            output = "".join(self._parts) if self._parts else None
            self._span.attributes["stream_completed"] = completed
            self._span.end(output=output, error=None if error is None else _describe(error))
            if self._implicit:
                self._trace.output = output
                if error is not None:
                    self._trace.metadata.setdefault("error", _describe(error))
                self._trace.end(status="ok" if error is None else "error")
            elif self._trace.ended_at is None:
                return  # the open trace will carry this span when it is submitted
            self._submit()
        except Exception:  # noqa: BLE001
            log.debug("anvil: failed to record stream", exc_info=True)

    def discard(self) -> None:
        """The call did not return a stream after all: record nothing."""
        self._done = True
        if self._span in self._trace.spans:
            self._trace.spans.remove(self._span)

    def _submit(self) -> None:
        # Re-sending an already submitted trace is safe: ingestion merges by id
        # and fills in spans that were stored while still open.
        from . import get_client

        # A redact hook may have swapped our open span for a copy on first send.
        spans = self._trace.spans
        for index, sent in enumerate(spans):
            if sent.id == self._span.id:
                spans[index] = self._span
        resend = getattr(self._trace, "_resend", None)
        if resend is not None:
            resend(self._trace)
        elif (client := get_client()) is not None:
            client.submit(self._trace)


class TracedStream:
    def __init__(self, stream: Any, recorder: StreamSpan) -> None:
        self._stream = stream
        self._recorder = recorder
        self._iterator: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def __next__(self) -> Any:
        try:
            if self._iterator is None:
                self._iterator = iter(self._stream)
            chunk = next(self._iterator)
        except StopIteration:
            self._recorder.finish(completed=True)
            raise
        except BaseException as exc:
            self._recorder.finish(exc)
            raise
        self._recorder.chunk(chunk)
        return chunk

    def __iter__(self) -> Any:
        # A generator, so that `break` closes it (and the span) straight away.
        try:
            while True:
                try:
                    chunk = self.__next__()
                except StopIteration:
                    return
                yield chunk
        finally:
            self._recorder.finish()

    def __enter__(self) -> TracedStream:
        enter = getattr(self._stream, "__enter__", None)
        if enter is not None:
            enter()
        return self

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> Any:
        leave = getattr(self._stream, "__exit__", None)
        try:
            result = leave(exc_type, exc, tb) if leave is not None else None
        except BaseException as cleanup:
            self._recorder.finish(exc or cleanup)
            raise
        self._recorder.finish(exc)
        return result

    def close(self) -> None:
        try:
            close = getattr(self._stream, "close", None)
            if close is not None:
                close()
        except BaseException as exc:
            self._recorder.finish(exc)
            raise
        self._recorder.finish()


class TracedAsyncStream:
    def __init__(self, stream: Any, recorder: StreamSpan) -> None:
        self._stream = stream
        self._recorder = recorder
        self._iterator: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    async def __anext__(self) -> Any:
        try:
            if self._iterator is None:
                self._iterator = self._stream.__aiter__()
            chunk = await self._iterator.__anext__()
        except StopAsyncIteration:
            self._recorder.finish(completed=True)
            raise
        except BaseException as exc:
            self._recorder.finish(exc)
            raise
        self._recorder.chunk(chunk)
        return chunk

    async def __aiter__(self) -> Any:
        try:
            while True:
                try:
                    chunk = await self.__anext__()
                except StopAsyncIteration:
                    return
                yield chunk
        finally:
            self._recorder.finish()

    async def __aenter__(self) -> TracedAsyncStream:
        enter = getattr(self._stream, "__aenter__", None)
        if enter is not None:
            await enter()
        return self

    async def __aexit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> Any:
        leave = getattr(self._stream, "__aexit__", None)
        try:
            result = await leave(exc_type, exc, tb) if leave is not None else None
        except BaseException as cleanup:
            self._recorder.finish(exc or cleanup)
            raise
        self._recorder.finish(exc)
        return result

    async def close(self) -> None:
        try:
            close = getattr(self._stream, "close", None) or getattr(self._stream, "aclose", None)
            if close is not None:
                await close()
        except BaseException as exc:
            self._recorder.finish(exc)
            raise
        self._recorder.finish()

    aclose = close
