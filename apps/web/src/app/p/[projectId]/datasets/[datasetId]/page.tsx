"use client";

import { useRouter } from "next/navigation";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  addDatasetItems,
  cloneDataset,
  deleteDatasetItem,
  getDataset,
  listDatasetItems,
  updateDatasetItem,
} from "@/lib/api";
import { diffTextLines } from "@/lib/diff";
import type { Dataset, DatasetItem } from "@/lib/types";
import { DatasetImportPanel } from "@/components/datasets/DatasetImportPanel";
import { PowerCalculator } from "@/components/evals/PowerCalculator";
import { ErrorNote, Spinner } from "@/components/ui";

function asEditorText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

function fromEditorText(text: string): unknown {
  const trimmed = text.trim();
  if (!trimmed) return null;
  try {
    return JSON.parse(trimmed);
  } catch {
    return text;
  }
}

function EditableCell({
  value,
  onSave,
  label,
}: {
  value: unknown;
  onSave: (next: unknown) => Promise<void>;
  label: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [clipped, setClipped] = useState(false);
  const preRef = useRef<HTMLPreElement>(null);
  const text = asEditorText(value);

  useEffect(() => {
    const el = preRef.current;
    if (!el || expanded) return;
    setClipped(el.scrollHeight > el.clientHeight + 1);
  }, [text, expanded, editing]);

  if (!editing) {
    return (
      <div className="relative">
        <button
          type="button"
          onClick={() => {
            setDraft(text);
            setEditing(true);
          }}
          aria-label={`Edit ${label}`}
          title="Click to edit"
          className="block w-full cursor-pointer rounded px-1 py-0.5 text-left transition-colors duration-150 hover:bg-iron-800"
        >
          <pre
            ref={preRef}
            className={`whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-ink ${
              expanded ? "" : "max-h-24 overflow-hidden"
            }`}
          >
            {text || <span className="text-ink-faint">empty</span>}
          </pre>
        </button>
        {(clipped || expanded) && (
          <>
            {!expanded && (
              <div
                aria-hidden
                className="pointer-events-none absolute inset-x-0 bottom-4 h-6 bg-gradient-to-b from-transparent to-iron-950"
              />
            )}
            {/* Sibling rather than nested — a button inside the edit button
                would be invalid markup and unreachable by keyboard. */}
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="relative cursor-pointer px-1 font-mono text-2xs text-ink-faint transition-colors duration-150 hover:text-ink"
            >
              {expanded ? "show less" : "show more"}
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <div>
      <textarea
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={4}
        autoFocus
        aria-label={label}
        className="w-full rounded-md border border-ember bg-iron-950 p-2 font-mono text-2xs leading-relaxed text-ink focus:outline-none"
      />
      <div className="mt-1 flex items-center gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setFailed(false);
            try {
              await onSave(fromEditorText(draft));
              setEditing(false);
            } catch {
              setFailed(true);
            } finally {
              setBusy(false);
            }
          }}
          className="btn-ember h-6 px-2 text-2xs"
        >
          {busy ? <Spinner className="h-3 w-3 text-iron-950" /> : "Save"}
        </button>
        <button type="button" onClick={() => setEditing(false)} className="btn-ghost h-6 px-2 text-2xs">
          Cancel
        </button>
        {failed && <span className="text-2xs text-status-error">Save failed — try again</span>}
      </div>
    </div>
  );
}

function ExpectedOutputCell({
  item,
  onSave,
}: {
  item: DatasetItem;
  onSave: (next: unknown) => Promise<void>;
}) {
  const [showDiff, setShowDiff] = useState(false);
  const recorded = asEditorText(item.metadata?.recorded_output);
  const expected = asEditorText(item.expected_output);
  const canCompare = recorded !== "" && expected !== "";
  const lines = canCompare && showDiff ? diffTextLines(recorded, expected) : null;

  return (
    <div>
      <EditableCell label="expected output" value={item.expected_output} onSave={onSave} />
      {canCompare && (
        <>
          <button
            type="button"
            onClick={() => setShowDiff((v) => !v)}
            aria-expanded={showDiff}
            className="mt-1 cursor-pointer font-mono text-2xs text-ink-faint transition-colors duration-150 hover:text-ink"
          >
            {showDiff ? "hide comparison" : "compare with original"}
          </button>
          {showDiff && (
            <div className="mt-2 rounded-md border border-line bg-iron-950 p-2">
              <p className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
                Original recorded output (immutable) vs current expected
              </p>
              {lines ? (
                <div className="mt-1 font-mono text-2xs leading-relaxed">
                  {lines.map((line, idx) => (
                    <div
                      key={idx}
                      className={`whitespace-pre-wrap break-words ${
                        line.kind === "removed"
                          ? "bg-status-error/5 text-status-error"
                          : line.kind === "added"
                            ? "bg-status-ok/5 text-status-ok"
                            : "text-ink"
                      }`}
                    >
                      <span aria-hidden>
                        {line.kind === "removed" ? "− " : line.kind === "added" ? "+ " : "  "}
                      </span>
                      {line.text || " "}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mt-1 grid gap-2 font-mono text-2xs leading-relaxed">
                  <div>
                    <p className="text-status-error">Recorded (immutable)</p>
                    <pre className="whitespace-pre-wrap break-words text-ink">{recorded}</pre>
                  </div>
                  <div>
                    <p className="text-status-ok">Current expected</p>
                    <pre className="whitespace-pre-wrap break-words text-ink">{expected}</pre>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

type EditedFilter = "all" | "edited" | "unedited";

export default function DatasetDetailPage({
  params,
}: {
  params: { projectId: string; datasetId: string };
}) {
  const { projectId, datasetId } = params;
  const router = useRouter();
  const [cloning, setCloning] = useState(false);
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [items, setItems] = useState<DatasetItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [editedFilter, setEditedFilter] = useState<EditedFilter>("all");
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [newInput, setNewInput] = useState("");
  const [newExpected, setNewExpected] = useState("");
  const [busy, setBusy] = useState(false);
  const fetchSeq = useRef(0);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(searchInput.trim()), 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  const load = useCallback(() => {
    const seq = ++fetchSeq.current;
    setError(null);
    const edited =
      editedFilter === "edited" ? true : editedFilter === "unedited" ? false : undefined;
    Promise.all([
      getDataset(datasetId),
      listDatasetItems(datasetId, { q: debouncedQuery || undefined, edited }),
    ])
      .then(([d, page]) => {
        if (seq !== fetchSeq.current) return;
        setDataset(d);
        setItems(page.items);
        setTotal(page.total);
      })
      .catch(() => {
        if (seq !== fetchSeq.current) return;
        setError("Couldn't load the dataset. Check that the API is running.");
      });
  }, [datasetId, debouncedQuery, editedFilter]);

  useEffect(() => {
    load();
  }, [load]);

  const isFiltered = debouncedQuery !== "" || editedFilter !== "all";

  async function onAdd(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await addDatasetItems(datasetId, [
        { input: fromEditorText(newInput), expected_output: fromEditorText(newExpected) },
      ]);
      setNewInput("");
      setNewExpected("");
      setAdding(false);
      load();
    } catch {
      setError("Couldn't add the item. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-screen flex-col">
      <header className="border-b border-line px-4 py-3">
        <nav aria-label="Breadcrumb" className="mb-1 font-mono text-2xs text-ink-faint">
          <Link href={`/p/${projectId}/datasets`} className="hover:text-ink">
            Datasets
          </Link>
          <span className="mx-1">/</span>
        </nav>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="font-display text-base font-semibold tracking-tight">
            {dataset?.name ?? "…"}
          </h1>
          <span className="font-mono text-2xs text-ink-faint">{total} items</span>
          <div className="ml-auto flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!dataset || cloning}
                className="btn-ghost"
                onClick={async () => {
                  setCloning(true);
                  try {
                    const copy = await cloneDataset(projectId, datasetId);
                    router.push(`/p/${projectId}/datasets/${copy.id}`);
                  } catch {
                    setError("Couldn't clone the dataset. Try again.");
                    setCloning(false);
                  }
                }}
              >
                {cloning ? "Cloning…" : "Clone dataset"}
              </button>
            <button type="button" onClick={() => setAdding((v) => !v)} className="btn-ghost">
              {adding ? "Close" : "Add item"}
            </button>
            <Link
              href={`/p/${projectId}/evals/new?dataset=${datasetId}`}
              className="btn-ember"
              aria-disabled={total === 0}
            >
              Run eval
            </Link>
          </div>
        </div>
      </header>

      {error && (
        <div className="px-4 pt-3">
          <ErrorNote message={error} onRetry={load} />
        </div>
      )}

      {dataset && (
        <div className="flex items-center justify-end gap-2 px-4 pt-3">
          <PowerCalculator projectId={projectId} itemCount={dataset.item_count} />
        </div>
      )}

      {dataset && (
        <DatasetImportPanel
          key={datasetId}
          projectId={projectId}
          datasetId={datasetId}
          onImported={load}
        />
      )}

      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search input or expected output…"
          aria-label="Search dataset items"
          className="min-w-0 flex-1 rounded-md border border-line bg-iron-950 px-2.5 py-1.5 font-mono text-2xs text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none sm:max-w-xs"
        />
        <div
          role="group"
          aria-label="Filter by expected output status"
          className="flex min-w-0 flex-wrap items-center gap-1 rounded-md border border-line bg-iron-950 p-0.5"
        >
          {(
            [
              { value: "all", label: "All" },
              { value: "edited", label: "Edited" },
              { value: "unedited", label: "Unedited" },
            ] as const
          ).map((opt) => (
            <button
              key={opt.value}
              type="button"
              aria-pressed={editedFilter === opt.value}
              onClick={() => setEditedFilter(opt.value)}
              className={`cursor-pointer rounded px-2 py-1 font-mono text-2xs transition-colors duration-150 ${
                editedFilter === opt.value
                  ? "bg-iron-800 text-ink"
                  : "text-ink-faint hover:text-ink"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
        {(searchInput !== "" || editedFilter !== "all") && (
          <button
            type="button"
            onClick={() => {
              setSearchInput("");
              setDebouncedQuery("");
              setEditedFilter("all");
            }}
            className="btn-ghost h-7 px-2.5 text-2xs"
          >
            Clear
          </button>
        )}
      </div>

      {adding && (
        <form onSubmit={onAdd} className="border-b border-line bg-iron-900 px-4 py-3">
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
                Input (JSON or text)
              </span>
              <textarea
                value={newInput}
                onChange={(e) => setNewInput(e.target.value)}
                rows={3}
                placeholder='{"question": "…"}'
                className="rounded-md border border-line bg-iron-950 p-2 font-mono text-2xs text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
                Expected output
              </span>
              <textarea
                value={newExpected}
                onChange={(e) => setNewExpected(e.target.value)}
                rows={3}
                placeholder="The answer the system should give"
                className="rounded-md border border-line bg-iron-950 p-2 font-mono text-2xs text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none"
              />
            </label>
          </div>
          <button type="submit" disabled={busy} className="btn-ember mt-2">
            {busy ? <Spinner className="text-iron-950" /> : "Add item"}
          </button>
        </form>
      )}

      {items === null ? (
        <div className="flex flex-1 items-center justify-center">
          <Spinner />
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8">
          <p className="max-w-md text-center text-[13px] leading-relaxed text-ink-muted">
            {isFiltered
              ? "No items match your search or edited-status filter."
              : "No items yet. Add one above, or select traces on the Traces page and use “Add to dataset”."}
          </p>
          {isFiltered && (
            <button
              type="button"
              onClick={() => {
                setSearchInput("");
                setDebouncedQuery("");
                setEditedFilter("all");
              }}
              className="btn-ghost text-2xs"
            >
              Clear filters
            </button>
          )}
        </div>
      ) : (
        <div className="flex-1 overflow-auto">
          <table className="w-full min-w-[720px] border-collapse">
            <thead className="sticky top-0 z-10 bg-iron-950">
              <tr className="border-b border-line text-left font-mono text-2xs uppercase tracking-wider text-ink-faint">
                <th className="px-4 py-2 font-medium">Input</th>
                <th className="px-4 py-2 font-medium">Expected output</th>
                <th className="w-24 px-4 py-2 font-medium">Source</th>
                <th className="w-16 px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className="border-b border-line/50 align-top">
                  <td className="w-[40%] px-3 py-2">
                    <EditableCell
                      label="item input"
                      value={item.input}
                      onSave={async (next) => {
                        await updateDatasetItem(item.id, { input: next });
                        load();
                      }}
                    />
                  </td>
                  <td className="w-[40%] px-3 py-2">
                    <ExpectedOutputCell
                      item={item}
                      onSave={async (next) => {
                        await updateDatasetItem(item.id, { expected_output: next });
                        load();
                      }}
                    />
                  </td>
                  <td className="px-4 py-2.5">
                    {item.source_trace_id ? (
                      <Link
                        href={`/traces/${item.source_trace_id}`}
                        className="font-mono text-2xs text-span-retrieval hover:underline"
                        title="Open the source trace"
                      >
                        trace ↗
                      </Link>
                    ) : (
                      <span className="font-mono text-2xs text-ink-faint">manual</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <button
                      type="button"
                      onClick={async () => {
                        await deleteDatasetItem(item.id).catch(() => setError("Couldn't delete the item."));
                        load();
                      }}
                      className="cursor-pointer font-mono text-2xs text-ink-faint transition-colors duration-150 hover:text-status-error"
                    >
                      delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
