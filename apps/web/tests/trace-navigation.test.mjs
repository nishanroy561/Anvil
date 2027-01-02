// Run with node --test tests/trace-navigation.test.mjs.
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/traceNavigation.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { traceNavigationAction, nextTraceIndex } = await import(
  "data:text/javascript;base64," + Buffer.from(outputText).toString("base64")
);

test("maps supported shortcuts and ignores other keys", () => {
  for (const key of ["j", "ArrowDown"]) assert.equal(traceNavigationAction({ key }), "next");
  for (const key of ["k", "ArrowUp"]) assert.equal(traceNavigationAction({ key }), "previous");
  assert.equal(traceNavigationAction({ key: "Enter" }), "activate");
  assert.equal(traceNavigationAction({ key: "Escape" }), "clear");
  assert.equal(traceNavigationAction({ key: "Tab" }), null);
});

test("ignores modifiers, composition, handled events and repeated activation", () => {
  for (const field of ["altKey", "ctrlKey", "metaKey", "shiftKey", "isComposing", "defaultPrevented"]) {
    assert.equal(traceNavigationAction({ key: "j", [field]: true }), null);
  }
  assert.equal(traceNavigationAction({ key: "Enter", repeat: true }), null);
  assert.equal(traceNavigationAction({ key: "Escape", repeat: true }), null);
  assert.equal(traceNavigationAction({ key: "ArrowDown", repeat: true }), "next");
});

test("starts at a boundary and clamps when navigating lists", () => {
  assert.equal(nextTraceIndex(-1, 5, "next"), 0);
  assert.equal(nextTraceIndex(-1, 5, "previous"), 4);
  assert.equal(nextTraceIndex(1, 5, "next"), 2);
  assert.equal(nextTraceIndex(1, 5, "previous"), 0);
  assert.equal(nextTraceIndex(4, 5, "next"), 4);
  assert.equal(nextTraceIndex(0, 5, "previous"), 0);
  assert.equal(nextTraceIndex(-1, 0, "next"), -1);
});
