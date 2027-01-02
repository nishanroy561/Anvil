// Run with node --test tests/power-estimate.test.mjs (Node 20+).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

// Same approach as prompts.test.mjs: the module has only type imports.
const source = readFileSync(new URL("../src/lib/powerEstimate.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { toPowerParams, describeShortfall } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

const base = { mdePercent: 5, baselineMode: "std", baselineValue: 20, alpha: 0.05, power: 0.8, paired: false };

test("turns percent into the fraction the endpoint expects", () => {
  const result = toPowerParams(base);
  assert.equal(result.ok, true);
  assert.deepEqual(result.params, { mde: 0.05, baselineStd: 20, alpha: 0.05, power: 0.8 });
});

test("sends a pass rate when the baseline is a rate", () => {
  const result = toPowerParams({ ...base, baselineMode: "rate", baselineValue: 0.6, paired: true, correlation: 0.4 });
  assert.equal(result.ok, true);
  assert.deepEqual(result.params, {
    mde: 0.05,
    baselineRate: 0.6,
    alpha: 0.05,
    power: 0.8,
    correlation: 0.4,
  });
});

test("refuses the values the endpoint would reject", () => {
  assert.equal(toPowerParams({ ...base, mdePercent: 0 }).ok, false);
  assert.equal(toPowerParams({ ...base, mdePercent: 120 }).ok, false);
  assert.equal(toPowerParams({ ...base, alpha: 1 }).ok, false);
  assert.equal(toPowerParams({ ...base, power: 0 }).ok, false);
  assert.equal(toPowerParams({ ...base, baselineValue: 0 }).ok, false);
  assert.equal(toPowerParams({ ...base, baselineMode: "rate", baselineValue: 1 }).ok, false);
  assert.equal(
    toPowerParams({ ...base, baselineMode: "rate", baselineValue: 0.5, paired: true, correlation: 1 }).ok,
    false,
  );
});

test("says whether the dataset is big enough", () => {
  assert.match(describeShortfall(1200, 900) ?? "", /about 300 more needed/);
  assert.match(describeShortfall(800, 900) ?? "", /enough for this shift/);
  assert.equal(describeShortfall(800, null), null);
  assert.equal(describeShortfall(800, undefined), null);
});
