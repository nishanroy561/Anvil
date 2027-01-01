"""Detect a change in scores, and tell whether the system or the judge changed.

Each check is a betting e-process (Waudby-Smith and Ramdas, arXiv:2010.09686). It
starts with a capital of 1 and bets that the mean has moved from its baseline. While
the mean has not moved, the capital ever reaches `1 / alpha` with probability at most
`alpha`, so the check can run after every score.

Attribution follows Li (arXiv:2606.15474). Anchor items never change, so only the
judge can move their scores.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

# How much each older score still counts when sizing the next bet. Any value keeps the
# false-alarm limit. A lower one reacts faster to a late change.
MEMORY = 0.98
# The largest share of the capital that one score can lose.
MAX_LOSS = 0.5

Verdict = Literal["no_drift", "system_drift", "judge_drift"]


@dataclass(frozen=True)
class DriftResult:
    """`anchor_e_value` is None when no anchor scores were given."""

    verdict: Verdict
    e_value: float
    anchor_e_value: float | None


def _check_scores(name: str, scores: Sequence[float]) -> None:
    for score in scores:
        if not 0.0 <= score <= 1.0:
            raise ValueError(f"{name} must be between 0 and 1, got {score!r}")


def _e_value(scores: Sequence[float], mean: float, alpha: float) -> float:
    """Evidence that the scores, oldest first, do not have this mean. Stops at `1 / alpha`."""
    up = down = evidence = 1.0
    max_up = MAX_LOSS / max(mean, 0.01)
    max_down = MAX_LOSS / max(1.0 - mean, 0.01)
    # Start from one imaginary score on the baseline with a wide spread.
    weight, total, squares = 1.0, 0.0, 0.25
    for score in scores:
        # Size the bet before looking at the score. The limit on false alarms needs it.
        drift = total / weight
        spread = max(squares / weight, 1e-4)
        bet = drift / (spread + drift**2)
        gap = score - mean
        up *= 1.0 + min(max(bet, 0.0), max_up) * gap
        down *= 1.0 - min(max(-bet, 0.0), max_down) * gap
        evidence = (up + down) / 2
        if evidence >= 1.0 / alpha:
            break
        weight = MEMORY * weight + 1.0
        total = MEMORY * total + gap
        squares = MEMORY * squares + (gap - drift) ** 2
    return evidence


def classify_drift(
    live_scores: Sequence[float],
    baseline_mean: float,
    anchor_live_scores: Sequence[float] | None = None,
    anchor_baseline_scores: Sequence[float] | None = None,
    alpha: float = 0.05,
) -> DriftResult:
    """Compare live scores, oldest first, with their baseline mean.

    Anchors are fixed items that the judge scores again. `anchor_live_scores[i]` and
    `anchor_baseline_scores[i]` are the new and the original score of the same item.
    If the anchors moved, the verdict is `judge_drift`, whatever the live scores did.
    Without anchors, a change in the judge also shows up as `system_drift`.

    A rise counts as drift too. `alpha` limits false alarms for the live scores and for
    the anchors separately, and treats `baseline_mean` as exact, so estimate it from
    many scores. Leave out items whose grader failed.
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be between 0 and 1, got {alpha!r}")
    _check_scores("baseline_mean", [baseline_mean])
    _check_scores("live_scores", live_scores)

    anchor_e_value = None
    if anchor_live_scores is not None or anchor_baseline_scores is not None:
        if anchor_live_scores is None or anchor_baseline_scores is None:
            raise ValueError("anchor_live_scores and anchor_baseline_scores go together")
        if len(anchor_live_scores) != len(anchor_baseline_scores):
            raise ValueError("anchor_live_scores and anchor_baseline_scores differ in length")
        _check_scores("anchor_live_scores", anchor_live_scores)
        _check_scores("anchor_baseline_scores", anchor_baseline_scores)
        # A difference lies in [-1, 1] with mean 0. Move it to [0, 1] with mean 0.5.
        changes = [
            (1.0 + live - baseline) / 2
            for live, baseline in zip(anchor_live_scores, anchor_baseline_scores, strict=True)
        ]
        anchor_e_value = _e_value(changes, 0.5, alpha)

    e_value = _e_value(live_scores, baseline_mean, alpha)
    verdict: Verdict = "no_drift"
    if anchor_e_value is not None and anchor_e_value >= 1.0 / alpha:
        verdict = "judge_drift"
    elif e_value >= 1.0 / alpha:
        verdict = "system_drift"
    return DriftResult(verdict, e_value, anchor_e_value)
