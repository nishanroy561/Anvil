"""Drift detection and attribution. Pure functions: no services, no keys, no network."""

import itertools
import math
import random

import pytest
from anvil_worker.drift import classify_drift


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
