"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, listTraces, type TraceFilters } from "@/lib/api";
import type { TraceSummary } from "@/lib/types";
import {
  DEFAULT_FILTERS,
  filtersFromSearch,
  filtersToSearch,
  sameFilters,
  type Filters,
} from "@/lib/traceFilters";
import { FilterBar, rangeToSince } from "@/components/FilterBar";
import { TracesTable } from "@/components/TracesTable";
import { ExportTraces } from "@/components/ExportTraces";
import { EmptyTraces } from "@/components/EmptyTraces";
import { AddToDataset } from "@/components/evals/AddToDataset";
import { ErrorNote, Spinner } from "@/components/ui";

function toApiFilters(f: Filters): TraceFilters {
  return {
    q: f.q.trim().length >= 3 ? f.q.trim() : undefined,
    status: f.status || undefined,
    name: f.name.trim() || undefined,
    model: f.model.trim() || undefined,
    feedback: f.feedback || undefined,
    since: rangeToSince(f.range),
    minLatencyMs: f.minLatencyMs ? Number(f.minLatencyMs) : undefined,
    metadataKey: f.metadataKey.trim() || undefined,
    metadataValue: f.metadataValue.trim() || undefined,
    limit: 50,
  };
}

export default function TracesPage({ params }: { params: { projectId: string } }) {
  const { projectId } = params;
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [filters, setFilters] = useState<Filters>(() => filtersFromSearch(searchParams.toString()));
  const [traces, setTraces] = useState<TraceSummary[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // Monotonic token: a stale response from an abandoned filter set must not land.
  const fetchSeq = useRef(0);

  // Back/forward and in-app links change the URL without going through the bar.
  // Read the address bar, not `searchParams`: after quick edits the hook can still
  // be reporting an earlier URL, which would undo the newest filter.
  useEffect(() => {
    const next = filtersFromSearch(window.location.search);
    setFilters((prev) => (sameFilters(prev, next) ? prev : next));
  }, [searchParams]);

  function applyFilters(next: Filters) {
    setFilters(next);
    const search = filtersToSearch(next, window.location.search);
    window.history.pushState(null, "", search ? `${pathname}?${search}` : pathname);
  }

  const fetchFirstPage = useCallback(
    async (f: Filters, quiet = false) => {
      const seq = ++fetchSeq.current;
      if (!quiet) setTraces(null);
      setError(null);
      try {
        const page = await listTraces(projectId, toApiFilters(f));
        if (seq !== fetchSeq.current) return;
        setTraces(page.items);
        setCursor(page.next_cursor);
      } catch (err) {
        if (seq !== fetchSeq.current) return;
        setError(
          err instanceof ApiError
            ? err.message
            : "Couldn't reach the API. Check that it's running.",
        );
        if (!quiet) setTraces([]);
      }
    },
    [projectId],
  );

  useEffect(() => {
    fetchFirstPage(filters);
    setSelected(new Set());
  }, [filters, fetchFirstPage]);

  useEffect(() => {
    if (!autoRefresh) return;
    const t = setInterval(() => fetchFirstPage(filters, true), 10_000);
    return () => clearInterval(t);
  }, [autoRefresh, filters, fetchFirstPage]);

  async function loadMore() {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    const seq = fetchSeq.current;
    try {
      const page = await listTraces(projectId, { ...toApiFilters(filters), cursor });
      if (seq !== fetchSeq.current) return;
      setTraces((prev) => [...(prev ?? []), ...page.items]);
      setCursor(page.next_cursor);
    } catch {
      // keep what we have; the button stays for a retry
    } finally {
      setLoadingMore(false);
    }
  }

  const isFiltered = !sameFilters({ ...filters, range: DEFAULT_FILTERS.range }, DEFAULT_FILTERS);

  return (
    <div className="flex min-w-0 h-screen flex-col">
      <header className="border-b border-line bg-white px-5 py-3.5">
        <div className="mb-3 flex min-w-0 flex-wrap items-center gap-3">
          <h1 className="font-display text-[20px] font-medium tracking-[-0.025em] text-ink">Traces</h1>
          {traces && (
            <span className="border border-line bg-iron-850 px-2 py-0.5 font-mono text-[10.5px] text-ink-muted">
              {traces.length}
              {cursor ? "+" : ""} in view
            </span>
          )}
          <ExportTraces projectId={projectId} filters={toApiFilters(filters)} />
        </div>
        <FilterBar
          value={filters}
          onChange={applyFilters}
          autoRefresh={autoRefresh}
          onAutoRefresh={setAutoRefresh}
        />
      </header>

      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-3 border-b border-ember/30 bg-[#EEF4FF] px-5 py-2">
          <span className="font-mono text-[11px] font-medium text-ember">
            {selected.size} selected
          </span>
          {selected.size === 2 && (() => {
            const [a, b] = Array.from(selected);
            return (
              <Link
                href={`/traces/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`}
                className="btn-ghost"
              >
                Compare traces
              </Link>
            );
          })()}
          <AddToDataset
            projectId={projectId}
            traceIds={Array.from(selected)}
            onDone={() => setSelected(new Set())}
          />
          <button
            type="button"
            onClick={() => setSelected(new Set())}
            className="cursor-pointer text-2xs text-ink-muted transition-colors duration-150 hover:text-ink"
          >
            clear
          </button>
        </div>
      )}

      {error && (
        <div className="px-4 pt-3">
          <ErrorNote message={error} onRetry={() => fetchFirstPage(filters)} />
        </div>
      )}

      {traces === null ? (
        <div className="flex flex-1 items-center justify-center">
          <Spinner />
        </div>
      ) : traces.length === 0 && !isFiltered && !error ? (
        <EmptyTraces projectId={projectId} />
      ) : traces.length === 0 ? (
        <div className="flex flex-1 items-center justify-center">
          <p className="text-[13px] text-ink-muted">
            Nothing matches these filters. Widen the time range or reset them.
          </p>
        </div>
      ) : (
        <TracesTable
          traces={traces}
          hasMore={cursor !== null}
          loadingMore={loadingMore}
          onLoadMore={loadMore}
          selected={selected}
          onToggle={(id) =>
            setSelected((prev) => {
              const next = new Set(prev);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })
          }
          onClearSelection={() => setSelected(new Set())}
          onToggleAll={() =>
            setSelected((prev) =>
              prev.size === traces.length ? new Set() : new Set(traces.map((t) => t.id)),
            )
          }
        />
      )}
    </div>
  );
}
