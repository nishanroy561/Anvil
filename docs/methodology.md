# Research and Statistical Methodology

Anvil is built on one rule: do not report confidence the data does not support.
This document explains the methods behind that rule in plain language and points
to the code that implements them.

## Paired comparison over item snapshots

Comparing two eval runs only makes sense on the same items. Anvil freezes the
item IDs of a run (`eval_runs.item_ids`) when the run starts. A comparison then
uses the intersection of the two runs' snapshots.

- Items added or removed between runs are excluded.
- `compared_items` shows how many items took part, and `partial` is true when the
  intersection is smaller than either run.
- Pairs where either side has a grader error are dropped, because an error is an
  absence, not a score of zero.

This keeps a shrunken comparison from looking like a complete one, and it keeps
the two scores in each pair tied to the same input.

## Bootstrap confidence intervals

For each grader, Anvil computes the per-item score difference (run B minus run A)
and builds a confidence interval for the mean difference.

- It uses the percentile bootstrap with 10,000 resamples and a fixed random seed
  (`BOOTSTRAP_SEED = 0`), so the same data always gives the same interval.
- The interval covers the middle 95% (2.5th to 97.5th percentiles).
- When `cluster_by` is set (`session_id` or `cluster_id`), Anvil block-bootstraps
  whole groups instead of individual items, because items from one session are
  not independent. The effective sample size becomes the number of clusters
  (`cluster_count`).

The interval is the main gate for the verdict. If it includes zero, the result is
`inconclusive` with reason `ci_contains_zero`.

## McNemar and Wilcoxon tests

Anvil also reports a p-value when the pairs are independent (no repeated
clusters):

- **Binary scores (0/1):** a two-sided exact McNemar test over the discordant
  pairs. The exact test is used instead of the chi-squared approximation because
  the number of discordant pairs is often below 10 at these sample sizes, where
  the approximation can manufacture significance.
- **Non-binary scores:** a two-sided Wilcoxon signed-rank test using a
  tie-corrected normal approximation.

When cluster IDs repeat, both tests assume independent pairs, so Anvil omits the
p-value instead of reporting an invalid one.

## `MIN_N = 30` and the inconclusive verdict

A verdict is one of `improved`, `regressed`, or `inconclusive`.

- If the effective sample size is below 30 (`MIN_N`), the result is
  `inconclusive` with reason `insufficient_data`.
- If the confidence interval contains zero, the result is `inconclusive` with
  reason `ci_contains_zero`.
- If every pair is tautological (see the next section), the result is
  `inconclusive` with reason `tautological`.
- If there are no usable pairs, the result is `inconclusive` with reason
  `no_paired_scores`.

Only when the sample is large enough and the interval does not cross zero does
Anvil call a result `improved` or `regressed`. The same gate controls the
`conclusive` summary so the UI never shows a bare percentage for a comparison
that the data cannot support.

`MIN_N`, the resample count, and the interval percentiles are fixed by
[ADR-0008](../plan/adr/0008-small-n-statistics.md). They are not tuning knobs:
changing them changes what the product claims.

## Recorded output versus expected output

A grader can only be honest if it knows what it is judging. Anvil keeps two
outputs apart ([ADR-0018](../plan/adr/0018-recorded-output-is-kept-apart-from-expected-output.md)):

- **Recorded output** — what the application actually produced. When a trace is
  promoted to a dataset, its output is stored in `metadata.recorded_output`, and
  a rescore run grades that value.
- **Expected output** — the reference a human says the answer should have been.
  It lives in `expected_output` and can be edited in the dataset.

Graders that compare an output against the reference (`exact_match` and the
`accuracy` judge) declare `compares_expected: true`. In rescore mode (not
generating), when the graded output equals `expected_output`, any score from
those graders is marked `tautological: true`. The separate flag
`metadata.expected_output_edited = true` is set when a human edits
`expected_output` through the dataset API; it records that the reference was
edited, not that an output matched it. `summarize()` reports
`tautological_items` per grader, and a comparison where every pair is
tautological returns `inconclusive`, not a clean zero delta.

Without this split, rescoring a promoted trace would grade an answer against
itself and report a perfect score that measured nothing.

## Grader errors are absences, not zeros

An item whose grader fails (timeout, missing judge key, provider error) is
excluded from that grader's mean and pass rate. The summary reports
`errored_items`, and a grader with no usable scores reports `mean: null` rather
than `0`. Readiness uses the share of expected grades that actually exist as its
reliability signal, so missing coverage is visible instead of being hidden as a
low score.

## Anytime-valid drift detection

Live monitors compare new scores with a baseline mean without waiting for a
fixed sample size. Each check is a betting e-process (Waudby-Smith and Ramdas,
arXiv:2010.09686) that starts with capital 1 and bets that the mean has moved.
Attribution follows Li (arXiv:2606.15474).

- Evidence accumulates as scores arrive, oldest first, and stops once it reaches
  `1 / alpha` (default `alpha = 0.05`).
- The false-alarm guarantee holds at any time you look, so a monitor can check
  after every score without inflating false alarms.
- `MEMORY = 0.98` controls how much older scores still count, and `MAX_LOSS = 0.5`
  caps how much one score can lose. Either value keeps the false-alarm limit;
  a lower `MEMORY` reacts faster to a late change.
- A rise counts as drift too, not only a drop.
- Anchor items are graded again by the judge. If anchors move, the verdict is
  `judge_drift`; otherwise a moved live mean is `system_drift`; otherwise
  `no_drift`. Without anchors, a change in the judge appears as `system_drift`.
- Failed grader items are left out, and the baseline mean is treated as exact, so
  estimate it from many scores.

## Structural agent testing

Agent traces are tested on structure, not only on final text. Anvil runs two
complementary kinds of structural checks.

**Online grading of recorded spans.** `allowed_tools` scores 1 when every tool
span name is in the configured allowlist and 0 when any tool outside the list
was called. The result includes the number of tool spans checked and the
distinct violations. Multi-turn session coherence measures label-free
continuity between turns, repeated or corrective re-asks, and error cascades
across a session, without returning raw text.

**Offline structural tests in the SDK.** `InMemorySpanCollector` captures
traces and spans in memory with no network I/O, timers, or database, and is a
drop-in replacement for the client in tests. Python tests assert on
`collector.traces`, `collector.spans`, and `collector.spans_of_type(...)`; the
`anvil_spans` pytest fixture gives each test a fresh collector. The TypeScript
`@anvil/sdk/testing` package adds trajectory assertions:

- `assertToolCalled` checks a named tool was called within count bounds.
- `assertSpanOrder` checks spans appear in the expected order.
- `assertNoRetryLoop` fails when the same span repeats consecutively with
  identical input more than a small limit.
- `assertMaxLlmCalls` caps the number of LLM calls.

The MAST and TRAIL taxonomies (Cemri et al., 2025; and related agent-error
taxonomies) guide which structural failures this kind of testing targets:
coordination, tool-use, and retry failures that a final-answer score alone
cannot see. Structural checks use recorded spans, so they are deterministic and
run offline without API keys.

## References

- Miller (2024), *Adding Error Bars to Evals: A Statistical Approach to Language
  Model Evaluations* (arXiv:2411.00640).
- Dror et al. (2018), *The Hitchhiker's Guide to Testing Statistical Significance
  in Natural Language Processing*.
- Waudby-Smith and Ramdas (2024), *Estimating means of bounded random variables
  by betting* (arXiv:2010.09686).
- Cemri et al. (2025), *Why Do Multi-Agent LLM Systems Fail?* (MAST).
- Li (2026), attribution of drift evidence (arXiv:2606.15474).
- Hafez et al. (2026), multi-turn session coherence (arXiv:2604.13061).
- [ADR-0008](../plan/adr/0008-small-n-statistics.md) and
  [ADR-0018](../plan/adr/0018-recorded-output-is-kept-apart-from-expected-output.md).
