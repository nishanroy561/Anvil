"""Drift detection, attribution, and session coherence. Pure functions: no services, no keys."""

import itertools
import math
import random

import pytest
from anvil_worker.drift import (
    calibrate_risk_threshold,
    classify_drift,
    compute_session_coherence,
)


def noisy(rng, mean, n, spread=8):
    """Scores between 0 and 1 around `mean`."""
    return [rng.betavariate(mean * spread, (1 - mean) * spread) for _ in range(n)]


def anchors(rng, n, change=0.0):
    """Two scorings of the same items, with the second one moved by `change`."""
    quality = [rng.uniform(0.35, 0.9) for _ in range(n)]
    baseline = [q + rng.uniform(-0.05, 0.05) for q in quality]
    live = [q + change + rng.uniform(-0.05, 0.05) for q in quality]
    return live, baseline


@pytest.mark.parametrize("mean", [0.1, 0.5, 0.9])
@pytest.mark.parametrize("alpha", [0.05, 0.4])
def test_the_false_alarm_limit_holds_exactly(mean, alpha):
    """Go through every pass/fail stream of 12 scores instead of sampling some.

    Under the null, a fair bet has an expected value of exactly 1.
    """
    expected = alarms = 0.0
    for stream in itertools.product((0.0, 1.0), repeat=12):
        probability = math.prod(mean if score else 1 - mean for score in stream)
        result = classify_drift(stream, mean, alpha=alpha)
        expected += probability * result.e_value
        alarms += probability * (result.verdict != "no_drift")
    assert expected == pytest.approx(1.0)
    assert alarms <= alpha


@pytest.mark.parametrize("mean", [0.5, 0.8, 0.95])
def test_stationary_streams_rarely_alarm_when_checked_after_every_score(mean):
    rng = random.Random(7)
    streams = 200
    alarms = sum(
        classify_drift(noisy(rng, mean, 600), mean).verdict != "no_drift" for _ in range(streams)
    )
    # At the 5% limit, more than 20 alarms in 200 streams would happen about once in 1,000 runs.
    assert alarms <= 20


@pytest.mark.parametrize("before", [0, 500])
@pytest.mark.parametrize("change", [-0.15, 0.15])
def test_a_shift_is_found_within_100_scores(before, change):
    rng = random.Random(11)
    found = 0
    for _ in range(100):
        steady = noisy(rng, 0.7, before)
        shifted = noisy(rng, 0.7 + change, 100)
        found += (
            classify_drift(steady, 0.7).verdict == "no_drift"
            and classify_drift(steady + shifted, 0.7).verdict == "system_drift"
        )
    assert found >= 90


def test_a_drop_with_steady_anchors_is_the_system():
    rng = random.Random(1)
    live, baseline = anchors(rng, 100)
    result = classify_drift(noisy(rng, 0.6, 100), 0.8, live, baseline)
    assert result.verdict == "system_drift"
    assert result.e_value >= 20
    assert result.anchor_e_value < 20


def test_a_drop_with_moved_anchors_is_the_judge():
    rng = random.Random(2)
    live, baseline = anchors(rng, 100, change=-0.2)
    result = classify_drift(noisy(rng, 0.6, 100), 0.8, live, baseline)
    assert result.verdict == "judge_drift"
    assert result.e_value >= 20
    assert result.anchor_e_value >= 20


def test_moved_anchors_are_the_judge_even_when_live_scores_hold():
    rng = random.Random(3)
    live, baseline = anchors(rng, 100, change=-0.2)
    result = classify_drift([0.8] * 100, 0.8, live, baseline)
    assert result.verdict == "judge_drift"


def test_without_anchors_a_drop_is_reported_as_the_system():
    result = classify_drift([0.5] * 50, 0.9)
    assert result.verdict == "system_drift"
    assert result.anchor_e_value is None


def test_no_scores_are_no_evidence():
    result = classify_drift([], 0.9, [], [])
    assert (result.verdict, result.e_value, result.anchor_e_value) == ("no_drift", 1.0, 1.0)


@pytest.mark.parametrize("mean", [0.0, 0.5, 1.0])
def test_long_constant_streams_on_the_baseline_stay_quiet(mean):
    assert classify_drift([mean] * 50_000, mean).verdict == "no_drift"


@pytest.mark.parametrize("mean", [0.0, 1.0])
def test_a_shift_away_from_either_end_is_found(mean):
    assert classify_drift([abs(mean - 0.3)] * 100, mean).verdict == "system_drift"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"live_scores": [0.5, 1.2]}, "live_scores"),
        ({"live_scores": [math.nan]}, "live_scores"),
        ({"baseline_mean": -0.1}, "baseline_mean"),
        ({"alpha": 0}, "alpha"),
        ({"alpha": 1}, "alpha"),
        ({"anchor_live_scores": [0.5]}, "go together"),
        ({"anchor_baseline_scores": [0.5]}, "go together"),
        ({"anchor_live_scores": [0.5], "anchor_baseline_scores": []}, "length"),
        ({"anchor_live_scores": [2], "anchor_baseline_scores": [1]}, "anchor_live_scores"),
        ({"anchor_live_scores": [1], "anchor_baseline_scores": [2]}, "anchor_baseline_scores"),
    ],
)
def test_bad_input_is_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        classify_drift(**{"live_scores": [0.5], "baseline_mean": 0.5, **kwargs})


@pytest.mark.parametrize("target_fpr", [0.05, 0.1, 0.29, 0.5])
@pytest.mark.parametrize("n", [19, 20, 50, 99])
@pytest.mark.parametrize("digits", [1, 12])
def test_calibrated_false_alarms_stay_within_the_target_for_any_scores(target_fpr, n, digits):
    """Hold out each of n + 1 healthy scores in turn and calibrate on the rest.

    This is the finite-sample limit itself, so no sampling error has to be allowed for.
    One digit gives many ties.
    """
    rng = random.Random(n)
    scores = [round(score, digits) for score in noisy(rng, 0.8, n + 1)]
    alarms = sum(
        score < calibrate_risk_threshold(scores[:i] + scores[i + 1 :], target_fpr)
        for i, score in enumerate(scores)
    )
    assert alarms <= target_fpr * (n + 1) + 1e-9
    if digits == 12:  # Without ties, no alarm that the target allows is given away.
        assert alarms == math.floor(target_fpr * (n + 1) + 1e-9)


@pytest.mark.parametrize("target_fpr", [0.05, 0.2])
@pytest.mark.parametrize("mean", [0.5, 0.9])
def test_held_out_streams_stay_within_the_target(mean, target_fpr):
    """With 28 scores the expected rates are 1/29 and 5/29, which leaves room for chance."""
    rng = random.Random(7)
    alarms = total = 0
    for _ in range(300):
        threshold = calibrate_risk_threshold(noisy(rng, mean, 28), target_fpr)
        live = noisy(rng, mean, 100)
        alarms += sum(score < threshold for score in live)
        total += len(live)
    assert 0 < alarms / total <= target_fpr


def test_a_calibrated_threshold_catches_bad_scores():
    rng = random.Random(3)
    threshold = calibrate_risk_threshold(noisy(rng, 0.9, 200))
    unsafe = noisy(rng, 0.2, 200)
    assert sum(score < threshold for score in unsafe) / len(unsafe) > 0.95


def test_calibration_uses_the_rank_and_ignores_the_order():
    scores = [i / 100 for i in range(1, 40)]  # 39 scores, so 0.05 * 40 picks the 2nd lowest.
    assert calibrate_risk_threshold(scores) == 0.02
    assert calibrate_risk_threshold(scores[::-1]) == 0.02


def test_identical_calibration_scores_do_not_alarm_on_themselves():
    score = 1.0
    threshold = calibrate_risk_threshold([score] * 30)
    assert threshold == score
    assert not score < threshold


@pytest.mark.parametrize(("target_fpr", "needed"), [(0.05, 19), (0.1, 9), (0.01, 99), (0.3, 3)])
def test_too_few_calibration_scores_are_refused(target_fpr, needed):
    assert calibrate_risk_threshold([0.5] * needed, target_fpr) == 0.5
    with pytest.raises(ValueError, match=f"at least {needed} scores"):
        calibrate_risk_threshold([0.5] * (needed - 1), target_fpr)


@pytest.mark.parametrize("target_fpr", [0.05, 0.99, 1 - 1e-12, math.nextafter(1.0, 0.0)])
def test_the_rank_stays_inside_the_calibration_scores(target_fpr):
    """Just below 1 the rounding term used to push the rank past the last score."""
    with pytest.raises(ValueError, match=r"at least [1-9]\d* scores"):
        calibrate_risk_threshold([], target_fpr)
    scores = [i / 100 for i in range(1, 51)]
    assert calibrate_risk_threshold(scores, target_fpr) in scores


def test_a_target_just_below_one_uses_the_highest_score():
    assert calibrate_risk_threshold([0.3, 0.1, 0.2], math.nextafter(1.0, 0.0)) == 0.3
    assert calibrate_risk_threshold([0.4], math.nextafter(1.0, 0.0)) == 0.4


@pytest.mark.parametrize("target_fpr", [0, 1, -0.1, math.nan])
def test_a_bad_target_fpr_is_refused(target_fpr):
    with pytest.raises(ValueError, match="target_fpr"):
        calibrate_risk_threshold([0.5] * 50, target_fpr)


@pytest.mark.parametrize("bad", [-0.1, 1.1, math.nan])
def test_bad_calibration_scores_are_refused(bad):
    with pytest.raises(ValueError, match="calibration_scores"):
        calibrate_risk_threshold([0.5] * 50 + [bad])


def _turn(inp, out=None, status="ok"):
    return {"input": inp, "output": out, "status": status}


def test_coherent_beats_context_loss_and_reask_loops_when_status_ok():
    coherent = compute_session_coherence(
        [
            _turn("Where is order ORD-1234?", "Order ORD-1234 shipped via UPS."),
            _turn("Update delivery for ord-1234.", "ord-1234 delivery updated."),
            _turn("Keep ord-1234 delivery updated.", "Confirmed ord-1234."),
        ]
    )
    context_loss = compute_session_coherence(
        [
            _turn("Where is order ORD-1234?", "Order ORD-1234 shipped via UPS."),
            _turn("What is the weather in Tokyo?", "Tokyo is sunny."),
            _turn("Reset database node pg-42.", "Node pg-42 reset."),
        ]
    )
    reask_loop = compute_session_coherence(
        [
            _turn("Cancel invoice INV-900.", "Invoice INV-900 is active."),
            _turn("No, I meant cancel invoice INV-900.", "Invoice INV-900 is active."),
            _turn("Try again, cancel invoice INV-900.", "Invoice INV-900 is active."),
        ]
    )
    assert coherent["coherence_score"] > 0.8 and coherent["reask_rate"] == 0.0
    assert coherent["error_cascade_count"] == 0 and context_loss["communication_closure"] == 0.0
    assert context_loss["coherence_score"] < coherent["coherence_score"]
    assert reask_loop["reask_rate"] == 1.0
    assert all(r["is_reask"] and r["is_correction"] for r in reask_loop["turns"][1:])
    assert reask_loop["coherence_score"] < coherent["coherence_score"]


def test_repeat_reask_and_error_cascades():
    repeat = compute_session_coherence(
        [
            _turn("Reset password for acct-9", "General FAQ link."),
            _turn("Please reset password for acct-9", "General FAQ link."),
            _turn("Reset password for acct-9", "General FAQ link."),
        ]
    )
    isolated = compute_session_coherence(
        [
            _turn("Step one", "Failed", "error"),
            _turn("Step one retry", "Ok", "ok"),
            _turn("Step two", "Failed", "error"),
        ]
    )
    cascade = compute_session_coherence(
        [
            _turn("Step one", "Failed", "error"),
            _turn("Step two", "Failed", "ERROR"),
            _turn("Step three", "Failed", "timeout"),
            _turn("Step four", "Recovered", "ok"),
        ]
    )
    assert repeat["reask_rate"] == 1.0 and isolated["error_cascade_count"] == 0
    assert cascade["error_cascade_count"] == 2
    assert [t["error_streak"] for t in cascade["turns"]] == [1, 2, 3, 0]
    assert cascade["coherence_score"] < isolated["coherence_score"]


def test_mappings_case_folding_safe_defaults_and_no_pii():
    nested = compute_session_coherence(
        [
            _turn({"query": "Check INV-42"}, {"messages": [{"content": "Invoice INV-42 open"}]}),
            _turn({"content": "Close inv-42 invoice"}, {"response": "inv-42 closed"}),
        ]
    )
    assert nested["turns"][1]["identifier_overlap"] == 1.0
    assert nested["turns"][1]["transition_closure"] > 0.7
    empty = compute_session_coherence([])
    assert empty["coherence_score"] == 0.5 and empty["turn_count"] == 0 and empty["turns"] == []
    assert empty["communication_closure"] is None
    messy = compute_session_coherence([{}, _turn(None, None), "bad"])  # type: ignore[list-item]
    assert 0.0 <= messy["coherence_score"] <= 1.0
    assert all(t["transition_closure"] is None for t in messy["turns"])
    pii = compute_session_coherence(
        [
            _turn("Email alice@example.com key ak_secret1234567890", "Sent to 555-0199"),
            _turn("Confirm alice@example.com", "Done"),
        ]
    )
    assert all(s not in str(pii) for s in ("alice@example.com", "ak_secret1234567890", "555-0199"))


def test_consecutive_errors_lower_score_even_without_text():
    turns = [_turn(None, status="error") for _ in range(3)]
    report = compute_session_coherence(turns)
    assert report["error_cascade_count"] == 2
    assert report["communication_closure"] is None
    assert report["coherence_score"] == 0.3


def test_distinct_ticket_identifiers_break_continuity():
    first = _turn("Where is my parcel?", "Ticket CASE-33")
    same = compute_session_coherence([first, _turn("Ticket case-33")])
    other = compute_session_coherence([first, _turn("Ticket CASE-75")])
    assert same["coherence_score"] == 1.0
    assert other["turns"][1]["identifier_overlap"] == 0.0
    assert other["coherence_score"] < same["coherence_score"]


@pytest.mark.parametrize("target_fpr", [0.01, 0.05, 0.29, 0.5, math.nextafter(1.0, 0.0)])
def test_the_api_copy_of_the_calibration_agrees(target_fpr):
    """The API keeps its own copy (ADR-0014)."""
    from anvil_api.services.analysis import calibrate_risk_threshold as api_calibrate

    for n in (0, 1, 18, 19, 98, 99, 150):
        scores = noisy(random.Random(n), 0.8, n)
        try:
            expected = calibrate_risk_threshold(scores, target_fpr)
        except ValueError:
            with pytest.raises(ValueError, match="at least"):
                api_calibrate(scores, target_fpr)
        else:
            assert api_calibrate(scores, target_fpr) == expected
