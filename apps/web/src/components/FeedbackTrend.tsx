"use client";

import { useEffect, useState } from "react";
import { feedbackTrend } from "@/lib/api";
import type { FeedbackTrendDay } from "@/lib/types";

const percent = (rate: number) => `${Math.round(rate * 100)}%`;

function describe(day: FeedbackTrendDay): string {
  const rate = day.approval_rate === null ? "no feedback" : `${percent(day.approval_rate)} approval`;
  return `${day.date} (UTC): ${day.positive} positive, ${day.negative} negative, ${rate}`;
}

export function FeedbackTrend({ projectId }: { projectId: string }) {
  const [days, setDays] = useState<FeedbackTrendDay[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setDays(null);
    setFailed(false);
    feedbackTrend(projectId)
      .then((trend) => setDays(trend.days))
      .catch(() => setFailed(true));
  }, [projectId]);

  if (failed) {
    return (
      <p className="border-b border-line px-4 py-2 text-2xs text-status-error">
        Couldn&apos;t load the feedback trend. Reload the page to retry.
      </p>
    );
  }
  if (days === null) return null;

  const positive = days.reduce((sum, d) => sum + d.positive, 0);
  const total = days.reduce((sum, d) => sum + d.total, 0);
  const peak = Math.max(1, ...days.map((d) => d.total));

  return (
    <section className="border-b border-line px-4 py-3" aria-label="Feedback trend">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="font-display text-sm font-semibold tracking-tight">Last 30 days (UTC)</h2>
        <p className="text-2xs text-ink-muted">
          {total === 0
            ? "No feedback yet."
            : `${percent(positive / total)} approval: ${positive} positive, ${total - positive} negative`}
        </p>
      </div>
      {total > 0 && (
        <ul className="mt-2 flex h-12 items-end gap-0.5">
          {days.map((day) => (
            <li
              key={day.date}
              title={describe(day)}
              className="flex h-full min-w-0 flex-1 flex-col justify-end border-b border-line-strong"
            >
              <span className="sr-only">{describe(day)}</span>
              <span className="bg-status-error" style={{ height: `${(day.negative / peak) * 100}%` }} />
              <span className="bg-status-ok" style={{ height: `${(day.positive / peak) * 100}%` }} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
