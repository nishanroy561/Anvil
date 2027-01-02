"use client";

import clsx from "clsx";
import { useState } from "react";
import { formatCost, formatDuration } from "@/lib/format";
import type { EvalResult, EvalRun } from "@/lib/types";
import { JsonView } from "@/components/JsonView";
import { BiasWarnings } from "./BiasWarnings";
import { ScoreInterval } from "./ScoreInterval";

function scoreTone(score: number, threshold = 0.5): string {
  return score >= threshold ? "text-status-ok" : "text-status-error";
}

export function SummaryCards({ run }: { run: EvalRun }) {
  const summary = run.summary;
  if (!summary) return null;
  const graders = Object.entries(summary.graders);
  const showIntervals = graders.some(([, g]) => g.ci != null);
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
      <BiasWarnings run={run} />
      {graders.map(([name, g]) => (
        <div key={name} className="min-w-0 rounded-lg border border-line bg-iron-900 p-3">
          <p className="truncate font-mono text-2xs uppercase tracking-wider text-ink-faint" title={name}>
            {name}
          </p>
          <p className="mt-1 font-mono text-xl font-medium tabular-nums text-ink">
            {g.mean === null ? "—" : g.mean.toFixed(2)}
          </p>
          <p className="mt-0.5 font-mono text-2xs text-ink-muted">
            {g.pass_rate === null ? "no scores" : `${Math.round(g.pass_rate * 100)}% pass`}
            {g.errored_items > 0 && (
              <span className="text-status-error"> · {g.errored_items} errored</span>
            )}
          </p>
          {showIntervals && <ScoreInterval ci={g.ci} mean={g.mean} />}
          {(g.tautological_items ?? 0) > 0 && (
            <p
              className="mt-1.5 font-mono text-2xs leading-snug text-status-warn"
              title="These items were graded against their own output, so the grader could only return a perfect score. Edit the expected outputs, or run in generate mode, to measure anything."
            >
              {g.tautological_items === g.scored_items
                ? "measures nothing — graded against itself"
                : `${g.tautological_items} of ${g.scored_items} graded against itself`}
            </p>
          )}
        </div>
      ))}
      <div className="rounded-lg border border-line bg-iron-900 p-3">
        <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Run</p>
        <p className="mt-1 font-mono text-xl font-medium tabular-nums text-ink">
          {formatCost(summary.total_cost_usd)}
        </p>
        <p className="mt-0.5 font-mono text-2xs text-ink-muted">
          p95 {formatDuration(summary.p95_latency_ms)}
          {summary.failed_items > 0 && (
            <span className="text-status-error"> · {summary.failed_items} failed</span>
          )}
        </p>
      </div>
    </div>
  );
}

export function ResultRow({ result, graderNames }: { result: EvalResult; graderNames: string[] }) {
  const [open, setOpen] = useState(false);
  const reasoning = result.judge_reasoning ?? {};
  const graderErrors = Object.entries(result.scores ?? {}).flatMap(([name, entry]) =>
    entry?.error ? [[name, entry.error] as const] : [],
  );
  const tautological = Object.entries(result.scores ?? {}).flatMap(([name, entry]) =>
    entry?.tautological ? [name] : [],
  );
  const hasDetail =
    Object.keys(reasoning).length > 0 ||
    result.error !== null ||
    graderErrors.length > 0 ||
    tautological.length > 0;
  const toggle = () => setOpen((v) => !v);

  return (
    <>
      <tr
        className={clsx(
          "border-b border-line/50 align-top transition-colors duration-150",
          hasDetail && "cursor-pointer hover:bg-iron-850",
        )}
        onClick={hasDetail ? toggle : undefined}
        role={hasDetail ? "button" : undefined}
        tabIndex={hasDetail ? 0 : undefined}
        aria-expanded={hasDetail ? open : undefined}
        onKeyDown={
          hasDetail
            ? (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  toggle();
                }
              }
            : undefined
        }
      >
        <td className="px-4 py-2">
          <pre className="max-h-16 overflow-hidden whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-ink-muted">
            {typeof result.output === "object" ? JSON.stringify(result.output) : String(result.output ?? "")}
          </pre>
        </td>
        {graderNames.map((name) => {
          const entry = result.scores?.[name];
          return (
            <td key={name} className="px-3 py-2 text-right font-mono text-2xs tabular-nums">
              {result.error ? (
                <span className="text-ink-faint">—</span>
              ) : entry === undefined ? (
                <span className="text-ink-faint">—</span>
              ) : "error" in entry && entry.error ? (
                <span className="text-status-error" title={entry.error}>
                  err
                </span>
              ) : entry.tautological ? (
                <span
                  className="text-status-warn"
                  title="Graded against its own output — this score could only have been perfect"
                >
                  {(entry.score ?? 0).toFixed(2)}
                  <span aria-hidden> *</span>
                  <span className="sr-only"> (graded against itself)</span>
                </span>
              ) : (
                <span className={scoreTone(entry.score ?? 0)}>{(entry.score ?? 0).toFixed(2)}</span>
              )}
            </td>
          );
        })}
        <td className="px-3 py-2 text-right font-mono text-2xs text-ink-muted">
          {formatDuration(result.latency_ms)}
        </td>
        <td className="px-3 py-2 text-right">
          {hasDetail && (
            <span className="font-mono text-2xs text-ink-faint">{open ? "▾" : "▸"}</span>
          )}
        </td>
      </tr>

      {open && (
        <tr className="border-b border-line/50 bg-iron-900">
          <td colSpan={graderNames.length + 3} className="px-4 py-3">
            {result.error && (
              <div className="mb-3">
                <h4 className="mb-1 font-mono text-2xs uppercase tracking-wider text-status-error">
                  Item error
                </h4>
                <pre className="whitespace-pre-wrap break-words font-mono text-2xs text-status-error">
                  {result.error}
                </pre>
              </div>
            )}
            {graderErrors.map(([grader, message]) => (
              <div key={grader} className="mb-3">
                <h4 className="mb-1 font-mono text-2xs uppercase tracking-wider text-status-error">
                  {grader} — grader error
                </h4>
                <pre className="whitespace-pre-wrap break-words font-mono text-2xs text-status-error">
                  {message}
                </pre>
              </div>
            ))}
            {tautological.length > 0 && (
              <div className="mb-3">
                <h4 className="mb-1 font-mono text-2xs uppercase tracking-wider text-status-warn">
                  {tautological.join(", ")} — graded against itself
                </h4>
                <p className="text-2xs leading-relaxed text-ink-muted">
                  This item&apos;s expected output is the same value as the output being
                  graded, so these graders could only return a perfect score. Edit the
                  expected output on the dataset to say what the answer{" "}
                  <em>should</em> be, or run the eval in generate mode against a target
                  model.
                </p>
              </div>
            )}
            {Object.entries(reasoning).map(([grader, text]) => (
              <div key={grader} className="mb-3 last:mb-0">
                <h4 className="mb-1 font-mono text-2xs uppercase tracking-wider text-ink-faint">
                  {grader} — judge reasoning
                </h4>
                <p className="text-2xs leading-relaxed text-ink">{text}</p>
              </div>
            ))}
            <div className="mt-2">
              <h4 className="mb-1 font-mono text-2xs uppercase tracking-wider text-ink-faint">
                Full output
              </h4>
              <div className="max-h-48 overflow-y-auto">
                <JsonView value={result.output} />
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
