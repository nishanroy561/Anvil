import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/monitorDrift.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { DRIFT_MODE_LABELS, monitorDriftFields } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

test("default monitor uses threshold and no anchor settings", () => {
  assert.deepEqual(monitorDriftFields("threshold", "", ""), {
    drift_mode: "threshold", anchor_dataset_id: null, anchor_cadence_minutes: null,
  });
});

test("e-process sends the selected anchor and numeric cadence", () => {
  assert.deepEqual(monitorDriftFields("e_process", "dataset-1", "60"), {
    drift_mode: "e_process", anchor_dataset_id: "dataset-1", anchor_cadence_minutes: 60,
  });
});

test("optional cadence and dataset remain independent", () => {
  assert.equal(monitorDriftFields("threshold", "dataset-1", "").anchor_cadence_minutes, null);
  assert.equal(monitorDriftFields("threshold", "", "30").anchor_dataset_id, null);
});

test("accepts both API cadence boundaries", () => {
  for (const minutes of [1, 10080]) {
    assert.equal(monitorDriftFields("threshold", "", String(minutes)).anchor_cadence_minutes, minutes);
  }
});

test("rejects out-of-range and noninteger cadence", () => {
  for (const invalid of ["0", "-1", "10081", "1.5", "NaN", "Infinity"]) {
    assert.throws(() => monitorDriftFields("threshold", "", invalid), /Anchor cadence/);
  }
});

test("labels both supported drift modes", () => {
  assert.deepEqual(DRIFT_MODE_LABELS, { threshold: "Threshold", e_process: "Anytime-Valid e-Process" });
});
