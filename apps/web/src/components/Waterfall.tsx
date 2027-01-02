"use client";

import clsx from "clsx";
import { useEffect, useMemo, useRef, useState } from "react";
import { formatDuration } from "@/lib/format";
import type { TraceDetail } from "@/lib/types";
import { ignoreTraceNavigationTarget, nextTraceIndex, traceNavigationAction } from "@/lib/traceNavigation";
import { buildWaterfall, rulerTicks, spanDurationShare, type WaterfallRow } from "@/lib/waterfall";
import { SPAN_COLORS } from "./spanColors";
import { SpanTypeBadge } from "./SpanTypeBadge";

const ROW_H = 28;

export function Waterfall({
  trace,
  selectedId,
  onSelect,
  onBack,
}: {
  trace: TraceDetail;
  selectedId: string | null;
  onSelect: (spanId: string | null) => void;
  onBack?: () => void;
}) {
  const model = useMemo(() => buildWaterfall(trace), [trace]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const rootRef = useRef<HTMLDivElement>(null);

  const visible = useMemo(() => {
    const out: WaterfallRow[] = [];
    const walk = (rows: WaterfallRow[]) => {
      for (const r of rows) {
        out.push(r);
        if (!collapsed.has(r.span.id)) walk(r.children);
      }
    };
    walk(model.roots);
    return out;
  }, [model, collapsed]);

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const root = rootRef.current;
      const target = event.target;
      if (!root || ignoreTraceNavigationTarget(target)) return;

      const action = traceNavigationAction(event);
      if (!action) return;
      const fromPage = target === document.body || target === document.documentElement;
      const withinWidget = target instanceof Node && root.contains(target);
      if (!withinWidget && !(fromPage && action === "clear" && onBack)) return;

      const focused = target instanceof Element
        ? target.closest<HTMLElement>("[data-trace-nav-item]")
        : null;
      const id = focused?.dataset.traceNavItem ?? selectedId;
      const current = visible.findIndex((row) => row.span.id === id);

      if (action === "clear") {
        if (selectedId !== null) {
          event.preventDefault();
          onSelect(null);
          root.focus({ preventScroll: true });
        } else if (onBack) {
          event.preventDefault();
          onBack();
        } else if (current >= 0) {
          event.preventDefault();
          root.focus({ preventScroll: true });
        }
        return;
      }

      if (action === "activate") {
        if (current < 0) return;
        event.preventDefault();
        onSelect(visible[current].span.id);
        return;
      }

      const next = nextTraceIndex(current, visible.length, action);
      if (next < 0) return;
      const nextId = visible[next].span.id;
      const item = root.querySelector<HTMLElement>(
        `[data-trace-nav-item="${CSS.escape(nextId)}"]`,
      );
      if (!item) return;
      event.preventDefault();
      item.focus({ preventScroll: true });
      item.scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [visible, selectedId, onSelect, onBack]);

  const ticks = rulerTicks(model.totalMs);
  const traceOpen = trace.status === "in_progress" || trace.status === "abandoned";

  if (model.rows.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <p className="text-[13px] text-ink-muted">
          This trace has no spans{traceOpen ? " yet — it may still be running." : "."}
        </p>
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      data-trace-waterfall
      role="region"
      aria-label="Waterfall keyboard navigation"
      tabIndex={0}
      className="min-w-0 flex-1 overflow-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-ember"
    >
      <div className="w-full min-w-[520px] sm:min-w-0">
        <div className="sticky top-0 z-10 flex border-b border-line bg-iron-850">
          <div className="w-[140px] shrink-0 border-r border-line px-3 py-1.5 font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted sm:w-[220px]">
            {model.rows.length} spans
          </div>
          <div className="relative h-7 flex-1">
            {ticks.map((t) => (
              <span
                key={t.atPct}
                className="absolute top-0 flex h-full flex-col justify-between"
                style={{ left: `${t.atPct}%` }}
              >
                <span
                  className={clsx(
                    "font-mono text-2xs text-ink-faint",
                    t.atPct === 100 ? "-translate-x-full pr-1" : "pl-1",
                  )}
                >
                  {t.label}
                </span>
                <span className="h-1.5 w-px bg-line-strong" aria-hidden="true" />
              </span>
            ))}
          </div>
          <div
            className="sticky right-0 z-[1] w-[72px] shrink-0 whitespace-nowrap border-l border-line bg-iron-850 px-2 py-1.5 text-right font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted"
            title="Share of elapsed trace time; spans can overlap"
          >
            % trace
          </div>
        </div>

        <div role="list" aria-label="Span waterfall">
          {visible.map((row) => {
            const s = row.span;
            const leftPct = (row.startMs / model.totalMs) * 100;
            const widthPct = ((row.endMs - row.startMs) / model.totalMs) * 100;
            const color = SPAN_COLORS[s.type] ?? SPAN_COLORS.custom;
            const isHot = s.id === model.hottestSpanId;
            const isSelected = s.id === selectedId;
            const hasChildren = row.children.length > 0;
            const isCollapsed = collapsed.has(s.id);
            const share = spanDurationShare(row, model.elapsedMs);
            const durationLabel = row.openEnded
              ? trace.status === "abandoned"
                ? "abandoned"
                : "still running…"
              : formatDuration(row.endMs - row.startMs);

            return (
              <div
                key={s.id}
                role="listitem"
                className={clsx(
                  "group relative flex border-b border-line/60 transition-colors duration-150",
                  isSelected ? "bg-[#EEF4FF]/70" : "hover:bg-iron-850/70",
                )}
                style={{ height: ROW_H }}
              >
                {isSelected && (
                  <span className="absolute inset-y-0 left-0 w-[2px] bg-ember" aria-hidden="true" />
                )}
                <div
                  className="flex w-[140px] shrink-0 items-center gap-1 overflow-hidden border-r border-line pr-2 sm:w-[220px]"
                  style={{ paddingLeft: 8 + row.depth * 14 }}
                >
                  {hasChildren ? (
                    <button
                      type="button"
                      onClick={() => toggle(s.id)}
                      aria-label={isCollapsed ? `Expand ${s.name}` : `Collapse ${s.name}`}
                      aria-expanded={!isCollapsed}
                      className="flex h-4 w-4 shrink-0 cursor-pointer items-center justify-center rounded text-ink-faint hover:text-ink"
                    >
                      <svg
                        viewBox="0 0 16 16"
                        className={clsx(
                          "h-3 w-3 transition-transform duration-150",
                          !isCollapsed && "rotate-90",
                        )}
                        fill="none"
                        aria-hidden="true"
                      >
                        <path d="m6 4 4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    </button>
                  ) : (
                    <span className="w-4 shrink-0" aria-hidden="true" />
                  )}
                  <button
                    type="button"
                    data-trace-nav-item={s.id}
                    onClick={() => onSelect(s.id)}
                    className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-ember"
                  >
                    <SpanTypeBadge type={s.type} compact />
                    <span
                      className={clsx(
                        "truncate text-[13px]",
                        s.status === "error" ? "text-status-error" : "text-ink",
                      )}
                    >
                      {s.name}
                    </span>
                    {row.orphan && (
                      <span
                        className="shrink-0 border border-line bg-iron-850 px-1 font-mono text-[10px] text-ink-faint"
                        title="Parent span was never received — shown at root level"
                      >
                        orphan
                      </span>
                    )}
                  </button>
                </div>

                <button
                  type="button"
                  data-trace-nav-item={s.id}
                  onClick={() => onSelect(s.id)}
                  aria-label={`${s.name}, ${durationLabel}, ${share === null ? "share unavailable" : `${share} of elapsed trace time`}`}
                  className="relative min-w-0 flex-1 cursor-pointer overflow-hidden focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ember"
                >
                  {ticks.slice(1, -1).map((t) => (
                    <span
                      key={t.atPct}
                      className="absolute inset-y-0 w-px bg-line/40"
                      style={{ left: `${t.atPct}%` }}
                      aria-hidden="true"
                    />
                  ))}

                  <span
                    className={clsx("absolute top-1/2 h-3.5 -translate-y-1/2 rounded-[2px]", isHot && "shadow-ember")}
                    style={{
                      left: `${leftPct}%`,
                      width: `max(${widthPct}%, 3px)`,
                      background: row.openEnded
                        ? `linear-gradient(90deg, ${color} 0%, transparent 96%)`
                        : color,
                      outline: isSelected ? "1px solid #131316" : isHot ? "1px solid #3B76FF" : undefined,
                      outlineOffset: 1,
                    }}
                  />

                  <span
                    className={clsx(
                      "absolute top-1/2 -translate-y-1/2 whitespace-nowrap font-mono text-2xs",
                      isHot ? "font-medium text-ember" : "text-ink-muted",
                    )}
                    style={
                      leftPct + widthPct > 82
                        ? { right: `${Math.max(100 - leftPct, 2)}%`, paddingRight: 6 }
                        : { left: `${Math.min(leftPct + widthPct, 97)}%`, paddingLeft: 6 }
                    }
                  >
                    {durationLabel}
                  </span>
                </button>
                <div
                  aria-hidden="true"
                  title={share === null ? "Share unavailable" : `${share} of elapsed trace time`}
                  className={clsx(
                    "sticky right-0 z-[1] flex w-[72px] shrink-0 items-center justify-end border-l border-line/60 px-2 font-mono text-2xs tabular-nums",
                    isSelected ? "bg-[#EEF4FF]" : "bg-iron-950 group-hover:bg-iron-850",
                    isHot ? "font-medium text-ember-bright" : "text-ink-muted",
                  )}
                >
                  {share ?? "—"}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
