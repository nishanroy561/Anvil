"use client";

import clsx from "clsx";
import { useVirtualizer } from "@tanstack/react-virtual";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef } from "react";
import { formatAgo, formatCost, formatDuration, formatTime, formatTokens } from "@/lib/format";
import type { TraceSummary } from "@/lib/types";
import { FeedbackBadge } from "./Feedback";
import { StatusBadge } from "./StatusBadge";
import { Spinner, Timestamp } from "./ui";

const ROW_H = 36;

const ROW_COLS =
  "grid-cols-[108px_minmax(120px,1.4fr)_84px_minmax(100px,1fr)_76px_92px_76px_70px]";
const GRID = `flex min-w-[780px] items-center gap-x-2.5 px-3`;

export function TracesTable({
  traces,
  hasMore,
  loadingMore,
  onLoadMore,
  selected,
  onToggle,
  onToggleAll,
}: {
  traces: TraceSummary[];
  hasMore: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
  selected: Set<string>;
  onToggle: (traceId: string) => void;
  onToggleAll: () => void;
}) {
  const router = useRouter();
  const scrollRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: traces.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_H,
    overscan: 12,
  });

  const allSelected = traces.length > 0 && selected.size === traces.length;

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-x-auto">
      <div
        className={`${GRID} h-8 border-b border-line bg-iron-850 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted`}
      >
        <input
          type="checkbox"
          checked={allSelected}
          onChange={onToggleAll}
          aria-label={allSelected ? "Clear selection" : "Select all loaded traces"}
          className="h-3.5 w-3.5 shrink-0 cursor-pointer accent-[#3B76FF]"
        />
        <div className={`grid min-w-0 flex-1 ${ROW_COLS} items-center gap-x-2.5`}>
          <span>Time</span>
          <span>Name</span>
          <span>Status</span>
          <span>Model</span>
          <span className="text-right">Duration</span>
          <span className="text-right">Tokens in/out</span>
          <span className="text-right">Cost</span>
          <span className="text-right">Feedback</span>
        </div>
      </div>

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
          {virtualizer.getVirtualItems().map((row) => {
            const t = traces[row.index];
            const isSelected = selected.has(t.id);
            return (
              <div
                key={t.id}
                className={clsx(
                  `${GRID} absolute left-0 top-0 w-full border-b border-line/60 transition-colors duration-150`,
                  isSelected ? "border-l-2 border-l-ember bg-[#EEF4FF]/70" : "hover:bg-iron-850/70",
                )}
                style={{ height: ROW_H, transform: `translateY(${row.start}px)` }}
              >
                <input
                  type="checkbox"
                  checked={isSelected}
                  onChange={() => onToggle(t.id)}
                  aria-label={`Select trace ${t.name}`}
                  className="h-3.5 w-3.5 shrink-0 cursor-pointer accent-[#3B76FF]"
                />
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => router.push(`/traces/${t.id}`)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      router.push(`/traces/${t.id}`);
                    }
                  }}
                  className={`grid min-w-0 flex-1 ${ROW_COLS} cursor-pointer items-center gap-x-2.5 text-left`}
                >
                  <Timestamp
                    iso={t.started_at}
                    className="whitespace-nowrap font-mono text-2xs text-ink-muted"
                  >
                    {formatTime(t.started_at)}
                    <span className="ml-1 text-ink-faint">{formatAgo(t.started_at)}</span>
                  </Timestamp>
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className="min-w-0 truncate text-[13px] text-ink">{t.name}</span>
                    {t.session_id && (
                      <Link
                        href={`/p/${t.project_id}/sessions/${encodeURIComponent(t.session_id)}`}
                        onClick={(e) => e.stopPropagation()}
                        title={`Replay session ${t.session_id}`}
                        className="shrink-0 border border-line bg-iron-850 px-1.5 py-0.5 font-mono text-2xs text-ink-muted transition-colors duration-150 hover:border-ember/35 hover:bg-[#EEF4FF] hover:text-ember"
                      >
                        session
                      </Link>
                    )}
                  </span>
                  <StatusBadge status={t.status} />
                  <span className="truncate font-mono text-2xs text-ink-muted">{t.model ?? "—"}</span>
                  <span className="text-right font-mono text-2xs text-ink">
                    {formatDuration(t.latency_ms)}
                  </span>
                  <span className="text-right font-mono text-2xs text-ink-muted">
                    {formatTokens(t.total_tokens_in)}/{formatTokens(t.total_tokens_out)}
                  </span>
                  <span className="text-right font-mono text-2xs text-ink">
                    {formatCost(t.total_cost_usd)}
                  </span>
                  <span className="flex justify-end">
                    <FeedbackBadge counts={t.feedback} />
                  </span>
                </div>
              </div>
            );
          })}
        </div>

        {hasMore && (
          <div className="flex justify-center py-3">
            <button type="button" onClick={onLoadMore} disabled={loadingMore} className="btn-ghost">
              {loadingMore ? <Spinner /> : "Load more"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
