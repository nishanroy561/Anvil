import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/sessionDiagnostics.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { sessionDiagnostics } = await import(
  "data:text/javascript;base64," + Buffer.from(outputText).toString("base64")
);

const turn = (input, output = null, status = "ok") => ({ input, output, status });
const clear = { reask: false, lowClosure: false, cascade: false };

test("empty, first and missing turns do not imply context loss", () => {
  assert.deepEqual(sessionDiagnostics([]), []);
  assert.deepEqual(sessionDiagnostics([turn("Try again"), turn(null), turn({})]), [clear, clear, clear]);
});

test("corrections, low overlap and consecutive errors can coincide", () => {
  const rows = sessionDiagnostics([
    turn("Cancel invoice", "Weather forecast", "error"),
    turn("No, I meant cancel invoice", null, "error"),
  ]);
  assert.deepEqual(rows, [clear, { reask: true, lowClosure: true, cascade: true }]);
});

test("repeat detection looks back two inputs and accepts 75% word similarity", () => {
  const rows = sessionDiagnostics([
    turn("Reset account password"), turn("Please reset account password"),
    turn("RESET ACCOUNT PASSWORD"), turn("Show bills"), turn("List payments"),
    turn("Reset account password"),
  ]);
  assert.deepEqual(rows.map((row) => row.reask), [false, true, true, false, false, false]);
});

test("nested messages retain identifiers and half overlap is not low", () => {
  const rows = sessionDiagnostics([
    turn("Check", { messages: [{ content: "Invoice INV-42 open" }] }),
    turn({ query: "Close inv-42 invoice" }, "Tokyo"),
    turn("Tokyo weather", "Invoice INV-42 open"),
    turn("Invoice INV-43 open"),
  ]);
  assert.deepEqual(rows.map((row) => row.lowClosure), [false, false, false, true]);
});

test("only the second and subsequent errors in a streak are flagged", () => {
  const rows = sessionDiagnostics(["error", "error", "error", "ok", "error"].map(
    (status) => turn(null, null, status),
  ));
  assert.deepEqual(rows.map((row) => row.cascade), [false, true, true, false, false]);
});
