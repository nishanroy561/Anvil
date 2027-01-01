"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { cancelEvalRun, getEvalResults, getEvalRun } from "@/lib/api";
import type { EvalResult, EvalRun } from "@/lib/types";
import { CompareAgainst } from "@/components/evals/CompareAgainst";
import { ExportEval } from "@/components/evals/ExportEval";
import { ResultRow, SummaryCards } from "@/components/evals/RunResults";
import { RunProgress, RunStatus } from "@/components/evals/RunStatus";
import { TemperatureNote } from "@/components/evals/TemperatureNote";
import { ErrorNote, Spinner } from "@/components/ui";

const LIVE = ["queued", "running"];

export default function EvalRunPage({
  params,
}: {
  params: { projectId: string; runId: string };
}) {
  const { projectId, runId } = params;
  const [run, setRun] = useState<EvalRun | null>(null);
  const [results, setResults] = useState<EvalResult[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const load = () => {
    Promise.all([getEvalRun(runId), getEvalResults(runId)])
      .then(([r, page]) => {
        setRun(r);
        setResults(page.items);
        setError(null);
      })
      .catch(() => setError("Couldn't load the run. Check that the API is running."));
  };

  useEffect(load, [runId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!run || !LIVE.includes(run.status)) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [run?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const graderNames = useMemo(
    () => (run?.grader_config?.graders ?? []).map((g) => g.name),
    [run],
  );

  if (error && !run) {
    return (
      <div className="mx-auto mt-10 max-w-md px-4">
        <ErrorNote message={error} onRetry={load} />
      </div>
    );
  }

  if (!run) {
    return (
      <div className="flex h-screen items-center justify-center">
        <Spinner />
      </div>
    );
  }

  const temperature = run.target_config?.temperature ?? null;

  return (
    <div className="flex h-screen flex-col">
      <header className="border-b border-line px-4 py-3">
        <nav aria-label="Breadcrumb" className="mb-1 font-mono text-2xs text-ink-faint">
          <Link href={`/p/${projectId}/evals`} className="hover:text-ink">
            Evals
          </Link>
          <span className="mx-1">/</span>
        </nav>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="font-display text-base font-semibold tracking-tight">{run.name}</h1>
          <RunStatus status={run.status} />
          <span className="font-mono text-2xs text-ink-faint">
            {run.target_config?.mode === "generate"
              ? `generate · ${run.target_config.model}`
              : "re-score"}
          </span>
          {run.prompt_version && (
            <Link
              href={`/p/${projectId}/prompts/${run.prompt_version.template_id}`}
              className="min-w-0 font-mono text-2xs text-ember hover:underline [overflow-wrap:anywhere]"
            >
              {run.prompt_version.name} v{run.prompt_version.version}
            </Link>
          )}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <CompareAgainst projectId={projectId} run={run} />
            <ExportEval run={run} graderNames={graderNames} />
            <Link href={`/p/${projectId}/datasets/${run.dataset_id}`} className="btn-ghost">
              Dataset
            </Link>
            {LIVE.includes(run.status) && (
              <button
                type="button"
                disabled={cancelling}
                onClick={async () => {
                  setCancelling(true);
                  try {
                    await cancelEvalRun(runId);
                    load();
                  } finally {
                    setCancelling(false);
                  }
                }}
                className="btn-ghost hover:border-status-error/50 hover:text-status-error"
              >
                {cancelling ? <Spinner /> : "Cancel run"}
              </button>
            )}
          </div>
        </div>

        <div className="mt-3 max-w-xl">
          <RunProgress progress={run.progress} total={run.total} status={run.status} />
        </div>
        {run.target_config?.mode === "generate" && temperature !== null && (
          <div className="mt-2">
            <TemperatureNote value={temperature} />
          </div>
        )}
      </header>

      <div className="flex-1 overflow-y-auto">
        {run.summary && (
          <div className="border-b border-line px-4 py-3">
            <SummaryCards run={run} />
          </div>
        )}

        {results.length === 0 ? (
          <div className="flex items-center justify-center py-16">
            {LIVE.includes(run.status) ? (
              <p className="flex items-center gap-2 text-[13px] text-ink-muted">
                <Spinner /> Waiting for the first scored items…
              </p>
            ) : (
              <p className="text-[13px] text-ink-muted">No results were recorded for this run.</p>
            )}
          </div>
        ) : (
          <table className="w-full min-w-[720px] border-collapse">
            <thead className="sticky top-0 z-10 bg-iron-950">
              <tr className="border-b border-line text-left font-mono text-2xs uppercase tracking-wider text-ink-faint">
                <th className="px-4 py-2 font-medium">Output</th>
                {graderNames.map((name) => (
                  <th key={name} className="w-24 px-3 py-2 text-right font-medium">
                    {name}
                  </th>
                ))}
                <th className="w-24 px-3 py-2 text-right font-medium">Latency</th>
                <th className="w-10 px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {results.map((result) => (
                <ResultRow key={result.id} result={result} graderNames={graderNames} />
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
