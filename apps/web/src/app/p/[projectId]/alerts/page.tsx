"use client";

import { useCallback, useEffect, useState } from "react";
import {
  deleteAlertRule,
  listAlertEvents,
  listAlertRules,
  updateAlertRule,
} from "@/lib/api";
import type { AlertEvent, AlertRule } from "@/lib/types";
import { CreateRuleForm } from "@/components/alerts/CreateRuleForm";
import { EventRow, describeRule } from "@/components/alerts/EventRow";
import { WebhookPanel } from "@/components/alerts/WebhookPanel";
import { ErrorNote, Spinner } from "@/components/ui";

export default function AlertsPage({ params }: { params: { projectId: string } }) {
  const { projectId } = params;
  const [rules, setRules] = useState<AlertRule[] | null>(null);
  const [events, setEvents] = useState<AlertEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    setError(null);
    Promise.all([listAlertRules(projectId), listAlertEvents(projectId)])
      .then(([r, e]) => {
        setRules(r);
        setEvents(e);
      })
      .catch(() => setError("Couldn't load alerts. Check that the API is running."));
  }, [projectId]);

  useEffect(load, [load]);

  const firing = (events ?? []).filter((e) => e.resolved_at === null).length;

  return (
    <div className="flex h-screen flex-col">
      <header className="flex items-center justify-between border-b border-line bg-white px-5 py-3.5">
        <div className="flex items-baseline gap-3">
          <h1 className="font-display text-[20px] font-medium tracking-[-0.025em] text-ink">Alerts</h1>
          {firing > 0 && (
            <span className="border border-status-error/30 bg-status-error/5 px-2 py-0.5 font-mono text-[10.5px] font-medium text-status-error">
              {firing} firing
            </span>
          )}
        </div>
        <button type="button" onClick={() => setCreating((v) => !v)} className="btn-ember">
          {creating ? "Close" : "New rule"}
        </button>
      </header>

      {error && (
        <div className="px-4 pt-3">
          <ErrorNote message={error} onRetry={load} />
        </div>
      )}

      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {creating && (
          <CreateRuleForm
            projectId={projectId}
            onCreated={() => {
              setCreating(false);
              load();
            }}
            onCancel={() => setCreating(false)}
          />
        )}

        <WebhookPanel projectId={projectId} />

        <section className="border border-line bg-white p-4">
          <h2 className="font-display text-sm font-semibold tracking-tight">Rules</h2>
          {rules === null ? (
            <div className="flex justify-center py-6">
              <Spinner />
            </div>
          ) : rules.length === 0 ? (
            <p className="mt-2 text-2xs leading-relaxed text-ink-muted">
              No rules yet. A rule watches one metric over a trailing window and opens an
              event when it crosses your threshold.
            </p>
          ) : (
            <ul className="mt-2 divide-y divide-line/50">
              {rules.map((rule) => (
                <li key={rule.id} className="flex flex-wrap items-center gap-3 py-2">
                  <span className="text-[13px] text-ink">{rule.name}</span>
                  <span className="font-mono text-2xs text-ink-muted">{describeRule(rule)}</span>
                  {!rule.enabled && (
                    <span className="font-mono text-2xs text-status-warn">disabled</span>
                  )}
                  <div className="ml-auto flex items-center gap-2">
                    <button
                      type="button"
                      aria-pressed={rule.enabled}
                      onClick={async () => {
                        await updateAlertRule(rule.id, { enabled: !rule.enabled });
                        load();
                      }}
                      className="btn-ghost h-7 px-2 text-2xs"
                    >
                      {rule.enabled ? "Disable" : "Enable"}
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        await deleteAlertRule(rule.id);
                        load();
                      }}
                      className="cursor-pointer font-mono text-2xs text-ink-faint transition-colors duration-150 hover:text-status-error"
                    >
                      delete
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="border border-line bg-white">
          <h2 className="px-4 pt-4 font-display text-sm font-semibold tracking-tight">History</h2>
          {events === null ? (
            <div className="flex justify-center py-6">
              <Spinner />
            </div>
          ) : events.length === 0 ? (
            <p className="px-4 pb-4 pt-2 text-2xs leading-relaxed text-ink-muted">
              Nothing has fired. Rules are evaluated every 60 seconds.
            </p>
          ) : (
            <div className="mt-2 overflow-x-auto">
              <table className="w-full min-w-[720px] border-collapse">
                <thead>
                  <tr className="border-b border-line text-left font-mono text-2xs uppercase tracking-wider text-ink-faint">
                    <th className="px-4 py-2 font-medium">State</th>
                    <th className="px-3 py-2 font-medium">Rule</th>
                    <th className="px-3 py-2 text-right font-medium">Value</th>
                    <th className="px-3 py-2 font-medium">Fired</th>
                    <th className="px-3 py-2 font-medium">Resolved</th>
                    <th className="px-4 py-2" />
                  </tr>
                </thead>
                <tbody>
                  {events.map((e) => (
                    <EventRow key={e.id} projectId={projectId} event={e} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
