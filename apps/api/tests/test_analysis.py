"""Comparison statistics (plan/evaluation.md §4, ADR-0008).

No services needed — `analysis.py` is pure functions over dicts.

The tests that matter here are the ones about *refusing* to call a result: a
statistics module that only proves it can find an effect is half-tested, and
the half it skipped is the half this product exists for.
"""

import math
import uuid

import numpy as np
import pytest
from anvil_api.schemas.evaluation import RunComparison
from anvil_api.services.analysis import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    CI_PERCENTILES,
    MIN_N,
    _mcnemar_exact,
    compare_grader,
    compare_runs,
    compute_pareto_frontier,
)


def pairs(values, tautological=False):
    """(a, b) tuples → the (a, b, tautological) triples compare_grader takes."""
    return [(float(a), float(b), tautological) for a, b in values]


# ---- the honesty rule -------------------------------------------------------


def test_small_n_is_inconclusive_however_large_the_gap():
    """n=5 with every item improving 0 → 1. The delta could not be more
    obvious, and it is still not enough data to call it (ADR-0008)."""
    result = compare_grader("accuracy", pairs([(0, 1)] * 5))

    assert result["delta"] == 1.0
    assert result["verdict"] == "inconclusive"
    assert result["reason"] == "insufficient_data"
    assert result["significant"] is False


def test_a_clear_shift_at_adequate_n_is_called():
    """40 items, every one improving. Nothing subtle — if this reads
    inconclusive the module is broken in the other direction."""
    result = compare_grader("accuracy", pairs([(0, 1)] * 40))

    assert result["verdict"] == "improved"
    assert result["significant"] is True
    assert result["delta"] == 1.0
    lo, hi = result["ci"]
    assert lo > 0


def test_a_clear_regression_is_called_a_regression():
    result = compare_grader("accuracy", pairs([(1, 0)] * 40))

    assert result["verdict"] == "regressed"
    assert result["significant"] is True
    assert result["delta"] == -1.0
    assert result["ci"][1] < 0


def test_noise_at_adequate_n_is_inconclusive():
    """40 items split evenly between improving and regressing: mean delta 0.
    The CI must straddle zero and the verdict must decline."""
    result = compare_grader("accuracy", pairs([(0, 1)] * 20 + [(1, 0)] * 20))

    assert result["delta"] == 0.0
    assert result["verdict"] == "inconclusive"
    assert result["reason"] == "ci_contains_zero"
    lo, hi = result["ci"]
    assert lo <= 0 <= hi


def test_identical_runs_are_inconclusive_not_a_pass():
    """Comparing a run against itself is delta 0 with a tight CI. It must never
    read as 'no regression, confirmed' — that is a claim about the change, and
    there was no change."""
    result = compare_grader("accuracy", pairs([(1, 1)] * 40))

    assert result["delta"] == 0.0
    assert result["verdict"] == "inconclusive"
    assert result["reason"] == "ci_contains_zero"


def test_min_n_boundary():
    """The rule is n < 30, so 29 declines and 30 is allowed to speak."""
    assert compare_grader("g", pairs([(0, 1)] * (MIN_N - 1)))["reason"] == "insufficient_data"
    assert compare_grader("g", pairs([(0, 1)] * MIN_N))["verdict"] == "improved"


# ---- tautological scores (ADR-0018) ----------------------------------------


def test_all_tautological_pairs_refuse_to_compare():
    """Both sides graded against their own output. A zero delta here would
    report 'no regression' when the truth is that nothing was measured."""
    result = compare_grader("exact_match", pairs([(1, 1)] * 40, tautological=True))

    assert result["verdict"] == "inconclusive"
    assert result["reason"] == "tautological"
    assert result["tautological_pairs"] == 40
    # Refused before the bootstrap ran — there is nothing to put an interval on.
    assert result["ci"] is None


def test_some_tautological_pairs_are_counted_but_still_compared():
    """A partly-tautological grader is degraded, not void. The count is
    surfaced so the reader can discount it."""
    result = compare_grader(
        "exact_match", pairs([(0, 1)] * 35) + pairs([(1, 1)] * 5, tautological=True)
    )

    assert result["tautological_pairs"] == 5
    assert result["n"] == 40
    assert result["verdict"] == "improved"


# ---- McNemar ----------------------------------------------------------------


def test_mcnemar_matches_hand_computed_values():
    """Two-sided exact binomial over discordant pairs.

    n=10, k=1: 2 * (C(10,0) + C(10,1)) / 2^10 = 2 * 11 / 1024.
    """
    assert _mcnemar_exact(9, 1) == pytest.approx(2 * 11 / 1024)
    # No discordant pairs: nothing distinguishes the runs.
    assert _mcnemar_exact(0, 0) == 1.0
    # A perfectly even split is as unsurprising as it gets — p clamps at 1.0.
    assert _mcnemar_exact(5, 5) == 1.0


def test_binary_uses_mcnemar_and_continuous_uses_wilcoxon():
    """Binary graders keep exact McNemar; continuous scores use signed ranks."""
    binary = compare_grader("g", pairs([(0, 1)] * 20 + [(1, 1)] * 20))
    continuous = compare_grader("g", pairs([(0.4, 0.7)] * 40))

    assert binary["p_value"] == pytest.approx(2 / 2**20)
    assert continuous["p_value"] is not None
    assert 0.0 <= continuous["p_value"] <= 1.0
    assert continuous["ci"] is not None


def test_continuous_signed_rank_detects_clear_directional_change():
    result = compare_grader("g", pairs([(0.1, 0.1 + i * 0.01) for i in range(1, 41)]))

    assert result["p_value"] is not None
    assert result["p_value"] < 0.001


def test_continuous_signed_rank_uses_average_ranks_for_ties():
    result = compare_grader("g", pairs([(0.0, 0.25), (0.0, 0.25), (0.0, 0.25), (0.0, 0.75)]))

    expected = math.erfc((4.5 / math.sqrt(7)) / math.sqrt(2))
    assert result["p_value"] == pytest.approx(expected)


def test_continuous_signed_rank_all_zero_deltas_return_one():
    result = compare_grader("g", pairs([(0.4, 0.4)] * 4))

    assert result["p_value"] == 1.0


def test_continuous_signed_rank_handles_small_and_empty_samples():
    small = compare_grader("g", pairs([(0.4, 0.7)]))
    empty = compare_grader("g", [])

    assert small["p_value"] == 1.0
    assert empty["p_value"] is None


def test_mcnemar_is_exact_not_approximated():
    """Chi-squared would overstate significance at these counts; the exact test
    is the reason this is not a one-liner. 3 discordant pairs, all one way:
    2 * C(3,0) / 2^3 = 0.25 — nowhere near significant, as it should be."""
    assert _mcnemar_exact(0, 3) == pytest.approx(0.25)


# ---- pairing and intersection ----------------------------------------------


def _run(run_id, item_ids, graders=("accuracy",), name="run"):
    return {
        "id": run_id,
        "name": name,
        "item_ids": [str(i) for i in item_ids],
        "grader_config": {"graders": [{"name": g, "config": {}} for g in graders]},
    }


def _result(item_id, score, **kw):
    row = {
        "item_id": item_id,
        "scores": {"accuracy": {"score": score}} if score is not None else {},
        "latency_ms": kw.get("latency_ms", 100),
        "cost_usd": kw.get("cost_usd", 0.001),
    }
    row["scores"].update(kw.get("extra_scores", {}))
    if "session_id" in kw:
        row["session_id"] = kw["session_id"]
    if "metadata" in kw:
        row["metadata"] = kw["metadata"]
    return row


def test_adjustments_preserve_single_grader_p_value():
    items = [uuid.uuid4() for _ in range(40)]
    out = compare_runs(
        _run("a", items),
        _run("b", items),
        [_result(i, 0.0) for i in items],
        [_result(i, 1.0) for i in items],
    )
    grader = out["graders"][0]
    assert grader["p_adjusted_holm"] == grader["p_adjusted_bh"] == grader["p_value"]
    assert grader["verdict"] == "improved"
    assert out["multiple_testing"] is None


def test_adjustments_keep_grader_order_and_exclude_missing_tests():
    # Four and six discordant pairs give exact p-values of 1/8 and 1/32.
    # Only three graders have tests. The two tied p-values must stay equal.
    items = [uuid.uuid4() for _ in range(6)]
    graders = ("accuracy", "first", "unscored", "last")

    def rows(score):
        return [
            _result(
                item,
                score if j < 4 else 0.0,
                extra_scores={
                    "first": {"score": score},
                    "last": {"score": score},
                },
            )
            for j, item in enumerate(items)
        ]

    out = compare_runs(_run("a", items, graders), _run("b", items, graders), rows(0.0), rows(1.0))
    # Exercise the API response model too: undeclared fields would be dropped.
    result = RunComparison.model_validate(out).model_dump()
    assert result["multiple_testing"]
    stats = result["graders"]
    assert [g["grader"] for g in stats] == list(graders)
    assert [g["p_value"] for g in stats] == [1 / 8, 1 / 32, None, 1 / 32]
    assert [g["p_adjusted_holm"] for g in stats] == [1 / 8, 3 / 32, None, 3 / 32]
    assert [g["p_adjusted_bh"] for g in stats] == [1 / 8, 3 / 64, None, 3 / 64]
    assert all(g["verdict"] == "inconclusive" and not g["significant"] for g in stats)


def test_no_adjustment_without_any_p_values():
    items = [uuid.uuid4()]
    out = compare_runs(_run("a", items), _run("b", items), [], [])
    grader = out["graders"][0]
    assert grader["p_value"] is grader["p_adjusted_holm"] is grader["p_adjusted_bh"] is None
    assert out["multiple_testing"] is None


def test_comparison_is_restricted_to_the_snapshot_intersection():
    """The dataset grew between runs. Only the shared items are comparable, and
    the response has to say so or a partial comparison passes for a whole one."""
    shared = [uuid.uuid4() for _ in range(8)]
    only_b = [uuid.uuid4() for _ in range(4)]

    out = compare_runs(
        _run("a", shared),
        _run("b", shared + only_b),
        [_result(i, 0.0) for i in shared],
        [_result(i, 1.0) for i in shared + only_b],
    )

    assert out["compared_items"] == 8
    assert out["partial"] is True
    assert out["run_a"]["total_items"] == 8
    assert out["run_b"]["total_items"] == 12
    assert out["graders"][0]["n"] == 8


def test_identical_snapshots_are_not_partial():
    items = [uuid.uuid4() for _ in range(5)]
    out = compare_runs(
        _run("a", items),
        _run("b", items),
        [_result(i, 1.0) for i in items],
        [_result(i, 1.0) for i in items],
    )
    assert out["partial"] is False
    assert out["compared_items"] == 5


def test_disjoint_snapshots_compare_nothing_rather_than_erroring():
    out = compare_runs(
        _run("a", [uuid.uuid4() for _ in range(3)]),
        _run("b", [uuid.uuid4() for _ in range(3)]),
        [],
        [],
    )
    assert out["compared_items"] == 0
    assert out["graders"][0]["verdict"] == "inconclusive"
    assert out["graders"][0]["reason"] == "no_paired_scores"


def test_a_grader_error_on_either_side_drops_the_pair():
    """An errored grader is an absence, not a zero (plan/evaluation.md §3).
    Scoring it 0 would invent a regression out of a provider timeout."""
    items = [uuid.uuid4() for _ in range(4)]
    results_a = [_result(i, 1.0) for i in items]
    results_b = [_result(i, 1.0) for i in items]
    results_b[0]["scores"]["accuracy"] = {"error": "grader timed out after 30s"}

    out = compare_runs(_run("a", items), _run("b", items), results_a, results_b)

    grader = out["graders"][0]
    assert grader["n"] == 3, "errored pair was counted instead of dropped"
    assert grader["mean_b"] == 1.0, "error was averaged in as a zero"


def test_graders_present_in_only_one_run_still_appear():
    """Run B added a grader. It cannot be compared, but silently dropping it
    would hide that B measured something A did not."""
    items = [uuid.uuid4() for _ in range(4)]
    out = compare_runs(
        _run("a", items, graders=("accuracy",)),
        _run("b", items, graders=("accuracy", "tone")),
        [_result(i, 1.0) for i in items],
        [_result(i, 1.0) for i in items],
    )

    names = [g["grader"] for g in out["graders"]]
    assert names == ["accuracy", "tone"]
    tone = next(g for g in out["graders"] if g["grader"] == "tone")
    assert tone["n"] == 0
    assert tone["reason"] == "no_paired_scores"


def test_latency_and_cost_are_compared_over_the_intersection():
    items = [uuid.uuid4() for _ in range(4)]
    out = compare_runs(
        _run("a", items),
        _run("b", items),
        [_result(i, 1.0, latency_ms=100, cost_usd=0.001) for i in items],
        [_result(i, 1.0, latency_ms=200, cost_usd=0.002) for i in items],
    )

    assert out["latency"]["a"] == 100
    assert out["latency"]["b"] == 200
    assert out["latency"]["delta"] == 100
    assert out["cost"]["a"] == pytest.approx(0.004)
    assert out["cost"]["b"] == pytest.approx(0.008)
    assert out["cost"]["delta"] == pytest.approx(0.004)


# ---- reproducibility --------------------------------------------------------


def test_the_interval_is_stable_across_calls():
    """A user refreshing the page must not watch the CI move. Without a fixed
    seed the bootstrap jitters, which reads as instability in the measurement."""
    data = pairs([(0, 1)] * 20 + [(1, 0)] * 10 + [(0.5, 0.5)] * 10)
    first = compare_grader("g", data)["ci"]
    second = compare_grader("g", data)["ci"]
    assert first == second


# ---- clustered (block) bootstrap --------------------------------------------


def test_cluster_bootstrap_widens_ci_for_correlated_pairs():
    items = [uuid.UUID(int=i) for i in range(60)]
    a = [_result(i, 0.0, session_id=str(n // 2)) for n, i in enumerate(items)]
    b = [_result(i, float(n < 30)) for n, i in enumerate(items)]
    args = (_run("a", items), _run("b", items), a, b)
    default = compare_runs(*args)["graders"][0]
    grouped = compare_runs(*args, cluster_by="session_id")["graders"][0]
    assert "cluster_count" not in default
    assert default["p_value"] is not None
    assert grouped == compare_runs(*args, cluster_by="session_id")["graders"][0]
    assert grouped["cluster_count"] == MIN_N
    assert grouped["n"] == 60
    assert grouped["delta"] == default["delta"]
    assert grouped["p_value"] is None
    assert grouped["ci"][0] < default["ci"][0] < default["ci"][1] < grouped["ci"][1]


@pytest.mark.parametrize("count", [1, MIN_N - 1, MIN_N])
def test_clustered_verdict_requires_enough_independent_units(count):
    data = pairs([(0, 1)] * 60)
    stats = compare_grader("g", data, cluster_ids=[i % count for i in range(60)])
    assert stats["cluster_count"] == count
    assert stats["verdict"] == ("improved" if count == MIN_N else "inconclusive")


def test_cluster_count_uses_only_valid_pairs_and_keeps_missing_keys_separate():
    items = [uuid.uuid4() for _ in range(6)]
    keys = [str(items[2]), str(items[2]), None, " ", {}, "excluded"]
    a = [_result(i, 0.0, metadata={"cluster_id": k}) for i, k in zip(items, keys, strict=True)]
    b = [_result(i, 1.0) for i in items]
    b[-1]["scores"] = {"accuracy": {"error": "timeout"}}
    b[0]["metadata"] = {"cluster_id": "other"}
    b[1]["metadata"] = a[1].pop("metadata")
    args = (_run("a", items), _run("b", items), a, b)
    stats = compare_runs(*args, cluster_by="cluster_id")["graders"][0]
    assert stats["n"] == 5
    assert stats["cluster_count"] == 4
    empty = compare_runs(*args[:2], [], [], cluster_by="cluster_id")["graders"][0]
    assert empty["cluster_count"] == 0
    with pytest.raises(ValueError, match="cluster_by"):
        compare_runs(*args, cluster_by="user_id")


def test_unequal_cluster_bootstrap_matches_explicit_item_resampling():
    """Group sum/count resampling matches concatenating sampled whole clusters."""
    clusters = [
        [0.0],
        [0.2, 0.8],
        [-0.5, 0.5, 1.0],
        [1.0, 1.0, 0.5, 0.5, 1.0],
    ]
    data = [(0.0, d, False) for group in clusters for d in group]
    cluster_ids = [f"c-{g}" for g, group in enumerate(clusters) for _ in group]

    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = rng.integers(0, len(clusters), size=(BOOTSTRAP_RESAMPLES, len(clusters)))
    expected_means = np.asarray(
        [
            sum(d for g in row for d in clusters[g]) / sum(len(clusters[g]) for g in row)
            for row in draws
        ],
        dtype=float,
    )
    expected_lo, expected_hi = np.percentile(expected_means, CI_PERCENTILES)

    result = compare_grader("score", data, cluster_ids=cluster_ids)
    assert result["cluster_count"] == len(clusters)
    assert result["ci"] == pytest.approx([float(expected_lo), float(expected_hi)])
    assert result["p_value"] is None


# ---- resolution: what could this comparison have detected? -------------------


def noisy_pairs(rng, n, delta=0.0, spread=0.2):
    return pairs([(0.5, 0.5 + delta + spread * z) for z in rng.standard_normal(n)])


def test_resolution_matches_hand_computed_values():
    """Deltas 0.1 and 0.3, twice each: mean 0.2, s_d = sqrt(0.04 / 3).

    z(0.975) + z(0.80) = 1.959964 + 0.841621 = 2.801585.
    """
    result = compare_grader("score", pairs([(0, 0.1), (0, 0.3)] * 2))

    s_d = (0.04 / 3) ** 0.5
    assert result["mde_80"] == pytest.approx(2.801585 * s_d / 2, rel=1e-6)
    assert result["required_n"] == 42  # (2.801585 * s_d / 0.05) ** 2 = 41.86
    assert result["resolution_ratio"] == pytest.approx(4 / 42)


def test_target_delta_sets_the_required_n():
    data = noisy_pairs(np.random.default_rng(1), 50)
    default, wider = compare_grader("score", data), compare_grader("score", data, target_delta=0.1)

    assert default["required_n"] == pytest.approx(4 * wider["required_n"], abs=4)
    assert default["mde_80"] == wider["mde_80"]
    with pytest.raises(ValueError, match="target_delta"):
        compare_grader("score", data, target_delta=0)


def test_resolution_separates_no_difference_from_too_little_data():
    """Both are inconclusive with a true delta of 0. Only one has enough items to say so."""
    rng = np.random.default_rng(3)
    few = compare_grader("score", noisy_pairs(rng, 40))
    many = compare_grader("score", noisy_pairs(rng, 1000))

    assert few["verdict"] == many["verdict"] == "inconclusive"
    assert few["reason"] == many["reason"] == "ci_contains_zero"
    assert few["resolution_ratio"] < 1 < many["resolution_ratio"]
    assert many["mde_80"] < 0.05 < few["mde_80"]


def test_a_true_delta_of_the_mde_is_found_about_80_percent_of_the_time():
    rng = np.random.default_rng(5)
    mde = (1.959964 + 0.841621) * 0.2 / 100**0.5
    found = sum(
        compare_grader("score", noisy_pairs(rng, 100, delta=mde))["significant"]
        for _ in range(200)
    )
    assert 0.7 < found / 200 < 0.9


@pytest.mark.parametrize(
    "data",
    [
        pairs([(0, 1)] * 40),
        pairs([(0.5, 0.5)] * 40),
        # Each delta is 0.1, give or take the last bit.
        pairs([(0.1, 0.2), (0.2, 0.3), (0.7, 0.8)] * 12),
        pairs([(0, 1)]),
        pairs([]),
        pairs([(0, 1), (1, 0)] * 20, tautological=True),
    ],
    ids=["same-shift", "no-change", "float-noise", "one-pair", "no-pairs", "tautological"],
)
def test_resolution_is_null_when_the_spread_is_unknown(data):
    result = compare_grader("score", data)

    assert result["mde_80"] is None
    assert result["required_n"] is None
    assert result["resolution_ratio"] is None


def test_resolution_counts_clusters_as_the_independent_units():
    deltas = np.random.default_rng(9).normal(0, 0.2, 40)
    single = pairs([(0.5, 0.5 + d) for d in deltas])
    alone = compare_grader("score", single)
    own_cluster = compare_grader("score", single, cluster_ids=range(40))
    # Every item five times over adds rows but no information.
    copied = compare_grader(
        "score", single * 5, cluster_ids=[i for _ in range(5) for i in range(40)]
    )

    assert own_cluster["mde_80"] == pytest.approx(alone["mde_80"])
    assert own_cluster["required_n"] == alone["required_n"]
    assert copied["mde_80"] == pytest.approx(alone["mde_80"])
    assert copied["resolution_ratio"] == pytest.approx(alone["resolution_ratio"], rel=0.02)
    assert compare_grader("score", single, cluster_ids=["one"] * 40)["mde_80"] is None


def test_compute_pareto_frontier_tradeoffs_dominance_and_ties():
    runs = [
        {"id": "fast-low", "name": "Fast Low", "quality": 0.7, "p95_latency_ms": 100, "mean_cost_usd": 0.01},
        {"id": "best-mid", "name": "Best Mid", "quality": 0.9, "p95_latency_ms": 200, "mean_cost_usd": 0.02},
        {"id": "dominated", "name": "Dominated", "quality": 0.8, "p95_latency_ms": 250, "mean_cost_usd": 0.03},
        {"id": "tie-best", "name": "Tie Best", "quality": 0.9, "p95_latency_ms": 200, "mean_cost_usd": 0.02},
        {"id": "no-quality", "name": "Unscored", "quality": None, "p95_latency_ms": 50, "mean_cost_usd": 0.001},
    ]
    result = {row["id"]: row for row in compute_pareto_frontier(runs)}

    assert result["fast-low"]["is_pareto_optimal"] is True
    assert result["best-mid"]["is_pareto_optimal"] is True
    assert result["tie-best"]["is_pareto_optimal"] is True
    assert result["dominated"]["is_pareto_optimal"] is False
    assert result["no-quality"]["is_pareto_optimal"] is False
    assert compute_pareto_frontier([]) == []


def test_compute_pareto_frontier_handles_missing_metrics_and_grader_filter():
    # A run missing latency/cost must not dominate a fully measured run.
    missing = [
        {"id": "measured", "quality": 0.85, "p95_latency_ms": 200, "mean_cost_usd": 0.02},
        {"id": "partial-high", "quality": 0.95, "p95_latency_ms": None, "mean_cost_usd": None},
        {"id": "partial-low", "quality": 0.75, "p95_latency_ms": None, "mean_cost_usd": None},
    ]
    res = {row["id"]: row for row in compute_pareto_frontier(missing)}
    assert res["measured"]["is_pareto_optimal"] is True
    assert res["partial-high"]["is_pareto_optimal"] is True
    assert res["partial-low"]["is_pareto_optimal"] is False

    # Worker summary extraction with grader filter and tautological exclusion.
    summaries = [
        {
            "id": "r1",
            "name": "Run 1",
            "summary": {
                "total_items": 10,
                "p95_latency_ms": 150,
                "total_cost_usd": 0.2,
                "graders": {
                    "accuracy": {"mean": 0.9, "scored_items": 10, "tautological_items": 0},
                    "tone": {"mean": 0.6, "scored_items": 10, "tautological_items": 0},
                },
            },
        },
        {
            "id": "r2",
            "name": "Run 2",
            "summary": {
                "total_items": 10,
                "p95_latency_ms": 200,
                "total_cost_usd": 0.0,  # unknown price -> None, not free
                "graders": {
                    "accuracy": {"mean": 0.8, "scored_items": 10, "tautological_items": 0},
                    "tone": {"mean": 0.95, "scored_items": 10, "tautological_items": 0},
                    "self_graded": {"mean": 1.0, "scored_items": 10, "tautological_items": 10},
                },
            },
        },
    ]
    by_accuracy = {row["id"]: row for row in compute_pareto_frontier(summaries, grader="accuracy")}
    assert by_accuracy["r1"]["quality"] == pytest.approx(0.9)
    assert by_accuracy["r1"]["mean_cost_usd"] == pytest.approx(0.02)
    assert by_accuracy["r2"]["mean_cost_usd"] is None
    assert by_accuracy["r1"]["is_pareto_optimal"] is True
    assert by_accuracy["r2"]["is_pareto_optimal"] is False

    by_tone = {row["id"]: row for row in compute_pareto_frontier(summaries, grader="tone")}
    assert by_tone["r1"]["is_pareto_optimal"] is True
    assert by_tone["r2"]["is_pareto_optimal"] is True


def test_compute_pareto_frontier_matches_bruteforce_and_scales_on_ties():
    import time

    from anvil_api.services.analysis import _dominates

    rng = np.random.default_rng(42)
    sample = []
    metrics = []
    for i in range(120):
        q = None if rng.random() < 0.08 else round(float(rng.uniform(0, 1)), 2)
        lat = None if rng.random() < 0.2 else round(float(rng.uniform(50, 500)), 1)
        cost = None if rng.random() < 0.2 else round(float(rng.uniform(0.001, 0.1)), 3)
        sample.append({"id": f"r-{i}", "quality": q, "p95_latency_ms": lat, "mean_cost_usd": cost})
        metrics.append((q, lat, cost))

    fast = compute_pareto_frontier(sample)
    for i, row in enumerate(fast):
        expected = metrics[i][0] is not None and not any(
            j != i and _dominates(metrics[j], metrics[i]) for j in range(len(sample))
        )
        assert row["is_pareto_optimal"] is expected, (i, metrics[i])

    tied = [
        {"id": f"t-{i}", "quality": 0.9, "p95_latency_ms": 150, "mean_cost_usd": 0.02}
        for i in range(2000)
    ]
    start = time.perf_counter()
    tied_out = compute_pareto_frontier(tied)
    elapsed = time.perf_counter() - start
    assert len(tied_out) == 2000
    assert all(row["is_pareto_optimal"] for row in tied_out)
    assert elapsed < 0.5, f"2,000 tied runs took {elapsed:.3f}s"
