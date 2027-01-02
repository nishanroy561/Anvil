// Run with npm run test:waterfall (Node 20+).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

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

const asModuleUrl = (source) => {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  });
  return `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`;
};

const paletteUrl = asModuleUrl(readFileSync(
  new URL("../src/components/spanColors.ts", import.meta.url), "utf8",
));
const { SPAN_COLORS } = await import(paletteUrl);
const badgeSource = readFileSync(
  new URL("../src/components/SpanTypeBadge.tsx", import.meta.url), "utf8",
);
const { outputText: badgeJs } = ts.transpileModule(badgeSource, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    jsx: ts.JsxEmit.ReactJSX,
  },
});
const { SpanTypeBadge } = await import(
  `data:text/javascript;base64,${Buffer.from(
    badgeJs.replace("./spanColors", paletteUrl)
      .replace("react/jsx-runtime", import.meta.resolve("react/jsx-runtime")),
  ).toString("base64")}`
);

function luminance(hex) {
  const channels = hex.slice(1).match(/../g).map((channel) => {
    const srgb = parseInt(channel, 16) / 255;
    return srgb <= 0.04045 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
}

test("agent span colors are distinct and readable on dashboard surfaces", () => {
  const types = ["agent", "handoff", "guardrail"];
  const colors = types.map((type) => SPAN_COLORS[type]);
  assert.equal(new Set(Object.values(SPAN_COLORS)).size, Object.keys(SPAN_COLORS).length);
  for (const color of colors) {
    for (const surface of ["#FFFFFF", "#F6F6F5", "#EFEFED", "#E8E8E6"]) {
      assert.ok((luminance(surface) + 0.05) / (luminance(color) + 0.05) >= 4.5);
    }
  }
});

test("agent span badges have distinct icons and keep labels accessible in compact rows", () => {
  const icons = [];
  for (const type of ["agent", "handoff", "guardrail"]) {
    const detail = renderToStaticMarkup(createElement(SpanTypeBadge, { type }));
    const compact = renderToStaticMarkup(createElement(SpanTypeBadge, { type, compact: true }));
    assert.ok(detail.includes(`>${type}</span>`));
    assert.ok(detail.includes(SPAN_COLORS[type]));
    assert.ok(compact.includes("sr-only sm:not-sr-only"));
    assert.ok(compact.includes(`>${type}</span>`));
    const icon = detail.match(/<svg[\s\S]*?<\/svg>/)?.[0];
    assert.ok(icon?.includes('aria-hidden="true"'));
    icons.push(icon);
  }
  assert.equal(new Set(icons).size, 3);
});

test("existing span types keep their compact markers and detail labels", () => {
  for (const type of ["llm", "retrieval", "tool", "embedding", "chain", "custom"]) {
    const detail = renderToStaticMarkup(createElement(SpanTypeBadge, { type }));
    const compact = renderToStaticMarkup(createElement(SpanTypeBadge, { type, compact: true }));
    assert.equal(detail, `<span>${type}</span>`);
    assert.ok(compact.includes(SPAN_COLORS[type]));
    assert.ok(!compact.includes("<svg"));
  }
});
