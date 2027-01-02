import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

async function load(path) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  });
  return import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);
}
const { plotPoints, projectedFrontier } = await load("../src/lib/eval-pareto.ts");
const { getEvalPareto } = await load("../src/lib/api.ts");
const row = (id, quality, cost, latency, optimal = false) => ({
  id, name: id, quality, mean_cost_usd: cost, p95_latency_ms: latency, is_pareto_optimal: optimal,
});

test("missing or non-finite measurements are excluded per chart while zero stays valid", () => {
  const rows = [
    row("zero", 0, 0, 0, true), row("no-cost", 0.5, null, 100),
    row("no-latency", 0.6, 0.001, null), row("no-quality", null, 1, 2),
    row("invalid", 1, Infinity, NaN),
  ];
  assert.deepEqual(plotPoints(rows, "mean_cost_usd").map((p) => p.id), ["zero", "no-latency"]);
  assert.deepEqual(plotPoints(rows, "p95_latency_ms").map((p) => p.id), ["zero", "no-cost"]);
  assert.equal(plotPoints(rows, "mean_cost_usd")[0].is_pareto_optimal, true);
});

test("frontier is sorted by cost and excludes dominated points and duplicate coordinates", () => {
  const points = plotPoints([
    row("high", 0.9, 3, 5, true), row("poor", 0.2, 1, 2),
    row("middle", 0.7, 2, 9, true), row("same", 0.7, 2, 10),
    row("low", 0.5, 1, 4, true), row("dominated", 0.8, 4, 1, true),
  ], "mean_cost_usd");
  assert.deepEqual(projectedFrontier(points).map((p) => p.id), ["low", "middle", "high"]);
  assert.equal(points[0].id, "high");
  assert.equal(points.length, 6);
});

test("latency and cost projections have independent efficient boundaries", () => {
  const rows = [row("cheap", 0.3, 1, 10, true), row("fast", 0.5, 2, 1, true), row("best", 0.9, 3, 5, true)];
  assert.deepEqual(projectedFrontier(plotPoints(rows, "mean_cost_usd")).map((p) => p.id), ["cheap", "fast", "best"]);
  assert.deepEqual(projectedFrontier(plotPoints(rows, "p95_latency_ms")).map((p) => p.id), ["fast", "best"]);
  assert.deepEqual(projectedFrontier([]), []);
});

test("Pareto API requests encode dataset and grader, omit all-graders and carry cancellation", async () => {
  const oldFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response("[]", { status: 200 });
  };
  try {
    const controller = new AbortController();
    assert.deepEqual(await getEvalPareto("project", "dataset", "judge & tone", controller.signal), []);
    await getEvalPareto("project", "other", "");
    assert.equal(calls[0].url, "/api/v1/projects/project/evals/pareto?dataset_id=dataset&grader=judge+%26+tone");
    assert.equal(calls[0].init.signal, controller.signal);
    assert.equal(calls[0].init.credentials, "same-origin");
    assert.equal(calls[1].url, "/api/v1/projects/project/evals/pareto?dataset_id=other");
  } finally {
    globalThis.fetch = oldFetch;
  }
});
