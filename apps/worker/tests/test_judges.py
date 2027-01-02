"""Pairwise judging with swapped positions. No services, no keys, no network."""

import asyncio

import pytest
from anvil_worker import dogfood
from anvil_worker.eval_runner import summarize
from anvil_worker.graders import GradeContext, get_grader, judges, run_grader
from anvil_worker.graders.judges import PairwiseVerdict, judge_pairwise


class FakeJudge:
    """Answers each prompt with `choose(answer shown as A, answer shown as B)`."""

    def __init__(self, choose):
        self.choose = choose
        self.prompts = []

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        shown = prompt.split("Answer A:\n")[1]
        first, rest = shown.split("\n\nAnswer B:\n")
        reply = self.choose(first, rest.split("\n\n")[0])
        if isinstance(reply, Exception):
            raise reply
        raw = type("Raw", (), {"usage_metadata": {"input_tokens": 11, "output_tokens": 7}})()
        parsed = PairwiseVerdict(winner=reply, reasoning=f"{first} was shown first")
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


def prefer(answer):
    return lambda first, _second: "A" if first == answer else "B"


def compare(model, *, rubric="Be correct.", config=None):
    context = GradeContext(model_factory=lambda _name: model)
    config = config or {"model": "claude-sonnet-5"}
    return asyncio.run(judge_pairwise("question", "left", "right", rubric, config, context))


@pytest.mark.parametrize(("better", "score", "winner"), [("left", 1.0, "A"), ("right", 0.0, "B")])
def test_a_consistent_winner_is_reported_in_the_callers_terms(better, score, winner):
    result = compare(FakeJudge(prefer(better)))
    assert result.score == score
    assert result.detail["winner"] == winner
    assert result.detail["position_inconsistent"] is False
    assert [v["order"] for v in result.detail["verdicts"]] == ["AB", "BA"]
    assert {v["winner"] for v in result.detail["verdicts"]} == {winner}


@pytest.mark.parametrize("position", ["A", "B"])
def test_choosing_the_same_position_twice_is_a_flagged_tie(position):
    result = compare(FakeJudge(lambda _first, _second: position))
    assert result.score == 0.5
    assert result.detail["winner"] == "tie"
    assert result.detail["position_inconsistent"] is True
    assert "order was swapped" in result.reasoning


def test_two_ties_are_a_tie_without_the_flag():
    result = compare(FakeJudge(lambda _first, _second: "tie"))
    assert result.score == 0.5
    assert result.detail["position_inconsistent"] is False


@pytest.mark.parametrize("tied_when_first", ["left", "right"])
def test_a_win_in_only_one_order_is_a_tie(tied_when_first):
    judge = FakeJudge(lambda first, _second: "tie" if first == tied_when_first else "A")
    result = compare(judge)
    assert result.score == 0.5
    assert result.detail["winner"] == "tie"
    assert result.detail["position_inconsistent"] is False
    assert result.reasoning.startswith(tied_when_first), "the reasoning must explain the tie"


def test_both_orders_are_sent_with_the_input_and_rubric():
    judge = FakeJudge(prefer("left"))
    compare(judge, rubric="  Prefer short answers.  ")
    assert len(judge.prompts) == 2
    assert all("question" in p and "Rubric:\nPrefer short answers.\n" in p for p in judge.prompts)
    assert sorted(p.index("left") < p.index("right") for p in judge.prompts) == [False, True]


def test_token_usage_covers_both_calls():
    result = compare(FakeJudge(prefer("left")))
    assert (result.tokens_in, result.tokens_out) == (22, 14)
    assert result.model == "claude-sonnet-5"


def test_a_bare_dict_reply_is_accepted_and_reports_no_usage():
    class Bare:
        async def ainvoke(self, _prompt):
            return {"winner": "tie", "reasoning": "same"}

    result = compare(Bare())
    assert result.score == 0.5
    assert result.tokens_in is None


def test_an_unknown_winner_raises_instead_of_scoring():
    class Confused:
        async def ainvoke(self, _prompt):
            return {"winner": "both", "reasoning": "?"}

    with pytest.raises(ValueError, match="winner"):
        compare(Confused())


def test_one_failed_call_fails_the_comparison():
    judge = FakeJudge(lambda first, _second: ValueError("bad request") if first == "right" else "A")
    with pytest.raises(ValueError, match="bad request"):
        compare(judge)
    assert len(judge.prompts) == 2


@pytest.mark.parametrize("rubric", ["", "   ", None])
def test_a_rubric_is_required(rubric):
    judge = FakeJudge(prefer("left"))
    with pytest.raises(ValueError, match="rubric"):
        compare(judge, rubric=rubric)
    assert judge.prompts == []


def test_a_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr(judges, "BASE_BACKOFF_S", 0.0)
    replies = iter([RuntimeError("rate limit"), "tie", "tie"])
    judge = FakeJudge(lambda _first, _second: next(replies))
    assert compare(judge).score == 0.5
    assert len(judge.prompts) == 3


def test_a_real_model_is_asked_for_the_pairwise_shape(monkeypatch):
    schemas = []

    class Chat:
        def with_structured_output(self, schema, include_raw):
            schemas.append((schema, include_raw))
            return FakeJudge(prefer("left"))

    monkeypatch.setattr(judges, "build_chat_model", lambda _name: Chat())
    config = {"model": "claude-sonnet-5"}
    result = asyncio.run(judge_pairwise("q", "left", "right", "r", config, GradeContext()))
    assert result.score == 1.0
    assert schemas == [(PairwiseVerdict, True)] * 2


def test_both_calls_are_traced_with_the_winner_in_the_callers_terms(monkeypatch):
    traces = []
    client = type("Client", (), {"submit": lambda _self, trace: traces.append(trace)})()
    monkeypatch.setattr(dogfood, "_client", client)
    monkeypatch.setattr(dogfood, "_resolved", True)

    compare(FakeJudge(prefer("right")))

    assert [t.name for t in traces] == ["judge:pairwise"] * 2
    assert [t.output["score"] for t in traces] == [0.0, 0.0]
    assert traces[0].input != traces[1].input


def grade_pairwise(choose, *, output="new", rubric="Be correct.", settings=None, **context):
    """Runs the built-in through `run_grader`. Returns (result, error, model)."""
    model = FakeJudge(choose)
    context = GradeContext(input="question", model_factory=lambda _name: model, **context)
    config = {"rubric": rubric, "model": "claude-sonnet-5", **(settings or {})}
    result, error = asyncio.run(run_grader("pairwise_judge", output, context, config))
    return result, error, model


@pytest.mark.parametrize(
    ("choose", "score", "inconsistent"),
    [
        (prefer("new"), 1.0, False),
        (prefer("old"), 0.0, False),
        (lambda _first, _second: "tie", 0.5, False),
        (lambda _first, _second: "A", 0.5, True),
    ],
    ids=["candidate-wins", "baseline-wins", "tie", "inconsistent"],
)
def test_pairwise_judge_scores_the_output_against_the_baseline(choose, score, inconsistent):
    result, error, model = grade_pairwise(choose, expected_output="old")
    assert error is None
    assert result.score == score
    assert result.detail["position_inconsistent"] is inconsistent
    assert [v["order"] for v in result.detail["verdicts"]] == ["AB", "BA"]
    assert all(v["winner"] and v["reasoning"] for v in result.detail["verdicts"])
    assert (result.tokens_in, result.tokens_out) == (22, 14)
    assert all("Rubric:\nBe correct." in p and "Input:\nquestion" in p for p in model.prompts)


@pytest.mark.parametrize(
    ("metadata", "expected_output", "baseline", "source"),
    [
        ({"baseline_output": "old"}, None, "old", "baseline_output"),
        ({"baseline_output": "old"}, "reference", "old", "baseline_output"),
        ({"baseline_output": ""}, "reference", "", "baseline_output"),
        ({"baseline_output": None}, "reference", "reference", "expected_output"),
        ({}, "reference", "reference", "expected_output"),
        (None, "reference", "reference", "expected_output"),
    ],
    ids=["only-baseline", "both-set", "empty-string", "null", "no-key", "no-metadata"],
)
def test_pairwise_judge_picks_and_reports_the_baseline(metadata, expected_output, baseline, source):
    result, error, model = grade_pairwise(
        prefer("new"), metadata=metadata, expected_output=expected_output
    )
    assert error is None
    assert result.detail["baseline"] == source
    assert result.compares_expected is (source == "expected_output")
    assert f"Answer A:\nnew\n\nAnswer B:\n{baseline}\n\n" in model.prompts[0]


@pytest.mark.parametrize("metadata", [None, {}, {"baseline_output": None}])
def test_pairwise_judge_without_a_baseline_is_an_error_and_calls_no_model(metadata):
    result, error, model = grade_pairwise(prefer("new"), metadata=metadata)
    assert result is None
    assert "baseline_output" in error and "expected_output" in error
    assert model.prompts == []


@pytest.mark.parametrize("rubric", ["", "   ", None])
def test_pairwise_judge_without_a_rubric_is_an_error_and_calls_no_model(rubric):
    result, error, model = grade_pairwise(prefer("new"), rubric=rubric, expected_output="old")
    assert result is None
    assert "requires a rubric" in error
    assert model.prompts == []


@pytest.mark.parametrize(
    ("winner", "settings", "score", "passed"),
    [
        ("tie", {}, 0.5, True),
        ("tie", {"threshold": 1}, 0.5, False),
        ("new", {"threshold": 1}, 1.0, True),
        ("old", {}, 0.0, False),
        ("old", {"threshold": 0}, 0.0, True),
    ],
    ids=["tie-default", "tie-at-1", "win-at-1", "loss-default", "loss-at-0"],
)
def test_pairwise_judge_passed_agrees_with_the_run_pass_rate(winner, settings, score, passed):
    """The threshold decides what passes. It never changes the score."""
    choose = (lambda _first, _second: "tie") if winner == "tie" else prefer(winner)
    result, error, _ = grade_pairwise(choose, settings=settings, expected_output="old")
    assert error is None
    assert result.score == score
    assert result.detail["threshold"] == settings.get("threshold", 0.5)
    assert result.detail["passed"] is passed

    row = {"scores": {"pairwise_judge": {"score": result.score, "detail": result.detail}}}
    summary = summarize([row], [{"name": "pairwise_judge", "config": settings}])
    assert summary["graders"]["pairwise_judge"]["pass_rate"] == float(passed)


def span(step, **extra):
    return {"id": f"span-{step}", "name": f"step {step}", "type": "tool", **extra}


def test_span_summary_lists_every_step_in_order():
    summary, omitted = judges._summarize_spans([span(1, input="query"), span(2, error="boom")])
    assert omitted == 0
    assert summary.index("id=span-1") < summary.index("id=span-2")
    assert "input: query" in summary
    assert "error: boom" in summary


def test_span_summary_truncates_long_fields():
    summary, _ = judges._summarize_spans([span(1, output="x" * 5000)])
    assert "...[truncated]" in summary
    assert len(summary) < 1000


def test_span_summary_keeps_failed_steps_and_both_ends(monkeypatch):
    monkeypatch.setattr(judges, "MAX_SUMMARY_CHARS", 300)
    spans = [span(n, error="boom" if n == 10 else None) for n in range(1, 21)]
    summary, omitted = judges._summarize_spans(spans)
    assert omitted > 0
    assert all(f"id=span-{n} " in summary for n in (1, 10, 20))
    assert "steps omitted]" in summary


class FakeStructured:
    """Returns one fixed structured reply and remembers the prompt."""

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        return self.reply


def grade_trace(grader, reply, spans):
    model = FakeStructured(reply)
    context = GradeContext(input="book a flight", spans=spans, model_factory=lambda _name: model)
    result = asyncio.run(grader.grade("done", context, {"model": "claude-sonnet-5"}))
    return result, model


def mast_reply(category="none", failure_mode="none", score=1.0):
    return {"score": score, "category": category, "failure_mode": failure_mode, "reasoning": "r"}


@pytest.mark.parametrize(
    ("reply", "passed"),
    [
        (mast_reply(), True),
        (mast_reply("task_verification", "premature_termination", 0.0), False),
    ],
)
def test_mast_reports_the_category_and_mode(reply, passed):
    result, model = grade_trace(judges.MastFailureClassifier(), reply, [span(1)])
    assert result.score == reply["score"]
    assert result.detail["category"] == reply["category"]
    assert result.detail["failure_mode"] == reply["failure_mode"]
    assert result.detail["passed"] is passed
    assert "id=span-1" in model.prompts[0]


@pytest.mark.parametrize(
    "reply",
    [
        mast_reply("system_design", "step_repetition", 1.0),
        mast_reply("system_design", "premature_termination", 0.0),
    ],
)
def test_mast_rejects_a_contradictory_verdict(reply):
    with pytest.raises(ValueError):
        grade_trace(judges.MastFailureClassifier(), reply, [span(1)])


@pytest.mark.parametrize("spans", [None, []])
def test_mast_needs_spans(spans):
    with pytest.raises(ValueError, match="spans"):
        grade_trace(judges.MastFailureClassifier(), mast_reply(), spans)


def test_mast_failure_classifier_is_registered_as_a_judge():
    assert get_grader("mast_failure_classifier").kind == "judge"


def trail_reply(span_id=None, error_class="none", score=1.0):
    return {
        "score": score,
        "root_cause_span_id": span_id,
        "error_class": error_class,
        "reasoning": "r",
    }


@pytest.mark.parametrize(
    ("reply", "expected_id"),
    [
        (trail_reply("span-2", "system_execution", 0.0), "span-2"),
        (trail_reply("made-up", "reasoning", 0.0), None),
        (trail_reply(None, "planning_coordination", 0.0), None),
        (trail_reply("span-1"), None),
    ],
)
def test_trail_only_reports_a_span_id_from_the_trace(reply, expected_id):
    result, _ = grade_trace(judges.TrailIssueLocalizer(), reply, [span(1), span(2)])
    assert result.detail["root_cause_span_id"] == expected_id
    assert result.detail["error_class"] == reply["error_class"]
    assert result.score == reply["score"]


def test_trail_rejects_a_contradictory_verdict():
    with pytest.raises(ValueError):
        grade_trace(judges.TrailIssueLocalizer(), trail_reply("span-1", "reasoning", 1.0), [span(1)])


def test_trail_needs_spans():
    with pytest.raises(ValueError, match="spans"):
        grade_trace(judges.TrailIssueLocalizer(), trail_reply(), None)


def test_trail_issue_localizer_is_registered_as_a_judge():
    assert get_grader("trail_issue_localizer").kind == "judge"


class FakeScoreJudge:
    """Returns scripted Verdict scores keyed by prompt substring or call order."""

    def __init__(self, scores):
        self.scores = scores
        self.prompts = []

    async def ainvoke(self, prompt):
        idx = len(self.prompts)
        self.prompts.append(prompt)
        if isinstance(self.scores, dict):
            outcome = next(
                (val for key, val in self.scores.items() if key in prompt),
                AssertionError(f"no matching rubric in prompt: {prompt!r}"),
            )
        else:
            outcome = self.scores[idx]
        if isinstance(outcome, Exception):
            raise outcome
        raw = type("Raw", (), {"usage_metadata": {"input_tokens": 10, "output_tokens": 5}})()
        parsed = judges.Verdict(score=outcome, reasoning=f"variant-{idx}")
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


def test_consistency_disabled_by_default_keeps_single_call():
    model = FakeScoreJudge([0.8])
    context = GradeContext(input="q", model_factory=lambda _name: model)
    result = asyncio.run(
        judges.CustomJudge().grade(
            "answer", context, {"model": "claude-sonnet-5", "rubric": "Be accurate."}
        )
    )
    assert len(model.prompts) == 1
    assert "Be accurate." in model.prompts[0]
    assert result.score == 0.8
    assert "variant_scores" not in result.detail
    assert "consistency_warning" not in result.detail


def test_consistency_consistent_rubric_variants_no_warning():
    rubric = "Be accurate."
    variants = ["Answer must be factually correct.", "Verify accuracy."]
    model = FakeScoreJudge(
        {
            rubric: 0.8,
            variants[0]: 0.75,
            variants[1]: 0.85,
        }
    )
    context = GradeContext(input="q", model_factory=lambda _name: model)
    result = asyncio.run(
        judges.CustomJudge().grade(
            "answer",
            context,
            {
                "model": "claude-sonnet-5",
                "rubric": rubric,
                "rubric_variants": variants,
            },
        )
    )
    assert len(model.prompts) == 3
    assert len(set(model.prompts)) == 3
    for expected in (rubric, *variants):
        assert any(expected in prompt for prompt in model.prompts)
    assert result.score == 0.8
    assert result.detail["variant_scores"] == [0.8, 0.75, 0.85]
    assert result.detail["variant_std"] == pytest.approx((0.005 / 3) ** 0.5)
    assert result.detail["consistency_warning"] is False
    assert (result.tokens_in, result.tokens_out) == (30, 15)


def test_consistency_sensitive_rubric_variants_flags_warning():
    rubric = "Be concise."
    variants = ["Keep it brief.", "Avoid unnecessary words."]
    model = FakeScoreJudge(
        {
            rubric: 0.9,
            variants[0]: 0.4,
            variants[1]: 0.8,
        }
    )
    context = GradeContext(input="q", model_factory=lambda _name: model)
    result = asyncio.run(
        judges.CustomJudge().grade(
            "answer",
            context,
            {
                "model": "claude-sonnet-5",
                "rubric": rubric,
                "rubric_variants": variants,
            },
        )
    )
    assert len(set(model.prompts)) == 3
    for expected in (rubric, *variants):
        assert any(expected in prompt for prompt in model.prompts)
    assert result.score == 0.9
    assert result.detail["variant_scores"] == [0.9, 0.4, 0.8]
    assert result.detail["consistency_warning"] is True
    assert result.detail["variant_std"] > 0.2


def test_consistency_caps_variants_at_max_and_supports_check_consistency_flag():
    model = FakeScoreJudge([0.8, 0.7, 0.9, 0.1])
    context = GradeContext(input="q", expected_output="ref", model_factory=lambda _name: model)
    result = asyncio.run(
        judges.AccuracyJudge().grade(
            "answer",
            context,
            {
                "model": "claude-sonnet-5",
                "rubric_variants": ["v1", "v2", "v3", "v4"],
            },
        )
    )
    assert len(model.prompts) == judges.MAX_RUBRIC_VARIANTS
    assert len(set(model.prompts)) == judges.MAX_RUBRIC_VARIANTS
    assert any("same substance as the reference" in p for p in model.prompts)
    assert any("v1" in p for p in model.prompts)
    assert any("v2" in p for p in model.prompts)
    assert not any("v3" in p or "v4" in p for p in model.prompts)
    assert len(result.detail["variant_scores"]) == 3

    auto_model = FakeScoreJudge([0.9, 0.9, 0.9])
    auto_ctx = GradeContext(input="q", expected_output="ref", model_factory=lambda _name: auto_model)
    auto_res = asyncio.run(
        judges.AccuracyJudge().grade(
            "answer",
            auto_ctx,
            {"model": "claude-sonnet-5", "check_consistency": True},
        )
    )
    assert len(auto_model.prompts) == 3
    assert len(set(auto_model.prompts)) == 3
    assert auto_res.detail["consistency_warning"] is False
    assert auto_res.detail["variant_std"] == 0.0


def test_consistency_rejects_invalid_config_and_handles_variant_failure():
    model = FakeScoreJudge([0.8])
    context = GradeContext(input="q", model_factory=lambda _name: model)
    with pytest.raises(ValueError, match="rubric_variants"):
        asyncio.run(
            judges.CustomJudge().grade(
                "answer", context, {"rubric": "Be clear.", "rubric_variants": "not-a-list"}
            )
        )
    with pytest.raises(ValueError, match="consistency_threshold"):
        asyncio.run(
            judges.CustomJudge().grade(
                "answer",
                context,
                {
                    "rubric": "Be clear.",
                    "check_consistency": True,
                    "consistency_threshold": 1.5,
                },
            )
        )

    partial_model = FakeScoreJudge([0.8, 0.3, ValueError("bad variant")])
    partial_ctx = GradeContext(input="q", model_factory=lambda _name: partial_model)
    partial_res = asyncio.run(
        judges.CustomJudge().grade(
            "answer", partial_ctx, {"rubric": "Be clear.", "check_consistency": True}
        )
    )
    assert partial_res.detail["variant_scores"] == [0.8, 0.3]
    assert partial_res.detail["consistency_warning"] is True
    assert len(partial_res.detail["variant_errors"]) == 1

    fail_model = FakeScoreJudge([0.8, ValueError("bad1"), ValueError("bad2")])
    fail_ctx = GradeContext(input="q", model_factory=lambda _name: fail_model)
    with pytest.raises(RuntimeError, match="all variant rubrics"):
        asyncio.run(
            judges.CustomJudge().grade(
                "answer", fail_ctx, {"rubric": "Be clear.", "check_consistency": True}
            )
        )
