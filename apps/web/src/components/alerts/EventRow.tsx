"use client";

import type { AlertEvent, AlertRule } from "@/lib/types";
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

export function EventRow({ event }: { event: AlertEvent }) {
  const active = event.resolved_at === null;
  return (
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
      </td>
    </tr>
  );
}
