import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

async function load(path) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  });
  return import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);
}
const { buildRunMatrix, matrixMetrics, modelLabel } = await load("../src/lib/eval-matrix.ts");
const { listEvalMatrixRuns } = await load("../src/lib/api.ts");
const { formatPerItemCost } = await load("../src/lib/format.ts");
function run(id, version, model, extra = {}) {
  return {
    id, name: id, dataset_id: "dataset", status: "completed",
    created_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T01:00:00Z",
    prompt_version_id: version, prompt_version: version ? { id: version, name: "Support", version: Number(version.slice(1)) } : null,
    target_config: { model }, summary: null, ...extra,
  };
}
test("groups completed runs within one dataset and leaves sparse cells absent", () => {
  const matrix = buildRunMatrix([
    run("a", "v1", "model-a"), run("b", "v2", "model-b"),
    run("c", "v2", "model-a"), run("queued", "v1", "model-c", { status: "queued" }),
    run("other", "v3", "model-c", { dataset_id: "other" }),
  ], "dataset");
  assert.deepEqual(matrix.models, ["model-a", "model-b"]);
  assert.deepEqual(matrix.rows.map((r) => r.label), ["Support v1", "Support v2"]);
  assert.equal(matrix.rows[0].cells.get("model-b"), undefined);
  assert.equal(matrix.rows[1].cells.get("model-a")[0].id, "c");
  assert.equal(matrix.count, 3);
});
test("multiple runs remain distinct with latest completion first", () => {
  const old = run("a", "v1", "model-a");
  const newer = run("b", "v1", "model-a", { completed_at: "2026-01-02T00:00:00Z" });
  const matrix = buildRunMatrix([old, newer], "dataset");
  assert.deepEqual(matrix.rows[0].cells.get("model-a").map((r) => r.id), ["b", "a"]);
});
test("distinct version identities never collapse even with identical labels", () => {
  const a = run("a", "v1", "m");
  const b = run("b", "other-v1", "m", { prompt_version: { id: "other-v1", name: "Support", version: 1 } });
  const c = run("c", null, null);
  const matrix = buildRunMatrix([a, b, c], "dataset");
  assert.equal(matrix.rows.length, 3);
  assert.equal(modelLabel(""), "Unspecified model");
  assert.ok(matrix.rows.some((r) => r.label === "Unversioned prompt"));
});
test("metrics use usable grader means, preserve real zeros and exclude unknown price", () => {
  const example = run("a", "v1", "m", {
    readiness: { score: 0 },
    grader_mean: 0.4,
    summary: { graders: {
      accuracy: { mean: 0, scored_items: 2 }, helpfulness: { mean: 0.8, scored_items: 2 },
      invalid: { mean: 1, scored_items: 2, tautological_items: 2 }, missing: { mean: null, scored_items: 0 },
    }, p95_latency_ms: 0, total_cost_usd: 0, total_items: 10 },
  });
  assert.deepEqual(matrixMetrics(example), { graderMean: 0.4, readiness: 0, latency: 0, cost: null });
  assert.equal(matrixMetrics({ ...example, summary: { ...example.summary, total_cost_usd: 0.2 } }).cost, 0.02);
  assert.equal(matrixMetrics({ ...example, grader_mean: null }).graderMean, null);
  assert.equal(matrixMetrics({ ...example, grader_mean: 0 }).graderMean, 0);
  assert.deepEqual(matrixMetrics(run("x", null, null)), { graderMean: null, readiness: null, latency: null, cost: null });
});
test("per-item costs preserve tiny nonzero amounts and missing values", () => {
  assert.equal(formatPerItemCost(0.00000123), "$0.00000123");
  assert.equal(formatPerItemCost(0.0000037), "$0.00000370");
  assert.equal(formatPerItemCost(0), "$0");
  assert.equal(formatPerItemCost(null), "—");
  assert.equal(formatPerItemCost(0.02), "$0.020");
});
test("matrix request scopes completed runs, opts into readiness and can be aborted", async () => {
  const saved = globalThis.fetch;
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(url, "/api/v1/projects/project/eval-runs?dataset_id=data+set&completed_only=true&include_readiness=true&include_grader_mean=true&limit=200");
      assert.equal(init.signal, controller.signal);
      assert.equal(init.credentials, "same-origin");
      return new Response("[]");
    };
    const controller = new AbortController();
    assert.deepEqual(await listEvalMatrixRuns("project", "data set", controller.signal), []);
  } finally { globalThis.fetch = saved; }
});
