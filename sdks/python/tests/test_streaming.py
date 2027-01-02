"""Streaming instrumentation for `wrap_openai` and `wrap_gemini`. Keyless fakes."""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace as NS

import anvil_sdk as anvil
import pytest
from anvil_sdk.gemini import wrap_gemini
from anvil_sdk.openai import wrap_openai


def chunk(text=None, usage=None):
    choices = [] if usage else [NS(index=0, delta=NS(content=text))]
    return NS(model="gpt-test", choices=choices, usage=usage)


USAGE = NS(prompt_tokens=7, completion_tokens=2)
CHUNKS = [chunk(""), chunk("Hel"), chunk("lo"), chunk(usage=USAGE)]


class FakeStream:
    def __init__(self, chunks, error=None):
        self.pulled = 0
        self.closed = False
        self._chunks, self._error = chunks, error

    def __iter__(self):
        for item in self._chunks:
            self.pulled += 1
            yield item
        if self._error:
            raise self._error

    async def __aiter__(self):
        for item in self:
            yield item

    def close(self):
        self.closed = True


class SyncOnly:
    def __init__(self, stream):
        self._stream = stream
        self.close = stream.close

    def __iter__(self):
        return iter(self._stream)


def openai_client(result):
    def create(**kwargs):
        if isinstance(result, BaseException):
            raise result
        return result

    return wrap_openai(NS(chat=NS(completions=NS(create=create))))


def call(client):
    return client.chat.completions.create(model="m", messages=[{"q": 1}], stream=True)


def only_trace(client, validate_batch):
    batch = list(client._queue)
    assert len(batch) == 1
    validate_batch(batch)
    return batch[0]


def test_chunks_pass_through_one_at_a_time_and_are_assembled(client, validate_batch):
    source = FakeStream(CHUNKS)
    stream = call(openai_client(SyncOnly(source)))

    received = []
    for item in stream:
        received.append(item)
        assert source.pulled == len(received), "must not read ahead of the caller"

    assert received == CHUNKS
    trace = only_trace(client, validate_batch)
    span = trace["spans"][0]
    assert (trace["status"], trace["output"], trace["model"]) == ("ok", "Hello", "gpt-test")
    assert (span["output"], span["tokens_in"], span["tokens_out"]) == ("Hello", 7, 2)
    assert span["attributes"]["ttft_ms"] >= 0
    assert span["attributes"]["stream_completed"] is True


def test_breaking_early_closes_the_span(client, validate_batch):
    for item in call(openai_client(SyncOnly(FakeStream(CHUNKS)))):
        if item.choices[0].delta.content == "Hel":
            break

    span = only_trace(client, validate_batch)["spans"][0]
    assert (span["status"], span["output"]) == ("ok", "Hel")
    assert span["attributes"]["stream_completed"] is False


def test_context_manager_closes_the_provider_stream(client, validate_batch):
    source = FakeStream(CHUNKS)
    with call(openai_client(SyncOnly(source))) as stream:
        next(stream)
        stream.close()

    assert source.closed
    assert only_trace(client, validate_batch)["spans"][0]["status"] == "ok"


@pytest.mark.parametrize("fails_on_create", [False, True])
def test_provider_errors_propagate_and_mark_the_span(client, validate_batch, fails_on_create):
    boom = RuntimeError("boom")
    result = boom if fails_on_create else SyncOnly(FakeStream(CHUNKS[:2], boom))

    with pytest.raises(RuntimeError) as caught:
        list(call(openai_client(result)))

    assert caught.value is boom
    trace = only_trace(client, validate_batch)
    assert (trace["status"], trace["spans"][0]["status"]) == ("error", "error")
    assert "boom" in trace["spans"][0]["error"]


def test_stream_inside_a_trace_nests_and_leaves_the_context_alone(client, validate_batch):
    with anvil.trace("ask"), anvil.span("generate") as parent:
        stream = call(openai_client(SyncOnly(FakeStream(CHUNKS))))
        assert anvil.current_span() is parent
        list(stream)

    spans = only_trace(client, validate_batch)["spans"]
    assert spans[1]["parent_span_id"] == spans[0]["id"]
    assert spans[1]["output"] == "Hello"


def test_stream_consumed_after_its_trace_resends_the_finished_span(client, validate_batch):
    with anvil.trace("ask"):
        stream = call(openai_client(SyncOnly(FakeStream(CHUNKS))))

    list(stream)

    first, second = list(client._queue)
    validate_batch([first, second])
    assert first["id"] == second["id"]
    assert first["spans"][0]["id"] == second["spans"][0]["id"]
    assert (first["spans"][0]["ended_at"], first["spans"][0]["status"]) == (None, "in_progress")
    assert second["spans"][0]["output"] == "Hello"


def test_a_broken_chunk_reader_does_not_affect_the_caller(client):
    class Hostile:
        @property
        def choices(self):
            raise ValueError("no")

    hostile = Hostile()

    assert list(call(openai_client(SyncOnly(FakeStream([hostile]))))) == [hostile]


def test_a_non_stream_result_is_returned_as_is(client):
    raw = NS(parse=lambda: None)

    assert call(openai_client(raw)) is raw
    assert list(client._queue) == []


@pytest.mark.parametrize("stop_early", [False, True])
def test_async_openai_stream(client, validate_batch, stop_early):
    async def create(**kwargs):
        return FakeStream(CHUNKS)

    wrapped = wrap_openai(NS(chat=NS(completions=NS(create=create))))

    async def run():
        stream = await call(wrapped)
        async for item in stream:
            if stop_early and item.choices[0].delta.content == "Hel":
                break
        await asyncio.sleep(0.01)  # let the loop finalise an abandoned iterator

    asyncio.run(run())

    span = only_trace(client, validate_batch)["spans"][0]
    assert span["output"] == ("Hel" if stop_early else "Hello")
    assert span["attributes"]["stream_completed"] is not stop_early


def gemini_chunk(text, tokens_out):
    usage = NS(prompt_token_count=3, candidates_token_count=tokens_out)
    return NS(text=text, usage_metadata=usage)


GEMINI = [gemini_chunk("Hi ", 1), gemini_chunk("there", 4)]


@pytest.mark.parametrize("is_async", [False, True])
def test_gemini_stream(client, validate_batch, is_async):
    def sync_stream(model, contents):
        return iter(GEMINI)

    async def async_stream(model, contents):
        return FakeStream(GEMINI)

    models = NS(generate_content_stream=sync_stream)
    aio = NS(models=NS(generate_content_stream=async_stream))
    wrapped = wrap_gemini(NS(models=models, aio=aio))

    async def run():
        stream = await wrapped.aio.models.generate_content_stream("gemini-test", "hey")
        return [item async for item in stream]

    if is_async:
        received = asyncio.run(run())
    else:
        received = list(wrapped.models.generate_content_stream(model="gemini-test", contents="hey"))

    assert received == GEMINI
    span = only_trace(client, validate_batch)["spans"][0]
    assert (span["output"], span["tokens_in"], span["tokens_out"]) == ("Hi there", 3, 4)
    assert span["attributes"]["model"] == "gemini-test"
    assert "ttft_ms" in span["attributes"]


@pytest.mark.parametrize("how", ["close", "with"])
def test_a_failing_cleanup_marks_the_span_as_an_error(client, validate_batch, how):
    class BadClose(SyncOnly):
        def __init__(self):
            super().__init__(FakeStream(CHUNKS))

            def close():
                raise OSError("close failed")

            self.close = close

        def __exit__(self, *exc_info):
            self.close()

    stream = call(openai_client(BadClose()))

    with pytest.raises(OSError, match="close failed"):
        if how == "close":
            stream.close()
        else:
            with stream:
                pass

    assert only_trace(client, validate_batch)["spans"][0]["status"] == "error"


def test_late_stream_goes_to_the_client_that_sent_its_trace(client, monkeypatch):
    with anvil.trace("ask"):
        stream = call(openai_client(SyncOnly(FakeStream(CHUNKS))))
    monkeypatch.setattr(anvil, "get_client", lambda: None)

    list(stream)

    assert [t["spans"][0]["status"] for t in client._queue] == ["in_progress", "ok"]


def test_late_stream_survives_a_redact_hook_that_copies(client, monkeypatch):
    monkeypatch.setattr(client, "redact", copy.deepcopy)
    with anvil.trace("ask"):
        stream = call(openai_client(SyncOnly(FakeStream(CHUNKS))))

    list(stream)

    assert [t["spans"][0]["output"] for t in client._queue] == [None, "Hello"]


def test_refusal_chunks_are_recorded_as_output(client, validate_batch):
    delta = NS(content=None, refusal="I can't help with that")
    refusal = NS(model="gpt-test", choices=[NS(index=0, delta=delta)], usage=None)

    list(call(openai_client(SyncOnly(FakeStream([refusal])))))

    assert only_trace(client, validate_batch)["spans"][0]["output"] == delta.refusal


def test_gemini_chunk_whose_text_raises_keeps_the_other_fields(client, validate_batch):
    class FunctionCallChunk:
        function_calls = [NS(name="lookup")]
        usage_metadata = NS(prompt_token_count=3, candidates_token_count=1)

        @property
        def text(self):
            raise ValueError("non-text part")

    models = NS(generate_content_stream=lambda **_: iter([FunctionCallChunk()]))
    wrapped = wrap_gemini(NS(models=models))

    list(wrapped.models.generate_content_stream(model="gemini-test", contents="q"))

    span = only_trace(client, validate_batch)["spans"][0]
    assert (span["tokens_in"], span["tokens_out"]) == (3, 1)
    assert "ttft_ms" in span["attributes"]
