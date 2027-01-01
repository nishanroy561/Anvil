"use client";

import clsx from "clsx";
import { useEffect, useState } from "react";
import {
  DEFAULT_FILTERS,
  PRESETS,
  RANGES,
  STATUSES,
  isPresetActive,
  sameFilters,
  togglePreset,
  type Filters,
} from "@/lib/traceFilters";
import { ThumbIcon } from "./Feedback";

export function rangeToSince(range: string): string | undefined {
  const hours: Record<string, number> = { "1h": 1, "24h": 24, "7d": 168, "30d": 720 };
  const h = hours[range];
  if (!h) return undefined;
  return new Date(Date.now() - h * 3_600_000).toISOString();
}

const FEEDBACK_OPTIONS = [
  {
    value: "negative",
    label: "",
    title: "Only traces an end user marked with a thumbs-down",
    activeClass: "text-status-warn",
  },
  {
    value: "positive",
    label: "",
    title: "Only traces an end user marked with a thumbs-up",
    activeClass: "text-status-ok",
  },
  {
    value: "none",
    label: "unrated",
    title: "Only traces with no end-user feedback at all",
    activeClass: "text-ink",
  },
];

export function FilterBar({
  value,
  onChange,
  autoRefresh,
  onAutoRefresh,
}: {
  value: Filters;
  onChange: (f: Filters) => void;
  autoRefresh: boolean;
  onAutoRefresh: (on: boolean) => void;
}) {
  const [draft, setDraft] = useState(value);

  useEffect(() => setDraft(value), [value]);

  useEffect(() => {
    const t = setTimeout(() => {
      if (!sameFilters(draft, value)) onChange(draft);
    }, 400);
    return () => clearTimeout(t);
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps

  const set = (patch: Partial<Filters>) => setDraft((d) => ({ ...d, ...patch }));
  const commit = (patch: Partial<Filters>) => onChange({ ...draft, ...patch });

  const searchTooShort = draft.q.trim().length > 0 && draft.q.trim().length < 3;

  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <div className="flex w-full min-w-0 flex-wrap items-center gap-1.5" role="group" aria-label="Filter presets">
        {PRESETS.map((p) => {
          const active = isPresetActive(draft, p.patch);
          return (
            <button
              key={p.label}
              type="button"
              onClick={() => commit(togglePreset(draft, p.patch))}
              aria-pressed={active}
              title={p.title}
              className={clsx(
                "cursor-pointer rounded-full border px-2.5 py-1 font-mono text-2xs transition-colors duration-150",
                active
                  ? "border-ember/40 bg-ember/10 text-ember"
                  : "border-line text-ink-muted hover:text-ink",
              )}
            >
              {p.label}
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => {
            setDraft(DEFAULT_FILTERS);
            onChange(DEFAULT_FILTERS);
          }}
          disabled={sameFilters(draft, DEFAULT_FILTERS)}
          title="Reset every filter and the time range"
          className="cursor-pointer px-1.5 py-1 text-2xs text-ink-muted transition-colors duration-150 hover:text-ink disabled:cursor-default disabled:opacity-40"
        >
          Reset
        </button>
      </div>

      <div className="relative">
        <svg
          viewBox="0 0 16 16"
          className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint"
          fill="none"
          aria-hidden="true"
        >
          <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.4" />
          <path d="m10.5 10.5 3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        <input
          value={draft.q}
          onChange={(e) => set({ q: e.target.value })}
          placeholder="Search input/output…"
          aria-label="Free-text search"
          className={clsx("field w-52 pl-8", searchTooShort && "border-status-error/60")}
          title={searchTooShort ? "Search needs at least 3 characters" : undefined}
        />
      </div>

      <div className="flex divide-x divide-line border border-line bg-iron-850" role="group" aria-label="Time range">
        {RANGES.map((r) => (
          <button
            key={r}
            type="button"
            onClick={() => commit({ range: r })}
            aria-pressed={draft.range === r}
            className={clsx(
              "cursor-pointer px-2.5 py-1.5 font-mono text-[11px] transition-colors duration-150",
              draft.range === r
                ? "bg-ink font-medium text-white"
                : "bg-transparent text-ink-muted hover:bg-white hover:text-ink",
            )}
          >
            {r}
          </button>
        ))}
      </div>

      <select
        value={draft.status}
        onChange={(e) => commit({ status: e.target.value })}
        aria-label="Status filter"
        className="field cursor-pointer pr-7"
      >
        {STATUSES.map((s) => (
          <option key={s} value={s}>
            {s === "" ? "any status" : s.replace("_", " ")}
          </option>
        ))}
      </select>

      <input
        value={draft.name}
        onChange={(e) => set({ name: e.target.value })}
        placeholder="name"
        aria-label="Trace name filter"
        className="field w-28"
      />
      <input
        value={draft.model}
        onChange={(e) => set({ model: e.target.value })}
        placeholder="model"
        aria-label="Model filter"
        className="field w-36"
      />

      <div
        className="flex divide-x divide-line border border-line bg-iron-850"
        role="group"
        aria-label="End-user feedback"
      >
        {FEEDBACK_OPTIONS.map((o) => {
          const active = draft.feedback === o.value;
          return (
            <button
              key={o.value}
              type="button"
              onClick={() => commit({ feedback: active ? "" : o.value })}
              aria-pressed={active}
              aria-label={o.title}
              title={o.title}
              className={clsx(
                "flex cursor-pointer items-center gap-1 px-2.5 py-1.5 font-mono text-[11px] transition-colors duration-150",
                active ? "bg-[#EEF4FF] font-medium" : "bg-transparent hover:bg-white hover:text-ink",
                active ? o.activeClass : "text-ink-muted",
              )}
            >
              {o.value === "negative" && <ThumbIcon down />}
              {o.value === "positive" && <ThumbIcon down={false} />}
              {o.label}
            </button>
          );
        })}
      </div>

      <div className="flex items-center border border-line bg-white transition-colors duration-150 focus-within:border-ember">
        <input
          value={draft.metadataKey}
          onChange={(e) => set({ metadataKey: e.target.value })}
          placeholder="meta key"
          aria-label="Metadata key"
          className="h-8 w-24 bg-transparent px-2.5 text-[13px] placeholder:text-ink-faint focus:outline-none"
        />
        <span className="font-mono text-2xs text-ink-faint">=</span>
        <input
          value={draft.metadataValue}
          onChange={(e) => set({ metadataValue: e.target.value })}
          placeholder="value"
          aria-label="Metadata value"
          className="h-8 w-24 bg-transparent px-2.5 text-[13px] placeholder:text-ink-faint focus:outline-none"
        />
      </div>

      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={() => onAutoRefresh(!autoRefresh)}
          aria-pressed={autoRefresh}
          className={clsx(
            "flex cursor-pointer items-center gap-1.5 border px-2.5 py-1.5 font-mono text-[11px] transition-colors duration-150",
            autoRefresh
              ? "border-ember/35 bg-[#EEF4FF] font-medium text-ember"
              : "border-line bg-white text-ink-muted hover:border-line-strong hover:text-ink",
          )}
          title="Refresh the list every 10 seconds"
        >
          <span
            className={clsx(
              "h-1.5 w-1.5 rounded-full",
              autoRefresh ? "bg-ember animate-pulse-soft" : "bg-ink-faint",
            )}
            aria-hidden="true"
          />
          live 10s
        </button>
      </div>
    </div>
  );
}
