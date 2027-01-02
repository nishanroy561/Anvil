"""Detect score drift (anytime-valid e-processes) and multi-turn session coherence.

Each score-drift check is a betting e-process (Waudby-Smith and Ramdas,
arXiv:2010.09686). It starts with capital 1 and bets that the mean has moved
from its baseline; attribution follows Li (arXiv:2606.15474).

Session coherence (Hafez et al., arXiv:2604.13061) measures label-free
input/output continuity, repeated/correction re-asks, and error cascades across
multi-turn sessions without returning raw text.

Risk thresholds for safety monitors are calibrated on healthy scores instead of guessed
(Schirmer et al., arXiv:2607.02510).
"""

import math
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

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


def calibrate_risk_threshold(
    calibration_scores: Sequence[float], target_fpr: float = 0.05
) -> float:
    """Pick the threshold that raises an alarm on at most `target_fpr` of healthy scores.

    Alarm when a live score is strictly below the returned threshold. Scores run from 0 to
    1 and a low one is bad, as for Anvil's graders. `calibration_scores` must come from
    traffic known to be healthy, without items whose grader failed.

    This is split conformal calibration. If the live score is exchangeable with `n`
    calibration scores, it falls below the k-th lowest of them with probability at most
    `k / (n + 1)`, for any score distribution and also with ties. The largest k within
    `target_fpr` is used. The limit applies to each score, averaged over calibration sets:
    one set can land a little above it, and a long stream still gives some false alarms.

    At least `1 / target_fpr - 1` scores are needed (19 for 0.05), because with fewer no
    threshold keeps the limit. Raises ValueError below that.
    """
    if not 0.0 < target_fpr < 1.0:
        raise ValueError(f"target_fpr must be between 0 and 1, got {target_fpr!r}")
    _check_scores("calibration_scores", calibration_scores)
    n = len(calibration_scores)
    # The small term undoes float rounding, as in 0.29 * 100 == 28.999999999999996.
    rank = min(n, math.floor(target_fpr * (n + 1) + 1e-9))
    if rank < 1:
        needed = max(1, math.ceil(1.0 / target_fpr - 1e-9) - 1)
        raise ValueError(
            f"calibration_scores needs at least {needed} scores for target_fpr={target_fpr}, got {n}"
        )
    return float(sorted(calibration_scores)[rank - 1])


_TEXT_KEYS = (
    "text",
    "content",
    "message",
    "messages",
    "query",
    "prompt",
    "question",
    "answer",
    "response",
    "output",
    "input",
    "body",
)
_ERROR_STATUSES = frozenset({"error", "failed", "timeout"})
_STOPWORDS = frozenset({
    "an", "and", "are", "as", "at", "be", "by", "can", "could", "did", "do", "does", "for",
    "from", "had", "has", "have", "if", "in", "is", "it", "its", "me", "my", "no", "not",
    "of", "on", "or", "our", "so", "that", "the", "this", "to", "was", "we", "were", "what",
    "when", "where", "which", "who", "will", "with", "would", "you", "your",
})
_WORD_RE = re.compile(r"[^\W_]+")
_ID_RE = re.compile(
    r"\b(?:[A-Za-z]+[-_#/][A-Za-z0-9_-]+|[A-Za-z]+\d+[A-Za-z0-9_-]*"
    r"|\d+[A-Za-z][A-Za-z0-9_-]*|[a-z]+[A-Z][A-Za-z0-9]*|\d{3,})\b"
)
_CORRECTION_RE = re.compile(
    r"\b(?:no,?\s+i\s+(?:meant|asked|said)|i\s+(?:meant|already\s+asked|still\s+need)"
    r"|try\s+again|please\s+repeat|repeat\s+that|wrong\s+(?:answer|result|format|one)"
    r"|still\s+(?:wrong|broken|missing|failing|incorrect)|not\s+what\s+i\s+(?:asked|meant|wanted)"
    r"|that(?:'s|\s+is)\s+(?:wrong|incorrect|not\s+(?:right|what))"
    r"|you\s+(?:forgot|missed|ignored|misunderstood))\b"
)


def _extract_text(value: Any, depth: int = 0) -> str:
    if value is None or depth > 4:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list | tuple):
        return " ".join(p for item in value if (p := _extract_text(item, depth + 1)))
    if isinstance(value, Mapping):
        for key in _TEXT_KEYS:
            if part := _extract_text(value.get(key), depth + 1):
                return part
    return ""


def _features(raw: Any) -> tuple[str, set[str], set[str]]:
    text = _extract_text(raw).strip()
    folded = text.casefold()
    words = {t for t in _WORD_RE.findall(folded) if len(t) > 1 or t.isdigit()} - _STOPWORDS
    return folded, words, {t.casefold() for t in _ID_RE.findall(text)}


def compute_session_coherence(turns: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute a normalized 0..1 heuristic coherence score and PII-free turn breakdown."""
    count, reasks, cascades, streak = len(turns), 0, 0, 0
    rows: list[dict[str, Any]] = []
    closures: list[float] = []
    recent: deque[tuple[str, set[str]]] = deque(maxlen=2)
    previous: tuple[set[str], set[str]] = (set(), set())
    for idx, turn in enumerate(turns):
        row = turn if isinstance(turn, Mapping) else {}
        question, words, identifiers = _features(row.get("input"))
        _, output_words, output_ids = _features(row.get("output"))
        status = row.get("status")
        is_error = isinstance(status, str) and status.casefold().strip() in _ERROR_STATUSES
        streak = streak + 1 if is_error else 0
        cascades += int(streak >= 2)
        lexical = id_overlap = closure = None
        is_correction = is_reask = False
        if idx > 0:
            if (previous[0] or previous[1]) and (words or identifiers):
                lexical = len(previous[0] & words) / len(words) if words else None
                id_overlap = (
                    len(previous[1] & identifiers) / len(identifiers) if identifiers else None
                )
                closure = (
                    0.6 * lexical + 0.4 * id_overlap
                    if lexical is not None and id_overlap is not None
                    else (id_overlap if id_overlap is not None else lexical)
                )
                if closure is not None:
                    closures.append(closure)
            is_correction = bool(question and _CORRECTION_RE.search(question))
            is_reask = is_correction or any(
                (question and question == past_text)
                or (len(words) >= 2 and len(words & past_words) / len(words | past_words) >= 0.75)
                for past_text, past_words in recent
            )
            reasks += int(is_reask)
        rows.append(
            {
                "index": idx,
                "is_reask": is_reask,
                "is_correction": is_correction,
                "lexical_overlap": None if lexical is None else round(lexical, 4),
                "identifier_overlap": None if id_overlap is None else round(id_overlap, 4),
                "transition_closure": None if closure is None else round(closure, 4),
                "is_error": is_error,
                "error_streak": streak,
            }
        )
        previous = (output_words, output_ids)
        recent.append((question, words))
    transitions = max(1, count - 1)
    reask_rate = reasks / transitions
    cascade_rate = cascades / transitions
    # Missing evidence starts at neutral. Observed failures still count.
    mean_closure = sum(closures) / len(closures) if closures else None
    baseline = 0.5 if mean_closure is None else 0.5 + 0.5 * mean_closure
    score = baseline - 0.3 * reask_rate - 0.2 * cascade_rate
    return {
        "coherence_score": round(max(0.0, min(1.0, score)), 4),
        "communication_closure": None if mean_closure is None else round(mean_closure, 4),
        "reask_rate": round(reask_rate, 4),
        "error_cascade_count": cascades,
        "turn_count": count,
        "turns": rows,
    }
