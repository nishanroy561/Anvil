// Run with npm run test:compare (Node 20+).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import ts from "typescript";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const source = readFileSync(new URL("../src/components/evals/CompareTable.tsx", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.CommonJS,
    target: ts.ScriptTarget.ES2022,
    jsx: ts.JsxEmit.ReactJSX,
  },
});
const component = { exports: {} };
new Function("require", "module", "exports", outputText)(
  createRequire(import.meta.url),
  component,
  component.exports,
);
const { GraderTable, resolutionCallout } = component.exports;

const grader = (overrides = {}) => ({
  grader: "accuracy",
  n: 120,
  mean_a: 0.71,
  mean_b: 0.74,
  delta: 0.03,
  ci: [-0.04, 0.1],
  p_value: null,
  significant: false,
  verdict: "inconclusive",
  reason: "ci_contains_zero",
  tautological_pairs: 0,
  mde_80: 0.1,
  required_n: 482,
  resolution_ratio: 120 / 482,
  ...overrides,
});
const render = (...graders) =>
  renderToStaticMarkup(createElement(GraderTable, { comparison: { graders } }));

test("an under-resolved comparison says how many items it needs", () => {
  assert.equal(
    resolutionCallout(grader()),
    "Need ~482 paired items to detect a 5% shift at 80% power. This comparison has 120.",
  );
  assert.match(
    resolutionCallout(grader({ required_n: 12345, resolution_ratio: 120 / 12345 })),
    /Need ~12,345 paired items/,
  );
  const html = render(grader());
  assert.match(html, /Need ~482 paired items/);
  assert.match(html, />0\.10<\/td>/);
  assert.match(html, />0\.24<\/td>/);
});

test("too few items always get a callout, and never one below the minimum of 30", () => {
  const few = { n: 12, reason: "insufficient_data" };
  assert.match(
    resolutionCallout(grader({ ...few, required_n: 20, resolution_ratio: 0.6 })),
    /^Need ~30 paired items/,
  );
  const minimum = "Need at least 30 paired items before a difference can be called. This comparison has 12.";
  assert.equal(resolutionCallout(grader({ ...few, required_n: 8, resolution_ratio: 1.5 })), minimum);
  assert.equal(
    resolutionCallout(grader({ ...few, mde_80: null, required_n: null, resolution_ratio: null })),
    minimum,
  );
});

test("no callout when more items would not help", () => {
  for (const overrides of [
    { required_n: 100, resolution_ratio: 1.2 },
    { required_n: 120, resolution_ratio: 1 },
    { reason: "tautological" },
    { reason: "no_paired_scores", n: 0 },
    { verdict: "improved", reason: null, significant: true },
    { verdict: "regressed", reason: null, significant: true },
  ]) {
    assert.equal(resolutionCallout(grader(overrides)), null);
    assert.doesNotMatch(render(grader(overrides)), /Need/);
  }
});

test("a response without the new fields shows dashes", () => {
  const old = grader();
  delete old.mde_80;
  delete old.required_n;
  delete old.resolution_ratio;
  assert.equal(resolutionCallout(old), null);
  // p, MDE and q.
  assert.equal(render(old).match(/>—<\/td>/g).length, 3);
});

test("q just below 1 is not rounded up to 1, and a tiny one is not 0", () => {
  const html = render(grader({ n: 249, required_n: 250, resolution_ratio: 0.996 }));
  assert.match(html, />0\.99<\/td>/);
  assert.match(html, /Need ~250 paired items/);
  assert.match(render(grader({ resolution_ratio: 0.002 })), />&lt;0\.01<\/td>/);
});

test("the callout spans every column", () => {
  const html = render(grader());
  assert.equal(Number(html.match(/colSpan="(\d+)"/i)[1]), html.match(/<th /g).length);
});
