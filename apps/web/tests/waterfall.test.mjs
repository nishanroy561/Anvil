// Run with npm run test:waterfall (Node 20+).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

// This pure module has only type imports. Use the existing TypeScript compiler
// so the dependency-free test also runs on Node 20, without a TS loader.
const source = readFileSync(new URL("../src/lib/waterfall.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { buildWaterfall, spanDurationShare } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

const origin = Date.parse("2026-01-01T00:00:00.000Z");
const at = (ms) => new Date(origin + ms).toISOString();
const span = (id, start, end, parent = null) => ({
  id,
  parent_span_id: parent,
  started_at: at(start),
  ended_at: end === null ? null : at(end),
});
const trace = (spans, end = 1000) => ({
  started_at: at(0),
  ended_at: at(end),
  spans,
});
const shares = (model) =>
  Object.fromEntries(model.rows.map((row) => [row.span.id, spanDurationShare(row, model.elapsedMs)]));

test("shares use trace elapsed time, including overlapping nested spans", () => {
  const model = buildWaterfall(trace([
    span("root", 0, 1000),
    span("child", 100, 440, "root"),
    span("parallel", 300, 800, "root"),
    span("instant", 800, 800, "root"),
  ]));
  assert.equal(model.elapsedMs, 1000);
  assert.equal(model.hottestSpanId, "root");
  assert.deepEqual(shares(model), { root: "100%", child: "34%", parallel: "50%", instant: "0%" });
});

test("shares match expanded waterfall boundaries", () => {
  const model = buildWaterfall(trace([span("early", -100, 0), span("late", 1000, 1900)]));
  assert.equal(model.totalMs, 2000);
  assert.deepEqual(shares(model), { early: "5%", late: "45%" });
});

test("tiny and fractional completed spans remain distinguishable from zero", () => {
  const model = buildWaterfall(trace([span("tiny", 0, 1), span("fractional", 0, 3333)], 10_000));
  assert.deepEqual(shares(model), { fractional: "33.3%", tiny: "<0.1%" });
});

test("zero or invalid trace elapsed time does not use the 1ms plotting floor", () => {
  const zero = buildWaterfall(trace([span("instant", 0, 0)], 0));
  assert.equal(zero.totalMs, 1);
  assert.deepEqual(shares(zero), { instant: null });

  const invalid = buildWaterfall({ ...trace([span("instant", 0, 0)]), started_at: "invalid" });
  assert.deepEqual(shares(invalid), { instant: null });
});

test("running and invalid spans have no completed-duration share", () => {
  const model = buildWaterfall(trace([
    span("running", 200, null),
    span("reversed", 300, 200),
    { ...span("invalid", 300, 400), ended_at: "invalid" },
  ]));
  assert.deepEqual(shares(model), { running: null, invalid: null, reversed: null });
});

test("an in-progress trace uses elapsed time so far, but hides unfinished span shares", (t) => {
  t.mock.method(Date, "now", () => origin + 2000);
  const model = buildWaterfall({
    ...trace([span("completed", 0, 500), span("running", 500, null)]),
    ended_at: null,
  });
  assert.equal(model.elapsedMs, 2000);
  assert.deepEqual(shares(model), { completed: "25%", running: null });
});
