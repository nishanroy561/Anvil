"""Judge usage is recorded per call and priced even when grading fails."""

import asyncio
from types import SimpleNamespace

import pytest
from anvil_worker.eval_runner import _grade
from anvil_worker.graders import GradeContext, judges
from anvil_worker.judge_usage import collect_judge_usage, judge_cost, record_judge_call


def reply(tokens_in=1000, tokens_out=100):
    usage = {"input_tokens": tokens_in, "output_tokens": tokens_out}
    return {"raw": SimpleNamespace(usage_metadata=usage), "parsed": None}


def test_calls_from_concurrent_tasks_are_collected():
    async def call():
        record_judge_call("claude-sonnet-5", reply())

    async def run():
        with collect_judge_usage() as calls:
            await asyncio.gather(call(), call())
        return calls

    assert len(asyncio.run(run())) == 2


def test_calls_survive_a_timeout():
    async def call_then_hang():
        record_judge_call("claude-sonnet-5", reply())
        await asyncio.sleep(10)

    async def run():
        with collect_judge_usage() as calls, pytest.raises(TimeoutError):
            await asyncio.wait_for(call_then_hang(), timeout=0.01)
        return calls

    assert len(asyncio.run(run())) == 1


def test_unknown_cost_is_none_not_zero():
    with collect_judge_usage() as calls:
        assert judge_cost(calls) is None
        record_judge_call("no-such-model", reply())
    assert judge_cost(calls) is None


class Unparseable:
    async def ainvoke(self, _prompt):
        return {**reply(), "parsing_error": ValueError("bad reply")}


@pytest.mark.parametrize("samples", [1, 3])
def test_unparseable_judge_replies_are_still_recorded(samples):
    context = GradeContext(input="q", model_factory=lambda _name: Unparseable())
    config = {"model": "claude-sonnet-5", "samples": samples}

    async def run():
        with collect_judge_usage() as calls, pytest.raises(RuntimeError):
            await judges.ToneJudge().grade("a", context, config)
        return calls

    assert len(asyncio.run(run())) == samples


def test_failed_grading_counts_toward_eval_cost():
    item = {"input": "q", "expected_output": "a", "metadata": {}}
    graders = [{"name": "tone", "config": {"model": "claude-sonnet-5"}}]

    scores, _, cost, _ = asyncio.run(
        _grade(item, "a", graders, False, lambda _name: Unparseable())
    )

    assert "error" in scores["tone"]
    assert "score" not in scores["tone"]
    assert cost > 0
    assert scores["tone"]["cost_usd"] == round(cost, 8)
