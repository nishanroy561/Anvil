import type { DatasetItem, EvalResult, EvalRun } from "./types";

export interface EvalExportGraderEntry {
  score: number | null;
  error: string | null;
  tautological: boolean;
  detail: Record<string, unknown> | null;
  reasoning: string | null;
}

export interface EvalExportRow {
  item_id: string;
  input: unknown;
  expected_output: unknown;
  output: unknown;
  error: string | null;
  latency_ms: number | null;
  cost_usd: number | null;
  graders: Record<string, EvalExportGraderEntry>;
}

/** Serialize arbitrary JSON values for flat CSV cells; null/undefined stay empty. */
function serializeValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

/** RFC 4180 CSV cell escaping for quotes, commas, and line breaks. */
export function csvCell(value: unknown): string {
  const text = serializeValue(value);
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/** Preserve configured grader order and append any extra keys present on results. */
export function collectGraderNames(configured: string[], results: EvalResult[]): string[] {
  const seen = new Set<string>();
  const names: string[] = [];
  for (const name of configured) {
    if (!seen.has(name)) {
      seen.add(name);
      names.push(name);
    }
  }
  for (const result of results) {
    for (const name of Object.keys(result.scores ?? {})) {
      if (!seen.has(name)) {
        seen.add(name);
        names.push(name);
      }
    }
  }
  return names;
}

/**
 * Join eval results with dataset items by `item_id` into normalized export rows.
 * Missing or errored grader scores always stay `null` (never coerced to `0`).
 */
export function parseEvalExportRows(
  results: EvalResult[],
  datasetItems: DatasetItem[],
  graderNames: string[],
): EvalExportRow[] {
  const itemsById = new Map<string, DatasetItem>();
  for (const item of datasetItems) {
    itemsById.set(item.id, item);
  }

  const allGraders = collectGraderNames(graderNames, results);

  return results.map((result) => {
    const item = itemsById.get(result.item_id);
    const reasoning = result.judge_reasoning ?? {};
    const graders: Record<string, EvalExportGraderEntry> = {};

    for (const name of allGraders) {
      const entry = result.scores?.[name];
      const error = entry?.error ?? null;
      const hasValidScore =
        !result.error &&
        !error &&
        typeof entry?.score === "number" &&
        Number.isFinite(entry.score);

      graders[name] = {
        score: hasValidScore ? entry.score! : null,
        error,
        tautological: Boolean(entry?.tautological),
        detail: entry?.detail ?? null,
        reasoning: reasoning[name] ?? null,
      };
    }

    return {
      item_id: result.item_id,
      input: item ? item.input : null,
      expected_output: item ? item.expected_output : null,
      output: result.output ?? null,
      error: result.error ?? null,
      latency_ms: result.latency_ms ?? null,
      cost_usd: result.cost_usd ?? null,
      graders,
    };
  });
}

/** Render normalized eval export rows as RFC 4180 CSV. */
export function formatEvalResultsCsv(rows: EvalExportRow[], graderNames: string[]): string {
  const headers = [
    "item_id",
    "input",
    "expected_output",
    "output",
    "item_error",
    "latency_ms",
    "cost_usd",
    ...graderNames.flatMap((name) => [`${name}_score`, `${name}_error`]),
  ];

  const lines = [headers.map(csvCell).join(",")];
  for (const row of rows) {
    const cells: unknown[] = [
      row.item_id,
      row.input,
      row.expected_output,
      row.output,
      row.error,
      row.latency_ms,
      row.cost_usd,
    ];
    for (const name of graderNames) {
      const g = row.graders[name];
      cells.push(g && g.score !== null ? g.score : "");
      cells.push(g?.error ?? "");
    }
    lines.push(cells.map(csvCell).join(","));
  }
  return `${lines.join("\n")}\n`;
}

/** Render structured JSON preserving full item results and null grader scores. */
export function formatEvalResultsJson(run: EvalRun, rows: EvalExportRow[]): string {
  return `${JSON.stringify(
    {
      run_id: run.id,
      run_name: run.name,
      project_id: run.project_id,
      dataset_id: run.dataset_id,
      status: run.status,
      total_items: rows.length,
      results: rows,
    },
    null,
    2,
  )}\n`;
}
