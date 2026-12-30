"use client";

import { useState, type FormEvent } from "react";
import { importDatasetItems } from "@/lib/api";
import type { DatasetImportResult } from "@/lib/types";

const MAX_BYTES = 1024 * 1024;

export function DatasetImportPanel({ projectId, datasetId, onImported }: {
  projectId: string;
  datasetId: string;
  onImported: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [deduplicate, setDeduplicate] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<DatasetImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy) return;
    setResult(null);
    setError(null);
    const extension = file.name.split(".").pop()?.toLowerCase();
    const format = extension === "csv" ? "csv"
      : extension === "jsonl" || extension === "ndjson" ? "jsonl" : null;
    if (!format || file.size > MAX_BYTES || file.size === 0) {
      setError("Choose a non-empty CSV or JSONL file up to 1 MiB.");
      return;
    }
    setBusy(true);
    try {
      const next = await importDatasetItems(projectId, datasetId, file, format, deduplicate);
      setResult(next);
      if (next.imported > 0) onImported();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="min-w-0 border-b border-line bg-iron-900 px-4 py-2.5">
      <summary className="cursor-pointer text-[13px] font-medium text-ink">Import items</summary>
      <form className="mt-3 space-y-3" onSubmit={submit} aria-label="Import dataset items">
        <p id="dataset-import-help" className="break-words text-2xs text-ink-muted">
          Upload up to 1,000 rows or 1 MiB. Each JSONL row is an object with an
          <code> input</code> field. CSV needs an <code>input</code> header. Both formats
          accept optional <code>expected_output</code> and <code>metadata</code>.
        </p>
        <fieldset disabled={busy} className="grid min-w-0 gap-2">
          <label htmlFor="dataset-import-file" className="text-2xs font-medium text-ink">Dataset file</label>
          <input
            id="dataset-import-file"
            type="file"
            accept=".csv,.jsonl,.ndjson"
            aria-describedby="dataset-import-help"
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setError(null);
              setResult(null);
            }}
            className="min-w-0 max-w-full text-2xs text-ink file:mr-2 file:rounded file:border-0 file:bg-iron-800 file:px-2 file:py-1 file:text-ink"
          />
          <label className="flex items-center gap-2 text-2xs text-ink-muted">
            <input
              type="checkbox"
              checked={deduplicate}
              onChange={(event) => setDeduplicate(event.target.checked)}
            />
            Skip rows with the same input and expected output
          </label>
          <button type="submit" disabled={!file || busy} className="btn-ember justify-self-start">
            {busy ? "Importing…" : "Import file"}
          </button>
        </fieldset>

        {error && <p role="alert" className="break-words text-[13px] text-status-error">{error}</p>}
        {result && (
          <div>
            <p role="status" className="text-[13px] text-ink">
              Imported {result.imported} · Duplicates skipped {result.duplicates} · Invalid rows {result.errors.length}
            </p>
            {result.errors.length > 0 && (
              <ul aria-label="Import row errors" className="mt-1 max-h-40 space-y-1 overflow-auto break-words text-2xs text-status-error">
                {result.errors.map((row) => <li key={row.row}>Line {row.row}: {row.message}</li>)}
              </ul>
            )}
          </div>
        )}
      </form>
    </details>
  );
}
