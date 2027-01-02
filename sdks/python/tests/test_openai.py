"""Tests for the optional OpenAI Python client instrumentation helper.

All tests run keyless using lightweight fakes with no `openai` package,
network access, or Docker required.
"""

from __future__ import annotations

import asyncio
import functools
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import anvil_sdk as anvil
import anvil_sdk.openai as openai_mod
import pytest
from anvil_sdk._client import AnvilClient
from anvil_sdk.openai import wrap_openai

_OMIT = object()


def queued(client) -> list[dict]:
    return list(client._queue)


def single_trace(client, validate_batch) -> dict:
    batch = queued(client)
    assert len(batch) == 1
    validate_batch(batch)
    return batch[0]


def make_response(
    content: str | None = "Hello there!",
    *,
    model: str | None = "test-model",
    prompt_tokens: int | None = 12,
    completion_tokens: int | None = 5,
    usage: object = _OMIT,
    choices: object = _OMIT,
) -> SimpleNamespace:
    ns = SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        if choices is _OMIT
        else choices,
    )
    if usage is _OMIT:
        ns.usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
    elif usage is not False:
        ns.usage = usage
    return ns


class FakeCompletions:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[tuple[tuple, dict]] = []

    def create(self, *args, **kwargs):
        """Create a chat completion."""
        self.calls.append((args, kwargs))
        return self._handler(*args, **kwargs)


class FakeOpenAI:
    def __init__(self, handler):
        self.chat = SimpleNamespace(completions=FakeCompletions(handler))


def _raise(exc: BaseException):
    def handler(*args, **kwargs):
        raise exc

    return handler


def test_standalone_request_emits_valid_llm_trace(client, validate_batch):
    raw_response = make_response(
        "Hello there!", model="test-model", prompt_tokens=12, completion_tokens=5
    )
    raw_client = FakeOpenAI(lambda *args, **kwargs: raw_response)
    original_doc = raw_client.chat.completions.create.__doc__
    original_name = raw_client.chat.completions.create.__name__

    wrapped = wrap_openai(raw_client)
    assert wrapped is raw_client
    assert wrapped.chat.completions.create.__name__ == original_name
    assert wrapped.chat.completions.create.__doc__ == original_doc

    messages = [{"role": "user", "content": "Hello"}]
    result = wrapped.chat.completions.create(model="test-model", messages=messages, temperature=0.3)

    assert result is raw_response
    assert raw_client.chat.completions.calls == [
        ((), {"model": "test-model", "messages": messages, "temperature": 0.3})
    ]

    trace = single_trace(client, validate_batch)
    assert trace["status"] == "ok"
    assert trace["model"] == "test-model"
    assert trace["output"] == "Hello there!"
    span = trace["spans"][0]
    assert len(trace["spans"]) == 1
    assert span["name"] == "openai.chat.completions.create"
    assert span["type"] == "llm"
    assert span["status"] == "ok"
    assert span["input"] == messages
    assert span["output"] == "Hello there!"
    assert span["attributes"]["model"] == "test-model"
    assert (span["tokens_in"], span["tokens_out"]) == (12, 5)


@pytest.mark.parametrize(
    ("req_model", "resp_model", "expected"),
    [
        ("requested-alias", "served-model-v2", "served-model-v2"),
        ("requested-only", None, "requested-only"),
        (None, None, None),
    ],
)
def test_model_precedence_and_fallback(client, validate_batch, req_model, resp_model, expected):
    fake = wrap_openai(FakeOpenAI(lambda **_: make_response("hi", model=resp_model)))
    kwargs = {"messages": [{"role": "user", "content": "hi"}]}
    if req_model is not None:
        kwargs["model"] = req_model
    fake.chat.completions.create(**kwargs)

    trace = single_trace(client, validate_batch)
    assert trace["model"] == expected
    assert trace["spans"][0]["attributes"].get("model") == expected


def test_sequential_calls_keep_first_model_on_trace(client, validate_batch):
    responses = iter([make_response("first", model="m1"), make_response("second", model="m2")])
    fake = wrap_openai(FakeOpenAI(lambda **_: next(responses)))

    with anvil.trace("multi"):
        fake.chat.completions.create(model="req-1", messages=[{"role": "user", "content": "1"}])
        fake.chat.completions.create(model="req-2", messages=[{"role": "user", "content": "2"}])

    trace = single_trace(client, validate_batch)
    assert trace["model"] == "m1"
    assert [s["attributes"]["model"] for s in trace["spans"]] == ["m1", "m2"]


@pytest.mark.parametrize(
    ("usage", "expected_in", "expected_out"),
    [
        (False, None, None),
        (None, None, None),
        (SimpleNamespace(completion_tokens=4), None, 4),
        (SimpleNamespace(prompt_tokens=9), 9, None),
        (SimpleNamespace(prompt_tokens=None, completion_tokens=None), None, None),
        (SimpleNamespace(prompt_tokens=0, completion_tokens=0), 0, 0),
        (SimpleNamespace(prompt_tokens=True, completion_tokens=-1), None, None),
    ],
)
def test_token_usage_extraction(client, validate_batch, usage, expected_in, expected_out):
    raw_response = make_response("ok", model="m", usage=usage)
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert (
        fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "x"}])
        is raw_response
    )
    span = single_trace(client, validate_batch)["spans"][0]
    assert span["output"] == "ok"
    assert (span["tokens_in"], span["tokens_out"]) == (expected_in, expected_out)


def test_nested_tracing_preserves_parent_and_trace_model(client, validate_batch):
    raw_response = make_response(
        "generated", model="gpt-served", prompt_tokens=3, completion_tokens=2
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    with anvil.trace("answer_question", model="existing-model") as outer_trace:
        with anvil.span("generate_answer") as parent_span:
            result = fake.chat.completions.create(
                model="gpt-req", messages=[{"role": "user", "content": "q"}]
            )
            assert result is raw_response
            assert anvil.current_span() is parent_span
            assert anvil.current_trace() is outer_trace
            assert queued(client) == []
        outer_trace.output = "caller-output"

    trace = single_trace(client, validate_batch)
    assert (trace["name"], trace["model"], trace["output"]) == (
        "answer_question",
        "existing-model",
        "caller-output",
    )
    spans = {s["name"]: s for s in trace["spans"]}
    assert (
        spans["openai.chat.completions.create"]["parent_span_id"] == spans["generate_answer"]["id"]
    )
    assert spans["openai.chat.completions.create"]["attributes"]["model"] == "gpt-served"
    assert anvil.current_trace() is None
    assert anvil.current_span() is None


def test_repeated_wrapping_is_idempotent(client, validate_batch):
    fake = FakeOpenAI(lambda **_: make_response("once"))
    assert wrap_openai(wrap_openai(wrap_openai(fake))) is fake
    fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])

    assert len(fake.chat.completions.calls) == 1
    assert len(single_trace(client, validate_batch)["spans"]) == 1


def test_repeated_wrapping_handles_magicmock(client, validate_batch):
    mock_client = MagicMock()
    mock_resp = make_response("mocked", model="mock-model", prompt_tokens=1, completion_tokens=2)
    mock_create = mock_client.chat.completions.create
    mock_create.return_value = mock_resp

    assert wrap_openai(wrap_openai(wrap_openai(mock_client))) is mock_client
    assert (
        mock_client.chat.completions.create(
            model="mock-model", messages=[{"role": "user", "content": "hi"}]
        )
        is mock_resp
    )
    assert mock_create.call_count == 1
    assert len(single_trace(client, validate_batch)["spans"]) == 1


def test_wrapping_is_isolated_to_target_client_instance(client):
    c1 = FakeOpenAI(lambda **_: make_response("one"))
    c2 = FakeOpenAI(lambda **_: make_response("two"))

    wrap_openai(c1)
    c1.chat.completions.create(model="m", messages=[{"role": "user", "content": "1"}])
    c2.chat.completions.create(model="m", messages=[{"role": "user", "content": "2"}])

    assert len(queued(client)) == 1
    assert queued(client)[0]["output"] == "one"


class _ReadOnlyCompletions:
    __slots__ = ()

    def create(self, *args, **kwargs):
        return "ok"


@pytest.mark.parametrize(
    "obj",
    [
        None,
        object(),
        SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create="nope"))),
        SimpleNamespace(chat=SimpleNamespace(completions=_ReadOnlyCompletions())),
    ],
)
def test_unsupported_clients_return_unchanged(obj):
    assert wrap_openai(obj) is obj


def test_provider_exception_propagates_and_marks_standalone_error(client, validate_batch):
    err = RuntimeError("provider timeout")
    fake = wrap_openai(FakeOpenAI(_raise(err)))

    with pytest.raises(RuntimeError) as exc_info:
        fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "boom"}])

    assert exc_info.value is err
    assert len(fake.chat.completions.calls) == 1
    assert anvil.current_trace() is None
    assert anvil.current_span() is None

    trace = single_trace(client, validate_batch)
    assert trace["status"] == "error"
    assert trace["model"] == "m"
    assert "RuntimeError: provider timeout" in trace["metadata"]["error"]
    assert trace["spans"][0]["status"] == "error"


def test_caught_provider_exception_does_not_fail_outer_trace(client, validate_batch):
    err = RuntimeError("transient")
    fake = wrap_openai(FakeOpenAI(_raise(err)))

    with anvil.trace("outer") as outer:
        with pytest.raises(RuntimeError) as exc_info:
            fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "boom"}])
        assert exc_info.value is err
        outer.output = "recovered"

    trace = single_trace(client, validate_batch)
    assert trace["status"] == "ok"
    assert trace["output"] == "recovered"
    assert trace["spans"][0]["status"] == "error"


def test_response_extraction_failure_returns_original_response(client, validate_batch):
    class ExplodingResponse:
        @property
        def model(self):
            raise RuntimeError("bad model")

        @property
        def choices(self):
            raise RuntimeError("bad choices")

        @property
        def usage(self):
            raise RuntimeError("bad usage")

    raw_response = ExplodingResponse()
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert (
        fake.chat.completions.create(model="fallback", messages=[{"role": "user", "content": "hi"}])
        is raw_response
    )
    assert len(fake.chat.completions.calls) == 1
    trace = single_trace(client, validate_batch)
    assert trace["model"] == "fallback"
    assert (
        trace["spans"][0]["output"],
        trace["spans"][0]["tokens_in"],
        trace["spans"][0]["tokens_out"],
    ) == (None, None, None)


def _patch_broken_exit(monkeypatch):
    real_span = openai_mod.span

    class BrokenExitCM:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return self._inner.__enter__()

        def __exit__(self, exc_type, exc, tb):
            raise RuntimeError("exit boom")

    monkeypatch.setattr(openai_mod, "span", lambda *a, **kw: BrokenExitCM(real_span(*a, **kw)))


@pytest.mark.parametrize("failure", ["setup", "submit", "cleanup"])
@pytest.mark.parametrize("provider_fails", [False, True])
def test_instrumentation_failure_preserves_provider_behavior(
    client, monkeypatch, failure, provider_fails
):
    raw_response = make_response("ok")
    err = ValueError("real provider error")
    handler = _raise(err) if provider_fails else lambda **_: raw_response
    fake = wrap_openai(FakeOpenAI(handler))

    if failure == "setup":
        monkeypatch.setattr(openai_mod, "span", _raise(RuntimeError("setup boom")))
    elif failure == "submit":
        monkeypatch.setattr(client, "submit", _raise(RuntimeError("submit boom")))
    else:
        _patch_broken_exit(monkeypatch)

    if provider_fails:
        with pytest.raises(ValueError) as exc_info:
            fake.chat.completions.create(model="m", messages=[])
        assert exc_info.value is err
    else:
        assert fake.chat.completions.create(model="m", messages=[]) is raw_response

    assert len(fake.chat.completions.calls) == 1
    assert anvil.current_trace() is None
    assert anvil.current_span() is None


@pytest.mark.parametrize(
    "choices",
    [
        [],
        [SimpleNamespace()],
        [SimpleNamespace(message=None)],
        [SimpleNamespace(message=SimpleNamespace())],
        [SimpleNamespace(message=SimpleNamespace(content=None))],
    ],
)
def test_unsupported_response_shapes_produce_none_output(client, validate_batch, choices):
    raw_response = make_response(model="m", choices=choices, usage=False)
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert (
        fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "tool"}])
        is raw_response
    )
    trace = single_trace(client, validate_batch)
    assert trace["spans"][0]["output"] is None


def test_one_shot_iterator_messages_are_not_consumed(client, validate_batch):
    seen: list[dict] = []

    def handler(*, model, messages):
        seen.extend(list(messages))
        return make_response("done", model=model)

    fake = wrap_openai(FakeOpenAI(handler))
    fake.chat.completions.create(model="m", messages=iter([{"role": "user", "content": "once"}]))

    assert seen == [{"role": "user", "content": "once"}]
    trace = single_trace(client, validate_batch)
    assert trace["spans"][0]["input"] is None


@pytest.mark.parametrize("exploding_messages", [False, True])
def test_streaming_passthrough(client, exploding_messages):
    inspected = False

    class ExplodingMessages(list):
        def __iter__(self):
            nonlocal inspected
            inspected = True
            raise RuntimeError("messages must not be inspected")

    messages = ExplodingMessages() if exploding_messages else [{"role": "user", "content": "s"}]
    chunks = ["a", "b", "c"]
    stream = iter(chunks)
    fake = wrap_openai(FakeOpenAI(lambda **_: stream))

    result = fake.chat.completions.create(model="m", messages=messages, stream=True)
    assert result is stream
    assert not inspected
    assert len(fake.chat.completions.calls) == 1
    assert queued(client) == []
    assert list(result) == chunks


def test_optional_dependency_imports_without_openai_installed():
    sdk_root = Path(__file__).resolve().parents[1]
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(sdk_root)!r})\n"
        "sys.modules['openai'] = None\n"
        "import anvil_sdk\n"
        "from anvil_sdk.openai import wrap_openai\n"
        "assert callable(wrap_openai)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stderr


def test_redaction_and_caller_mutation_isolation(validate_batch):
    def scrub(obj):
        if isinstance(obj.input, list):
            for msg in obj.input:
                if isinstance(msg, dict) and "content" in msg:
                    msg["content"] = "[redacted]"
        return obj

    instance = AnvilClient(
        api_key="ak_secret", base_url="https://anvil.test", redact=scrub, start_worker=False
    )
    anvil.set_client(instance)
    try:
        messages = [{"role": "user", "content": "alice@example.com"}]
        fake = wrap_openai(FakeOpenAI(lambda **_: make_response("reply", model="m")))
        fake.chat.completions.create(
            model="m",
            messages=messages,
            extra_headers={"Authorization": "Bearer super-secret-header"},
            timeout=10,
        )
        assert messages[0]["content"] == "alice@example.com"

        batch = queued(instance)
        validate_batch(batch)
        wire = json.dumps(batch)
        assert "alice@example.com" not in wire
        assert "super-secret-header" not in wire
        assert "Authorization" not in wire
        assert "[redacted]" in wire
    finally:
        anvil.set_client(None)


@pytest.mark.parametrize("decorated", [False, True])
def test_async_create_is_left_unwrapped(client, decorated):
    calls = 0
    raw_response = make_response("async response")

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)

        return wrapper

    class AsyncCompletions:
        async def create(self, **kwargs):
            nonlocal calls
            calls += 1
            return raw_response

        if decorated:
            create = decorator(create)

    async_client = SimpleNamespace(chat=SimpleNamespace(completions=AsyncCompletions()))
    wrapped = wrap_openai(async_client)
    assert wrapped is async_client
    assert "create" not in wrapped.chat.completions.__dict__
    assert wrapped.chat.completions.create.__func__ is AsyncCompletions.create

    coro = wrapped.chat.completions.create(model="m", messages=[])
    assert queued(client) == [], "must not emit a trace before awaiting"
    assert asyncio.run(coro) is raw_response
    assert calls == 1
    assert queued(client) == [], "must not emit a trace after awaiting"


@pytest.mark.parametrize("accessor", ["current_trace", "current_span"])
def test_context_acquisition_failure_isolates_and_executes_once(client, monkeypatch, accessor):
    raw_response = make_response("still works")
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))
    provider_err = ValueError("real provider failure")
    failing_fake = wrap_openai(FakeOpenAI(_raise(provider_err)))

    monkeypatch.setattr(openai_mod, accessor, _raise(RuntimeError(f"{accessor} boom")))

    with anvil.trace("outer") as outer_trace, anvil.span("parent") as parent_span:
        result = fake.chat.completions.create(
            model="m", messages=[{"role": "user", "content": "hi"}]
        )
        assert result is raw_response
        assert len(fake.chat.completions.calls) == 1
        assert queued(client) == []
        assert [s.name for s in outer_trace.spans] == ["parent"]
        assert anvil.current_trace() is outer_trace
        assert anvil.current_span() is parent_span

        with pytest.raises(ValueError) as exc_info:
            failing_fake.chat.completions.create(
                model="m", messages=[{"role": "user", "content": "boom"}]
            )
        assert exc_info.value is provider_err
        assert len(failing_fake.chat.completions.calls) == 1
        assert anvil.current_trace() is outer_trace
        assert anvil.current_span() is parent_span


def test_openai_token_logprobs_record_mean_logprob_and_confidence(client, validate_batch):
    tokens = [
        SimpleNamespace(token="Hel", logprob=-0.1),
        SimpleNamespace(token="lo", logprob=-0.3),
    ]
    tokens_before = [vars(token).copy() for token in tokens]
    raw_response = make_response(
        "Hello",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="Hello"),
                logprobs=SimpleNamespace(content=tokens),
            )
        ],
        usage=False,
    )
    choices_before = list(raw_response.choices)
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    result = fake.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])

    assert result is raw_response
    assert raw_response.choices == choices_before
    assert [vars(token) for token in tokens] == tokens_before
    span = single_trace(client, validate_batch)["spans"][0]
    confidence = span["attributes"]["llm.confidence"]
    assert confidence["mean_logprob"] == pytest.approx(-0.2)
    assert confidence["mean_confidence"] == pytest.approx(math.exp(-0.2))


def test_openai_logprobs_use_only_valid_token_values(client, validate_batch):
    tokens = [
        SimpleNamespace(logprob=-0.2),
        SimpleNamespace(logprob=None),
        SimpleNamespace(logprob="bad"),
        SimpleNamespace(logprob=float("nan")),
        SimpleNamespace(logprob=True),
        SimpleNamespace(logprob=0.5),
        SimpleNamespace(logprob=1.0),
        SimpleNamespace(logprob=-0.4),
        SimpleNamespace(),
    ]
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=SimpleNamespace(content=tokens),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    confidence = single_trace(client, validate_batch)["spans"][0]["attributes"][
        "llm.confidence"
    ]
    assert confidence["mean_logprob"] == pytest.approx(-0.3)
    assert confidence["mean_confidence"] == pytest.approx(math.exp(-0.3))


@pytest.mark.parametrize(
    "logprobs",
    [None, SimpleNamespace(), SimpleNamespace(content=None), SimpleNamespace(content=[])],
)
def test_missing_openai_logprobs_omit_confidence(client, validate_batch, logprobs):
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=logprobs,
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert span["output"] == "ok"
    assert "llm.confidence" not in span["attributes"]


def test_openai_response_without_logprobs_omits_confidence(client, validate_batch):
    raw_response = make_response("ok")
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert "llm.confidence" not in span["attributes"]


@pytest.mark.parametrize(
    "content",
    [
        object(),
        [SimpleNamespace(token="a")],
        [SimpleNamespace(token="a", logprob=None)],
        [SimpleNamespace(token="a", logprob="bad")],
        [SimpleNamespace(token="a", logprob=True)],
        [SimpleNamespace(token="a", logprob=float("nan"))],
        [SimpleNamespace(token="a", logprob=float("inf"))],
        [SimpleNamespace(token="a", logprob=float("-inf"))],
        [SimpleNamespace(token="a", logprob=1000.0)],
    ],
)
def test_malformed_openai_logprobs_omit_confidence(client, validate_batch, content):
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=SimpleNamespace(content=content),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert "llm.confidence" not in span["attributes"]


def test_openai_logprob_access_failure_keeps_response(client, validate_batch):
    class ExplodingLogprobs:
        @property
        def content(self):
            raise RuntimeError("bad logprobs")

    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=ExplodingLogprobs(),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert span["output"] == "ok"
    assert "llm.confidence" not in span["attributes"]


@pytest.mark.parametrize("logprob", [0.5, 1.0])
def test_positive_openai_logprobs_omit_confidence(client, validate_batch, logprob):
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=SimpleNamespace(content=[SimpleNamespace(logprob=logprob)]),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert "llm.confidence" not in span["attributes"]


def test_openai_ignores_9999_sentinel_in_mean(client, validate_batch):
    tokens = [
        SimpleNamespace(token="a", logprob=-0.2),
        SimpleNamespace(token="b", logprob=-9999.0),
        SimpleNamespace(token="c", logprob=-0.4),
    ]
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=SimpleNamespace(content=tokens),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    confidence = single_trace(client, validate_batch)["spans"][0]["attributes"][
        "llm.confidence"
    ]
    assert confidence["mean_logprob"] == pytest.approx(-0.3)
    assert confidence["mean_confidence"] == pytest.approx(math.exp(-0.3))


def test_openai_keeps_other_negative_logprobs(client, validate_batch):
    tokens = [SimpleNamespace(token="a", logprob=-9998.0)]
    raw_response = make_response(
        "ok",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok"),
                logprobs=SimpleNamespace(content=tokens),
            )
        ],
        usage=False,
    )
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    confidence = single_trace(client, validate_batch)["spans"][0]["attributes"][
        "llm.confidence"
    ]
    assert confidence["mean_logprob"] == pytest.approx(-9998.0)
    assert confidence["mean_confidence"] == 0.0


@pytest.mark.parametrize("choices", [None, []])
def test_openai_missing_choices_omit_confidence(client, validate_batch, choices):
    raw_response = make_response("ok", choices=choices, usage=False)
    fake = wrap_openai(FakeOpenAI(lambda **_: raw_response))

    assert fake.chat.completions.create(model="m", messages=[]) is raw_response
    span = single_trace(client, validate_batch)["spans"][0]
    assert "llm.confidence" not in span["attributes"]
