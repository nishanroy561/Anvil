from types import SimpleNamespace

import anvil_sdk as anvil
import anvil_sdk.anthropic as anthropic_mod
import pytest
from anvil_sdk._tracer import current_span, current_trace
from anvil_sdk.anthropic import wrap_anthropic


def test_standalone_anthropic_trace(client, validate_batch):
    response = SimpleNamespace(
        model="claude-test",
        content=[SimpleNamespace(type="text", text="Hello!")],
        usage=SimpleNamespace(input_tokens=12, output_tokens=5),
    )
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    messages = [{"role": "user", "content": "Hi"}]

    assert wrap_anthropic(fake) is fake
    result = fake.messages.create(model="claude-test", messages=messages)
    assert result is response
    assert len(calls) == 1

    batch = list(client._queue)
    validate_batch(batch)
    assert len(batch) == 1
    span = batch[0]["spans"][0]
    assert span["type"] == "llm"
    assert span["attributes"]["model"] == "claude-test"
    assert span["input"] == {"messages": messages}
    assert span["output"] == "Hello!"
    assert (span["tokens_in"], span["tokens_out"]) == (12, 5)


def test_provider_call_is_nested_in_active_span(client, validate_batch):
    response = SimpleNamespace(content=[], usage=None)

    def create(**kwargs):
        active = current_span()
        assert active is not None
        assert active.name == "anthropic.messages.create"
        return response

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    with anvil.trace("request"), anvil.span("parent") as parent:
        assert wrap_anthropic(fake).messages.create(model="claude-test") is response
        assert current_span() is parent

    batch = list(client._queue)
    validate_batch(batch)
    parent, child = batch[0]["spans"]
    assert child["parent_span_id"] == parent["id"]
    assert current_span() is None
    assert current_trace() is None


def test_provider_error_is_recorded_and_propagated(client, validate_batch):
    failure = RuntimeError("provider failed")
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise failure

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    with pytest.raises(RuntimeError) as caught:
        wrap_anthropic(fake).messages.create(model="claude-test")

    assert caught.value is failure
    assert len(calls) == 1
    batch = list(client._queue)
    validate_batch(batch)
    assert batch[0]["spans"][0]["status"] == "error"
    assert current_span() is None
    assert current_trace() is None


def test_instrumentation_failure_never_retries_call(client, monkeypatch):
    response = object()
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response

    def broken_span(*args, **kwargs):
        raise RuntimeError("telemetry unavailable")

    monkeypatch.setattr(anthropic_mod, "span", broken_span)
    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    assert wrap_anthropic(fake).messages.create(model="claude-test") is response
    assert len(calls) == 1
    assert not client._queue


def test_wrap_is_idempotent_and_streams_pass_through(client):
    stream = iter(["first", "second"])
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return stream

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    wrap_anthropic(fake)
    first_wrapper = fake.messages.create
    wrap_anthropic(fake)
    assert fake.messages.create is first_wrapper
    assert fake.messages.create(stream=True) is stream
    assert len(calls) == 1
    assert not client._queue
    assert list(stream) == ["first", "second"]


def test_async_client_is_unchanged(client):
    import asyncio

    response = object()

    async def create(**kwargs):
        return response

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    assert wrap_anthropic(fake) is fake
    assert fake.messages.create is create
    assert asyncio.run(fake.messages.create(model="claude-test")) is response
    assert not client._queue


def test_wrap_only_changes_selected_client(client):
    response = object()

    def create(**kwargs):
        return response

    selected = SimpleNamespace(messages=SimpleNamespace(create=create))
    untouched = SimpleNamespace(messages=SimpleNamespace(create=create))

    wrap_anthropic(selected)
    assert selected.messages.create is not create
    assert untouched.messages.create is create
    assert untouched.messages.create() is response
    assert not client._queue


def test_optional_dependency_import():
    import subprocess
    import sys

    script = (
        "import sys; sys.modules['anthropic'] = None; "
        "import anvil_sdk; "
        "from anvil_sdk.anthropic import wrap_anthropic; "
        "assert callable(wrap_anthropic)"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_mixed_content_and_one_shot_messages(client, validate_batch):
    response = SimpleNamespace(
        model="claude-served",
        content=[
            SimpleNamespace(type="text", text="Hello "),
            SimpleNamespace(type="tool_use", name="example"),
            SimpleNamespace(type="text", text="world"),
        ],
        usage=SimpleNamespace(input_tokens=0, output_tokens=8),
    )
    seen = []

    def create(**kwargs):
        seen.extend(kwargs["messages"])
        return response

    original_messages = [{"role": "user", "content": "hello"}]
    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    result = wrap_anthropic(fake).messages.create(
        model="claude-requested", messages=iter(original_messages)
    )
    assert result is response
    assert seen == original_messages

    batch = list(client._queue)
    validate_batch(batch)
    span = batch[0]["spans"][0]
    assert span["output"] == "Hello world"
    assert span["attributes"]["model"] == "claude-served"
    assert (span["tokens_in"], span["tokens_out"]) == (0, 8)


def test_redaction_does_not_mutate_caller_messages(client, validate_batch):
    def redact(obj):
        if isinstance(obj.input, dict):
            for message in obj.input.get("messages", []):
                message["content"] = "[redacted]"
        return obj

    client.redact = redact
    messages = [{"role": "user", "content": "dummy-sensitive-value"}]
    response = SimpleNamespace(content=[], usage=None)
    fake = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response))
    result = wrap_anthropic(fake).messages.create(model="claude-test", messages=messages)
    assert result is response
    assert messages[0]["content"] == "dummy-sensitive-value"

    batch = list(client._queue)
    validate_batch(batch)
    assert "dummy-sensitive-value" not in str(batch)
    assert batch[0]["spans"][0]["input"]["messages"][0]["content"] == "[redacted]"


@pytest.mark.parametrize("provider_fails", [False, True])
def test_cleanup_failure_preserves_provider_outcome(client, monkeypatch, provider_fails):
    response = object()
    error = ValueError("provider failed")
    calls = []

    def broken_end(*args, **kwargs):
        raise RuntimeError("span cleanup failed")

    def create(**kwargs):
        calls.append(kwargs)
        if provider_fails:
            raise error
        return response

    monkeypatch.setattr("anvil_sdk._wire.Span.end", broken_end)
    fake = wrap_anthropic(SimpleNamespace(messages=SimpleNamespace(create=create)))

    if provider_fails:
        with pytest.raises(ValueError) as caught:
            fake.messages.create(model="claude-test")
        assert caught.value is error
    else:
        assert fake.messages.create(model="claude-test") is response

    assert len(calls) == 1
    assert current_trace() is None
    assert current_span() is None


def test_recording_failure_preserves_response(client, monkeypatch):
    response = object()
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response

    def broken_recording(*args, **kwargs):
        raise RuntimeError("metadata capture failed")

    monkeypatch.setattr(anthropic_mod, "_record_response", broken_recording)
    fake = wrap_anthropic(SimpleNamespace(messages=SimpleNamespace(create=create)))
    assert fake.messages.create(model="claude-test") is response
    assert len(calls) == 1
    assert current_trace() is None
    assert current_span() is None
