import type { Span, TraceDetail } from "./types";

export interface WaterfallRow {
  span: Span;
  depth: number;
  children: WaterfallRow[];
  orphan: boolean;
  startMs: number;
  endMs: number;
  openEnded: boolean;
}

export interface WaterfallModel {
  roots: WaterfallRow[];
  rows: WaterfallRow[];
  totalMs: number;
  // The unpadded extent: zero or invalid timing must not be shown as a share.
  elapsedMs: number;
  hottestSpanId: string | null;
}

const ORPHANED_FLAG = "anvil_orphaned";

function markedOrphan(span: Span): boolean {
  const attributes = span.attributes;
  return Boolean(attributes && typeof attributes === "object" && ORPHANED_FLAG in attributes);
}

export function buildWaterfall(trace: TraceDetail): WaterfallModel {
  const spans = trace.spans;
  const byId = new Map(spans.map((s) => [s.id, s]));

  let t0 = Date.parse(trace.started_at);
  let t1 = trace.ended_at ? Date.parse(trace.ended_at) : Date.now();
  for (const s of spans) {
    const st = Date.parse(s.started_at);
    if (st < t0) t0 = st;
    const en = s.ended_at ? Date.parse(s.ended_at) : null;
    if (en !== null && en > t1) t1 = en;
  }
  const elapsedMs = t1 - t0;
  const totalMs = Number.isFinite(elapsedMs) ? Math.max(elapsedMs, 1) : 1;

  const nodes = new Map<string, WaterfallRow>();
  for (const s of spans) {
    const startMs = Math.max(Date.parse(s.started_at) - t0, 0);
    const rawEnd = s.ended_at ? Date.parse(s.ended_at) - t0 : totalMs;
    nodes.set(s.id, {
      span: s,
      depth: 0,
      children: [],
      orphan: false,
      startMs,
      endMs: Math.max(rawEnd, startMs),
      openEnded: s.ended_at === null,
    });
  }

  const roots: WaterfallRow[] = [];
  for (const node of Array.from(nodes.values())) {
    const pid = node.span.parent_span_id;
    if (pid === null || pid === node.span.id || !byId.has(pid)) {
      node.orphan =
        markedOrphan(node.span) || (pid !== null && pid !== node.span.id && !byId.has(pid));
      roots.push(node);
      continue;
    }
    let cursor: string | null = pid;
    let cyclic = false;
    const seen = new Set<string>([node.span.id]);
    while (cursor !== null) {
      if (seen.has(cursor)) {
        cyclic = true;
        break;
      }
      seen.add(cursor);
      cursor = byId.get(cursor)?.parent_span_id ?? null;
    }
    if (cyclic) {
      node.orphan = true;
      roots.push(node);
    } else {
      nodes.get(pid)!.children.push(node);
    }
  }

  const byStart = (a: WaterfallRow, b: WaterfallRow) =>
    a.startMs - b.startMs || a.span.id.localeCompare(b.span.id);
  roots.sort(byStart);

  const rows: WaterfallRow[] = [];
  const walk = (node: WaterfallRow, depth: number) => {
    node.depth = depth;
    rows.push(node);
    node.children.sort(byStart);
    for (const c of node.children) walk(c, depth + 1);
  };
  for (const r of roots) walk(r, 0);

  let hottestSpanId: string | null = null;
  let hottest = -1;
  for (const r of rows) {
    if (r.openEnded) continue;
    const d = r.endMs - r.startMs;
    if (d > hottest) {
      hottest = d;
      hottestSpanId = r.span.id;
    }
  }

  return { roots, rows, totalMs, elapsedMs, hottestSpanId };
}

/** Share of wall-clock trace extent, not a share of summed (possibly overlapping) spans. */
export function spanDurationShare(row: WaterfallRow, elapsedMs: number): string | null {
  if (row.openEnded || !row.span.ended_at || !Number.isFinite(elapsedMs) || elapsedMs <= 0) return null;

  const duration = Date.parse(row.span.ended_at) - Date.parse(row.span.started_at);
  if (!Number.isFinite(duration) || duration < 0) return null;

  const percentage = (duration / elapsedMs) * 100;
  if (percentage > 0 && percentage < 0.1) return "<0.1%";
  return `${Math.round(percentage * 10) / 10}%`;
}

export function rulerTicks(totalMs: number): { atPct: number; label: string }[] {
  const ticks = [];
  for (let i = 0; i <= 5; i++) {
    const ms = (totalMs / 5) * i;
    ticks.push({
      atPct: i * 20,
      label: ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10_000 ? 0 : 1)}s` : `${Math.round(ms)}ms`,
    });
  }
  return ticks;
}
