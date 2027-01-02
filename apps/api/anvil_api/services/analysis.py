"""Paired run comparison (plan/evaluation.md §4, ADR-0008).

Pure functions over plain dicts; lives in API per ADR-0014.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Hashable, Iterable, Mapping, Sequence
from statistics import NormalDist
from types import MappingProxyType
from typing import Any, Literal

import numpy as np

# ADR-0008 fixes these. They are not tuning knobs — moving them changes what
# the product claims, so a change here needs a superseding ADR.
BOOTSTRAP_RESAMPLES = 10_000
MIN_N = 30
CI_PERCENTILES = (2.5, 97.5)

# Fixed seed for reproducible CIs across requests.
BOOTSTRAP_SEED = 0

# For the minimum detectable effect: a two-sided test at alpha=0.05 with 80% power.
_MDE_Z = NormalDist().inv_cdf(1 - 0.05 / 2) + NormalDist().inv_cdf(0.80)
# The true difference that `required_n` is sized for, in score points.
DEFAULT_TARGET_DELTA = 0.05

# Bounds per-chunk index/value arrays during cluster bootstrap (~8 MB per int64/float64 array).
_BOOTSTRAP_CHUNK_ELEMENTS = 1_000_000

ClusterBy = Literal["session_id", "cluster_id"]

Verdict = str  # "improved" | "regressed" | "inconclusive"


# Matched against the start of the model name once any provider path is dropped.
_FAMILY_PREFIXES = (
    ("gpt-", "openai"),
    ("chatgpt-", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("claude-", "anthropic"),
    ("gemini-", "google"),
    ("gemma", "google"),
    ("llama", "meta"),
    ("mistral", "mistral"),
    ("mixtral", "mistral"),
    ("qwen", "alibaba"),
    ("deepseek", "deepseek"),
)
# Used when the name itself says nothing. A host such as `groq/` serves several
# families, so it is not listed.
_FAMILY_PROVIDERS = {"openai": "openai", "anthropic": "anthropic", "gemini": "google"}


def model_family(model: str | None) -> str | None:
    """Who made `model`, or `None` when the name does not say."""
    if not isinstance(model, str) or not model.strip():
        return None
    parts = model.strip().lower().split("/")
    for prefix, family in _FAMILY_PREFIXES:
        if parts[-1].startswith(prefix):
            return family
    return _FAMILY_PROVIDERS.get(parts[0]) if len(parts) > 1 else None


def self_enhancement_warnings(
    target_config: dict | None, grader_config: dict | None, judge_names: set[str]
) -> list[dict]:
    """One warning for each judge from the same family as the model it grades.

    Only models named in the run's config are compared: which model a judge
    falls back to is decided by the worker's keys, which the API cannot see.
    """
    target = target_config or {}
    if target.get("mode", "generate") != "generate":
        return []
    family = model_family(target.get("model"))
    if family is None:
        return []
    warnings = []
    for spec in (grader_config or {}).get("graders", []):
        judge = (spec.get("config") or {}).get("model")
        if spec.get("name") in judge_names and model_family(judge) == family:
            warnings.append(
                {
                    "code": "self_enhancement_bias",
                    "grader": spec["name"],
                    "message": (
                        f"Judge model {judge} is from the same family ({family}) as the "
                        f"evaluated model {target['model']}. Judges tend to score their own "
                        "family's output higher."
                    ),
                }
            )
    return warnings


def _usable(entry: Any) -> bool:
    """A score that can take part in a pair.

    A grader error is not a zero — it is an absence (plan/evaluation.md §3), so
    the pair is dropped rather than counted against the run.
    """
    return isinstance(entry, dict) and "error" not in entry and entry.get("score") is not None


def _mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar p-value over discordant pairs.

    Exact rather than chi-squared: at these sample sizes the discordant count is
    routinely under 10, where the chi-squared approximation is unreliable in
    precisely the direction that manufactures significance.
    """
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1))
    return min(1.0, 2.0 * tail / (2**n))


def _wilcoxon_signed_rank_normal(deltas: Sequence[float]) -> float:
    """Tie-corrected, two-sided normal approximation for paired signed ranks."""
    nonzero = [delta for delta in deltas if delta != 0.0]
    if not nonzero:
        return 1.0

    ordered = sorted((abs(delta), delta) for delta in nonzero)
    positive_rank_sum = 0.0
    squared_rank_sum = 0.0
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and ordered[end][0] == ordered[start][0]:
            end += 1

        # Average ranks handle ties; their squared sum gives the tie-corrected variance.
        average_rank = ((start + 1) + end) / 2.0
        squared_rank_sum += (end - start) * average_rank**2
        positive_rank_sum += sum(average_rank for _, delta in ordered[start:end] if delta > 0.0)
        start = end

    mean_rank_sum = len(ordered) * (len(ordered) + 1) / 4.0
    standard_deviation = math.sqrt(squared_rank_sum / 4.0)
    distance = max(0.0, abs(positive_rank_sum - mean_rank_sum) - 0.5)
    p_value = math.erfc(distance / (standard_deviation * math.sqrt(2.0)))
    return min(1.0, max(0.0, p_value))


def _bootstrap_ci(deltas: np.ndarray) -> tuple[float, float]:
    """Percentile CI of the mean paired delta, over `BOOTSTRAP_RESAMPLES`."""
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    idx = rng.integers(0, deltas.size, size=(BOOTSTRAP_RESAMPLES, deltas.size))
    means = deltas[idx].mean(axis=1)
    lo, hi = np.percentile(means, CI_PERCENTILES)
    return float(lo), float(hi)


def _normalize_cluster_value(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _extract_cluster_key(row: dict, cluster_by: ClusterBy) -> str | None:
    if cluster_by == "session_id":
        raw = row.get("session_id")
    else:
        metadata = row.get("metadata")
        raw = metadata.get("cluster_id") if isinstance(metadata, dict) else None
    return _normalize_cluster_value(raw)


def _cluster_key(
    row_a: dict,
    row_b: dict,
    item_id: uuid.UUID,
    cluster_by: ClusterBy,
) -> tuple[str, str | uuid.UUID]:
    """First valid cluster key across A and B, or a collision-free per-item fallback."""
    key = _extract_cluster_key(row_a, cluster_by)
    if key is None:
        key = _extract_cluster_key(row_b, cluster_by)
    if key is not None:
        return ("cluster", key)
    return ("item", item_id)


def _aggregate_clusters(
    deltas: np.ndarray,
    cluster_ids: Sequence[Hashable],
) -> tuple[np.ndarray, np.ndarray]:
    """Aggregate item deltas into per-cluster sums and counts in first-seen order."""
    indices: dict[Hashable, int] = {}
    group = [indices.setdefault(key, len(indices)) for key in cluster_ids]
    return np.bincount(group, weights=deltas), np.bincount(group)


def _bootstrap_cluster_ci(
    cluster_sums: np.ndarray,
    cluster_counts: np.ndarray,
) -> tuple[float, float]:
    """Percentile CI of the item-weighted mean via seeded cluster (block) bootstrap.

    Whole clusters are resampled with replacement and each resample computes
    ``sum(cluster_sums) / sum(cluster_counts)`` in bounded-memory chunks.
    """
    n_clusters = cluster_sums.size
    if n_clusters == 1:
        mean = float(cluster_sums[0] / cluster_counts[0])
        return mean, mean

    rng = np.random.default_rng(BOOTSTRAP_SEED)
    chunk_size = max(1, _BOOTSTRAP_CHUNK_ELEMENTS // n_clusters)
    means = np.empty(BOOTSTRAP_RESAMPLES, dtype=float)
    for start in range(0, BOOTSTRAP_RESAMPLES, chunk_size):
        size = min(chunk_size, BOOTSTRAP_RESAMPLES - start)
        idx = rng.integers(0, n_clusters, size=(size, n_clusters))
        totals = cluster_sums[idx].sum(axis=1)
        counts = cluster_counts[idx].sum(axis=1)
        means[start : start + size] = totals / counts
    lo, hi = np.percentile(means, CI_PERCENTILES)
    return float(lo), float(hi)


def _resolution(
    deltas: np.ndarray,
    target_delta: float,
    clusters: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, float | int | None]:
    """How small a true difference this comparison could have detected.

    Separates "the runs are about the same" from "there is too little data to tell"
    (Kotawala, arXiv:2605.30315). `mde_80` is the smallest true mean delta found 80% of
    the time at alpha=0.05. `required_n` is the number of paired items that detects
    `target_delta`, and `resolution_ratio` is `n / required_n`, so below 1 means
    under-resolved. They are a normal approximation, and never change the verdict.

    `clusters` holds per-cluster sums and counts. Items in a cluster are not independent,
    so the spread is then taken between clusters. With one item per cluster this is the
    ordinary sample standard deviation.

    All None when the spread is unknown: fewer than two independent units, or no spread at
    all. Identical deltas do not show that the true spread is zero.
    """
    unknown = {"mde_80": None, "required_n": None, "resolution_ratio": None}
    n = deltas.size
    sums, counts = clusters if clusters is not None else (deltas, np.ones(n))
    units = sums.size
    if units < 2:
        return unknown
    residuals = sums - counts * deltas.mean()
    s_d = math.sqrt(float((residuals**2).sum()) * units / ((units - 1) * n))
    if s_d < 1e-9:  # Equal deltas such as 0.3 - 0.2 still differ by float rounding.
        return unknown
    required_n = math.ceil((_MDE_Z * s_d / target_delta) ** 2)
    return {
        "mde_80": _MDE_Z * s_d / math.sqrt(n),
        "required_n": required_n,
        "resolution_ratio": n / required_n,
    }


def _single_run_ci(values: list[float]) -> list[float] | None:
    """95% CI of one grader's mean over one run, or `None` below two scores.

    Each item is its own cluster, which is an ordinary bootstrap of the mean
    that holds only a chunk of the resamples in memory at a time.
    """
    if len(values) < 2:
        return None
    scores = np.asarray(values, dtype=float)
    return list(_bootstrap_cluster_ci(scores, np.ones(scores.size)))


def add_grader_cis(summary: dict, score_rows: list[dict | None]) -> dict:
    """A copy of a run summary with a `ci` beside each grader's mean.

    Errored and unscored entries are left out, as they are from the mean.
    """
    graders = {
        name: {
            **stats,
            "ci": _single_run_ci(
                [
                    float(row[name]["score"])
                    for row in score_rows
                    if row and _usable(row.get(name))
                ]
            ),
        }
        for name, stats in (summary.get("graders") or {}).items()
    }
    return {**summary, "graders": graders}


def calibrate_risk_threshold(scores: Sequence[float], target_fpr: float = 0.05) -> float:
    """Pick the threshold that at most `target_fpr` of healthy scores fall below.

    Split conformal calibration, as in `anvil_worker/drift.py`, which explains the
    guarantee. The services share no code (ADR-0014), so keep the two in step; the worker
    tests compare them. Raises ValueError with fewer than `1 / target_fpr - 1` scores.
    """
    n = len(scores)
    # The small term undoes float rounding, as in 0.29 * 100 == 28.999999999999996.
    rank = min(n, math.floor(target_fpr * (n + 1) + 1e-9))
    if rank < 1:
        needed = max(1, math.ceil(1.0 / target_fpr - 1e-9) - 1)
        raise ValueError(
            f"A target_fpr of {target_fpr} needs at least {needed} healthy scores, found {n}."
        )
    return float(sorted(scores)[rank - 1])


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    return float(np.percentile(np.asarray(values, dtype=float), pct))


def _mean(values: list[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def _delta(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else b - a


def estimate_required_n(
    *,
    mde: float,
    baseline_std: float,
    alpha: float = 0.05,
    power: float = 0.8,
    correlation: float | None = None,
) -> int:
    """Items needed to detect `mde` at the given alpha/power, with the MIN_N floor.

    Without `correlation` this is the per-group size for two independent sets;
    with it, the number of paired items, using the standard deviation of the
    paired difference, `baseline_std * sqrt(2 * (1 - correlation))`.
    """
    z = NormalDist().inv_cdf(1 - alpha / 2) + NormalDist().inv_cdf(power)
    if correlation is None:
        raw = 2 * ((z * baseline_std) / mde) ** 2
    else:
        raw = ((z * baseline_std * math.sqrt(2 * (1 - correlation))) / mde) ** 2
    return max(MIN_N, math.ceil(raw))


def compare_grader(
    grader: str,
    pairs: list[tuple[float, float, bool]],
    cluster_ids: Sequence[Hashable] | None = None,
    target_delta: float = DEFAULT_TARGET_DELTA,
) -> dict:
    """Statistics for one grader over its paired scores.

    `pairs` is (score_a, score_b, tautological) in a stable order — the caller
    sorts, because the bootstrap must be reproducible. When `cluster_ids` is
    provided, whole clusters are bootstrapped while preserving the item-weighted
    mean, `cluster_count` is included, ADR-0008's minimum-n check applies to
    independent clusters, and exact McNemar is omitted when units repeat.

    `mde_80`, `required_n` and `resolution_ratio` say how small a difference the data can
    resolve, with `required_n` sized for a true delta of `target_delta`.
    """
    if not target_delta > 0:
        raise ValueError(f"target_delta must be above 0, got {target_delta!r}")
    n = len(pairs)
    tautological = sum(1 for *_, taut in pairs if taut)
    scores_a = [a for a, _, _ in pairs]
    scores_b = [b for _, b, _ in pairs]

    result: dict[str, Any] = {
        "grader": grader,
        "n": n,
        "mean_a": _mean(scores_a),
        "mean_b": _mean(scores_b),
        "delta": _delta(_mean(scores_a), _mean(scores_b)),
        "ci": None,
        "p_value": None,
        "significant": False,
        "verdict": "inconclusive",
        "reason": None,
        "tautological_pairs": tautological,
        "mde_80": None,
        "required_n": None,
        "resolution_ratio": None,
    }

    cluster_count: int | None = None
    if cluster_ids is not None:
        if len(cluster_ids) != n:
            raise ValueError(
                f"cluster_ids length ({len(cluster_ids)}) must match pairs length ({n})"
            )
        cluster_count = len(set(cluster_ids))
        result["cluster_count"] = cluster_count

    if n == 0:
        result["reason"] = "no_paired_scores"
        return result

    # Both sides graded against own output; zero delta would be false confidence (ADR-0018).
    if tautological == n:
        result["reason"] = "tautological"
        return result

    deltas = np.asarray([b - a for a, b, _ in pairs], dtype=float)
    if cluster_ids is not None:
        cluster_sums, cluster_counts = _aggregate_clusters(deltas, cluster_ids)
        lo, hi = _bootstrap_cluster_ci(cluster_sums, cluster_counts)
        result |= _resolution(deltas, target_delta, (cluster_sums, cluster_counts))
    else:
        lo, hi = _bootstrap_ci(deltas)
        result |= _resolution(deltas, target_delta)
    result["ci"] = [lo, hi]

    has_repeated_units = cluster_count is not None and cluster_count < n
    # Both tests assume independent pairs, so omit them when cluster IDs repeat.
    if not has_repeated_units:
        # Infer binary from data so 0/1 plugin graders keep exact McNemar.
        if all(s in (0.0, 1.0) for s in scores_a + scores_b):
            only_a = sum(1 for a, b, _ in pairs if a == 1.0 and b == 0.0)
            only_b = sum(1 for a, b, _ in pairs if a == 0.0 and b == 1.0)
            result["p_value"] = _mcnemar_exact(only_a, only_b)
        else:
            result["p_value"] = _wilcoxon_signed_rank_normal(deltas.tolist())

    ci_spans_zero = lo <= 0.0 <= hi
    effective_n = cluster_count if cluster_count is not None else n
    if effective_n < MIN_N:
        result["reason"] = "insufficient_data"
    elif ci_spans_zero:
        result["reason"] = "ci_contains_zero"
    else:
        result["significant"] = True
        result["verdict"] = "improved" if result["delta"] > 0 else "regressed"

    return result


def _adjust_p_values(values: Sequence[float | None]) -> tuple[list[float | None], list[float | None]]:
    """Holm (family-wise error) and Benjamini-Hochberg (false discovery rate).

    Rank only graders with a test, then write back in the original grader order.
    The running maximum and minimum keep adjustments monotone, including ties.
    """
    ranked = sorted((p, i) for i, p in enumerate(values) if p is not None)
    m = len(ranked)
    holm: list[float | None] = [None] * len(values)
    bh: list[float | None] = [None] * len(values)

    upper = 0.0
    for rank, (p, i) in enumerate(ranked):
        upper = max(upper, min(1.0, (m - rank) * p))
        holm[i] = upper

    lower = 1.0
    for rank in range(m, 0, -1):
        p, i = ranked[rank - 1]
        lower = min(lower, p * m / rank)
        bh[i] = lower

    return holm, bh


def compare_runs(
    run_a: dict,
    run_b: dict,
    results_a: Iterable[dict],
    results_b: Iterable[dict],
    cluster_by: ClusterBy | None = None,
) -> dict:
    """Compares two runs over the intersection of their item snapshots.

    The dataset can change between runs — items added, items deleted — so the
    snapshots (`eval_runs.item_ids`, frozen at claim) are what make the
    comparison paired at all. Anything outside the intersection is not
    comparable and is excluded, with `compared_items` vs each run's total left
    visible so a shrunken comparison cannot pass for a whole one.

    When `cluster_by` is set (`"session_id"` or `"cluster_id"`), each paired
    item uses the first valid key across runs A and B (falling back to a unique
    per-item group), whole groups are block-bootstrapped, and each grader adds
    `cluster_count` counted after dropping unusable pairs.
    """
    if cluster_by not in (None, "session_id", "cluster_id"):
        raise ValueError(f"Invalid cluster_by {cluster_by!r}")

    ids_a = {uuid.UUID(str(i)) for i in (run_a.get("item_ids") or [])}
    ids_b = {uuid.UUID(str(i)) for i in (run_b.get("item_ids") or [])}
    intersection = sorted(ids_a & ids_b)

    by_item_a = {r["item_id"]: r for r in results_a}
    by_item_b = {r["item_id"]: r for r in results_b}

    graders: list[str] = []
    for run in (run_a, run_b):
        for spec in ((run.get("grader_config") or {}).get("graders") or []):
            name = spec.get("name")
            if name and name not in graders:
                graders.append(name)

    per_grader = []
    for grader in graders:
        pairs: list[tuple[float, float, bool]] = []
        cluster_ids = []
        for item_id in intersection:
            ra, rb = by_item_a.get(item_id), by_item_b.get(item_id)
            if ra is None or rb is None:
                continue
            ea = (ra.get("scores") or {}).get(grader)
            eb = (rb.get("scores") or {}).get(grader)
            if not _usable(ea) or not _usable(eb):
                continue
            pairs.append(
                (
                    float(ea["score"]),
                    float(eb["score"]),
                    bool(ea.get("tautological") or eb.get("tautological")),
                )
            )
            if cluster_by is not None:
                cluster_ids.append(_cluster_key(ra, rb, item_id, cluster_by))
        per_grader.append(compare_grader(grader, pairs, cluster_ids if cluster_by else None))

    p_values = [stats["p_value"] for stats in per_grader]
    holm, bh = _adjust_p_values(p_values)
    for stats, p_holm, p_bh in zip(per_grader, holm, bh, strict=True):
        stats["p_adjusted_holm"] = p_holm
        stats["p_adjusted_bh"] = p_bh

    multiple_testing = None
    tested = sum(p is not None for p in p_values)
    if tested > 1:
        multiple_testing = (
            f"Holm and Benjamini-Hochberg adjustments cover {tested} graders. "
            "Verdicts still use the original paired confidence intervals and sample-size rules."
        )

    def _run_metrics(by_item: dict) -> dict:
        rows = [by_item[i] for i in intersection if i in by_item]
        latencies = [float(r["latency_ms"]) for r in rows if r.get("latency_ms") is not None]
        costs = [float(r["cost_usd"]) for r in rows if r.get("cost_usd") is not None]
        return {
            "mean_latency_ms": _mean(latencies),
            "p95_latency_ms": _percentile(latencies, 95),
            "total_cost_usd": sum(costs) if costs else 0.0,
            "mean_cost_usd": _mean(costs),
        }

    metrics_a, metrics_b = _run_metrics(by_item_a), _run_metrics(by_item_b)

    return {
        "run_a": {"id": str(run_a["id"]), "name": run_a.get("name"), "total_items": len(ids_a)},
        "run_b": {"id": str(run_b["id"]), "name": run_b.get("name"), "total_items": len(ids_b)},
        "compared_items": len(intersection),
        "partial": len(intersection) < max(len(ids_a), len(ids_b)),
        "graders": per_grader,
        "multiple_testing": multiple_testing,
        "latency": {
            "a": metrics_a["mean_latency_ms"],
            "b": metrics_b["mean_latency_ms"],
            "delta": _delta(metrics_a["mean_latency_ms"], metrics_b["mean_latency_ms"]),
            "p95_a": metrics_a["p95_latency_ms"],
            "p95_b": metrics_b["p95_latency_ms"],
            "p95_delta": _delta(metrics_a["p95_latency_ms"], metrics_b["p95_latency_ms"]),
        },
        "cost": {
            "a": metrics_a["total_cost_usd"],
            "b": metrics_b["total_cost_usd"],
            "delta": _delta(metrics_a["total_cost_usd"], metrics_b["total_cost_usd"]),
            "mean_a": metrics_a["mean_cost_usd"],
            "mean_b": metrics_b["mean_cost_usd"],
        },
    }


READINESS_WEIGHTS: Mapping[str, float] = MappingProxyType(
    {"quality": 0.4, "latency": 0.2, "cost": 0.2, "reliability": 0.2}
)
# Latency and cost have no budget that suits every product, so without one they are not scored.
READINESS_BUDGETS: Mapping[str, float | None] = MappingProxyType(
    {"latency": None, "cost": None, "reliability": 0.0}
)


def _within_budget(actual: float, budget: float) -> float:
    """1 up to the budget, then falling in proportion: twice the budget scores 0.5."""
    return 1.0 if actual <= budget else budget / actual


def compute_readiness_score(
    quality: float | None,
    p95_latency_ms: float | None,
    mean_cost_usd: float | None,
    error_rate: float | None,
    weights: Mapping[str, float] | None = None,
    budgets: Mapping[str, float | None] | None = None,
) -> dict:
    """Weighted mean of quality, latency, cost and reliability, each in `[0, 1]`.

    `weights` and `budgets` override the defaults per dimension. Weights are
    relative. The budgets are the highest p95 latency, mean cost per item and
    error rate that still score 1.

    A dimension that was not measured or has no budget gets no score and no
    weight, and the others share its weight. Without a quality score there is no
    composite, because fast and cheap says nothing about a run nobody graded.
    """
    weights = {**READINESS_WEIGHTS, **(weights or {})}
    budgets = {**READINESS_BUDGETS, **(budgets or {})}
    if unknown := (weights.keys() - READINESS_WEIGHTS.keys()) | (
        budgets.keys() - READINESS_BUDGETS.keys()
    ):
        raise ValueError(f"unknown readiness dimension: {', '.join(sorted(unknown))}")
    if not all(math.isfinite(w) and w >= 0 for w in weights.values()):
        raise ValueError("readiness weights must be finite and not negative")
    if not all(b is None or (math.isfinite(b) and b >= 0) for b in budgets.values()):
        raise ValueError("readiness budgets must be finite and not negative")
    if weights["quality"] == 0:
        raise ValueError("the quality weight must be more than 0")

    values = {
        "quality": quality,
        "latency": p95_latency_ms,
        "cost": mean_cost_usd,
        "reliability": error_rate,
    }
    scores: dict[str, float | None] = dict.fromkeys(values)
    if quality is not None:
        scores["quality"] = min(1.0, max(0.0, quality))
    for name in ("latency", "cost"):
        if values[name] is not None and budgets[name] is not None:
            scores[name] = _within_budget(values[name], budgets[name])
    if error_rate is not None and budgets["reliability"] is not None:
        # Compares the share that worked, so that a budget of 0 is still a scale.
        allowed = min(1.0, budgets["reliability"])
        scores["reliability"] = (
            1.0 if error_rate <= allowed else max(0.0, 1.0 - error_rate) / (1.0 - allowed)
        )

    total = sum(weights[name] for name, score in scores.items() if score is not None)
    dimensions = {
        name: {
            "value": values[name],
            "budget": budgets.get(name),
            "score": score,
            "weight": weights[name] / total if score is not None and total else 0.0,
            "over_budget": (
                score is not None and name in budgets and values[name] > budgets[name]
            ),
        }
        for name, score in scores.items()
    }
    return {
        "score": (
            None
            if quality is None
            else sum(d["weight"] * d["score"] for d in dimensions.values() if d["score"] is not None)
        ),
        "dimensions": dimensions,
    }


def run_readiness(
    summary: Mapping[str, Any],
    weights: Mapping[str, float] | None = None,
    budgets: Mapping[str, float | None] | None = None,
) -> dict:
    """`compute_readiness_score` for the summary a worker stored on a finished run."""
    graders = summary.get("graders") or {}
    means = [
        g["mean"]
        for g in graders.values()
        # An output graded against itself can only be right, so it says nothing (ADR-0018).
        if g.get("mean") is not None and g.get("tautological_items", 0) < g.get("scored_items", 0)
    ]
    items = summary.get("total_items") or 0
    # An item whose target call failed has no grades at all, so count the ones that should be there.
    expected = items * len(graders)
    scored = sum(g.get("scored_items", 0) for g in graders.values())
    # The worker stores 0 when it knows no price, which must not look like a free run.
    cost = summary.get("total_cost_usd")
    return compute_readiness_score(
        quality=_mean(means),
        p95_latency_ms=summary.get("p95_latency_ms"),
        mean_cost_usd=cost / items if cost and items else None,
        error_rate=max(0, expected - scored) / expected if expected else None,
        weights=weights,
        budgets=budgets,
    )


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _extract_pareto_metrics(
    run: Mapping[str, Any], grader: str | None = None
) -> tuple[float | None, float | None, float | None]:
    """Extract `(quality, p95_latency_ms, mean_cost_usd)` from a run or its worker summary."""
    summary = run.get("summary") or {}
    graders = summary.get("graders") or {}

    if "quality" in run:
        quality = _finite_number(run["quality"])
    elif grader is not None:
        stats = graders.get(grader) or {}
        if stats.get("mean") is not None and stats.get("tautological_items", 0) < stats.get(
            "scored_items", 0
        ):
            quality = _finite_number(stats["mean"])
        else:
            quality = None
    else:
        means = [
            float(g["mean"])
            for g in graders.values()
            if g.get("mean") is not None
            and g.get("tautological_items", 0) < g.get("scored_items", 0)
        ]
        quality = _finite_number(_mean(means))

    if "p95_latency_ms" in run:
        latency = _finite_number(run["p95_latency_ms"])
    else:
        latency = _finite_number(summary.get("p95_latency_ms"))

    if "mean_cost_usd" in run:
        cost = _finite_number(run["mean_cost_usd"])
    else:
        total_cost = _finite_number(summary.get("total_cost_usd"))
        items = summary.get("total_items") or 0
        # The worker stores 0 when it knows no price, which must not look like a free run.
        cost = (total_cost / items) if total_cost and items else None

    return quality, latency, cost


def _dominates(
    candidate: tuple[float | None, float | None, float | None],
    other: tuple[float | None, float | None, float | None],
) -> bool:
    """Return True iff `candidate` strictly dominates `other` on `(quality ↑, latency ↓, cost ↓)`.

    Missing metrics never confer dominance: `candidate` must supply every metric
    that `other` measured, be at least as good on all of them, and strictly better
    on at least one. Runs without quality neither dominate nor get dominated.
    """
    cand_q, cand_lat, cand_cost = candidate
    other_q, other_lat, other_cost = other
    if cand_q is None or other_q is None:
        return False

    pairs: list[tuple[float, float, int]] = [(cand_q, other_q, 1)]
    for cand_v, other_v in ((cand_lat, other_lat), (cand_cost, other_cost)):
        if other_v is not None:
            if cand_v is None:
                return False
            pairs.append((cand_v, other_v, -1))

    strictly_better = False
    for cand_v, other_v, direction in pairs:
        delta = (cand_v - other_v) * direction
        if delta < 0:
            return False
        if delta > 0:
            strictly_better = True
    return strictly_better


def compute_pareto_frontier(
    runs: Iterable[Mapping[str, Any]], grader: str | None = None
) -> list[dict[str, Any]]:
    """Tag each run with `is_pareto_optimal` across `(quality ↑, p95_latency_ms ↓, mean_cost_usd ↓)`.

    Deduplicates identical metric tuples and evaluates dominance against the
    running frontier in `(-quality, latency, cost)` order, which is exact
    because a dominator must appear earlier under that ordering and dominance
    is transitive across metric subsets.

    Runs missing a quality score are retained with `is_pareto_optimal=False` so
    callers still see every completed run on the dataset.
    """
    run_list = list(runs)
    metrics = [_extract_pareto_metrics(run, grader=grader) for run in run_list]

    unique_with_q = {m for m in metrics if m[0] is not None}
    ordered = sorted(
        unique_with_q,
        key=lambda m: (
            -m[0],  # type: ignore[operator]
            m[1] if m[1] is not None else math.inf,
            m[2] if m[2] is not None else math.inf,
        ),
    )

    frontier: list[tuple[float | None, float | None, float | None]] = []
    optimal_set: set[tuple[float | None, float | None, float | None]] = set()
    for candidate in ordered:
        if any(_dominates(existing, candidate) for existing in frontier):
            continue
        frontier.append(candidate)
        optimal_set.add(candidate)

    results: list[dict[str, Any]] = []
    for idx, run in enumerate(run_list):
        metric = metrics[idx]
        quality, latency, cost = metric
        results.append(
            {
                "id": run["id"],
                "name": run.get("name"),
                "quality": quality,
                "p95_latency_ms": latency,
                "mean_cost_usd": cost,
                "is_pareto_optimal": metric in optimal_set,
            }
        )
    return results
