"use client";

import { useState } from "react";
import { listAlertDeliveries } from "@/lib/api";
import type { AlertDelivery, AlertEvent, AlertRule } from "@/lib/types";
import { COMPARISONS, METRICS } from "@/components/alerts/CreateRuleForm";
import { Timestamp } from "@/components/ui";

export function describeRule(rule: AlertRule): string {
  const metric = METRICS.find((m) => m.value === rule.metric);
  const comparison = COMPARISONS.find((c) => c.value === rule.comparison);
  return `${metric?.label ?? rule.metric} ${comparison?.label ?? rule.comparison} ${rule.threshold} over ${rule.window_minutes} min`;
}

function formatAlertValue(metric: string | null, value: number): string {
  if (metric === "error_rate" || metric === "eval_score") return value.toFixed(3);
  if (metric === "cost") return `$${value.toFixed(4)}`;
  if (metric === "latency_p95") return `${Math.round(value)} ms`;
  return String(value);
}

function DeliveryList({ rows }: { rows: AlertDelivery[] }) {
  if (rows.length === 0) {
    return <p className="text-2xs text-ink-muted">No delivery attempts recorded for this alert.</p>;
  }
  return (
    <ul className="flex flex-col gap-1 font-mono text-2xs text-ink-muted">
      {rows.map((row) => (
        <li key={row.id} className="flex flex-wrap gap-x-4">
          <span><Timestamp iso={row.attempted_at} /></span>
          <span>
            {row.channel}, {row.kind} notice, attempt {row.attempt}
          </span>
          <span className={row.ok ? "text-status-ok" : "text-status-error"}>
            {row.ok ? "delivered" : (row.error ?? "failed")}
            {row.ok && row.status_code !== null && ` (HTTP ${row.status_code})`}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function EventRow({ projectId, event }: { projectId: string; event: AlertEvent }) {
  const active = event.resolved_at === null;
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<AlertDelivery[] | null>(null);
  const [failed, setFailed] = useState(false);

  // Refetched on every open: a later "resolved" notice adds attempts.
  function toggle() {
    setOpen(!open);
    if (open) return;
    setRows(null);
    setFailed(false);
    listAlertDeliveries(projectId, event.id)
      .then(setRows)
      .catch(() => setFailed(true));
  }

  return (
    <>
    <tr className="border-b border-line/50">
      <td className="px-4 py-2">
        <span
          className={`inline-flex items-center gap-1.5 font-mono text-2xs font-medium ${
            active ? "text-status-error" : "text-status-ok"
          }`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              active ? "bg-status-error animate-pulse-soft" : "bg-status-ok"
            }`}
            aria-hidden
          />
          {active ? "firing" : "resolved"}
        </span>
      </td>
      <td className="px-3 py-2 text-[13px] text-ink">{event.rule_name ?? "—"}</td>
      <td className="px-3 py-2 text-right font-mono text-2xs tabular-nums text-ink">
        {formatAlertValue(event.metric, event.value)}
      </td>
      <td className="px-3 py-2 font-mono text-2xs text-ink-muted">
        <Timestamp iso={event.fired_at} />
      </td>
      <td className="px-3 py-2 font-mono text-2xs text-ink-muted">
        {event.resolved_at ? <Timestamp iso={event.resolved_at} /> : "—"}
      </td>
      <td className="px-4 py-2 text-right">
        {!event.notified && (
          <span
            className="font-mono text-2xs text-status-warn"
            title="The event fired but a channel could not be reached."
          >
            not delivered
          </span>
        )}
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          className="ml-3 cursor-pointer whitespace-nowrap font-mono text-2xs text-ember hover:underline"
        >
          {open ? "Hide history" : "Delivery history"}
        </button>
      </td>
    </tr>
    {open && (
      <tr className="border-b border-line/50 bg-iron-950">
        <td colSpan={6} className="px-4 py-2">
          {failed ? (
            <p className="text-2xs text-status-error">
              Couldn&apos;t load delivery history. Close and reopen to retry.
            </p>
          ) : rows === null ? (
            <p className="text-2xs text-ink-muted">Loading…</p>
          ) : (
            <DeliveryList rows={rows} />
          )}
        </td>
      </tr>
    )}
    </>
  );
}
