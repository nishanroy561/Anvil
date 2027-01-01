import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../src/lib/evalCompareMarkdown.ts", import.meta.url),
  "utf8",
);
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { formatComparisonMarkdown } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

function makeComparison(overrides = {}) {
  return {
    run_a: { id: "run-a", name: "Baseline", total_items: 50 },
    run_b: { id: "run-b", name: "Candidate", total_items: 50 },
    compared_items: 50,
    partial: false,
    graders: [],
    latency: { a: null, b: null, delta: null, p95_a: null, p95_b: null, p95_delta: null },
    cost: { a: 0, b: 0, delta: null, mean_a: null, mean_b: null },
    ...overrides,
  };
}

test("formats run names, verdict sentences, and GFM table for mixed verdicts", () => {
  const md = formatComparisonMarkdown(
    makeComparison({
      graders: [
        {
          grader: "exact_match",
          n: 50,
          mean_a: 0.7,
          mean_b: 0.88,
          delta: 0.18,
          ci: [0.05, 0.31],
          p_value: 0.008,
          significant: true,
          verdict: "improved",
          reason: null,
          tautological_pairs: 0,
        },
        {
          grader: "conciseness",
          n: 50,
          mean_a: 0.9,
          mean_b: 0.65,
          delta: -0.25,
          ci: [-0.39, -0.11],
          p_value: 0.0004,
          significant: true,
          verdict: "regressed",
          reason: null,
          tautological_pairs: 0,
        },
      ],
    }),
    "Baseline",
    "Candidate",
  );

  assert.match(md, /^### Eval Run Comparison: Baseline → Candidate/m);
  assert.match(md, /^Compared on 50 of 50 items\.$/m);
  assert.match(md, /^- Candidate raised exact_match 70% → 88% vs Baseline/m);
  assert.match(md, /^- Candidate lowered conciseness 90% → 65% vs Baseline/m);
  assert.match(md, /^\| Grader \| Baseline \| Candidate \| Delta \| 95% CI \| p \| n \| Verdict \|$/m);
  assert.match(md, /^\| exact_match \| 0\.70 \| 0\.88 \| \+0\.18 \| \+0\.05 … \+0\.31 \| 0\.008 \| 50 \| improved \|$/m);
  assert.match(md, /^\| conciseness \| 0\.90 \| 0\.65 \| -0\.25 \| -0\.39 … -0\.11 \| 4\.0e-4 \| 50 \| regressed \|$/m);
});

test("handles inconclusive verdicts and null means honestly without fabricating numbers", () => {
  const md = formatComparisonMarkdown(
    makeComparison({
      compared_items: 12,
      partial: true,
      graders: [
        {
          grader: "json_valid",
          n: 0,
          mean_a: null,
          mean_b: null,
          delta: null,
          ci: null,
          p_value: null,
          significant: false,
          verdict: "inconclusive",
          reason: "no_paired_scores",
          tautological_pairs: 0,
        },
        {
          grader: "faithfulness",
          n: 12,
          mean_a: 0.75,
          mean_b: null,
          delta: null,
          ci: null,
          p_value: null,
          significant: false,
          verdict: "inconclusive",
          reason: "insufficient_data",
          tautological_pairs: 0,
        },
      ],
    }),
    "Prompt v1",
    "Prompt v2",
  );

  assert.match(
    md,
    /Compared on 12 of 50 items \(the dataset changed between these runs — only shared items are comparable\)\./,
  );
  assert.match(md, /_Nothing here reaches significance\._/);
  assert.match(md, /^\| json_valid \| — \| — \| — \| — \| — \| 0 \| inconclusive \|$/m);
  assert.match(md, /^\| faithfulness \| 0\.75 \| — \| — \| — \| — \| 12 \| inconclusive \|$/m);
  assert.doesNotMatch(md, /NaN|undefined|null/);
});

test("handles empty graders and escapes pipes and newlines in names", () => {
  const emptyMd = formatComparisonMarkdown(makeComparison(), "A | 1\nnext", "B | 2");
  assert.match(emptyMd, /^### Eval Run Comparison: A \| 1 next → B \| 2$/m);
  assert.match(emptyMd, /These runs share no graders to compare\./);

  const pipedMd = formatComparisonMarkdown(
    makeComparison({
      graders: [
        {
          grader: "my|grader",
          n: 40,
          mean_a: 0.5,
          mean_b: 0.5,
          delta: 0,
          ci: [-0.1, 0.1],
          p_value: 1,
          significant: false,
          verdict: "inconclusive",
          reason: "ci_contains_zero",
          tautological_pairs: 0,
        },
      ],
    }),
    "A | 1",
    "B | 2",
  );
  assert.match(pipedMd, /^\| Grader \| A \\\| 1 \| B \\\| 2 \| Delta \| 95% CI \| p \| n \| Verdict \|$/m);
  assert.match(pipedMd, /^\| my\\\|grader \| 0\.50 \| 0\.50 \| 0\.00 \| -0\.10 … \+0\.10 \| 1\.000 \| 40 \| inconclusive \|$/m);
});
