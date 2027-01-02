"""On-demand trace diagnosis, with both judges faked."""

import asyncio
import json
import time
import uuid

import pytest
from anvil_worker import diagnoser as module
from anvil_worker import streams, trace_spans
from anvil_worker.diagnoser import Diagnoser, diagnose
from anvil_worker.graders.judges import MastVerdict
from anvil_worker.trace_spans import load_spans

from .conftest import requires_services
from .test_trace_spans import make_trace

pytestmark = requires_services


class FakeJudge:
    """Answers the MAST prompt and the TRAIL prompt, which names the last span it saw."""

    def __init__(self, span_id="made-up", fail=None, delay=0.0):
        self.span_id, self.fail, self.delay, self.calls = span_id, fail, delay, 0

    async def ainvoke(self, prompt):
        self.calls += 1
        await asyncio.sleep(self.delay)
        mast = "MAST" in str(prompt)
        if self.fail == ("mast" if mast else "trail"):
            raise ValueError("judge broke")
        if mast:
            return MastVerdict(
                score=0.0,
                category="task_verification",
                failure_mode="premature_termination",
                reasoning="stopped early",
            ).model_dump()
        return {
            "score": 0.0,
            "root_cause_span_id": self.span_id,
            "error_class": "system_execution",
            "reasoning": "the lookup failed",
        }


def job(project_id, trace_id, ttl=30.0):
    return {
        "id": str(uuid.uuid4()),
        "project_id": str(project_id),
        "trace_id": str(trace_id),
        "expires_at": str(time.time() + ttl),
    }


async def test_both_judges_make_one_diagnosis(project_factory):
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["search", "book"])
    span_id = (await load_spans(project_id, [trace_id]))[trace_id][1]["id"]

    result = await diagnose(project_id, trace_id, lambda _name: FakeJudge(span_id))
    assert result == {
        "failure_category": "task_verification",
        "failure_mode": "premature_termination",
        "root_cause_span_id": span_id,
        "error_class": "system_execution",
        "reasoning": "Failure mode: stopped early\n\nRoot cause: the lookup failed",
    }


async def test_without_a_key_no_judge_is_built(project_factory):
    project_id = await project_factory()
    result = await diagnose(project_id, await make_trace(project_id, ["search"]))
    assert result["error"]["code"] == "judge_unavailable"
    assert "ANTHROPIC_API_KEY" in result["error"]["message"]


async def test_traces_that_cannot_be_diagnosed_cost_nothing(project_factory, monkeypatch):
    project_id, other = await project_factory("One"), await project_factory("Two")
    judge = FakeJudge()

    async def code(project, trace):
        return (await diagnose(project, trace, lambda _name: judge))["error"]["code"]

    trace_id = await make_trace(project_id, ["search", "book"])
    assert await code(project_id, uuid.uuid4()) == "not_found"
    assert await code(other, trace_id) == "not_found"
    assert await code(project_id, await make_trace(project_id)) == "trace_without_spans"
    monkeypatch.setattr(trace_spans, "MAX_SPANS_PER_TRACE", 1)
    assert await code(project_id, trace_id) == "trace_too_large"
    assert judge.calls == 0


@pytest.mark.parametrize("broken", ["mast", "trail"])
async def test_half_a_diagnosis_is_a_failure(project_factory, broken, caplog):
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["search"])
    result = await diagnose(project_id, trace_id, lambda _name: FakeJudge(fail=broken))
    assert result["error"]["code"] == "diagnosis_failed"
    # The provider's own words stay in the worker log.
    assert "judge broke" not in result["error"]["message"]
    assert "judge broke" in caplog.text


async def test_the_loop_answers_and_clears_the_queue(project_factory, redis_client, monkeypatch):
    monkeypatch.setattr(module, "BLOCK_MS", 50)
    project_id = await project_factory()
    jobs = [job(project_id, await make_trace(project_id, ["search"])) for _ in range(6)]
    for fields in jobs:
        await redis_client.xadd(streams.DIAGNOSE_JOBS_STREAM, fields)

    diagnoser = Diagnoser(redis_client, lambda _name: FakeJudge(delay=0.1))
    task = asyncio.create_task(diagnoser.run())
    try:
        for fields in jobs:
            key = f"{streams.DIAGNOSE_REPLY_PREFIX}{fields['id']}"
            _key, raw = await redis_client.blpop([key], timeout=5)
            assert json.loads(raw)["failure_mode"] == "premature_termination"
    finally:
        diagnoser.stop()
        await asyncio.wait_for(task, timeout=5)
    assert await redis_client.xlen(streams.DIAGNOSE_JOBS_STREAM) == 0
    pending = await redis_client.xpending(streams.DIAGNOSE_JOBS_STREAM, streams.DIAGNOSERS_GROUP)
    assert pending["pending"] == 0


async def test_stopping_finishes_the_request_in_progress(
    project_factory, redis_client, monkeypatch
):
    monkeypatch.setattr(module, "BLOCK_MS", 50)
    project_id = await project_factory()
    fields = job(project_id, await make_trace(project_id, ["search"]))
    await redis_client.xadd(streams.DIAGNOSE_JOBS_STREAM, fields)

    judge = FakeJudge(delay=0.5)
    diagnoser = Diagnoser(redis_client, lambda _name: judge)
    task = asyncio.create_task(diagnoser.run())
    while judge.calls == 0:
        await asyncio.sleep(0.02)
    diagnoser.stop()
    await asyncio.wait_for(task, timeout=5)
    assert await redis_client.exists(f"{streams.DIAGNOSE_REPLY_PREFIX}{fields['id']}")


async def test_requests_nobody_waits_for_are_dropped(project_factory, redis_client):
    project_id = await project_factory()
    trace_id = await make_trace(project_id, ["search"])
    judge = FakeJudge(delay=1.0)
    diagnoser = Diagnoser(redis_client, lambda _name: judge)

    await diagnoser.handle(job(project_id, trace_id, ttl=-1))
    await diagnoser.handle({"id": "nonsense"})
    assert judge.calls == 0
    await diagnoser.handle(job(project_id, trace_id, ttl=0.3))
    assert judge.calls > 0
    assert await redis_client.keys(f"{streams.DIAGNOSE_REPLY_PREFIX}*") == []


async def test_the_reply_expires(project_factory, redis_client):
    project_id = await project_factory()
    fields = job(project_id, await make_trace(project_id, ["search"]))
    await Diagnoser(redis_client, lambda _name: FakeJudge()).handle(fields)
    assert 0 < await redis_client.ttl(f"{streams.DIAGNOSE_REPLY_PREFIX}{fields['id']}") <= 60


def test_the_api_uses_the_same_names():
    from anvil_api import streams as api

    assert api.DIAGNOSE_JOBS_STREAM == streams.DIAGNOSE_JOBS_STREAM
    assert api.DIAGNOSE_REPLY_PREFIX == streams.DIAGNOSE_REPLY_PREFIX
