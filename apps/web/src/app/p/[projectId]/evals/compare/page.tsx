"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { compareEvalRuns, getEvalResults, getEvalRun } from "@/lib/api";
import { formatCost, formatDuration } from "@/lib/format";
import type { EvalRun, RunComparison } from "@/lib/types";
import { BiasWarnings } from "@/components/evals/BiasWarnings";
import { GraderTable, verdictSentence } from "@/components/evals/CompareTable";
import { ItemDiff, buildDiff, type DiffRow } from "@/components/evals/ItemDiff";
import { TargetConfigComparison } from "@/components/evals/TargetConfigComparison";
import { ErrorNote, Spinner } from "@/components/ui";

function CompareView({ projectId }: { projectId: string }) {
  const search = useSearchParams();
  const a = search.get("a");
  const b = search.get("b");

  const [comparison, setComparison] = useState<RunComparison | null>(null);
  const [runs, setRuns] = useState<{ a: EvalRun; b: EvalRun } | null>(null);
  const [diff, setDiff] = useState<DiffRow[] | null>(null);
  const [clusterBySession, setClusterBySession] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!a || !b) return;
    let cancelled = false;
    setError(null);
    Promise.all([getEvalRun(a), getEvalRun(b), getEvalResults(a), getEvalResults(b)])
      .then(([runA, runB, resA, resB]) => {
        if (cancelled) return;
        setRuns({ a: runA, b: runB });
        setDiff(buildDiff(resA.items, resB.items));
      })
      .catch((e) => {
        if (cancelled) return;
        setError(
          e?.message ??
            "Couldn't load the comparison. Both runs must exist and score the same dataset.",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [a, b, reloadKey]);

  useEffect(() => {
    if (!a || !b) return;
    let cancelled = false;
    setError(null);
    const clusterBy = clusterBySession ? "session_id" : undefined;
    compareEvalRuns(a, b, clusterBy)
      .then((cmp) => {
        if (cancelled) return;
        setComparison(cmp);
      })
      .catch((e) => {
        if (cancelled) return;
        setError(
          e?.message ??
            "Couldn't load the comparison. Both runs must exist and score the same dataset.",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [a, b, clusterBySession, reloadKey]);

  if (!a || !b) {
    return (
      <div className="flex flex-1 items-center justify-center p-8">
        <p className="max-w-md text-center text-[13px] leading-relaxed text-ink-muted">
          Pick two runs to compare from the{" "}
          <Link href={`/p/${projectId}/evals`} className="text-ember hover:underline">
            eval runs list
          </Link>
          .
        </p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="px-4 pt-3">
        <ErrorNote message={error} onRetry={() => setReloadKey((k) => k + 1)} />
      </div>
    );
  }

  if (!comparison || !runs || diff === null) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Spinner />
      </div>
    );
  }

  const nameA = runs.a.name || "Run A";
  const nameB = runs.b.name || "Run B";
  const called = comparison.graders.filter((g) => g.verdict !== "inconclusive");

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="border-b border-line px-4 py-4">
        <div className="mb-3 flex flex-wrap items-center gap-2 font-mono text-2xs text-ink-muted">
          <Link href={`/p/${projectId}/evals/${runs.a.id}`} className="hover:text-ink hover:underline">
            {nameA}
          </Link>
          <span aria-hidden>→</span>
          <Link href={`/p/${projectId}/evals/${runs.b.id}`} className="hover:text-ink hover:underline">
            {nameB}
          </Link>
        </div>

        <div className="space-y-1.5">
          {comparison.graders.map((g) => (
            <p
              key={g.grader}
              className={`text-[13px] leading-relaxed ${
                g.verdict === "inconclusive" ? "text-ink-muted" : "font-medium text-ink"
              }`}
            >
              {verdictSentence(g, nameA, nameB)}
            </p>
          ))}
          {comparison.graders.length === 0 && (
            <p className="text-[13px] text-ink-muted">These runs share no graders to compare.</p>
          )}
        </div>

        <BiasWarnings run={runs.a} label={`A · ${nameA}`} warnings={comparison.warnings} />
        <BiasWarnings run={runs.b} label={`B · ${nameB}`} warnings={comparison.warnings} />

        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-2xs text-ink-muted">
          <span>
            compared on {comparison.compared_items} of{" "}
            {Math.max(comparison.run_a.total_items, comparison.run_b.total_items)} items
          </span>
          {comparison.partial && (
            <span className="text-status-warn">
              the dataset changed between these runs — only shared items are comparable
            </span>
          )}
          {called.length === 0 && comparison.graders.length > 0 && (
            <span>nothing here reaches significance</span>
          )}
        </div>
      </div>

      <TargetConfigComparison
        a={runs.a}
        b={runs.b}
        nameA={nameA}
        nameB={nameB}
      />

      <section className="border-b border-line">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3">
          <h2 className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
            Per grader
          </h2>
          <label className="flex cursor-pointer select-none items-center gap-2 font-mono text-2xs text-ink-muted">
            <input
              type="checkbox"
              checked={clusterBySession}
              onChange={(e) => {
                setComparison(null);
                setClusterBySession(e.target.checked);
              }}
              className="h-3.5 w-3.5 accent-ember"
            />
            <span>
              Cluster by <code className="text-ink">session_id</code>
            </span>
          </label>
        </div>
        <div className="mt-2">
          <GraderTable comparison={comparison} />
        </div>
      </section>

      <section className="grid gap-3 border-b border-line px-4 py-3 sm:grid-cols-2">
        <div className="rounded-lg border border-line bg-iron-900 p-3">
          <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Latency</p>
          <p className="mt-1 font-mono text-sm tabular-nums text-ink">
            {formatDuration(comparison.latency.a)} → {formatDuration(comparison.latency.b)}
          </p>
          <p className="mt-0.5 font-mono text-2xs text-ink-muted">
            p95 {formatDuration(comparison.latency.p95_a)} → {formatDuration(comparison.latency.p95_b)}
          </p>
        </div>
        <div className="rounded-lg border border-line bg-iron-900 p-3">
          <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Cost</p>
          <p className="mt-1 font-mono text-sm tabular-nums text-ink">
            {formatCost(comparison.cost.a)} → {formatCost(comparison.cost.b)}
          </p>
          <p className="mt-0.5 font-mono text-2xs text-ink-muted">
            {comparison.cost.delta === null
              ? "—"
              : `${comparison.cost.delta >= 0 ? "+" : ""}${formatCost(Math.abs(comparison.cost.delta))} over the compared items`}
          </p>
        </div>
      </section>

      <section>
        <h2 className="px-4 pt-3 font-mono text-2xs uppercase tracking-wider text-ink-faint">
          Items that changed{" "}
          <span className="text-ink-muted">({diff.length})</span>
        </h2>
        <div className="mt-1">
          <ItemDiff rows={diff} nameA={nameA} nameB={nameB} />
        </div>
      </section>
    </div>
  );
}

export default function ComparePage({ params }: { params: { projectId: string } }) {
  return (
    <div className="flex h-screen flex-col">
      <header className="border-b border-line px-4 py-3">
        <nav aria-label="Breadcrumb" className="mb-1 font-mono text-2xs text-ink-faint">
          <Link href={`/p/${params.projectId}/evals`} className="hover:text-ink">
            Evals
          </Link>
          <span className="mx-1">/</span>
        </nav>
        <h1 className="font-display text-base font-semibold tracking-tight">Compare runs</h1>
      </header>
      {/* useSearchParams needs a Suspense boundary in the App Router. */}
      <Suspense
        fallback={
          <div className="flex flex-1 items-center justify-center">
            <Spinner />
          </div>
        }
      >
        <CompareView projectId={params.projectId} />
      </Suspense>
    </div>
  );
}
