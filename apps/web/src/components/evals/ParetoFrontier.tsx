"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  CartesianGrid, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart,
  Tooltip, XAxis, YAxis,
} from "recharts";
import { getEvalPareto, getEvalRun, listEvalRuns, listGraders } from "@/lib/api";
import { formatCost, formatDuration } from "@/lib/format";
import { plotPoints, projectedFrontier, type ParetoMetric } from "@/lib/eval-pareto";
import type { Dataset, EvalRun, ParetoRun } from "@/lib/types";
import { ErrorNote, Spinner } from "@/components/ui";

const AXIS = { stroke: "#72727F", tick: { fontSize: 11 }, tickLine: false };
const OPTIMAL = "#2563EB";
const OTHER = "#72727F";
const qualityLabel = (value: number | null) =>
  value === null ? "—" : Number(value.toPrecision(4)).toString();
const promptLabel = (run: EvalRun) => run.prompt_version
  ? `${run.prompt_version.name} v${run.prompt_version.version}`
  : run.target_config?.prompt ? "Inline prompt" : "—";

function RunTooltip({ row, known, projectId }: {
  row: ParetoRun; known?: EvalRun; projectId: string;
}) {
  // The list endpoint is bounded. Fetch detail on demand for older runs
  // returned by the unbounded Pareto endpoint rather than dropping them.
  const [detail, setDetail] = useState<EvalRun | null>(known ?? null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (known) return;
    let active = true;
    getEvalRun(row.id).then(
      (run) => { if (active && run.project_id === projectId) setDetail(run); },
      () => { if (active) setFailed(true); },
    );
    return () => { active = false; };
  }, [row.id, known, projectId]);
  const run = known ?? detail;
  return (
    <div className="max-w-xs rounded-md border border-line bg-iron-900 p-3 text-xs shadow-panel">
      <p className="break-words font-semibold text-ink">{row.name ?? row.id}</p>
      <p className="mt-1 font-mono text-ink-muted">{row.is_pareto_optimal ? "Three-metric Pareto optimal" : "Other run"}</p>
      <p>Quality: {qualityLabel(row.quality)}</p>
      <p>Mean cost: {formatCost(row.mean_cost_usd)}</p>
      <p>p95 latency: {formatDuration(row.p95_latency_ms)}</p>
      {run ? (
        <>
          <p className="break-words">Model: {run.target_config?.model ?? "—"}</p>
          <p className="break-words">Prompt: {promptLabel(run)}</p>
        </>
      ) : <p className="text-ink-muted">{failed ? "Run details unavailable" : "Loading run details…"}</p>}
      <p className="mt-1 text-ink-faint">Click point to open run</p>
    </div>
  );
}

function FrontierChart({ rows, metric, projectId, details }: {
  rows: ParetoRun[]; metric: ParetoMetric; projectId: string; details: Map<string, EvalRun>;
}) {
  const router = useRouter();
  const points = plotPoints(rows, metric);
  const frontier = projectedFrontier(points);
  const cost = metric === "mean_cost_usd";
  const title = cost ? "Quality vs. mean cost" : "Quality vs. p95 latency";
  const tickFormat = cost ? (value: number) => value === 0 ? "$0" : `$${Number(value.toPrecision(3))}` : formatDuration;
  const openRun = (point: { payload?: { id?: string } }) => {
    if (point.payload?.id) router.push(`/p/${projectId}/evals/${point.payload.id}`);
  };

  return (
    <section className="min-w-0 rounded-lg border border-line bg-iron-900 p-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      {points.length === 0 ? (
        <p className="flex h-64 items-center justify-center text-sm text-ink-muted">
          No runs with both quality and {cost ? "cost" : "latency"} measurements.
        </p>
      ) : (
        <div className="h-72 min-w-0" aria-label={title}>
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart margin={{ top: 16, right: 20, left: 0, bottom: 18 }}>
              <CartesianGrid stroke="#E5E5E3" strokeDasharray="3 3" />
              <XAxis type="number" dataKey="x" name={cost ? "Mean cost" : "p95 latency"}
                domain={[0, "auto"]} tickFormatter={tickFormat} {...AXIS}
                label={{ value: cost ? "Mean cost (USD/item)" : "p95 latency", position: "insideBottom", offset: -12, fontSize: 11 }} />
              <YAxis type="number" dataKey="quality" name="Quality" domain={["auto", "auto"]}
                tickFormatter={qualityLabel} {...AXIS} width={56} />
              {frontier.slice(1).map((point, i) => (
                <ReferenceLine key={point.id} stroke={OPTIMAL} strokeWidth={2}
                  segment={[{ x: frontier[i].x, y: frontier[i].quality }, { x: point.x, y: point.quality }]} />
              ))}
              <Tooltip cursor={{ strokeDasharray: "3 3" }} content={({ active, payload }) => {
                const row = payload?.[0]?.payload as ParetoRun | undefined;
                return active && row ? <RunTooltip key={row.id} row={row} known={details.get(row.id)} projectId={projectId} /> : null;
              }} />
              <Scatter name="Other runs" data={points.filter((p) => !p.is_pareto_optimal)}
                fill={OTHER} onClick={openRun} cursor="pointer" isAnimationActive={false} />
              <Scatter name="Pareto optimal" data={points.filter((p) => p.is_pareto_optimal)}
                fill={OPTIMAL} shape="diamond" onClick={openRun} cursor="pointer" isAnimationActive={false} />
            </ScatterChart>
          </ResponsiveContainer>
        </div>
      )}
      <p className="mt-1 text-2xs text-ink-muted">{points.length} of {rows.length} completed runs plotted</p>
    </section>
  );
}

export function ParetoFrontier({ projectId, datasets, runs }: {
  projectId: string; datasets: Map<string, Dataset>; runs: EvalRun[];
}) {
  const [selection, setSelection] = useState(() =>
    runs.find((run) => run.status === "completed" && datasets.has(run.dataset_id))?.dataset_id
    ?? datasets.keys().next().value ?? "");
  const datasetId = datasets.has(selection) ? selection : datasets.keys().next().value ?? "";
  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4">
      <h2 className="font-display text-base font-semibold">Pareto frontier</h2>
      <p className="mt-1 text-[13px] text-ink-muted">
        Compare quality, cost and latency for completed runs on the same dataset.
      </p>
      <label className="mt-4 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
        Dataset
        <select className="field min-w-0 max-w-full" value={datasetId} onChange={(event) => setSelection(event.target.value)}>
          {Array.from(datasets.values(), (dataset) => <option key={dataset.id} value={dataset.id}>{dataset.name}</option>)}
        </select>
      </label>
      {datasetId && <DatasetFrontier key={datasetId} projectId={projectId} datasetId={datasetId} runs={runs} />}
    </div>
  );
}

function DatasetFrontier({ projectId, datasetId, runs }: {
  projectId: string; datasetId: string; runs: EvalRun[];
}) {
  const [grader, setGrader] = useState("");
  const [registry, setRegistry] = useState<string[]>([]);
  const [datasetRuns, setDatasetRuns] = useState<EvalRun[]>([]);
  const [response, setResponse] = useState<{ grader: string; rows: ParetoRun[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    listGraders().then((items) => { if (active) setRegistry(items.map((g) => g.name)); }, () => {});
    listEvalRuns(projectId, datasetId).then((items) => { if (active) setDatasetRuns(items); }, () => {});
    return () => { active = false; };
  }, [projectId, datasetId]);

  const completed = runs.filter((run) => run.dataset_id === datasetId && run.status === "completed").map((run) => run.id).join(",");
  useEffect(() => {
    const controller = new AbortController();
    setResponse(null);
    setError(null);
    getEvalPareto(projectId, datasetId, grader || undefined, controller.signal).then(
      (rows) => { if (!controller.signal.aborted) setResponse({ grader, rows }); },
      () => { if (!controller.signal.aborted) setError("Couldn't load the Pareto frontier."); },
    );
    return () => controller.abort();
  }, [projectId, datasetId, grader, retry, completed]);

  const details = new Map([...datasetRuns, ...runs.filter((run) => run.dataset_id === datasetId)].map((run) => [run.id, run]));
  const graders = Array.from(new Set([...registry, ...Array.from(details.values()).flatMap((run) => Object.keys(run.summary?.graders ?? {}))])).sort();
  const rows = response?.grader === grader ? response.rows : null;
  return (
    <>
      <label className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
        Grader
        <select className="field min-w-0 max-w-full" value={grader} onChange={(event) => { setGrader(event.target.value); setError(null); }}>
          <option value="">All graders (mean quality)</option>
          {graders.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      </label>
      <div className="mt-4">
        {error ? <ErrorNote message={error} onRetry={() => setRetry((n) => n + 1)} />
          : rows === null ? <div className="flex justify-center py-12" role="status"><Spinner /><span className="sr-only">Loading frontier</span></div>
          : rows.length === 0 ? <p className="rounded-lg border border-line bg-iron-900 p-6 text-center text-sm text-ink-muted">No completed runs for this dataset.</p>
          : (
            <>
              <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
                <span><span className="mr-1 text-ember-bright" aria-hidden="true">◆</span>Three-metric Pareto optimal</span>
                <span><span className="mr-1 text-ink-faint" aria-hidden="true">●</span>Other runs</span>
                <span><span className="mr-1 text-ember-bright" aria-hidden="true">━</span>Two-metric frontier line</span>
              </div>
              <p className="mb-3 text-2xs text-ink-muted">The diamonds use the API's quality, cost and latency optimality flag. Each line shows the efficient boundary for the two plotted metrics. Missing measurements are not plotted as zero.</p>
              <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                <FrontierChart rows={rows} metric="mean_cost_usd" projectId={projectId} details={details} />
                <FrontierChart rows={rows} metric="p95_latency_ms" projectId={projectId} details={details} />
              </div>
              <details className="mt-4 rounded-lg border border-line bg-iron-900 p-3">
                <summary className="cursor-pointer text-sm font-medium">Run details ({rows.length})</summary>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-line text-ink-muted"><tr>
                      {["Run", "Quality", "Mean cost", "p95 latency", "Optimal"].map((label) => <th key={label} scope="col" className="p-2">{label}</th>)}
                    </tr></thead>
                    <tbody>{rows.map((row) => <tr key={row.id} className="border-b border-line/50">
                      <td className="p-2"><Link href={`/p/${projectId}/evals/${row.id}`} className="text-ember-bright hover:underline">{row.name ?? row.id}</Link></td>
                      <td className="p-2">{qualityLabel(row.quality)}</td><td className="p-2">{formatCost(row.mean_cost_usd)}</td>
                      <td className="p-2">{formatDuration(row.p95_latency_ms)}</td><td className="p-2">{row.is_pareto_optimal ? "Yes" : "No"}</td>
                    </tr>)}</tbody>
                  </table>
                </div>
              </details>
            </>
          )}
      </div>
    </>
  );
}
