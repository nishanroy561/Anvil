import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/evalExport.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const {
  csvCell,
  collectGraderNames,
  parseEvalExportRows,
  formatEvalResultsCsv,
  formatEvalResultsJson,
} = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

const run = {
  id: "run-1",
  project_id: "proj-1",
  dataset_id: "ds-1",
  name: "nightly-eval",
  status: "completed",
  target_config: { mode: "generate", model: "gpt-4o-mini" },
  grader_config: { graders: [{ name: "accuracy", config: {} }, { name: "json_ok", config: {} }] },
  progress: 2,
  total: 2,
  summary: null,
  created_at: "2027-01-01T00:00:00Z",
  started_at: null,
  completed_at: null,
};

test("csvCell escapes commas, quotes, newlines, and leaves null/undefined empty", () => {
  assert.equal(csvCell(null), "");
  assert.equal(csvCell(undefined), "");
  assert.equal(csvCell(0), "0");
  assert.equal(csvCell("plain"), "plain");
  assert.equal(csvCell("a,b"), '"a,b"');
  assert.equal(csvCell('say "hi"'), '"say ""hi"""');
  assert.equal(csvCell("line1\nline2"), '"line1\nline2"');
  assert.equal(csvCell("line1\r\nline2"), '"line1\r\nline2"');
  assert.equal(csvCell({ answer: "x,y" }), '"{""answer"":""x,y""}"');
});

test("parseEvalExportRows keeps null/errored scores as null and preserves real zero scores", () => {
  const datasetItems = [
    {
      id: "item-1",
      dataset_id: "ds-1",
      input: { question: "What is 2+2, really?" },
      expected_output: 'The answer is "4"\nverified',
      source_trace_id: null,
    },
  ];
  const results = [
    {
      id: "res-1",
      run_id: "run-1",
      item_id: "item-1",
      output: "4",
      scores: {
        accuracy: { score: 0, detail: { reason: "format mismatch" } },
        json_ok: { error: "judge timeout" },
        extra: { score: 0.75, tautological: true },
      },
      judge_reasoning: { accuracy: "Expected exact phrase" },
      latency_ms: 120,
      cost_usd: 0.002,
      error: null,
    },
    {
      id: "res-2",
      run_id: "run-1",
      item_id: "item-missing",
      output: null,
      scores: { accuracy: { score: 1 } },
      judge_reasoning: null,
      latency_ms: null,
      cost_usd: null,
      error: "target crashed",
    },
  ];

  const graders = collectGraderNames(["accuracy", "json_ok"], results);
  assert.deepEqual(graders, ["accuracy", "json_ok", "extra"]);

  const rows = parseEvalExportRows(results, datasetItems, graders);
  assert.equal(rows.length, 2);

  // Real 0 score stays 0; errored grader stays null (never 0)
  assert.equal(rows[0].graders.accuracy.score, 0);
  assert.equal(rows[0].graders.accuracy.reasoning, "Expected exact phrase");
  assert.equal(rows[0].graders.json_ok.score, null);
  assert.equal(rows[0].graders.json_ok.error, "judge timeout");
  assert.equal(rows[0].graders.extra.score, 0.75);
  assert.equal(rows[0].graders.extra.tautological, true);

  // Missing dataset item and item-level error: scores stay null, never 0
  assert.equal(rows[1].input, null);
  assert.equal(rows[1].expected_output, null);
  assert.equal(rows[1].graders.accuracy.score, null);
  assert.equal(rows[1].error, "target crashed");
});

test("formatEvalResultsCsv emits properly escaped RFC 4180 CSV with empty null cells", () => {
  const datasetItems = [
    {
      id: "item-1",
      dataset_id: "ds-1",
      input: "hi, world",
      expected_output: 'quote "here"\nnext',
      source_trace_id: null,
    },
  ];
  const results = [
    {
      id: "res-1",
      run_id: "run-1",
      item_id: "item-1",
      output: "ok",
      scores: {
        accuracy: { score: 0 },
        json_ok: { error: "bad, error" },
      },
      judge_reasoning: null,
      latency_ms: 50,
      cost_usd: null,
      error: null,
    },
  ];

  const rows = parseEvalExportRows(results, datasetItems, ["accuracy", "json_ok"]);
  const csv = formatEvalResultsCsv(rows, ["accuracy", "json_ok"]);
  assert.equal(
    csv,
    [
      "item_id,input,expected_output,output,item_error,latency_ms,cost_usd,accuracy_score,accuracy_error,json_ok_score,json_ok_error",
      'item-1,"hi, world","quote ""here""\nnext",ok,,50,,0,,,"bad, error"',
      "",
    ].join("\n"),
  );
});

test("formatEvalResultsJson preserves full structured run and item results", () => {
  const rows = parseEvalExportRows(
    [
      {
        id: "res-1",
        run_id: "run-1",
        item_id: "item-1",
        output: { text: "hello" },
        scores: { accuracy: { error: "timeout" } },
        judge_reasoning: null,
        latency_ms: null,
        cost_usd: null,
        error: null,
      },
    ],
    [],
    ["accuracy"],
  );
  const parsed = JSON.parse(formatEvalResultsJson(run, rows));
  assert.equal(parsed.run_id, "run-1");
  assert.equal(parsed.run_name, "nightly-eval");
  assert.equal(parsed.dataset_id, "ds-1");
  assert.equal(parsed.total_items, 1);
  assert.equal(parsed.results[0].graders.accuracy.score, null);
  assert.equal(parsed.results[0].graders.accuracy.error, "timeout");
});
