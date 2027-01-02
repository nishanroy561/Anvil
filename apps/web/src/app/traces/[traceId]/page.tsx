"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { ApiError, getTrace } from "@/lib/api";
import { formatCost, formatDateTime, formatDuration, formatTokens, shortId } from "@/lib/format";
import type { TraceDetail } from "@/lib/types";
import { FeedbackBadge, FeedbackPanel } from "@/components/Feedback";
import { StatusBadge } from "@/components/StatusBadge";
import { Waterfall } from "@/components/Waterfall";
import { OtelTraceLink } from "@/components/OtelTraceLink";
import { SpanDetail } from "@/components/SpanDetail";
import { JsonView } from "@/components/JsonView";
import { CopyButton, ErrorNote, Spinner } from "@/components/ui";
import { Wordmark } from "@/components/Brand";
import { AddToDataset } from "@/components/evals/AddToDataset";

function HeaderStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col">
      <span className="font-mono text-2xs uppercase tracking-wider text-ink-faint">{label}</span>
      <span className="font-mono text-[13px] text-ink">{value}</span>
    </div>
  );
}

export default function TracePage({ params }: { params: { traceId: string } }) {
  const router = useRouter();
  const [trace, setTrace] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showTraceIO, setShowTraceIO] = useState(false);

  const load = () => {
    setError(null);
    getTrace(params.traceId)
      .then(setTrace)
      .catch((err) =>
        setError(
          err instanceof ApiError && err.status === 404
            ? "This trace doesn't exist, or belongs to another organization."
            : "Couldn't load the trace. Check that the API is running.",
        ),
      );
  };

  useEffect(load, [params.traceId]); // eslint-disable-line react-hooks/exhaustive-deps

  const selectedSpan = useMemo(
    () => trace?.spans.find((s) => s.id === selectedId) ?? null,
    [trace, selectedId],
  );

  const models = useMemo(() => {
    if (!trace) return "—";
    const set = new Set<string>();
    if (trace.model) set.add(trace.model);
    for (const s of trace.spans) {
      const m = s.attributes?.model;
      if (typeof m === "string") set.add(m);
    }
    return set.size ? Array.from(set).join(", ") : "—";
  }, [trace]);

  if (error) {
    return (
      <main className="flex min-h-screen flex-col">
        <TopBar projectId={null} />
        <div className="mx-auto mt-16 w-full max-w-md">
          <ErrorNote message={error} onRetry={load} />
        </div>
      </main>
    );
  }

  if (!trace) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <Spinner />
      </main>
    );
  }

  return (
    <main className="flex min-h-screen flex-col lg:h-screen">
      <TopBar projectId={trace.project_id} />

      <header className="border-b border-line bg-white px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h1 className="min-w-0 truncate font-display text-[20px] font-medium tracking-[-0.025em] text-ink">
            {trace.name}
          </h1>
          <StatusBadge status={trace.status} />
          <FeedbackBadge counts={trace.feedback} />
          <span className="font-mono text-2xs text-ink-faint" title={trace.id}>
            {shortId(trace.id)}
          </span>
          <CopyButton value={trace.id} label="Copy trace id" />

          <div className="flex flex-wrap items-center gap-2 sm:ml-auto">
            <Link
              href={`/traces/compare?a=${encodeURIComponent(trace.id)}`}
              className="btn-ghost"
            >
              Compare
            </Link>
            <button
              type="button"
              onClick={() => setShowTraceIO((v) => !v)}
              aria-pressed={showTraceIO}
              className="btn-ghost"
            >
              {showTraceIO ? "Hide" : "Show"} trace I/O
            </button>
            <OtelTraceLink metadata={trace.metadata} />
            <AddToDataset projectId={trace.project_id} traceIds={[trace.id]} />
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-stretch divide-x divide-line border border-line bg-white">
          <div className="px-3.5 py-2">
            <HeaderStat label="started" value={formatDateTime(trace.started_at)} />
          </div>
          <div className="px-3.5 py-2">
            <HeaderStat label="latency" value={formatDuration(trace.latency_ms)} />
          </div>
          <div className="px-3.5 py-2">
            <HeaderStat
              label="tokens in/out"
              value={`${formatTokens(trace.total_tokens_in)} / ${formatTokens(trace.total_tokens_out)}`}
            />
          </div>
          <div className="px-3.5 py-2">
            <HeaderStat label="cost" value={formatCost(trace.total_cost_usd)} />
          </div>
          <div className="px-3.5 py-2">
            <HeaderStat label="model(s)" value={models} />
          </div>
          {trace.session_id && (
            <div className="flex flex-col px-3.5 py-2">
              <span className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
                session
              </span>
              <Link
                href={`/p/${trace.project_id}/sessions/${encodeURIComponent(trace.session_id)}`}
                className="font-mono text-[13px] text-ember underline-offset-2 hover:underline"
              >
                {trace.session_id}
              </Link>
            </div>
          )}
          {trace.user_ref && (
            <div className="px-3.5 py-2">
              <HeaderStat label="user" value={trace.user_ref} />
            </div>
          )}
        </div>

        {showTraceIO && (
          <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="border border-line bg-white">
              <h3 className="border-b border-line bg-iron-850 px-3 py-1.5 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Trace input
              </h3>
              <div className="max-h-48 overflow-y-auto p-3">
                <JsonView value={trace.input} />
              </div>
            </div>
            <div className="border border-line bg-white">
              <h3 className="border-b border-line bg-iron-850 px-3 py-1.5 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Trace output
              </h3>
              <div className="max-h-48 overflow-y-auto p-3">
                <JsonView value={trace.output} />
              </div>
            </div>
          </div>
        )}
      </header>

      <FeedbackPanel events={trace.feedback_events} />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="flex min-h-[300px] min-w-0 flex-1">
          <Waterfall
            trace={trace}
            selectedId={selectedId}
            onSelect={setSelectedId}
            onBack={() => {
              if (window.history.length > 1) router.back();
              else router.push(`/p/${trace.project_id}/traces`);
            }}
          />
        </div>

        <aside
          className="w-full shrink-0 border-t border-line bg-iron-900 lg:w-[380px] lg:border-l lg:border-t-0"
          aria-label="Span details"
        >
          {selectedSpan ? (
            <SpanDetail span={selectedSpan} />
          ) : (
            <div className="flex h-full items-center justify-center p-6">
              <p className="text-center text-[13px] leading-relaxed text-ink-muted">
                Select a span to inspect its
                <br />
                input, output, and timing.
              </p>
            </div>
          )}
        </aside>
      </div>
    </main>
  );
}

function TopBar({ projectId }: { projectId: string | null }) {
  return (
    <div className="flex h-12 shrink-0 items-center gap-4 border-b border-line bg-iron-900 px-4">
      <Link href="/" aria-label="Anvil home">
        <Wordmark />
      </Link>
      {projectId && (
        <Link
          href={`/p/${projectId}/traces`}
          className="flex items-center gap-1 text-[13px] text-ink-muted transition-colors duration-150 hover:text-ink"
        >
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" aria-hidden="true">
            <path d="M10 4 6 8l4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          All traces
        </Link>
      )}
    </div>
  );
}
