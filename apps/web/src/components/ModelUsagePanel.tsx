"use client";

import { useEffect, useState } from "react";
import { modelUsageBreakdown } from "@/lib/api";
import { formatCost, formatCount, formatTokens } from "@/lib/format";
import type { ModelUsageBreakdown } from "@/lib/types";
import { ErrorNote, Spinner } from "@/components/ui";

const LABEL = "font-mono text-2xs uppercase tracking-wider text-ink-faint";

function Metric({ label, value, muted }: { label: string; value: string; muted?: boolean }) {
  return (
    <div className="min-w-0">
      <p className={`${LABEL} sm:hidden`}>{label}</p>
      <p
        className={`font-mono text-2xs tabular-nums sm:text-right ${
          muted ? "text-ink-muted" : "text-ink"
        }`}
      >
        {value}
      </p>
    </div>
  );
}

export function ModelUsagePanel({ projectId, since }: { projectId: string; since: string }) {
  const [data, setData] = useState<ModelUsageBreakdown | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    modelUsageBreakdown(projectId, { since })
      .then(setData)
      .catch(() => setError("Couldn't load the model breakdown. Check that the API is running."));
  };

  useEffect(load, [projectId, since]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <section className="min-w-0 overflow-hidden border border-line bg-white">
      <div className="flex flex-wrap items-baseline gap-x-2.5 border-b border-line px-4 py-3">
        <h2 className="font-display text-[14px] font-semibold tracking-tight text-ink">
          Usage by model
        </h2>
        <span className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">tokens and cost in the selected range</span>
      </div>

      {error ? (
        <div className="p-4">
          <ErrorNote message={error} onRetry={load} />
        </div>
      ) : !data ? (
        <div className="flex justify-center p-6">
          <Spinner />
        </div>
      ) : data.models.length === 0 ? (
        <p className="p-4 text-[13px] text-ink-muted">
          No model usage in this window. Widen the range, or send some traffic.
        </p>
      ) : (
        <>
          <div className="hidden grid-cols-[minmax(0,1fr)_72px_96px_96px_96px] gap-x-3 border-b border-line bg-iron-850 px-4 py-2 sm:grid">
            <span className={LABEL}>Model</span>
            <span className={`${LABEL} text-right`}>Traces</span>
            <span className={`${LABEL} text-right`}>Tokens in</span>
            <span className={`${LABEL} text-right`}>Tokens out</span>
            <span className={`${LABEL} text-right`}>Cost</span>
          </div>
          <ul>
            {data.models.map((m) => (
              <li
                key={m.model ?? "__unknown__"}
                className="border-b border-line/50 px-4 py-2.5 last:border-b-0 sm:grid sm:grid-cols-[minmax(0,1fr)_72px_96px_96px_96px] sm:items-center sm:gap-x-3 sm:py-2"
              >
                <p
                  className={`min-w-0 truncate font-mono text-2xs ${
                    m.model === null ? "text-ink-muted italic" : "text-ink"
                  }`}
                  title={m.model ?? "Unknown model"}
                >
                  {m.model ?? "Unknown model"}
                </p>
                <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1 sm:contents">
                  <Metric label="Traces" value={formatCount(m.trace_count)} />
                  <Metric label="Tokens in" value={formatTokens(m.tokens_in)} muted />
                  <Metric label="Tokens out" value={formatTokens(m.tokens_out)} muted />
                  <Metric label="Cost" value={formatCost(m.cost_usd)} />
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
