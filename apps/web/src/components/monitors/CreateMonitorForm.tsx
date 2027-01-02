"use client";

import { useEffect, useState } from "react";
import { createMonitor, listGraders } from "@/lib/api";
import type { Dataset, DriftMode, GraderInfo } from "@/lib/types";
import { DRIFT_MODE_LABELS, monitorDriftFields } from "@/lib/monitorDrift";
import { Spinner } from "@/components/ui";

const CRON_PRESETS = [
  { label: "every 10 minutes", value: "*/10 * * * *" },
  { label: "hourly", value: "0 * * * *" },
  { label: "every 6 hours", value: "0 */6 * * *" },
  { label: "daily at 03:00 UTC", value: "0 3 * * *" },
];

export function CreateMonitorForm({
  projectId,
  datasets,
  datasetError,
  onCreated,
  onCancel,
}: {
  projectId: string;
  datasets: Dataset[] | null;
  datasetError: boolean;
  onCreated: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [rate, setRate] = useState(0.1);
  const [cron, setCron] = useState(CRON_PRESETS[0].value);
  const [driftMode, setDriftMode] = useState<DriftMode>("threshold");
  const [anchorDatasetId, setAnchorDatasetId] = useState("");
  const [anchorCadence, setAnchorCadence] = useState("");
  const [available, setAvailable] = useState<GraderInfo[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listGraders().then(setAvailable).catch(() => setAvailable([]));
  }, []);

  const unavailableJudges = available.filter((g) => g.available === false);
  const judges = picked.filter((n) => available.find((g) => g.name === n)?.kind === "judge");

  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await createMonitor(projectId, {
            name,
            sample_rate: rate,
            schedule_cron: cron,
            graders: picked.map((n) => ({ name: n, config: {} })),
            ...monitorDriftFields(driftMode, anchorDatasetId, anchorCadence),
          });
          onCreated();
        } catch (err) {
          setError(err instanceof Error ? err.message : "Couldn't create the monitor.");
        } finally {
          setBusy(false);
        }
      }}
      className="rounded-lg border border-line bg-iron-900 p-4"
    >
      <div className="grid gap-3 md:grid-cols-3">
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">Name</span>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="answer quality"
            className="rounded-md border border-line bg-iron-950 px-2 py-1.5 text-[13px] text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Sample rate — {Math.round(rate * 100)}%
          </span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={rate}
            onChange={(e) => setRate(Number(e.target.value))}
            className="mt-2 accent-ember"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Schedule (UTC)
          </span>
          <select
            value={cron}
            onChange={(e) => setCron(e.target.value)}
            className="rounded-md border border-line bg-iron-950 px-2 py-1.5 text-[13px] text-ink focus:border-ember focus:outline-none"
          >
            {CRON_PRESETS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="mt-3 grid gap-3 md:grid-cols-3">
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Drift Mode
          </span>
          <select
            value={driftMode}
            onChange={(e) => setDriftMode(e.target.value === "e_process" ? "e_process" : "threshold")}
            className="rounded-md border border-line bg-iron-950 px-2 py-1.5 text-[13px] text-ink focus:border-ember focus:outline-none"
          >
            <option value="threshold">{DRIFT_MODE_LABELS.threshold}</option>
            <option value="e_process">{DRIFT_MODE_LABELS.e_process}</option>
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Anchor Dataset (optional)
          </span>
          <select
            value={anchorDatasetId}
            onChange={(e) => setAnchorDatasetId(e.target.value)}
            disabled={datasets === null || datasetError || datasets.length === 0}
            className="rounded-md border border-line bg-iron-950 px-2 py-1.5 text-[13px] text-ink focus:border-ember focus:outline-none disabled:opacity-60"
          >
            <option value="">No anchor dataset</option>
            {(datasets ?? []).map((dataset) => (
              <option key={dataset.id} value={dataset.id}>
                {dataset.name}
              </option>
            ))}
          </select>
          {datasetError ? (
            <span role="status" className="text-2xs text-status-warn">
              Could not load project datasets. Reopen the page to retry.
            </span>
          ) : datasets === null ? (
            <span role="status" className="text-2xs text-ink-muted">Loading datasets…</span>
          ) : datasets.length === 0 ? (
            <span className="text-2xs text-ink-muted">No datasets in this project.</span>
          ) : null}
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Anchor Cadence (minutes)
          </span>
          <input
            type="number"
            min={1}
            max={10080}
            step={1}
            value={anchorCadence}
            onChange={(e) => setAnchorCadence(e.target.value)}
            placeholder="Optional"
            className="rounded-md border border-line bg-iron-950 px-2 py-1.5 text-[13px] text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none"
          />
        </label>
      </div>

      <fieldset className="mt-3 min-w-0">
        <legend className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
          Graders
        </legend>
        <div className="mt-1.5 flex flex-wrap gap-2">
          {available.map((g) => {
            const unavailable = g.available === false;
            const active = !unavailable && picked.includes(g.name);
            return (
              <button
                key={g.name}
                type="button"
                disabled={unavailable}
                aria-pressed={active}
                title={
                  unavailable
                    ? (g.unavailable_reason ?? "worker extra required")
                    : g.description
                }
                onClick={() => {
                  if (unavailable) return;
                  setPicked((p) =>
                    p.includes(g.name) ? p.filter((x) => x !== g.name) : [...p, g.name],
                  );
                }}
                className={`max-w-full rounded-full border px-2.5 py-1 font-mono text-2xs transition-colors duration-150 ${
                  unavailable
                    ? "cursor-not-allowed border-line/60 bg-iron-900/50 text-ink-faint opacity-60"
                    : active
                      ? "border-ember bg-ember/10 text-ember"
                      : "border-line text-ink-muted hover:text-ink"
                }`}
              >
                {g.name}
                {g.kind === "judge" && (
                  <span className="ml-1 text-ink-faint">
                    {unavailable ? "worker extra required" : "judge"}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        {unavailableJudges.length > 0 && (
          <p className="mt-1.5 break-words font-mono text-2xs leading-relaxed text-ink-faint">
            {unavailableJudges[0].unavailable_reason ??
              "LLM judges require the worker [judges] extra."}
          </p>
        )}
        <p className="mt-1.5 text-2xs leading-relaxed text-ink-muted">
          Live traffic has no reference answer, so graders that compare against an expected
          output (<code className="font-mono">exact_match</code>,{" "}
          <code className="font-mono">accuracy</code>) can&apos;t score here.
        </p>
        {judges.length > 0 && (
          <p className="mt-1 text-2xs leading-relaxed text-status-warn">
            {judges.join(", ")} {judges.length === 1 ? "is a judge" : "are judges"} — this monitor
            will spend provider credits on every sample, on a schedule, unattended. Keep the
            sample rate low.
          </p>
        )}
      </fieldset>

      {error && <p className="mt-2 text-2xs text-status-error">{error}</p>}

      <div className="mt-3 flex items-center gap-2">
        <button type="submit" disabled={busy || picked.length === 0} className="btn-ember">
          {busy ? <Spinner className="text-iron-950" /> : "Create monitor"}
        </button>
        <button type="button" onClick={onCancel} className="btn-ghost">
          Cancel
        </button>
        {picked.length === 0 && (
          <span className="font-mono text-2xs text-ink-faint">pick at least one grader</span>
        )}
      </div>
    </form>
  );
}
