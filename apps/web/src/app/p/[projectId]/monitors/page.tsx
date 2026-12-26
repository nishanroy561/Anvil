"use client";

import { useCallback, useEffect, useState } from "react";
import { listMonitors } from "@/lib/api";
import type { Monitor } from "@/lib/types";
import { CreateMonitorForm } from "@/components/monitors/CreateMonitorForm";
import { MonitorCard } from "@/components/monitors/MonitorCard";
import { ErrorNote, Spinner } from "@/components/ui";

export default function MonitorsPage({ params }: { params: { projectId: string } }) {
  const { projectId } = params;
  const [monitors, setMonitors] = useState<Monitor[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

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
            projectId={projectId}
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
          <div className="flex items-center justify-center py-16">
            <div className="max-w-md text-center">
              <h2 className="font-display text-base font-semibold">No monitors yet</h2>
              <p className="mt-2 text-[13px] leading-relaxed text-ink-muted">
                A monitor samples a slice of live traffic on a schedule and scores it, so
                quality drift shows up on a chart instead of in a support ticket. Pair one with
                an alert rule to be told about it.
              </p>
            </div>
          </div>
        ) : (
          monitors.map((m) => <MonitorCard key={m.id} monitor={m} onChanged={load} />)
        )}
      </div>
    </div>
  );
}
