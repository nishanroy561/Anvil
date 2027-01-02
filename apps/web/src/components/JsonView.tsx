"use client";

import clsx from "clsx";
import { useEffect, useState } from "react";
import { isTruncationMarker } from "@/lib/types";

function TruncationNotice({ bytes }: { bytes?: number }) {
  return (
    <div className="rounded-md border border-line bg-iron-850 px-3 py-2 text-2xs text-ink-muted">
      Content truncated at ingest
      {bytes ? ` (original ${(bytes / 1024).toFixed(0)} KB)` : ""} — the SDK caps
      fields at 100 KB.
    </div>
  );
}

function escapeRegExp(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// Strings are searched and shown with JSON escaping, without the outer quotes.
function asText(value: unknown) {
  return typeof value === "string" ? JSON.stringify(value).slice(1, -1) : String(value);
}

function includes(value: unknown, query: string) {
  return asText(value).toLowerCase().includes(query.toLowerCase());
}

function hasMatch(value: unknown, query: string): boolean {
  if (isTruncationMarker(value)) return false;
  if (value === null || typeof value !== "object") return includes(value, query);
  const isArray = Array.isArray(value);
  return Object.entries(value).some(
    ([k, v]) => (!isArray && includes(k, query)) || hasMatch(v, query),
  );
}

function Highlight({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  // The capturing group keeps the matches, at the odd positions.
  const parts = text.split(new RegExp(`(${escapeRegExp(query)})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <mark key={i} className="rounded-sm bg-ember-dim text-ink">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

function Key({ name, query }: { name: string; query: string }) {
  return (
    <span className="text-span-retrieval">
      "<Highlight text={asText(name)} query={query} />"
    </span>
  );
}

function Primitive({ value, query }: { value: unknown; query: string }) {
  const text = <Highlight text={asText(value)} query={query} />;
  if (typeof value === "string")
    return <span className="whitespace-pre-wrap break-all text-status-ok">"{text}"</span>;
  if (typeof value === "number") return <span className="text-span-tool">{text}</span>;
  if (typeof value === "boolean") return <span className="text-span-llm">{text}</span>;
  return <span className="text-ink-faint">{text}</span>;
}

function Node({
  value,
  depth,
  query,
  expandAll,
}: {
  value: unknown;
  depth: number;
  query: string;
  expandAll: boolean | null;
}) {
  // A node that contains a match starts open, whatever the toolbar says.
  const [open, setOpen] = useState(
    () => (query !== "" && hasMatch(value, query)) || (expandAll ?? depth < 2),
  );

  if (isTruncationMarker(value)) {
    return (
      <span className="text-ink-muted">
        <span className="text-ember">⟨truncated{value.original_bytes ? ` ${(value.original_bytes / 1024).toFixed(0)}KB` : ""}⟩</span>
        {value.preview ? <span className="text-ink-faint"> {JSON.stringify(value.preview.slice(0, 200))}…</span> : null}
      </span>
    );
  }

  if (value === null || typeof value !== "object") return <Primitive value={value} query={query} />;

  const isArray = Array.isArray(value);
  const entries = isArray
    ? (value as unknown[]).map((v, i) => [i, v] as const)
    : Object.entries(value as Record<string, unknown>);

  if (entries.length === 0) return <span className="text-ink-faint">{isArray ? "[]" : "{}"}</span>;

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="cursor-pointer text-ink-muted hover:text-ink"
        aria-label="Expand"
      >
        {isArray ? `[… ${entries.length}]` : `{… ${entries.length}}`}
      </button>
    );
  }

  return (
    <span>
      <button
        type="button"
        onClick={() => setOpen(false)}
        className="cursor-pointer text-ink-muted hover:text-ink"
        aria-label="Collapse"
      >
        {isArray ? "[" : "{"}
      </button>
      <span className="block pl-4">
        {entries.map(([k, v], i) => (
          <span key={String(k)} className="block">
            {!isArray && (
              <>
                <Key name={String(k)} query={query} />
                <span className="text-ink-faint">: </span>
              </>
            )}
            <Node value={v} depth={depth + 1} query={query} expandAll={expandAll} />
            {i < entries.length - 1 && <span className="text-ink-faint">,</span>}
          </span>
        ))}
      </span>
      <span className="text-ink-muted">{isArray ? "]" : "}"}</span>
    </span>
  );
}

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  if (value === undefined || value === null)
    return <p className="text-2xs text-ink-faint">empty</p>;

  if (isTruncationMarker(value)) {
    return (
      <div className={className}>
        <TruncationNotice bytes={value.original_bytes} />
        {value.preview && (
          <pre className="mt-2 whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-ink-muted">
            {value.preview}
          </pre>
        )}
      </div>
    );
  }

  if (typeof value === "string") {
    return (
      <pre
        className={clsx(
          "whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-ink",
          className,
        )}
      >
        {value}
      </pre>
    );
  }

  return <JsonTree value={value} className={className} />;
}

const BUTTON = "rounded border border-line px-2 py-1 text-ink-muted hover:bg-iron-850 hover:text-ink";

function JsonTree({ value, className }: { value: unknown; className?: string }) {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  // null = default depth. The version changes on every click to reset all nodes.
  const [mode, setMode] = useState<{ expandAll: boolean | null; version: number }>({
    expandAll: null,
    version: 0,
  });

  // Debounce, so large payloads are not searched on every keystroke.
  useEffect(() => {
    const timer = setTimeout(() => setQuery(input.trim()), 200);
    return () => clearTimeout(timer);
  }, [input]);

  const expandable = typeof value === "object" && value !== null && Object.keys(value).length > 0;
  const setAll = (expandAll: boolean) => setMode((m) => ({ expandAll, version: m.version + 1 }));

  return (
    <div className={clsx("min-w-0 font-mono text-2xs leading-relaxed", className)}>
      {expandable && (
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setAll(true)} className={BUTTON}>
            Expand all
          </button>
          <button type="button" onClick={() => setAll(false)} className={BUTTON}>
            Collapse all
          </button>
          <input
            type="search"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Search keys or values"
            aria-label="Search keys or values"
            className="min-w-0 flex-1 basis-40 rounded border border-line bg-iron-900 px-2 py-1 text-ink"
          />
          {query && !hasMatch(value, query) && (
            <span role="status" className="text-ink-faint">
              No matches
            </span>
          )}
        </div>
      )}
      {/* A new key remounts the tree, so each node recomputes whether it is open. */}
      <Node
        key={`${mode.version}:${query}`}
        value={value}
        depth={0}
        query={query}
        expandAll={mode.expandAll}
      />
    </div>
  );
}