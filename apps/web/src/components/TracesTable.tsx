"use client";

import clsx from "clsx";
import { useVirtualizer } from "@tanstack/react-virtual";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef } from "react";
import { formatAgo, formatCost, formatDuration, formatTime, formatTokens } from "@/lib/format";
import type { TraceSummary } from "@/lib/types";
import { ignoreTraceNavigationTarget, nextTraceIndex, traceNavigationAction } from "@/lib/traceNavigation";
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
  onClearSelection,
}: {
  traces: TraceSummary[];
  hasMore: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
  selected: Set<string>;
  onToggle: (traceId: string) => void;
  onToggleAll: () => void;
  onClearSelection: () => void;
}) {
  const router = useRouter();
  const scrollRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const pendingFocus = useRef<string | null>(null);

  const virtualizer = useVirtualizer({
    count: traces.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_H,
    overscan: 12,
  });

  const focusPending = useCallback(() => {
    const id = pendingFocus.current;
    if (id === null) return;
    const item = rootRef.current?.querySelector<HTMLElement>(
      `[data-trace-nav-item="${CSS.escape(id)}"]`,
    );
    if (item) {
      pendingFocus.current = null;
      item.focus({ preventScroll: true });
    }
  }, []);

  // Virtualized items may mount only after scrollToIndex has run.
  useEffect(() => {
    focusPending();
  });

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const root = rootRef.current;
      const target = event.target;
      if (!root || ignoreTraceNavigationTarget(target)) return;
      if (!(target instanceof Node) || !root.contains(target)) return;

      const action = traceNavigationAction(event);
      if (!action) return;

      const focused = target instanceof Element
        ? target.closest<HTMLElement>("[data-trace-nav-item]")
        : null;
      const id = pendingFocus.current ?? focused?.dataset.traceNavItem;
      const current = traces.findIndex((trace) => trace.id === id);

      if (action === "clear") {
        if (current < 0 && selected.size === 0) return;
        event.preventDefault();
        pendingFocus.current = null;
        onClearSelection();
        root.focus({ preventScroll: true });
        return;
      }

      if (action === "activate") {
        if (current < 0) return;
        event.preventDefault();
        router.push(`/traces/${traces[current].id}`);
        return;
      }

      const next = nextTraceIndex(current, traces.length, action);
      if (next < 0) return;
      event.preventDefault();
      pendingFocus.current = traces[next].id;
      root.focus({ preventScroll: true });
      virtualizer.scrollToIndex(next, { align: "auto" });
      focusPending();
    }

    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [traces, selected.size, router, virtualizer, onClearSelection, focusPending]);

  const allSelected = traces.length > 0 && selected.size === traces.length;

  return (
    <div
      ref={rootRef}
      tabIndex={0}
      role="region"
      aria-label="Trace list keyboard navigation"
      className="flex min-h-0 flex-1 flex-col overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-ember"
    >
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
                  data-trace-nav-item={t.id}
                  onClick={() => router.push(`/traces/${t.id}`)}
                  onKeyDown={(e) => {
                    if (e.key === " " && e.target === e.currentTarget) {
                      e.preventDefault();
                      router.push(`/traces/${t.id}`);
                    }
                  }}
                  className={`grid min-w-0 flex-1 ${ROW_COLS} cursor-pointer items-center gap-x-2.5 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ember`}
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
