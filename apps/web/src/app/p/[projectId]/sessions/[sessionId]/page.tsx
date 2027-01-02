"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { sessionDiagnostics } from "@/lib/sessionDiagnostics";
import { ApiError, getSessionReplay } from "@/lib/api";
import {
  formatCost,
  formatDateTime,
  formatDuration,
  formatTime,
  formatTokens,
  shortId,
} from "@/lib/format";
import type { SessionReplay } from "@/lib/types";
import { FeedbackBadge } from "@/components/Feedback";
import { JsonView } from "@/components/JsonView";
import { StatusBadge } from "@/components/StatusBadge";
import { CopyButton, ErrorNote, Spinner } from "@/components/ui";

function TurnDiagnostics({ flags }: { flags: ReturnType<typeof sessionDiagnostics>[number] }) {
  if (!flags.reask && !flags.lowClosure && !flags.cascade) return null;
  return (
    <ul aria-label="Turn diagnostics" className="mb-3 flex flex-wrap gap-2 text-xs font-medium">
      {flags.reask && (
        <li className="rounded bg-violet-50 px-2 py-1 text-violet-800">
          User Re-ask Detected
          <span className="sr-only"> — Correction or repeat of a recent request.</span>
        </li>
      )}
      {flags.lowClosure && (
        <li className="rounded bg-amber-50 px-2 py-1 text-status-warn">
          Low Turn Closure
          <span className="sr-only"> — Little overlap with the previous response.</span>
        </li>
      )}
      {flags.cascade && (
        <li className="rounded bg-red-50 px-2 py-1 text-red-800">
          Error Cascade
          <span className="sr-only"> — Both this turn and the previous turn failed.</span>
        </li>
      )}
    </ul>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <div className="font-mono text-2xs uppercase tracking-wider text-ink-faint">{label}</div>
      <div className="truncate font-mono text-[13px] text-ink">{value}</div>
    </div>
  );
}

function decodeSessionId(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export default function SessionReplayPage({
  params,
}: {
  params: { projectId: string; sessionId: string };
}) {
  const { projectId } = params;
  const sessionId = decodeSessionId(params.sessionId);
  const [replay, setReplay] = useState<SessionReplay | null>(null);
  const diagnostics = useMemo(() => sessionDiagnostics(replay?.turns ?? []), [replay]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    getSessionReplay(projectId, sessionId)
      .then(setReplay)
      .catch((err) =>
        setError(
          err instanceof ApiError && err.status === 404
            ? "This project doesn't exist, or belongs to another organization."
            : "Couldn't load the session replay. Check that the API is running.",
        ),
      );
  }, [projectId, sessionId]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) {
    return (
      <div className="mx-auto mt-16 w-full max-w-md px-4">
        <ErrorNote message={error} onRetry={load} />
      </div>
    );
  }

  if (!replay) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Spinner />
      </div>
    );
  }

  return (
    <div className="min-w-0 flex-1 overflow-y-auto">
      <header className="border-b border-line px-4 py-4">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px] text-ink-muted">
          <Link
            href={`/p/${projectId}/traces`}
            className="flex items-center gap-1 transition-colors duration-150 hover:text-ink"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" aria-hidden="true">
              <path
                d="M10 4 6 8l4 4"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            Traces
          </Link>
          <span className="text-ink-faint">/</span>
          <span className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
            Session replay
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h1 className="min-w-0 break-all font-display text-base font-semibold tracking-tight text-ink">
            {replay.session_id}
          </h1>
          <CopyButton value={replay.session_id} label="Copy session id" />
        </div>

        <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Turns" value={String(replay.turn_count)} />
          <Stat label="Cumulative latency" value={formatDuration(replay.total_latency_ms)} />
          <Stat label="Cumulative cost" value={formatCost(replay.total_cost_usd)} />
          <Stat
            label="Tokens in / out"
            value={`${formatTokens(replay.total_tokens_in)} / ${formatTokens(replay.total_tokens_out)}`}
          />
          <Stat label="Errors" value={String(replay.error_count)} />
          <div className="min-w-0">
            <div className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
              Feedback
            </div>
            <div className="mt-0.5">
              <FeedbackBadge
                counts={{
                  negative: replay.feedback_negative,
                  positive: replay.feedback_positive,
                }}
              />
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-4 px-4 py-5">
        {replay.turns.length === 0 ? (
          <div className="rounded-md border border-line bg-iron-900 p-8 text-center">
            <p className="text-[13px] text-ink-muted">
              No traces recorded for session <span className="font-mono text-ink">{replay.session_id}</span>.
            </p>
          </div>
        ) : (
          replay.turns.map((turn, index) => (
            <article
              key={turn.id}
              className="min-w-0 rounded-md border border-line bg-iron-900 p-4"
            >
              <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line/60 pb-3">
                <span className="rounded bg-iron-800 px-2 py-0.5 font-mono text-2xs text-ink">
                  Turn {index + 1}
                </span>
                <span className="min-w-0 truncate text-[13px] font-medium text-ink">
                  {turn.name}
                </span>
                <StatusBadge status={turn.status} />
                <FeedbackBadge counts={turn.feedback} />
                {turn.model && (
                  <span className="truncate font-mono text-2xs text-ink-muted">{turn.model}</span>
                )}
                <span
                  className="font-mono text-2xs text-ink-faint"
                  title={formatDateTime(turn.started_at)}
                >
                  {formatTime(turn.started_at)}
                </span>
                <span className="font-mono text-2xs text-ink-muted">
                  {formatDuration(turn.latency_ms)} · {formatCost(turn.total_cost_usd)}
                </span>
                <div className="flex items-center gap-2 sm:ml-auto">
                  <span className="font-mono text-2xs text-ink-faint" title={turn.id}>
                    {shortId(turn.id)}
                  </span>
                  <CopyButton value={turn.id} label="Copy trace id" />
                  <Link
                    href={`/traces/${turn.id}`}
                    className="font-mono text-2xs text-ember underline-offset-2 hover:underline"
                  >
                    View trace →
                  </Link>
                </div>
              </div>

              <TurnDiagnostics flags={diagnostics[index]} />
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                <div className="min-w-0 rounded border border-line bg-iron-950/60 p-3">
                  <h3 className="mb-2 font-mono text-2xs uppercase tracking-wider text-ink-faint">
                    Input
                  </h3>
                  <div className="max-h-64 overflow-auto">
                    <JsonView value={turn.input} />
                  </div>
                </div>
                <div className="min-w-0 rounded border border-line bg-iron-950/60 p-3">
                  <h3 className="mb-2 font-mono text-2xs uppercase tracking-wider text-ink-faint">
                    Output
                  </h3>
                  <div className="max-h-64 overflow-auto">
                    <JsonView value={turn.output} />
                  </div>
                </div>
              </div>
            </article>
          ))
        )}
      </main>
    </div>
  );
}
