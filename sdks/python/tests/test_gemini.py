import asyncio
from types import SimpleNamespace

import anvil_sdk as anvil
import anvil_sdk.gemini as gemini
import pytest
from anvil_sdk.gemini import wrap_gemini


class FakeModels:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def generate_content(self, model, contents):
        assert anvil.current_span() is not None
        self.calls.append((model, contents))
        return self.response


def queued(client) -> list:
    return list(client._queue)


def test_generate_content_records_model_prompt_output_and_usage(client, validate_batch):
    response = SimpleNamespace(
        text="Hello from Gemini",
        usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=4),
    )
    response_before = vars(response).copy()
    models = FakeModels(response)
    wrapped = wrap_gemini(SimpleNamespace(models=models))

    with anvil.trace("question"):
        result = wrapped.models.generate_content("gemini-test", "Say hello")

    assert result is response
    assert vars(response) == response_before
    assert models.calls == [("gemini-test", "Say hello")]
    batch = queued(client)
    validate_batch(batch)
    trace = batch[0]
    span = trace["spans"][0]
    assert trace["model"] == "gemini-test"
    assert span["type"] == "llm"
    assert span["attributes"]["model"] == "gemini-test"
    assert span["input"] == "Say hello"
    assert span["output"] == "Hello from Gemini"
    assert (span["tokens_in"], span["tokens_out"]) == (12, 4)


def test_generate_content_supports_keyword_arguments(client):
    response = SimpleNamespace(
        text="A",
        usage_metadata=SimpleNamespace(prompt_token_count=1, candidates_token_count=1),
    )
    models = FakeModels(response)
    wrapped = wrap_gemini(SimpleNamespace(models=models))

    wrapped.models.generate_content(model="gemini-test", contents={"parts": ["prompt"]})

    span = queued(client)[0]["spans"][0]
    assert span["input"] == {"parts": ["prompt"]}
    assert span["attributes"]["model"] == "gemini-test"


def test_aio_generate_content_is_traced_and_returns_original_response(client):
    response = SimpleNamespace(
        text="async answer",
        usage_metadata=SimpleNamespace(prompt_token_count=8, candidates_token_count=3),
    )

    class AsyncModels:
        async def generate_content(self, model, contents):
            assert anvil.current_span() is not None
            self.call = (model, contents)
            return response

    models = AsyncModels()
    wrapped = wrap_gemini(SimpleNamespace(aio=SimpleNamespace(models=models)))

    async def call():
        return await wrapped.aio.models.generate_content("gemini-async", "question")

    assert asyncio.run(call()) is response
    assert models.call == ("gemini-async", "question")
    span = queued(client)[0]["spans"][0]
    assert span["input"] == "question"
    assert span["output"] == "async answer"
    assert (span["tokens_in"], span["tokens_out"]) == (8, 3)


def test_instrumentation_failure_does_not_change_provider_response(monkeypatch):
    response = SimpleNamespace(text="still works")
    wrapped = wrap_gemini(SimpleNamespace(models=FakeModels(response)))

    def fail(model, contents, response):
        raise RuntimeError(f"instrumentation bug: {model}, {contents}, {response}")

    monkeypatch.setattr(gemini, "_record", fail)

    assert wrapped.models.generate_content("model", "prompt") is response


def test_provider_exceptions_still_propagate_and_record_error_span(client, validate_batch):
    class FailingModels:
        def generate_content(self, model, contents):
            raise RuntimeError(f"provider error for {model}: {contents}")

    wrapped = wrap_gemini(SimpleNamespace(models=FailingModels()))

    with pytest.raises(RuntimeError, match="provider error"):
        wrapped.models.generate_content("model", "prompt")

    batch = queued(client)
    validate_batch(batch)
    assert len(batch) == 1
    assert batch[0]["spans"][0]["status"] == "error"


