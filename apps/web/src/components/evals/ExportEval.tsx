"use client";

import { useRef, useState } from "react";
import { ApiError, getEvalResults, listDatasetItems } from "@/lib/api";
import {
  collectGraderNames,
  formatEvalResultsCsv,
  formatEvalResultsJson,
  parseEvalExportRows,
} from "@/lib/evalExport";
import type { EvalRun } from "@/lib/types";

const PAGE_SIZE = 200;

async function fetchAllPages<T>(
  fetchPage: (limit: number, offset: number) => Promise<{ items: T[]; total: number }>,
): Promise<T[]> {
  const all: T[] = [];
  let offset = 0;
  while (true) {
    const page = await fetchPage(PAGE_SIZE, offset);
    if (page.items.length === 0) break;
    all.push(...page.items);
    offset += page.items.length;
    if (all.length >= page.total) break;
  }
  return all;
}

function triggerDownload(content: string, filename: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    // Give the browser time to start reading the object URL for the download.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export function ExportEval({ run, graderNames }: { run: EvalRun; graderNames: string[] }) {
  const [loading, setLoading] = useState<"csv" | "json" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);

  async function download(format: "csv" | "json") {
    if (busy.current) return;
    busy.current = true;
    setLoading(format);
    setError(null);
    try {
      const [results, datasetItems] = await Promise.all([
        fetchAllPages((limit, offset) => getEvalResults(run.id, limit, offset)),
        fetchAllPages((limit, offset) => listDatasetItems(run.dataset_id, { limit, offset })),
      ]);
      const allGraders = collectGraderNames(graderNames, results);
      const rows = parseEvalExportRows(results, datasetItems, allGraders);

      if (format === "csv") {
        triggerDownload(
          formatEvalResultsCsv(rows, allGraders),
          `eval-run-${run.id}.csv`,
          "text/csv;charset=utf-8",
        );
      } else {
        triggerDownload(
          formatEvalResultsJson(run, rows),
          `eval-run-${run.id}.json`,
          "application/json;charset=utf-8",
        );
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Couldn't download eval results. Please try again.",
      );
    } finally {
      busy.current = false;
      setLoading(null);
    }
  }

  const disabled = loading !== null;

  return (
    <div className="flex flex-wrap items-center gap-2" aria-busy={disabled}>
      <button
        type="button"
        disabled={disabled}
        onClick={() => download("csv")}
        className="btn-ghost whitespace-nowrap disabled:cursor-wait disabled:opacity-50"
      >
        {loading === "csv" ? "Exporting CSV..." : "Download CSV"}
      </button>
      <button
        type="button"
        disabled={disabled}
        onClick={() => download("json")}
        className="btn-ghost whitespace-nowrap disabled:cursor-wait disabled:opacity-50"
      >
        {loading === "json" ? "Exporting JSON..." : "Download JSON"}
      </button>
      {error && (
        <p role="alert" className="w-full break-words text-[13px] text-status-error">
          {error}
        </p>
      )}
    </div>
  );
}
