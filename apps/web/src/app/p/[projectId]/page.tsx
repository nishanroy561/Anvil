"use client";

import clsx from "clsx";
import Link from "next/link";
import { useEffect, useState } from "react";
import { metricsOverview } from "@/lib/api";
import { formatCost, formatCount, formatDuration } from "@/lib/format";
import type { MetricsOverview } from "@/lib/types";
import { CostChart, FeedbackChart, TracesChart } from "@/components/OverviewCharts";
import { ModelUsagePanel } from "@/components/ModelUsagePanel";
import { ErrorNote, Spinner } from "@/components/ui";

const RANGES = [
  { key: "24h", hours: 24, interval: "hour" as const },
  { key: "7d", hours: 168, interval: "day" as const },
  { key: "30d", hours: 720, interval: "day" as const },
];

function StatTile({
  label,
  value,
  sub,
  alarming,
  attention,
  href,
}: {
  label: string;
  value: string;
  sub?: string;
  alarming?: boolean;
  attention?: boolean;
  href?: string;
}) {
  const body = (
    <>
      <p className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-faint">{label}</p>
      <p
        className={clsx(
          "mt-2 font-mono text-[26px] font-medium leading-none tabular-nums tracking-[-0.03em]",
          alarming ? "text-status-error" : attention ? "text-status-warn" : "text-ink",
        )}
      >
        {value}
      </p>
      {sub && <p className="mt-1.5 font-mono text-[11px] text-ink-muted">{sub}</p>}
    </>
  );

  return href ? (
    <Link
      href={href}
      className="block bg-white px-4 py-3.5 transition-colors duration-150 hover:bg-[#EEF4FF]/50"
    >
      {body}
    </Link>
  ) : (
    <div className="bg-white px-4 py-3.5">{body}</div>
  );
}

export default function OverviewPage({ params }: { params: { projectId: string } }) {
  const [range, setRange] = useState(RANGES[0]);
  const [metrics, setMetrics] = useState<MetricsOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Computed once per range so the overview and the model breakdown query the
  // exact same window.
  const [windowSince, setWindowSince] = useState<string | null>(null);

  const load = () => {
    setError(null);
    setMetrics(null);
    const since = new Date(Date.now() - range.hours * 3_600_000).toISOString();
    setWindowSince(since);
    metricsOverview(params.projectId, {
      since,
      interval: range.interval,
    })
      .then(setMetrics)
      .catch(() => setError("Couldn't load metrics. Check that the API is running."));
  };

  useEffect(load, [params.projectId, range]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-screen flex-col overflow-y-auto">
      <header className="flex items-center justify-between border-b border-line bg-white px-5 py-3.5">
        <div className="flex items-baseline gap-3">
          <h1 className="font-display text-[20px] font-medium tracking-[-0.025em] text-ink">Overview</h1>
          <span className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">
            {range.key} window
          </span>
        </div>
        <div className="flex divide-x divide-line border border-line bg-iron-850" role="group" aria-label="Time range">
          {RANGES.map((r) => (
            <button
              key={r.key}
              type="button"
              onClick={() => setRange(r)}
              aria-pressed={range.key === r.key}
              className={clsx(
                "cursor-pointer px-2.5 py-1.5 font-mono text-[11px] transition-colors duration-150",
                range.key === r.key
                  ? "bg-ink font-medium text-white"
                  : "bg-transparent text-ink-muted hover:bg-white hover:text-ink",
              )}
            >
              {r.key}
            </button>
          ))}
        </div>
      </header>

      <div className="flex flex-col gap-5 p-5">
        {error && <ErrorNote message={error} onRetry={load} />}

        {!metrics && !error ? (
          <div className="flex h-64 items-center justify-center">
            <Spinner />
          </div>
        ) : metrics ? (
          <>
            <div className="grid grid-cols-2 divide-x divide-y divide-line border border-line bg-white xl:grid-cols-5 xl:divide-y-0">
              <StatTile label={`Traces · ${range.key}`} value={formatCount(metrics.total_traces)} />
              <StatTile
                label="Error rate"
                value={`${(metrics.error_rate * 100).toFixed(1)}%`}
                alarming={metrics.error_rate > 0.05}
              />
              <StatTile
                label="p95 latency"
                value={formatDuration(metrics.p95_latency_ms)}
                sub={`p50 ${formatDuration(metrics.p50_latency_ms)}`}
              />
              <StatTile
                label="Cost"
                value={formatCost(metrics.total_cost_usd)}
                sub={`${formatCount(metrics.total_tokens_in)} in / ${formatCount(metrics.total_tokens_out)} out tokens`}
              />
              <StatTile
                label="Downvotes"
                value={formatCount(metrics.total_feedback_negative)}
                sub={
                  metrics.total_feedback_positive > 0
                    ? `${formatCount(metrics.total_feedback_positive)} up · triage in inbox`
                    : "triage in inbox"
                }
                attention={metrics.total_feedback_negative > 0}
                href={`/p/${params.projectId}/inbox`}
              />
            </div>

            {metrics.total_traces === 0 ? (
              <p className="py-8 text-center text-[13px] text-ink-muted">
                No traces in this window. Widen the range, or send some traffic.
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <TracesChart metrics={metrics} />
                <CostChart metrics={metrics} />
                <FeedbackChart metrics={metrics} />
              </div>
            )}

            {windowSince && (
              <ModelUsagePanel projectId={params.projectId} since={windowSince} />
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
