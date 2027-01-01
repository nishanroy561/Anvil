"""Comparison statistics (plan/evaluation.md §4, ADR-0008).

No services needed — `analysis.py` is pure functions over dicts.

The tests that matter here are the ones about *refusing* to call a result: a
statistics module that only proves it can find an effect is half-tested, and
the half it skipped is the half this product exists for.
"""

import uuid

import numpy as np
import pytest
from anvil_api.services.analysis import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    CI_PERCENTILES,
    MIN_N,
    _mcnemar_exact,
    compare_grader,
    compare_runs,
    compute_judge_alignment,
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


def test_mcnemar_only_runs_for_binary_graders():
    """Continuous scores get a CI but no McNemar p-value — the test is defined
    on discordant pairs, which graded 0.4 vs 0.7 does not have."""
    binary = compare_grader("g", pairs([(0, 1)] * 20 + [(1, 1)] * 20))
    continuous = compare_grader("g", pairs([(0.4, 0.7)] * 40))

    assert binary["p_value"] is not None
    assert continuous["p_value"] is None
    assert continuous["ci"] is not None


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



# ---- judge-vs-human alignment ------------------------------------------------


def test_alignment_hand_computed_case():
    """tp=3, fp=1, tn=4, fn=2 (n=10), worked out by hand:
    agreement 7/10; precision 3/4; recall 3/5; F1 = 2*.75*.6/1.35 = 2/3.
    Kappa: human pass rate 5/10, judge pass rate 4/10, so
    p_expected = .5*.4 + .5*.6 = .5 and kappa = (.7-.5)/(1-.5) = .4."""
    data = (
        [(True, 0.9, f"tp{i}") for i in range(3)]
        + [(False, 0.8, "fp0")]
        + [(False, 0.2, f"tn{i}") for i in range(4)]
        + [(True, 0.3, "fn0"), (True, 0.1, "fn1")]
    )
    result = compute_judge_alignment(data)

    assert result["n"] == 10
    assert result["confusion_matrix"] == {"tp": 3, "fp": 1, "tn": 4, "fn": 2}
    assert result["agreement_rate"] == pytest.approx(0.7)
    assert result["precision"] == pytest.approx(0.75)
    assert result["recall"] == pytest.approx(0.6)
    assert result["f1"] == pytest.approx(2 / 3)
    assert result["cohens_kappa"] == pytest.approx(0.4)
    assert result["disagreement_ids"] == {
        "false_positives": ["fp0"],
        "false_negatives": ["fn0", "fn1"],
    }


def test_alignment_perfect_agreement_gives_kappa_one():
    data = [(True, 0.9, "a"), (True, 0.8, "b"), (False, 0.2, "c"), (False, 0.1, "d")]
    result = compute_judge_alignment(data)

    assert result["agreement_rate"] == 1.0
    assert result["cohens_kappa"] == pytest.approx(1.0)
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["f1"] == 1.0
    assert result["disagreement_ids"] == {"false_positives": [], "false_negatives": []}


def test_alignment_total_disagreement_gives_negative_kappa():
    """Judge passes exactly what the human failed and vice versa: agreement 0,
    p_expected .5, kappa -1 — worse than chance, and it must say so."""
    data = [(True, 0.1, "a"), (True, 0.2, "b"), (False, 0.9, "c"), (False, 0.8, "d")]
    result = compute_judge_alignment(data)

    assert result["agreement_rate"] == 0.0
    assert result["cohens_kappa"] == pytest.approx(-1.0)
    assert result["precision"] == 0.0
    assert result["recall"] == 0.0
    assert result["f1"] == 0.0


def test_alignment_score_exactly_at_threshold_passes():
    """The boundary is inclusive (>=): 0.7 at the default threshold is a
    judge pass, so against a human fail it is a false positive, not a tn."""
    result = compute_judge_alignment([(True, 0.7, "edge-tp"), (False, 0.7, "edge-fp")])

    assert result["confusion_matrix"] == {"tp": 1, "fp": 1, "tn": 0, "fn": 0}
    assert result["disagreement_ids"]["false_positives"] == ["edge-fp"]


def test_alignment_custom_threshold_rebinarises_scores():
    data = [(True, 0.6, "a"), (False, 0.6, "b")]
    # Default 0.7: judge fails both. At 0.5 the same scores both pass.
    assert compute_judge_alignment(data)["confusion_matrix"] == {
        "tp": 0,
        "fp": 0,
        "tn": 1,
        "fn": 1,
    }
    assert compute_judge_alignment(data, threshold=0.5)["confusion_matrix"] == {
        "tp": 1,
        "fp": 1,
        "tn": 0,
        "fn": 0,
    }


def test_alignment_no_pairs_returns_none_metrics_not_zeros():
    """n=0 measured nothing; 0.0 would claim total disagreement."""
    result = compute_judge_alignment([])

    assert result["n"] == 0
    assert result["agreement_rate"] is None
    assert result["cohens_kappa"] is None
    assert result["precision"] is None
    assert result["recall"] is None
    assert result["f1"] is None
    assert result["confusion_matrix"] == {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    assert result["disagreement_ids"] == {"false_positives": [], "false_negatives": []}


def test_alignment_single_class_all_pass_kappa_undefined():
    """Every human label passes and the judge passes everything: agreement is
    perfect but kappa's denominator is 0, so kappa is None, not a claimed 1."""
    result = compute_judge_alignment([(True, 0.9, "a"), (True, 0.8, "b")])

    assert result["agreement_rate"] == 1.0
    assert result["cohens_kappa"] is None
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["f1"] == 1.0


def test_alignment_single_class_all_fail_precision_and_recall_undefined():
    """No human passes and the judge passes nothing: precision has no
    denominator (judge passed nothing) and neither does recall."""
    result = compute_judge_alignment([(False, 0.2, "a"), (False, 0.1, "b")])

    assert result["agreement_rate"] == 1.0
    assert result["cohens_kappa"] is None
    assert result["precision"] is None
    assert result["recall"] is None
    assert result["f1"] is None


def test_alignment_single_class_humans_but_judge_disagrees():
    """All human labels pass, judge fails half: kappa is defined here
    (p_expected = 1*.5 + 0*.5 = .5, agreement .5, so kappa 0) — single-class
    humans alone do not make the denominator vanish."""
    result = compute_judge_alignment([(True, 0.9, "a"), (True, 0.2, "b")])

    assert result["agreement_rate"] == pytest.approx(0.5)
    assert result["cohens_kappa"] == pytest.approx(0.0)
    assert result["precision"] == 1.0
    assert result["recall"] == pytest.approx(0.5)
    assert result["disagreement_ids"]["false_negatives"] == ["b"]


def test_alignment_judge_passes_nothing_precision_undefined():
    result = compute_judge_alignment([(True, 0.2, "a"), (False, 0.1, "b")])

    assert result["precision"] is None
    assert result["recall"] == 0.0
    assert result["f1"] is None


def test_alignment_disagreement_ids_keep_input_order():
    data = [
        (False, 0.9, "fp-first"),
        (True, 0.1, "fn-first"),
        (False, 0.8, "fp-second"),
        (True, 0.2, "fn-second"),
        (True, 0.95, "agree"),
    ]
    result = compute_judge_alignment(data)

    assert result["disagreement_ids"] == {
        "false_positives": ["fp-first", "fp-second"],
        "false_negatives": ["fn-first", "fn-second"],
    }

    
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
