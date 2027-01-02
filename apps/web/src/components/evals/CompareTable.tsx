"use client";

import { Fragment } from "react";

import type { GraderComparison, RunComparison } from "@/lib/types";

function pct(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function signed(value: number | null, digits = 2): string {
  if (value === null) return "—";
  const s = value.toFixed(digits);
  return value > 0 ? `+${s}` : s;
}

export function verdictSentence(g: GraderComparison, nameA: string, nameB: string): string {
  if (g.verdict === "inconclusive") {
    switch (g.reason) {
      case "no_paired_scores":
        return `${g.grader}: no items were scored by both runs, so there is nothing to compare.`;
      case "tautological":
        return `${g.grader}: both runs graded each output against itself, so neither number measured anything. Edit the dataset's expected outputs, or run against a target model.`;
      case "insufficient_data": {
        const unitCount = g.cluster_count ?? g.n;
        const unitLabel = g.cluster_count != null ? "cluster" : "item";
        return `${g.grader}: not enough data to call it — ${unitCount} ${unitLabel}${unitCount === 1 ? "" : "s"} compared, and it takes at least 30 before a difference this size can be told apart from chance.`;
      }
      default:
        return `${g.grader}: not enough data to call it — the range of plausible values (${signed(g.ci?.[0] ?? null)} to ${signed(g.ci?.[1] ?? null)}) still includes "no change".`;
    }
  }
  const direction = g.verdict === "improved" ? "raised" : "lowered";
  return `${nameB} ${direction} ${g.grader} ${pct(g.mean_a)} → ${pct(g.mean_b)} vs ${nameA} — significant, CI ${signed(g.ci?.[0] ?? null)} to ${signed(g.ci?.[1] ?? null)}.`;
}

/** How much more data an inconclusive comparison needs, or null when more data isn't the answer. */
export function resolutionCallout(g: GraderComparison): string | null {
  if (g.verdict !== "inconclusive") return null;
  if (g.reason !== "insufficient_data" && g.reason !== "ci_contains_zero") return null;
  const have = `This comparison has ${g.n}.`;
  if (g.required_n != null && g.resolution_ratio != null && g.resolution_ratio < 1) {
    // No verdict is given below 30 items, however small the spread is.
    const needed = Math.max(g.required_n, 30).toLocaleString("en-US");
    return `Need ~${needed} paired items to detect a 5% shift at 80% power. ${have}`;
  }
  return g.reason === "insufficient_data"
    ? `Need at least 30 paired items before a difference can be called. ${have}`
    : null;
}

/** Rounds down, so that an under-resolved 0.996 is never shown as 1.00. */
function ratio(value: number | null | undefined): string {
  if (value == null) return "—";
  return value < 0.01 ? "<0.01" : (Math.floor(value * 100) / 100).toFixed(2);
}

const VERDICT_STYLE: Record<GraderComparison["verdict"], string> = {
  improved: "border-status-ok/40 bg-status-ok/5 text-status-ok",
  regressed: "border-status-error/40 bg-status-error/5 text-status-error",
  inconclusive: "border-line bg-iron-900 text-ink-muted",
};

function VerdictChip({ g }: { g: GraderComparison }) {
  const label =
    g.verdict === "inconclusive" ? "inconclusive" : g.verdict === "improved" ? "improved" : "regressed";
  return (
    <span
      className={`inline-block rounded-full border px-2 py-0.5 font-mono text-2xs font-medium ${VERDICT_STYLE[g.verdict]}`}
    >
      {label}
    </span>
  );
}

export function GraderTable({ comparison }: { comparison: RunComparison }) {
  const hasClusters = comparison.graders.some((g) => g.cluster_count != null);
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] border-collapse">
        <thead>
          <tr className="border-b border-line text-left font-mono text-2xs uppercase tracking-wider text-ink-faint">
            <th className="px-4 py-2 font-medium">Grader</th>
            <th className="px-3 py-2 text-right font-medium">A</th>
            <th className="px-3 py-2 text-right font-medium">B</th>
            <th className="px-3 py-2 text-right font-medium">Delta</th>
            <th className="px-3 py-2 text-right font-medium" title="95% confidence interval of the mean paired delta">
              95% CI
            </th>
            <th className="px-3 py-2 text-right font-medium" title="Exact McNemar, binary graders only">
              p
            </th>
            <th className="px-3 py-2 text-right font-medium">n</th>
            {hasClusters && (
              <th className="px-3 py-2 text-right font-medium" title="Independent clusters (sessions)">
                Clusters
              </th>
            )}
            <th
              className="px-3 py-2 text-right font-medium"
              title="Minimum detectable effect: the smallest true delta that this many items find 80% of the time"
            >
              MDE
            </th>
            <th
              className="px-3 py-2 text-right font-medium"
              title="Resolution ratio q = n / items needed to detect a 5% shift at 80% power. Below 1 there is too little data."
            >
              q
            </th>
            <th className="px-3 py-2 font-medium">Verdict</th>
          </tr>
        </thead>
        <tbody>
          {comparison.graders.map((g) => {
            const callout = resolutionCallout(g);
            return (
              <Fragment key={g.grader}>
                <tr className={`align-top ${callout ? "" : "border-b border-line/50"}`}>
                  <td className="px-4 py-2.5">
                    <span className="font-mono text-2xs text-ink">{g.grader}</span>
                    {g.tautological_pairs > 0 && (
                      <p className="mt-0.5 font-mono text-2xs text-status-warn">
                        {g.tautological_pairs} of {g.n} graded against itself
                      </p>
                    )}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.mean_a === null ? "—" : g.mean_a.toFixed(2)}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.mean_b === null ? "—" : g.mean_b.toFixed(2)}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums">
                    <span
                      className={
                        g.delta === null || g.delta === 0
                          ? "text-ink-muted"
                          : g.delta > 0
                            ? "text-status-ok"
                            : "text-status-error"
                      }
                    >
                      {signed(g.delta)}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.ci ? `${signed(g.ci[0])} … ${signed(g.ci[1])}` : "—"}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.p_value === null ? "—" : g.p_value < 0.001 ? g.p_value.toExponential(1) : g.p_value.toFixed(3)}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.n}
                  </td>
                  {hasClusters && (
                    <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                      {g.cluster_count ?? "—"}
                    </td>
                  )}
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {g.mde_80 == null ? "—" : g.mde_80.toFixed(2)}
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono text-2xs tabular-nums text-ink-muted">
                    {ratio(g.resolution_ratio)}
                  </td>
                  <td className="px-3 py-2.5">
                    <VerdictChip g={g} />
                  </td>
                </tr>
                {callout && (
                  <tr className="border-b border-line/50">
                    <td colSpan={hasClusters ? 11 : 10} className="px-4 pb-2.5">
                      <p className="rounded border border-status-warn/30 bg-status-warn/5 px-2.5 py-1.5 text-xs text-status-warn">
                        {callout}
                      </p>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
