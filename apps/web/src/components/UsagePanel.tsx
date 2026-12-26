"use client";

import { useEffect, useState } from "react";
import { getUsage } from "@/lib/api";
import { formatCount } from "@/lib/format";
import type { UsageSummary } from "@/lib/types";
import { ErrorNote, Spinner } from "@/components/ui";

const ROW =
  "grid grid-cols-[minmax(64px,auto)_1fr_76px_76px] items-center gap-x-3";

function Headline({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="flex-1 rounded-lg border border-line bg-iron-900 p-4">
      <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">{label}</p>
      <p className="mt-1.5 font-mono text-2xl font-medium tabular-nums tracking-tight text-ink">
        {value}
      </p>
      {hint && <p className="mt-0.5 font-mono text-2xs text-ink-muted">{hint}</p>}
    </div>
  );
}

function monthLabel(iso: string): string {
  // The API sends a date; parsing it as UTC keeps a month from sliding backwards
  // for anyone west of Greenwich.
  const [y, m] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

function retentionSentence(days: number | null): string {
  if (days === null) {
    return "Traces are kept forever — no retention window is configured.";
  }
  return `Traces are deleted ${days} day${days === 1 ? "" : "s"} after they arrive.`;
}

export function UsagePanel() {
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    getUsage()
      .then(setUsage)
      .catch(() => setError("Couldn't load usage. Check that the API is running."));
  };

  useEffect(load, []);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!usage) {
    return (
      <div className="flex justify-center rounded-lg border border-line bg-iron-900 p-6">
        <Spinner />
      </div>
    );
  }

  const { months, current_month: current } = usage;
  const peak = months.reduce((m, r) => Math.max(m, r.traces_ingested), 0);

  return (
    <>
      <div className="mb-3 flex gap-3">
        <Headline
          label="Traces this month"
          value={current ? formatCount(current.traces_ingested) : "—"}
        />
        <Headline
          label="Eval items graded"
          value={current ? formatCount(current.eval_items) : "—"}
          hint="this month"
        />
      </div>

      <div className="overflow-hidden rounded-lg border border-line bg-iron-900">
        {months.length === 0 ? (
          <div className="p-4">
            <p className="text-[13px] text-ink-muted">
              Nothing recorded yet. Usage is rolled up once a day by the worker, so a
              brand-new install stays empty until its first pass — this isn&apos;t an error.
            </p>
          </div>
        ) : (
          <>
            <div className={`${ROW} border-b border-line px-4 py-2 font-mono text-2xs uppercase tracking-wider text-ink-faint`}>
              <span>Month</span>
              <span />
              <span className="text-right">Traces</span>
              <span className="text-right">Eval items</span>
            </div>
            <ul>
              {months
                .slice()
                .reverse()
                .map((m) => (
                  <li
                    key={m.month}
                    className={`${ROW} border-b border-line/50 px-4 py-2 last:border-b-0`}
                  >
                    <span className="font-mono text-2xs text-ink-muted">
                      {monthLabel(m.month)}
                    </span>
                    <span className="h-1.5 w-full overflow-hidden rounded-sm bg-line" aria-hidden="true">
                      <span
                        className="block h-full rounded-sm bg-ember/50"
                        style={{
                          width: peak > 0 ? `${Math.max(1.5, (m.traces_ingested / peak) * 100)}%` : "0%",
                        }}
                      />
                    </span>
                    <span className="text-right font-mono text-2xs tabular-nums text-ink">
                      {m.traces_ingested.toLocaleString()}
                    </span>
                    <span className="text-right font-mono text-2xs tabular-nums text-ink-muted">
                      {m.eval_items.toLocaleString()}
                    </span>
                  </li>
                ))}
            </ul>
          </>
        )}
      </div>

      <div className="mt-2 space-y-1">
        <p className="text-2xs leading-relaxed text-ink-muted">
          {retentionSentence(usage.retention_days)}{" "}
          {usage.retention_days !== null && (
            <>
              Datasets are unaffected — a promoted item keeps its own copy of the input and
              outputs, so curated test cases outlive the traffic they came from.
            </>
          )}
        </p>
        {usage.retention_days !== null && (
          <p className="text-2xs leading-relaxed text-ink-faint">
            These counts are what was <em>ingested</em>, so they don&apos;t fall when
            retention deletes the traces later.
          </p>
        )}
      </div>
    </>
  );
}
