"use client";

import { useCallback, useEffect, useState } from "react";
import { listDatasets, listMonitors } from "@/lib/api";
import type { Dataset, Monitor } from "@/lib/types";
import { CreateMonitorForm } from "@/components/monitors/CreateMonitorForm";
import { MonitorCard } from "@/components/monitors/MonitorCard";
import { ErrorNote, Spinner } from "@/components/ui";

export default function MonitorsPage({ params }: { params: { projectId: string } }) {
  const { projectId } = params;
  const [monitors, setMonitors] = useState<Monitor[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [datasetResult, setDatasetResult] = useState<{
    projectId: string;
    items: Dataset[];
    error: boolean;
  } | null>(null);
  const projectDatasets = datasetResult?.projectId === projectId ? datasetResult : null;

  useEffect(() => {
    let active = true;
    listDatasets(projectId)
      .then((items) => {
        if (active) setDatasetResult({ projectId, items, error: false });
      })
      .catch(() => {
        if (active) setDatasetResult({ projectId, items: [], error: true });
      });
    return () => { active = false; };
  }, [projectId]);

  const load = useCallback(() => {
    setError(null);
    listMonitors(projectId)
      .then(setMonitors)
      .catch(() => setError("Couldn't load monitors. Check that the API is running."));
  }, [projectId]);

  useEffect(load, [load]);

  return (
    <div className="flex h-screen flex-col">
      <header className="flex items-center justify-between border-b border-line px-4 py-3">
        <div className="flex items-baseline gap-3">
          <h1 className="font-display text-base font-semibold tracking-tight">Monitors</h1>
          {monitors && (
            <span className="font-mono text-2xs text-ink-faint">{monitors.length} configured</span>
          )}
        </div>
        <button type="button" onClick={() => setCreating((v) => !v)} className="btn-ember">
          {creating ? "Close" : "New monitor"}
        </button>
      </header>

      {error && (
        <div className="px-4 pt-3">
          <ErrorNote message={error} onRetry={load} />
        </div>
      )}

      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {creating && (
          <CreateMonitorForm
            key={projectId}
            projectId={projectId}
            datasets={projectDatasets?.items ?? null}
            datasetError={projectDatasets?.error ?? false}
            onCreated={() => {
              setCreating(false);
              load();
            }}
            onCancel={() => setCreating(false)}
          />
        )}

        {monitors === null ? (
          <div className="flex justify-center py-10">
            <Spinner />
          </div>
        ) : monitors.length === 0 && !creating ? (
          <div className="flex flex-1 items-center justify-center px-6 py-16">
            <div className="w-full max-w-lg rounded-lg border border-line bg-iron-900 p-6 text-center">
              <h2 className="font-display text-base font-semibold">
                Keep an eye on your AI quality
              </h2>

              <p className="mt-2 text-[13px] leading-relaxed text-ink-muted">
                Monitors periodically sample live traffic and score it using
                configured graders. Track quality changes over time and detect
                potential regressions before they affect your users.
              </p>

              <button
                type="button"
                onClick={() => setCreating(true)}
                className="btn-ember mt-5"
              >
                Create your first monitor
              </button>
            </div>
          </div>
        ) : (
          monitors.map((m) => (
            <MonitorCard key={m.id} monitor={m} datasets={projectDatasets?.items ?? null} onChanged={load} />
          ))
        )}
      </div>
    </div>
  );
}
