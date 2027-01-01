"use client";

import { useState } from "react";
import { createAlertRule } from "@/lib/api";
import type { AlertComparison, AlertMetric } from "@/lib/types";
import { Select, Spinner } from "@/components/ui";

export const METRICS: { value: AlertMetric; label: string; unit: string; hint: string }[] = [
  {
    value: "error_rate",
    label: "Error rate",
    unit: "0–1",
    hint: "Fraction of traces in the window that ended in error.",
  },
  {
    value: "cost",
    label: "Cost",
    unit: "USD",
    hint: "Total spend in the window, not an average — a mean hides a volume spike.",
  },
  {
    value: "latency_p95",
    label: "Latency p95",
    unit: "ms",
    hint: "95th percentile trace latency in the window.",
  },
  {
    value: "eval_score",
    label: "Eval score",
    unit: "0–1",
    hint: "Mean score from monitor samples. Needs a monitor to be running.",
  },
];

export const COMPARISONS: { value: AlertComparison; label: string }[] = [
  { value: "gt", label: "is above" },
  { value: "gte", label: "is at or above" },
  { value: "lt", label: "is below" },
  { value: "lte", label: "is at or below" },
];

export function CreateRuleForm({
  projectId,
  onCreated,
  onCancel,
}: {
  projectId: string;
  onCreated: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [metric, setMetric] = useState<AlertMetric>("error_rate");
  const [comparison, setComparison] = useState<AlertComparison>("gt");
  const [threshold, setThreshold] = useState("0.1");
  const [window, setWindow] = useState(15);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selected = METRICS.find((m) => m.value === metric);

  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await createAlertRule(projectId, {
            name,
            metric,
            comparison,
            threshold: Number(threshold),
            window_minutes: window,
          });
          onCreated();
        } catch (err) {
          setError(err instanceof Error ? err.message : "Couldn't create the rule.");
        } finally {
          setBusy(false);
        }
      }}
      className="border border-line bg-white p-4"
    >
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
        <label className="flex flex-col gap-1 xl:col-span-2">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">Name</span>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="error rate spike"
            className="field"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Metric
          </span>
          <Select
            aria-label="Metric"
            value={metric}
            onChange={(v) => setMetric(v as AlertMetric)}
            options={METRICS.map((m) => ({ value: m.value, label: m.label }))}
            className="w-full"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Condition
          </span>
          <Select
            aria-label="Condition"
            value={comparison}
            onChange={(v) => setComparison(v as AlertComparison)}
            options={COMPARISONS}
            className="w-full"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Threshold ({selected?.unit})
          </span>
          <input
            required
            type="number"
            step="any"
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            className="field font-mono"
          />
        </label>
      </div>

      <label className="mt-3 flex max-w-xs flex-col gap-1">
        <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
          Window — {window} minutes
        </span>
        <input
          type="range"
          min={5}
          max={240}
          step={5}
          value={window}
          onChange={(e) => setWindow(Number(e.target.value))}
          className="mt-1 accent-ember"
        />
      </label>

      <p className="mt-2 text-2xs leading-relaxed text-ink-muted">{selected?.hint}</p>
      <p className="mt-1 text-2xs leading-relaxed text-ink-faint">
        No data is never a breach, so a quiet project doesn&apos;t alert. While a rule is
        breaching it fires once and stays open until it recovers.
      </p>

      {error && <p className="mt-2 text-2xs text-status-error">{error}</p>}

      <div className="mt-3 flex items-center gap-2">
        <button type="submit" disabled={busy} className="btn-ember">
          {busy ? <Spinner className="text-iron-950" /> : "Create rule"}
        </button>
        <button type="button" onClick={onCancel} className="btn-ghost">
          Cancel
        </button>
      </div>
    </form>
  );
}
