import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/eval-warnings.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { biasWarnings } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

const family = { code: "self_enhancement_bias", grader: "judge", message: "Same model family." };
const run = { id: "a", summary: { graders: {}, warnings: [family] } };

test("old results and unflagged correlations stay quiet", () => {
  assert.deepEqual(biasWarnings({ summary: null }), []);
  const graders = {
    old: {},
    small: { length_score_correlation: null, verbosity_bias: false },
    unflagged: { length_score_correlation: 0.8, verbosity_bias: false },
  };
  assert.deepEqual(biasWarnings({ summary: { graders } }), []);
});

test("shows both diagnostics and formats only available correlations", () => {
  const graders = {
    judge: { verbosity_bias: true, length_score_correlation: 0.756 },
    second: { verbosity_bias: true, length_score_correlation: null },
  };
  const messages = biasWarnings({ summary: { graders, warnings: [family] } });
  assert.equal(messages.length, 3);
  assert.match(messages[0], /judge.*Same model family/);
  assert.match(messages[1], /judge.*verbosity bias.*Spearman ρ = 0\.76/);
  assert.match(messages[2], /second.*verbosity bias/);
  assert.doesNotMatch(messages[2], /Spearman|null|NaN/);
});

test("compare scopes warnings by run ID without repeating the summary", () => {
  const other = { id: "b", summary: null };
  const warnings = [{ ...family, run_id: "a" }];
  assert.deepEqual(biasWarnings(run, warnings), biasWarnings(run));
  assert.deepEqual(biasWarnings(other, warnings), []);
  const forB = [{ ...family, run_id: "b" }];
  assert.deepEqual(biasWarnings(other, forB), biasWarnings(run));
  assert.deepEqual(biasWarnings(run, forB), biasWarnings(run));
});

test("partial comparison warnings do not hide other graders on the same run", () => {
  const otherGrader = { ...family, grader: "accuracy", run_id: "a" };
  const messages = biasWarnings(run, [otherGrader, otherGrader]);
  assert.equal(messages.length, 2);
  assert.ok(messages.some((message) => message.startsWith("judge")));
  assert.ok(messages.some((message) => message.startsWith("accuracy")));
});
