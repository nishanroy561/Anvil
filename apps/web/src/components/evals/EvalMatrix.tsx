"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { listEvalMatrixRuns } from "@/lib/api";
import { formatPerItemCost, formatDuration } from "@/lib/format";
import { buildRunMatrix, matrixMetrics, modelLabel } from "@/lib/eval-matrix";
import type { Dataset, EvalRun } from "@/lib/types";
import { ErrorNote, Spinner } from "@/components/ui";

const score = (value: number | null) => value === null ? "—" : value.toFixed(3);

function RunCell({ run, projectId }: { run: EvalRun; projectId: string }) {
  const metrics = matrixMetrics(run);
  return (
    <div className="min-w-0 rounded-md border border-line bg-iron-900 p-2.5">
      <Link href={`/p/${projectId}/evals/${run.id}`} className="block break-words font-medium text-ember-bright hover:underline">
        {run.name}
      </Link>
      <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-2 gap-y-1 text-2xs">
        <dt className="text-ink-muted">Grader mean</dt><dd className="text-right font-mono">{score(metrics.graderMean)}</dd>
        <dt className="text-ink-muted">Readiness</dt><dd className="text-right font-mono">{score(metrics.readiness)}</dd>
        <dt className="text-ink-muted">p95 latency</dt><dd className="text-right font-mono">{formatDuration(metrics.latency)}</dd>
        <dt className="text-ink-muted">Cost/item</dt><dd className="text-right font-mono">{formatPerItemCost(metrics.cost)}</dd>
      </dl>
    </div>
  );
}

export function EvalMatrix({ projectId, datasets, runs }: {
  projectId: string; datasets: Map<string, Dataset>; runs: EvalRun[];
}) {
  const [chosen, setChosen] = useState(() =>
    runs.find((run) => run.status === "completed" && datasets.has(run.dataset_id))?.dataset_id
    ?? datasets.keys().next().value ?? "");
  const datasetId = datasets.has(chosen) ? chosen : datasets.keys().next().value ?? "";
  return (
    <div className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-4">
      <h2 className="font-display text-base font-semibold">Prompt version × model matrix</h2>
      <p className="mt-1 text-[13px] text-ink-muted">
        Compare completed evaluation runs on one dataset. Each cell shows the latest run, with older runs available below.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
        <label htmlFor="matrix-dataset">Dataset</label>
        <select id="matrix-dataset" className="field min-w-0 max-w-full" value={datasetId} onChange={(event) => setChosen(event.target.value)}>
          {Array.from(datasets.values(), (dataset) => <option key={dataset.id} value={dataset.id}>{dataset.name}</option>)}
        </select>
      </div>
      {datasetId && <DatasetMatrix key={datasetId} projectId={projectId} datasetId={datasetId} runs={runs} />}
    </div>
  );
}

function DatasetMatrix({ projectId, datasetId, runs }: {
  projectId: string; datasetId: string; runs: EvalRun[];
}) {
  const [data, setData] = useState<EvalRun[] | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const completed = runs.filter((run) => run.dataset_id === datasetId && run.status === "completed").map((run) => run.id).join(",");
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(false);
    listEvalMatrixRuns(projectId, datasetId, controller.signal).then(
      (rows) => { if (!controller.signal.aborted) setData(rows); },
      () => { if (!controller.signal.aborted) setError(true); },
    );
    return () => controller.abort();
  }, [projectId, datasetId, completed, retry]);

  if (error) return <div className="mt-4"><ErrorNote message="Couldn't load the comparison matrix." onRetry={() => setRetry((n) => n + 1)} /></div>;
  if (!data) return <div className="flex justify-center py-12" role="status"><Spinner /><span className="sr-only">Loading matrix</span></div>;

  const matrix = buildRunMatrix(data, datasetId);
  if (!matrix.count) return <p className="mt-4 rounded-lg border border-line bg-iron-900 p-6 text-center text-sm text-ink-muted">No completed runs for this dataset.</p>;
  return (
    <>
      <p className="my-4 text-xs text-ink-muted">
        {matrix.count} completed runs · {matrix.rows.length} prompt versions · {matrix.models.length} models.
        {data.length >= 200 && " Showing the latest 200 completed runs."}
        {" "}Grader mean excludes unscored and tautological grades. Readiness uses default API weights and budgets; unknown metrics are shown as —.
      </p>
      <div role="region" aria-label="Prompt version by model comparison" tabIndex={0}
        className="max-w-full overflow-x-auto rounded-lg border border-line bg-iron-900 focus-visible:outline-ember">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-line bg-iron-850">
              <th scope="col" className="sticky left-0 z-10 min-w-32 bg-iron-850 p-3">Prompt version</th>
              {matrix.models.map((model) => <th key={model} scope="col" className="min-w-44 max-w-64 break-words p-3">{modelLabel(model)}</th>)}
            </tr>
          </thead>
          <tbody>
            {matrix.rows.map((row) => (
              <tr key={row.id} className="border-b border-line align-top">
                <th scope="row" className="sticky left-0 z-10 max-w-40 break-words bg-iron-850 p-3 font-medium">{row.label}</th>
                {matrix.models.map((model) => {
                  const cell = row.cells.get(model);
                  return (
                    <td key={model} className="min-w-44 max-w-64 border-l border-line p-2">
                      {!cell?.length ? <span aria-label="No completed run" className="text-ink-faint">—</span> : (
                        <>
                          <RunCell run={cell[0]} projectId={projectId} />
                          {cell.length > 1 && <details className="mt-2">
                            <summary className="cursor-pointer text-ink-muted">Older runs ({cell.length - 1})</summary>
                            <div className="mt-2 space-y-2">{cell.slice(1).map((run) => <RunCell key={run.id} run={run} projectId={projectId} />)}</div>
                          </details>}
                        </>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
