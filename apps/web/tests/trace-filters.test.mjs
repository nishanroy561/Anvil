import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/traceFilters.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { DEFAULT_FILTERS, PRESETS, filtersFromSearch, filtersToSearch, isPresetActive, togglePreset } =
  await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

const preset = (label) => PRESETS.find((p) => p.label === label).patch;

test("every filter survives a round trip through the URL", () => {
  const filters = {
    q: "hello & goodbye ", status: "error", name: "chat=1", model: "model/x+y",
    feedback: "none", range: "7d", minLatencyMs: "2001", metadataKey: "env", metadataValue: "prod 1",
  };
  assert.deepEqual(filtersFromSearch(filtersToSearch(filters)), filters);
});

test("defaults stay out of the URL and unrelated params are kept", () => {
  assert.equal(filtersToSearch(DEFAULT_FILTERS), "");
  assert.equal(filtersToSearch(DEFAULT_FILTERS, "?status=error&range=7d&ref=mail"), "ref=mail");
  assert.deepEqual(filtersFromSearch(""), DEFAULT_FILTERS);
});

test("values the filter bar cannot show are ignored", () => {
  assert.deepEqual(
    filtersFromSearch("?status=bogus&feedback=any&range=99y&min_latency_ms=-5"),
    DEFAULT_FILTERS,
  );
});

test("presets combine and switch off independently", () => {
  let filters = { ...DEFAULT_FILTERS, model: "gpt-4o" };
  for (const label of ["Errors", "Slow (>2s)", "Downvoted"]) {
    filters = { ...filters, ...togglePreset(filters, preset(label)) };
  }
  assert.equal(
    filtersToSearch(filters),
    "status=error&model=gpt-4o&feedback=negative&min_latency_ms=2001",
  );

  filters = { ...filters, ...togglePreset(filters, preset("Errors")) };
  assert.equal(isPresetActive(filters, preset("Errors")), false);
  assert.equal(isPresetActive(filters, preset("Slow (>2s)")), true);
  assert.equal(filters.model, "gpt-4o");
});
