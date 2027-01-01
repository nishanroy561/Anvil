"""System text of a saved prompt version, sent as its own message (issue #153)."""

import importlib
import json
import socket
import uuid

import pytest
from anvil_worker.db import engine
from anvil_worker.eval_runner import EvalRunner, _generate
from sqlalchemy import text

from .conftest import requires_services
from .test_eval_runner import FakeModel, _make_dataset, _make_run, _requeue, _results, _run_row

ITEM = {"input": {"question": "why?", "tone": "kind", "blank": " "}}


class RecordingModel(FakeModel):
    """Keeps exactly what each call was given."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sent = []

    async def ainvoke(self, *args, **kwargs):
        self.sent.append((args, kwargs))
        return await super().ainvoke(str(args[0]))


async def sent_for(target: dict, item: dict = ITEM):
    model = RecordingModel()
    await _generate({"model": "fake", **target}, item, lambda _name: model)
    [call] = model.sent
    return call


async def test_both_texts_are_filled_and_sent_as_two_messages():
    sent = await sent_for(
        {"system": "Be {{tone}}. {{missing}}", "prompt": "Q: {{question}} {{missing}}"}
    )
    assert sent == (
        ([("system", "Be kind. {{missing}}"), ("human", "Q: why? {{missing}}")],),
        {},
    )


async def test_an_input_that_is_not_an_object_fills_both_texts():
    sent = await sent_for({"system": "About {{input}}", "prompt": "{{input}}?"}, {"input": "cats"})
    assert sent == (([("system", "About cats"), ("human", "cats?")],), {})


@pytest.mark.parametrize(
    "extra",
    [{}, {"system": None}, {"system": ""}, {"system": " \n"}, {"system": "{{blank}}"}],
    ids=["no_key", "null", "empty", "whitespace", "blank_after_filling"],
)
async def test_without_system_text_the_call_is_one_plain_string(extra):
    assert await sent_for({"prompt": "Q: {{question}}", **extra}) == (("Q: why?",), {})


# ---- retries ----

LINKED = {
    "mode": "generate",
    "model": "fake",
    "system": "Be brief.",
    "prompt": "Q: {{question}}",
}


@requires_services
async def test_a_retry_sends_the_copied_text_after_the_prompt_changed(
    project_factory, redis_client
):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=3)
    run_id = await _make_run(project_id, dataset_id, target=LINKED)
    ids = {"project": project_id, "prompt": uuid.uuid4(), "version": uuid.uuid4(), "run": run_id}
    async with engine.begin() as conn:
        for statement in (
            "INSERT INTO prompt_templates (id, project_id, name) VALUES (:prompt, :project, 'p')",
            "INSERT INTO prompt_versions (id, template_id, version, system_template, "
            "user_template, config) VALUES (:version, :prompt, 1, 'Be brief.', "
            "'Q: {{question}}', '{}')",
            "UPDATE eval_runs SET prompt_version_id = :version WHERE id = :run",
        ):
            await conn.execute(text(statement), ids)

    first = RecordingModel(fail_on="q1")
    await EvalRunner(redis_client, model_factory=lambda _m: first).execute(run_id)
    [failed] = [args for args, _ in first.sent if "q1" in str(args)]

    async with engine.begin() as conn:
        # The API never rewrites a version. Doing it here shows the worker doesn't read it.
        await conn.execute(
            text("UPDATE prompt_versions SET system_template = 'NEW', user_template = 'NEW'")
        )
        await conn.execute(text("UPDATE prompt_templates SET archived_at = now()"))
        await conn.execute(text("DELETE FROM eval_results WHERE error IS NOT NULL"))
    await _requeue(run_id)
    second = RecordingModel()
    await EvalRunner(redis_client, model_factory=lambda _m: second).execute(run_id)

    assert [args for args, _ in second.sent] == [failed]
    assert failed[0][0] == ("system", "Be brief.")
    assert (await _run_row(run_id))["summary"]["failed_items"] == 0


@requires_services
async def test_retrying_only_a_grader_makes_no_model_call(project_factory, redis_client):
    project_id = await project_factory()
    dataset_id, _ = await _make_dataset(project_id, n=2)
    run_id = await _make_run(project_id, dataset_id, target=LINKED)
    await EvalRunner(redis_client, model_factory=lambda _m: FakeModel()).execute(run_id)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE eval_results SET scores = '{}'"))
    await _requeue(run_id)

    model = RecordingModel()
    await EvalRunner(redis_client, model_factory=lambda _m: model).execute(run_id)

    assert model.sent == []
    assert all("score" in row["scores"]["exact_match"] for row in await _results(run_id))


# ---- what each provider's package puts on the wire ----

PROVIDERS = {
    "anthropic": (
        "langchain_anthropic",
        "ANTHROPIC_API_KEY",
        "claude-sonnet-5",
        {
            "id": "m", "type": "message", "role": "assistant", "model": "claude-sonnet-5",
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1},
        },
        lambda body: (body.get("system"), [(m["role"], m["content"]) for m in body["messages"]]),
    ),
    "gemini": (
        "langchain_google_genai",
        "GOOGLE_API_KEY",
        "gemini-2.5-flash",
        {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {
                "promptTokenCount": 3, "candidatesTokenCount": 1, "totalTokenCount": 4
            },
        },
        lambda body: (
            body["systemInstruction"]["parts"][0]["text"] if "systemInstruction" in body else None,
            [(c["role"], c["parts"][0]["text"]) for c in body["contents"]],
        ),
    ),
    "groq": (
        "langchain_groq",
        "GROQ_API_KEY",
        "groq/llama-3.3-70b-versatile",
        {
            "id": "c", "object": "chat.completion", "created": 1, "model": "llama",
            "choices": [
                {"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": "ok"}}
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
        },
        lambda body: (
            next((m["content"] for m in body["messages"] if m["role"] == "system"), None),
            [(m["role"], m["content"]) for m in body["messages"] if m["role"] != "system"],
        ),
    ),
}


def fake_http(monkeypatch, reply: dict) -> list[dict]:
    """Answers every request with `reply` and returns the JSON bodies sent.

    The packages don't share one HTTP library, so each is faked. Blocking name lookup
    makes a client missed here fail instead of reaching the real provider.
    """
    bodies = []

    def blocked(*_args, **_kwargs):
        raise OSError("tests must not use the network")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    for name in ("httpx", "httpx2"):
        try:
            library = importlib.import_module(name)
        except ImportError:
            continue

        async def send(_client, request, *, _library=library, **_kwargs):
            bodies.append(json.loads(request.content))
            return _library.Response(200, json=reply, request=request)

        monkeypatch.setattr(library.AsyncClient, "send", send)
    return bodies


@pytest.mark.parametrize("system", ["Be {{tone}}.", None], ids=["system", "no_system"])
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_each_provider_package_accepts_the_messages(monkeypatch, provider, system):
    """The real package builds the request; only the HTTP send is faked."""
    package, key, model, reply, read = PROVIDERS[provider]
    pytest.importorskip(package)
    monkeypatch.setenv(key, "test-key")
    bodies = fake_http(monkeypatch, reply)

    output, tokens_in, tokens_out = await _generate(
        {"model": model, "system": system, "prompt": "Q: {{question}}"}, ITEM, None
    )

    [body] = bodies
    assert read(body) == ("Be kind." if system else None, [("user", "Q: why?")])
    assert (output, tokens_in, tokens_out) == ("ok", 3, 1)
