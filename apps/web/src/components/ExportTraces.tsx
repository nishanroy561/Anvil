"use client";

import { useRef, useState } from "react";
import { ApiError, exportTraces, type TraceFilters } from "@/lib/api";

export function ExportTraces({ projectId, filters }: { projectId: string; filters: TraceFilters }) {
  const [format, setFormat] = useState<"jsonl" | "csv">("jsonl");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);

  async function download() {
    if (busy.current) return;
    busy.current = true;
    setLoading(true);
    setError(null);
    try {
      const blob = await exportTraces(projectId, filters, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `traces-${projectId}.${format}`;
      document.body.appendChild(link);
      try {
        link.click();
      } finally {
        link.remove();
        // Give the browser time to start reading the object URL for the download.
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't download traces. Please try again.");
    } finally {
      busy.current = false;
      setLoading(false);
    }
  }

  return (
    <div className="ml-auto flex min-w-0 max-w-full flex-wrap items-center gap-2" aria-busy={loading}>
      <select
        aria-label="Trace export format"
        value={format}
        disabled={loading}
        onChange={(event) => setFormat(event.target.value as "jsonl" | "csv")}
        className="field min-w-0 cursor-pointer disabled:opacity-50"
      >
        <option value="jsonl">JSONL</option>
        <option value="csv">CSV</option>
      </select>
      <button
        type="button"
        disabled={loading}
        onClick={download}
        className="h-8 border border-line bg-white px-2.5 font-mono text-[11px] text-ink-muted transition-colors duration-150 hover:border-line-strong hover:bg-iron-850 hover:text-ink disabled:cursor-wait disabled:opacity-50"
      >
        {loading ? "Exporting…" : "Export"}
      </button>
      {error && <p role="alert" className="w-full break-words text-[13px] text-status-error">{error}</p>}
    </div>
  );
}
