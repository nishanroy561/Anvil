"use client";

import type { EvalResult } from "@/lib/types";

function asText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object" && value !== null && "value" in (value as object)) {
    const inner = (value as { value: unknown }).value;
    return typeof inner === "string" ? inner : JSON.stringify(inner, null, 2);
  }
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

export interface DiffRow {
  itemId: string;
  a: EvalResult;
  b: EvalResult;
  changed: string[];
}

export function buildDiff(a: EvalResult[], b: EvalResult[]): DiffRow[] {
  const byItemB = new Map(b.map((r) => [r.item_id, r]));
  const rows: DiffRow[] = [];
  for (const ra of a) {
    const rb = byItemB.get(ra.item_id);
    if (!rb) continue;
    const changed: string[] = [];
    for (const [name, entry] of Object.entries(ra.scores ?? {})) {
      const other = rb.scores?.[name];
      if (!entry || !other) continue;
      if (entry.score !== undefined && other.score !== undefined && entry.score !== other.score) {
        changed.push(name);
      }
    }
    if (changed.length > 0) rows.push({ itemId: ra.item_id, a: ra, b: rb, changed });
  }
  return rows;
}

export function ItemDiff({ rows, nameA, nameB }: { rows: DiffRow[]; nameA: string; nameB: string }) {
  if (rows.length === 0) {
    return (
      <p className="px-4 py-6 text-[13px] text-ink-muted">
        No item changed its score between these runs.
      </p>
    );
  }
  return (
    <div className="divide-y divide-line/50">
      {rows.map((row) => (
        <div key={row.itemId} className="px-4 py-3">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            {row.changed.map((name) => {
              const before = row.a.scores?.[name]?.score ?? 0;
              const after = row.b.scores?.[name]?.score ?? 0;
              return (
                <span key={name} className="font-mono text-2xs text-ink-muted">
                  {name}{" "}
                  <span className={after > before ? "text-status-ok" : "text-status-error"}>
                    {before.toFixed(2)} → {after.toFixed(2)}
                  </span>
                </span>
              );
            })}
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {[
              { label: nameA, result: row.a },
              { label: nameB, result: row.b },
            ].map(({ label, result }) => (
              <div key={label} className="min-w-0">
                <p className="mb-1 truncate font-mono text-2xs uppercase tracking-wider text-ink-faint">
                  {label}
                </p>
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border border-line bg-iron-900 p-2 font-mono text-2xs leading-relaxed text-ink">
                  {asText(result.output) || <span className="text-ink-faint">empty</span>}
                </pre>
                {Object.entries(result.judge_reasoning ?? {}).map(([grader, text]) => (
                  <p key={grader} className="mt-1 text-2xs leading-relaxed text-ink-muted">
                    <span className="font-mono text-ink-faint">{grader}:</span> {text}
                  </p>
                ))}
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
