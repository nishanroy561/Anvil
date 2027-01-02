"use client";

import clsx from "clsx";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, getTrace } from "@/lib/api";
import { formatCost, formatDateTime, formatDuration, formatTokens, shortId } from "@/lib/format";
import type { Span, TraceDetail } from "@/lib/types";
import { Wordmark } from "@/components/Brand";
import { JsonView } from "@/components/JsonView";
import { SpanDetail } from "@/components/SpanDetail";
import { StatusBadge } from "@/components/StatusBadge";
import { Waterfall } from "@/components/Waterfall";
import { CopyButton, ErrorNote, Spinner } from "@/components/ui";

type TraceSlot = {
  id: string;
  trace: TraceDetail | null;
  loading: boolean;
  error: string | null;
};

function traceModels(trace: TraceDetail): string[] {
  const set = new Set<string>();
  if (trace.model) set.add(trace.model);
  for (const s of trace.spans) {
    const m = s.attributes?.model;
    if (typeof m === "string" && m.trim()) set.add(m);
  }
  return Array.from(set);
}

function spanDurationMs(span: Span): number | null {
  if (!span.ended_at) return null;
  const delta = Date.parse(span.ended_at) - Date.parse(span.started_at);
  return Number.isFinite(delta) ? Math.max(delta, 0) : null;
}

function safeStableJson(value: unknown): string {
  try {
    return (
      JSON.stringify(value, (_key, val) => {
        if (val && typeof val === "object" && !Array.isArray(val)) {
          return Object.fromEntries(
            Object.entries(val as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b)),
          );
        }
        return val;
      }) ?? "undefined"
    );
  } catch {
    return String(value);
  }
}

function signedDuration(a: number | null, b: number | null): { text: string; tone: "good" | "bad" | "neutral" } {
  if (a === null || b === null) return { text: "—", tone: "neutral" };
  const diff = b - a;
  if (Math.abs(diff) < 1) return { text: "0 ms", tone: "neutral" };
  const pct = a > 0 ? ` (${diff > 0 ? "+" : ""}${Math.round((diff / a) * 100)}%)` : "";
  return {
    text: `${diff > 0 ? "+" : "-"}${formatDuration(Math.abs(diff))}${pct}`,
    tone: diff > 0 ? "bad" : "good",
  };
}

function signedCost(a: number | null, b: number | null): { text: string; tone: "good" | "bad" | "neutral" } {
  if (a === null || b === null) return { text: "—", tone: "neutral" };
  const diff = b - a;
  if (Math.abs(diff) < 1e-7) return { text: "$0", tone: "neutral" };
  return {
    text: `${diff > 0 ? "+" : "-"}${formatCost(Math.abs(diff))}`,
    tone: diff > 0 ? "bad" : "good",
  };
}

function signedTokens(a: number | null, b: number | null): { text: string; tone: "good" | "bad" | "neutral" } {
  if (a === null || b === null) return { text: "—", tone: "neutral" };
  const diff = b - a;
  if (diff === 0) return { text: "0", tone: "neutral" };
  return {
    text: `${diff > 0 ? "+" : "-"}${formatTokens(Math.abs(diff))}`,
    tone: diff > 0 ? "bad" : "good",
  };
}

function deltaToneClass(tone: "good" | "bad" | "neutral"): string {
  if (tone === "good") return "text-status-ok";
  if (tone === "bad") return "text-status-error";
  return "text-ink-muted";
}

function traceErrorMessage(err: unknown): string {
  if (err instanceof ApiError && err.status === 404) {
    return "This trace doesn't exist, or belongs to another organization.";
  }
  return "Couldn't load this trace. Check that the API is running.";
}

function TopBar({ projectId }: { projectId: string | null }) {
  return (
    <div className="flex h-12 shrink-0 items-center gap-4 border-b border-line bg-iron-900 px-4">
      <Link href="/" aria-label="Anvil home" className="shrink-0">
        <Wordmark />
      </Link>
      {projectId ? (
        <Link
          href={`/p/${projectId}/traces`}
          className="flex min-w-0 items-center gap-1 truncate text-[13px] text-ink-muted transition-colors duration-150 hover:text-ink"
        >
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0" fill="none" aria-hidden="true">
            <path d="M10 4 6 8l4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          All traces
        </Link>
      ) : (
        <span className="truncate font-mono text-2xs uppercase tracking-wider text-ink-faint">
          Compare traces
        </span>
      )}
    </div>
  );
}

function DeltaCard({
  label,
  valueA,
  valueB,
  delta,
  deltaTone = "neutral",
}: {
  label: string;
  valueA: string;
  valueB: string;
  delta: string;
  deltaTone?: "good" | "bad" | "neutral";
}) {
  return (
    <div className="min-w-0 rounded-lg border border-line bg-iron-900 p-3">
      <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">{label}</p>
      <p className="mt-1 truncate font-mono text-[13px] tabular-nums text-ink" title={`${valueA} → ${valueB}`}>
        {valueA} <span className="text-ink-faint">→</span> {valueB}
      </p>
      <p className={clsx("mt-0.5 truncate font-mono text-2xs tabular-nums", deltaToneClass(deltaTone))}>
        {delta}
      </p>
    </div>
  );
}

function IoCard({
  label,
  traceA,
  traceB,
  field,
}: {
  label: string;
  traceA: TraceDetail;
  traceB: TraceDetail;
  field: "input" | "output";
}) {
  const valA = traceA[field];
  const valB = traceB[field];
  const differs = useMemo(
    () => safeStableJson(valA) !== safeStableJson(valB),
    [valA, valB],
  );

  return (
    <section className="min-w-0 overflow-hidden rounded-lg border border-line bg-iron-900">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
        <h3 className="font-mono text-2xs uppercase tracking-wider text-ink-faint">{label}</h3>
        <span
          className={clsx(
            "rounded border px-1.5 py-0.5 font-mono text-2xs",
            differs
              ? "border-status-warn/40 bg-status-warn/10 text-status-warn"
              : "border-line text-ink-faint",
          )}
        >
          {differs ? "differs" : "identical"}
        </span>
      </div>
      <div className="grid grid-cols-1 divide-y divide-line lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        <div className="min-w-0 p-3">
          <p className="mb-1.5 font-mono text-2xs text-ink-faint">
            A · {shortId(traceA.id)}
          </p>
          <div className="max-h-72 overflow-auto">
            <JsonView value={valA} />
          </div>
        </div>
        <div className="min-w-0 p-3">
          <p className="mb-1.5 font-mono text-2xs text-ink-faint">
            B · {shortId(traceB.id)}
          </p>
          <div className="max-h-72 overflow-auto">
            <JsonView value={valB} />
          </div>
        </div>
      </div>
    </section>
  );
}

type SpanDiffRow = {
  key: string;
  name: string;
  type: string;
  spanA: Span | null;
  spanB: Span | null;
};

function buildSpanRows(spansA: Span[], spansB: Span[]): SpanDiffRow[] {
  const byKey = new Map<string, { name: string; type: string; a: Span[]; b: Span[] }>();
  const keyFor = (s: Span) => `${s.type}::${s.name}`;

  for (const s of spansA) {
    const k = keyFor(s);
    const entry = byKey.get(k) ?? { name: s.name, type: s.type, a: [], b: [] };
    entry.a.push(s);
    byKey.set(k, entry);
  }
  for (const s of spansB) {
    const k = keyFor(s);
    const entry = byKey.get(k) ?? { name: s.name, type: s.type, a: [], b: [] };
    entry.b.push(s);
    byKey.set(k, entry);
  }

  const rows: SpanDiffRow[] = [];
  for (const [k, entry] of Array.from(byKey.entries())) {
    const count = Math.max(entry.a.length, entry.b.length);
    for (let i = 0; i < count; i += 1) {
      rows.push({
        key: `${k}#${i}`,
        name: count > 1 ? `${entry.name} (${i + 1})` : entry.name,
        type: entry.type,
        spanA: entry.a[i] ?? null,
        spanB: entry.b[i] ?? null,
      });
    }
  }
  return rows;
}

function SpanSummaryTable({
  traceA,
  traceB,
  onSelectA,
  onSelectB,
}: {
  traceA: TraceDetail;
  traceB: TraceDetail;
  onSelectA: (id: string) => void;
  onSelectB: (id: string) => void;
}) {
  const rows = useMemo(() => buildSpanRows(traceA.spans, traceB.spans), [traceA.spans, traceB.spans]);

  if (rows.length === 0) return null;

  return (
    <section className="min-w-0 overflow-hidden rounded-lg border border-line bg-iron-900">
      <div className="border-b border-line px-3 py-2">
        <h2 className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
          Span delta ({traceA.spans.length} vs {traceB.spans.length})
        </h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[600px] border-collapse text-left font-mono text-2xs">
          <thead>
            <tr className="border-b border-line text-ink-faint">
              <th className="px-3 py-2 font-normal uppercase tracking-wider">Span</th>
              <th className="px-3 py-2 font-normal uppercase tracking-wider">Type</th>
              <th className="px-3 py-2 font-normal uppercase tracking-wider">Status A / B</th>
              <th className="px-3 py-2 text-right font-normal uppercase tracking-wider">Duration A</th>
              <th className="px-3 py-2 text-right font-normal uppercase tracking-wider">Duration B</th>
              <th className="px-3 py-2 text-right font-normal uppercase tracking-wider">Δ Duration</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const durA = row.spanA ? spanDurationMs(row.spanA) : null;
              const durB = row.spanB ? spanDurationMs(row.spanB) : null;
              const delta = signedDuration(durA, durB);
              const missingOne = !row.spanA || !row.spanB;
              return (
                <tr
                  key={row.key}
                  className={clsx(
                    "border-b border-line/50 last:border-b-0",
                    missingOne ? "bg-status-warn/5" : "hover:bg-iron-850",
                  )}
                >
                  <td className="max-w-[220px] truncate px-3 py-2 text-ink" title={row.name}>
                    {row.spanA ? (
                      <button
                        type="button"
                        onClick={() => {
                          onSelectA(row.spanA!.id);
                          if (row.spanB) onSelectB(row.spanB.id);
                        }}
                        className="cursor-pointer truncate text-left hover:text-ember hover:underline"
                      >
                        {row.name}
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onSelectB(row.spanB!.id)}
                        className="cursor-pointer truncate text-left hover:text-ember hover:underline"
                      >
                        {row.name}
                      </button>
                    )}
                  </td>
                  <td className="px-3 py-2 text-ink-muted">{row.type}</td>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-1.5">
                      {row.spanA ? <StatusBadge status={row.spanA.status} /> : <span className="text-ink-faint">—</span>}
                      <span className="text-ink-faint">/</span>
                      {row.spanB ? <StatusBadge status={row.spanB.status} /> : <span className="text-ink-faint">—</span>}
                    </div>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-ink-muted">
                    {formatDuration(durA)}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-ink">
                    {formatDuration(durB)}
                  </td>
                  <td className={clsx("px-3 py-2 text-right tabular-nums", deltaToneClass(delta.tone))}>
                    {missingOne ? (row.spanA ? "only A" : "only B") : delta.text}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function TracePane({
  label,
  slot,
  selectedId,
  onSelect,
  onRetry,
}: {
  label: "A" | "B";
  slot: TraceSlot;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onRetry: () => void;
}) {
  const selectedSpan = useMemo(
    () => slot.trace?.spans.find((s) => s.id === selectedId) ?? null,
    [slot.trace, selectedId],
  );

  return (
    <section className="flex min-w-0 flex-col overflow-hidden rounded-lg border border-line bg-iron-900">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <span className="rounded border border-line bg-iron-950 px-1.5 py-0.5 font-mono text-2xs font-medium text-ink">
          Trace {label}
        </span>
        {slot.trace ? (
          <>
            <Link
              href={`/traces/${slot.trace.id}`}
              className="min-w-0 flex-1 truncate font-display text-[13px] font-semibold text-ink hover:text-ember hover:underline"
              title={slot.trace.name}
            >
              {slot.trace.name}
            </Link>
            <StatusBadge status={slot.trace.status} />
            <span className="font-mono text-2xs text-ink-faint" title={slot.trace.id}>
              {shortId(slot.trace.id)}
            </span>
            <CopyButton value={slot.trace.id} label={`Copy trace ${label} id`} />
          </>
        ) : (
          <span className="min-w-0 flex-1 truncate font-mono text-2xs text-ink-faint">
            {slot.id || "not selected"}
          </span>
        )}
      </div>

      {slot.loading && (
        <div className="flex h-48 items-center justify-center">
          <Spinner />
        </div>
      )}

      {!slot.loading && slot.error && (
        <div className="p-3">
          <ErrorNote message={slot.error} onRetry={onRetry} />
        </div>
      )}

      {!slot.loading && !slot.error && slot.trace && (
        <>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-line px-3 py-2 font-mono text-2xs text-ink-muted">
            <span>{formatDateTime(slot.trace.started_at)}</span>
            <span>{formatDuration(slot.trace.latency_ms)}</span>
            <span>
              {formatTokens(slot.trace.total_tokens_in)}/{formatTokens(slot.trace.total_tokens_out)} tok
            </span>
            <span>{formatCost(slot.trace.total_cost_usd)}</span>
          </div>

          <div className="flex min-h-[220px] min-w-0 flex-col border-b border-line">
            <Waterfall trace={slot.trace} selectedId={selectedId} onSelect={onSelect} />
          </div>

          <div className="min-w-0 bg-iron-950/40">
            {selectedSpan ? (
              <SpanDetail span={selectedSpan} />
            ) : (
              <p className="px-3 py-4 text-center text-2xs text-ink-muted">
                Select a span above to inspect its input, output, and timing.
              </p>
            )}
          </div>
        </>
      )}
    </section>
  );
}

function CompareTracesContent() {
  const router = useRouter();
  const search = useSearchParams();
  const paramA = search.get("a")?.trim() ?? "";
  const paramB = search.get("b")?.trim() ?? "";

  const [inputA, setInputA] = useState(paramA);
  const [inputB, setInputB] = useState(paramB);
  const [slotA, setSlotA] = useState<TraceSlot>({ id: paramA, trace: null, loading: false, error: null });
  const [slotB, setSlotB] = useState<TraceSlot>({ id: paramB, trace: null, loading: false, error: null });
  const [selectedA, setSelectedA] = useState<string | null>(null);
  const [selectedB, setSelectedB] = useState<string | null>(null);

  useEffect(() => {
    setInputA(paramA);
    setInputB(paramB);
  }, [paramA, paramB]);

  const loadSlot = useCallback((id: string, setter: React.Dispatch<React.SetStateAction<TraceSlot>>) => {
    if (!id) {
      setter({ id: "", trace: null, loading: false, error: null });
      return;
    }
    setter({ id, trace: null, loading: true, error: null });
    getTrace(id)
      .then((trace) => setter({ id, trace, loading: false, error: null }))
      .catch((err) => setter({ id, trace: null, loading: false, error: traceErrorMessage(err) }));
  }, []);

  useEffect(() => {
    setSelectedA(null);
    loadSlot(paramA, setSlotA);
  }, [paramA, loadSlot]);

  useEffect(() => {
    setSelectedB(null);
    loadSlot(paramB, setSlotB);
  }, [paramB, loadSlot]);

  function navigateToCompare(nextA: string, nextB: string) {
    const params = new URLSearchParams();
    if (nextA.trim()) params.set("a", nextA.trim());
    if (nextB.trim()) params.set("b", nextB.trim());
    const qs = params.toString();
    router.push(`/traces/compare${qs ? `?${qs}` : ""}`);
  }

  const projectId = slotA.trace?.project_id ?? slotB.trace?.project_id ?? null;
  const bothLoaded = Boolean(slotA.trace && slotB.trace);
  const sameId = Boolean(paramA && paramB && paramA === paramB);

  const latencyDelta = bothLoaded ? signedDuration(slotA.trace!.latency_ms, slotB.trace!.latency_ms) : null;
  const costDelta = bothLoaded ? signedCost(slotA.trace!.total_cost_usd, slotB.trace!.total_cost_usd) : null;
  const totalTokA = bothLoaded
    ? (slotA.trace!.total_tokens_in ?? 0) + (slotA.trace!.total_tokens_out ?? 0)
    : null;
  const totalTokB = bothLoaded
    ? (slotB.trace!.total_tokens_in ?? 0) + (slotB.trace!.total_tokens_out ?? 0)
    : null;
  const tokensDelta = bothLoaded ? signedTokens(totalTokA, totalTokB) : null;
  const modelsA = slotA.trace ? traceModels(slotA.trace) : [];
  const modelsB = slotB.trace ? traceModels(slotB.trace) : [];
  const modelsChanged = bothLoaded && modelsA.join(", ") !== modelsB.join(", ");
  const statusChanged = bothLoaded && slotA.trace!.status !== slotB.trace!.status;

  return (
    <main className="flex min-h-screen flex-col overflow-x-hidden">
      <TopBar projectId={projectId} />

      <header className="border-b border-line px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h1 className="font-display text-base font-semibold tracking-tight">Compare traces</h1>
            <p className="mt-0.5 text-2xs text-ink-muted">
              Inspect latency, cost, token, model, status, span, and I/O differences side by side.
            </p>
          </div>
          {(paramA || paramB) && (
            <button
              type="button"
              onClick={() => navigateToCompare(paramB, paramA)}
              className="btn-ghost shrink-0"
            >
              Swap A ↔ B
            </button>
          )}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            navigateToCompare(inputA, inputB);
          }}
          className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]"
        >
          <label className="flex min-w-0 flex-col gap-1">
            <span className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Trace A ID</span>
            <input
              type="text"
              value={inputA}
              onChange={(e) => setInputA(e.target.value)}
              placeholder="Paste baseline trace UUID…"
              className="field min-w-0 font-mono text-2xs"
            />
          </label>
          <label className="flex min-w-0 flex-col gap-1">
            <span className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Trace B ID</span>
            <input
              type="text"
              value={inputB}
              onChange={(e) => setInputB(e.target.value)}
              placeholder="Paste candidate trace UUID…"
              className="field min-w-0 font-mono text-2xs"
            />
          </label>
          <div className="flex items-end">
            <button type="submit" className="btn-ember w-full sm:w-auto">
              Compare
            </button>
          </div>
        </form>

        {sameId && (
          <p className="mt-2 font-mono text-2xs text-status-warn">
            Both IDs match — enter a different trace ID to see meaningful deltas.
          </p>
        )}
      </header>

      <div className="flex-1 space-y-4 px-4 py-4">
        {!paramA && !paramB && (
          <div className="rounded-lg border border-dashed border-line bg-iron-900/50 p-6 text-center">
            <p className="text-[13px] text-ink-muted">
              Enter two trace IDs above, or select two traces in a project table to compare them side by side.
            </p>
          </div>
        )}

        {bothLoaded && latencyDelta && costDelta && tokensDelta && (
          <section
            aria-label="Metadata deltas"
            className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5"
          >
            <DeltaCard
              label="Latency"
              valueA={formatDuration(slotA.trace!.latency_ms)}
              valueB={formatDuration(slotB.trace!.latency_ms)}
              delta={latencyDelta.text}
              deltaTone={latencyDelta.tone}
            />
            <DeltaCard
              label="Cost"
              valueA={formatCost(slotA.trace!.total_cost_usd)}
              valueB={formatCost(slotB.trace!.total_cost_usd)}
              delta={costDelta.text}
              deltaTone={costDelta.tone}
            />
            <DeltaCard
              label="Total tokens"
              valueA={formatTokens(totalTokA)}
              valueB={formatTokens(totalTokB)}
              delta={`${tokensDelta.text} (in ${formatTokens(slotA.trace!.total_tokens_in)}→${formatTokens(slotB.trace!.total_tokens_in)}, out ${formatTokens(slotA.trace!.total_tokens_out)}→${formatTokens(slotB.trace!.total_tokens_out)})`}
              deltaTone={tokensDelta.tone}
            />
            <DeltaCard
              label="Model(s)"
              valueA={modelsA.join(", ") || "—"}
              valueB={modelsB.join(", ") || "—"}
              delta={modelsChanged ? "changed" : "same"}
              deltaTone="neutral"
            />
            <div className="min-w-0 rounded-lg border border-line bg-iron-900 p-3">
              <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">Status</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <StatusBadge status={slotA.trace!.status} />
                <span className="font-mono text-2xs text-ink-faint">→</span>
                <StatusBadge status={slotB.trace!.status} />
              </div>
              <p
                className={clsx(
                  "mt-1 font-mono text-2xs",
                  !statusChanged
                    ? "text-ink-muted"
                    : slotB.trace!.status === "ok"
                      ? "text-status-ok"
                      : slotB.trace!.status === "error"
                        ? "text-status-error"
                        : "text-status-warn",
                )}
              >
                {statusChanged ? "status changed" : "same"}
              </p>
            </div>
          </section>
        )}

        {bothLoaded && (
          <div className="space-y-3">
            <IoCard label="Trace input" traceA={slotA.trace!} traceB={slotB.trace!} field="input" />
            <IoCard label="Trace output" traceA={slotA.trace!} traceB={slotB.trace!} field="output" />
          </div>
        )}

        {bothLoaded && (
          <SpanSummaryTable
            traceA={slotA.trace!}
            traceB={slotB.trace!}
            onSelectA={setSelectedA}
            onSelectB={setSelectedB}
          />
        )}

        {(paramA || paramB) && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <TracePane
              label="A"
              slot={slotA}
              selectedId={selectedA}
              onSelect={setSelectedA}
              onRetry={() => loadSlot(paramA, setSlotA)}
            />
            <TracePane
              label="B"
              slot={slotB}
              selectedId={selectedB}
              onSelect={setSelectedB}
              onRetry={() => loadSlot(paramB, setSlotB)}
            />
          </div>
        )}
      </div>
    </main>
  );
}

export default function CompareTracesPage() {
  return (
    <Suspense
      fallback={
        <main className="flex min-h-screen items-center justify-center">
          <Spinner />
        </main>
      }
    >
      <CompareTracesContent />
    </Suspense>
  );
}
