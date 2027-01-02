import type { EvalRun } from "./types";

export interface MatrixRow {
  id: string;
  label: string;
  cells: Map<string, EvalRun[]>;
}
export interface RunMatrix {
  models: string[];
  rows: MatrixRow[];
  count: number;
}

const NO_MODEL = "";
const NO_VERSION = "";
export const modelLabel = (model: string) => model || "Unspecified model";

export function buildRunMatrix(runs: EvalRun[], datasetId: string): RunMatrix {
  const models = new Set<string>();
  const rows = new Map<string, MatrixRow>();
  let count = 0;
  const sorted = runs.filter((run) => run.status === "completed" && run.dataset_id === datasetId)
    .sort((a, b) => {
      const time = (run: EvalRun) => Date.parse(run.completed_at ?? run.created_at) || 0;
      return time(b) - time(a) || a.id.localeCompare(b.id);
    });
  for (const run of sorted) {
    const version = run.prompt_version;
    const id = run.prompt_version_id ?? version?.id ?? NO_VERSION;
    const label = version ? `${version.name} v${version.version}` : id ? `Version ${id.slice(0, 8)}` : "Unversioned prompt";
    const model = run.target_config?.model?.trim() || NO_MODEL;
    models.add(model);
    const row = rows.get(id) ?? { id, label, cells: new Map<string, EvalRun[]>() };
    rows.set(id, row);
    const cell = row.cells.get(model) ?? [];
    cell.push(run);
    row.cells.set(model, cell);
    count++;
  }
  return {
    models: Array.from(models).sort((a, b) => modelLabel(a).localeCompare(modelLabel(b))),
    rows: Array.from(rows.values()).sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }) || a.id.localeCompare(b.id)),
    count,
  };
}

export function matrixMetrics(run: EvalRun) {
  const finite = (n: number | null | undefined) => typeof n === "number" && Number.isFinite(n) ? n : null;
  const s = run.summary;
  const means = Object.values(s?.graders ?? {}).flatMap((g) =>
    g.mean !== null && Number.isFinite(g.mean) && (g.tautological_items ?? 0) < g.scored_items ? [g.mean] : []);
  // The worker stores zero when price is unknown; do not present it as free.
  const cost = s && s.total_items > 0 && s.total_cost_usd > 0 ? finite(s.total_cost_usd / s.total_items) : null;
  return {
    graderMean: means.length ? means.reduce((sum, mean) => sum + mean, 0) / means.length : null,
    readiness: finite(run.readiness?.score),
    latency: finite(s?.p95_latency_ms),
    cost,
  };
}
