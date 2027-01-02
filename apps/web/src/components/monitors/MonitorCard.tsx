"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { deleteMonitor, monitorSamples, monitorScores, updateMonitor } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { DRIFT_MODE_LABELS } from "@/lib/monitorDrift";
import type { Dataset, Monitor, MonitorSample, MonitorScoreSeries } from "@/lib/types";
import { Spinner } from "@/components/ui";

const CHART = {
  score: "#039855",
  grid: "#ECECEA",
  axis: "#72727F",
};

function scoreOf(sample: MonitorSample): number | null {
  const values = Object.values(sample.scores ?? {})
    .filter((e) => e && !e.error && e.score !== undefined)
    .map((e) => e.score as number);
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
}

function DriftChart({ series }: { series: MonitorScoreSeries }) {
  const points = series.buckets
    .filter((b) => b.mean_score !== null)
    .map((b) => ({
      day: new Date(b.bucket).toLocaleDateString(undefined, { month: "short", day: "numeric" }),
      score: b.mean_score as number,
      samples: b.samples,
    }));

  if (points.length < 2) {
    return (
      <p className="px-1 py-6 text-2xs text-ink-muted">
        {points.length === 0
          ? "No scores yet — the chart fills in once the monitor has run."
          : "One day of scores so far. Drift needs at least two points to show."}
      </p>
    );
  }

  return (
    <div className="h-40 max-w-2xl">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 6, right: 6, left: -18, bottom: 0 }}>
          <CartesianGrid stroke={CHART.grid} vertical={false} />
          <XAxis
            dataKey="day"
            stroke={CHART.axis}
            tick={{ fill: CHART.axis, fontSize: 10, fontFamily: "var(--font-mono)" }}
            axisLine={{ stroke: CHART.grid }}
            tickLine={false}
          />
          <YAxis
            // Pinned to 0..1: an auto domain would rescale a 0.02 wobble to fill
            // the panel and make routine noise look like a collapse.
            domain={[0, 1]}
            stroke={CHART.axis}
            tick={{ fill: CHART.axis, fontSize: 10, fontFamily: "var(--font-mono)" }}
            axisLine={{ stroke: CHART.grid }}
            tickLine={false}
          />
          <Tooltip
            contentStyle={{
              background: "#131316",
              border: "none",
              borderRadius: 8,
              fontSize: 11,
              fontFamily: "var(--font-mono)",
            }}
            labelStyle={{ color: "#9A9AA5" }}
            itemStyle={{ color: "#F6F6F5" }}
            formatter={(value, _name, item) => [
              `${Number(value).toFixed(2)} (${item?.payload?.samples ?? 0} samples)`,
              "mean score",
            ]}
          />
          <Line
            type="monotone"
            dataKey="score"
            stroke={CHART.score}
            strokeWidth={2}
            dot={{ r: 2, strokeWidth: 0, fill: CHART.score }}
            activeDot={{ r: 4, strokeWidth: 0 }}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function MonitorCard({
  monitor,
  datasets,
  onChanged,
}: {
  monitor: Monitor;
  datasets: Dataset[] | null;
  onChanged: () => void;
}) {
  const [series, setSeries] = useState<MonitorScoreSeries | null>(null);
  const [samples, setSamples] = useState<MonitorSample[] | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    monitorScores(monitor.id).then(setSeries).catch(() => setSeries(null));
    monitorSamples(monitor.id, 20).then(setSamples).catch(() => setSamples([]));
  }, [monitor.id]);

  const worst = (samples ?? [])
    .map((s) => ({ sample: s, score: scoreOf(s) }))
    .filter((s) => s.score !== null)
    .sort((a, b) => (a.score as number) - (b.score as number))
    .slice(0, 5);

  const graders = monitor.grader_config?.graders ?? [];
  const anchor = datasets?.find((dataset) => dataset.id === monitor.anchor_dataset_id);

  return (
    <section className="rounded-lg border border-line bg-iron-900 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-sm font-semibold tracking-tight">{monitor.name}</h2>
        <span className="font-mono text-2xs text-ink-faint">
          {Math.round(monitor.sample_rate * 100)}% of traffic · {monitor.schedule_cron}
        </span>
        <span className="font-mono text-2xs text-ink-faint">
          {monitor.last_run_at ? `last run ${formatDateTime(monitor.last_run_at)}` : "never run"}
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            disabled={busy}
            aria-pressed={monitor.enabled}
            onClick={async () => {
              setBusy(true);
              try {
                await updateMonitor(monitor.id, { enabled: !monitor.enabled });
                onChanged();
              } finally {
                setBusy(false);
              }
            }}
            className="btn-ghost h-7 px-2 text-2xs"
          >
            {monitor.enabled ? "Disable" : "Enable"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await deleteMonitor(monitor.id);
                onChanged();
              } finally {
                setBusy(false);
              }
            }}
            className="cursor-pointer font-mono text-2xs text-ink-faint transition-colors duration-150 hover:text-status-error"
          >
            delete
          </button>
        </div>
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-2">
        {!monitor.enabled && (
          <span className="font-mono text-2xs text-status-warn">
            disabled — nothing is being sampled
          </span>
        )}
        <span className="rounded-full border border-line px-2 py-0.5 font-mono text-2xs text-ink-muted">
          Drift: {DRIFT_MODE_LABELS[monitor.drift_mode ?? "threshold"]}
        </span>
        {monitor.anchor_dataset_id && (
          <span
            title={monitor.anchor_dataset_id}
            className="rounded-full border border-line px-2 py-0.5 font-mono text-2xs text-ink-muted"
          >
            Anchor: {anchor?.name ?? monitor.anchor_dataset_id.slice(0, 8)}
            {monitor.anchor_cadence_minutes != null && ` · every ${monitor.anchor_cadence_minutes} min`}
          </span>
        )}
        {graders.map((g) => (
          <span
            key={g.name}
            className="rounded-full border border-line px-2 py-0.5 font-mono text-2xs text-ink-muted"
          >
            {g.name}
          </span>
        ))}
      </div>

      <div className="mt-3">
        {series ? (
          <DriftChart series={series} />
        ) : (
          <div className="flex h-40 items-center justify-center">
            <Spinner />
          </div>
        )}
      </div>

      {worst.length > 0 && (
        <div className="mt-3 border-t border-line pt-3">
          <h3 className="mb-1.5 font-mono text-2xs uppercase tracking-wider text-ink-faint">
            Lowest-scoring samples
          </h3>
          <ul className="space-y-1">
            {worst.map(({ sample, score }) => (
              <li key={sample.id} className="flex items-center gap-3">
                <span
                  className={`font-mono text-2xs tabular-nums ${
                    (score as number) < 0.5 ? "text-status-error" : "text-ink-muted"
                  }`}
                >
                  {(score as number).toFixed(2)}
                </span>
                <Link
                  href={`/traces/${sample.trace_id}`}
                  className="font-mono text-2xs text-ember hover:underline"
                >
                  {sample.trace_id.slice(0, 8)}
                </Link>
                <span className="font-mono text-2xs text-ink-faint">
                  {formatDateTime(sample.created_at)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
