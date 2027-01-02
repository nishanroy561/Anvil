"use client";

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatCost } from "@/lib/format";
import type { MetricsOverview } from "@/lib/types";

const CHART = {
  ok: "#039855",
  error: "#D5544A",
  cost: "#3B76FF",
  grid: "#E5E7EB",
  axis: "#6E7378",
  down: "#B54708",
  up: "#047857",
};

interface BucketRow {
  label: string;
  ok: number;
  errors: number;
  cost: number;
  down: number;
  up: number;
}

function toRows(m: MetricsOverview): BucketRow[] {
  return m.buckets.map((b) => {
    const d = new Date(b.bucket);
    return {
      label:
        m.interval === "hour"
          ? d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false })
          : d.toLocaleDateString(undefined, { month: "short", day: "numeric" }),
      ok: b.traces - b.errors,
      errors: b.errors,
      cost: b.cost_usd,
      down: -b.feedback_negative,
      up: b.feedback_positive,
    };
  });
}

function ChartTooltip({
  active,
  payload,
  label,
  money,
  signed,
}: {
  active?: boolean;
  payload?: { name: string; value: number; color?: string }[];
  label?: string;
  money?: boolean;
  signed?: boolean;
}) {
  if (!active || !payload?.length) return null;
  const rows = signed ? payload.filter((p) => p.value !== 0) : payload;
  if (rows.length === 0) return null;
  return (
    <div className="border border-line bg-white px-2.5 py-1.5 font-mono text-2xs tabular-nums shadow-panel">
      <p className="mb-1 text-ink-faint">{label}</p>
      {rows.map((p) => (
        <p key={p.name} className="flex items-center gap-1.5 text-ink">
          <span className="h-1.5 w-1.5 rounded-sm" style={{ background: p.color }} />
          {p.name}: {money ? formatCost(p.value) : signed ? Math.abs(p.value) : p.value}
        </p>
      ))}
    </div>
  );
}

function ChartFrame({
  title,
  legend,
  children,
}: {
  title: string;
  legend?: { label: string; color: string }[];
  children: React.ReactNode;
}) {
  return (
    <section className="border border-line bg-white">
      <div className="flex items-center justify-between border-b border-line bg-iron-850 px-4 py-2.5">
        <h2 className="font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-muted">{title}</h2>
        {legend && (
          <ul className="flex items-center gap-3">
            {legend.map((l) => (
              <li key={l.label} className="flex items-center gap-1.5 font-mono text-[10.5px] text-ink-muted">
                <span className="h-[7px] w-[7px]" style={{ background: l.color }} aria-hidden="true" />
                {l.label}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="h-44 p-4">{children}</div>
    </section>
  );
}

const AXIS_PROPS = {
  stroke: CHART.axis,
  tick: { fill: CHART.axis, fontSize: 10, fontFamily: "var(--font-mono)" },
  tickLine: false,
  axisLine: { stroke: CHART.grid },
};

export function TracesChart({ metrics }: { metrics: MetricsOverview }) {
  const rows = toRows(metrics);
  return (
    <ChartFrame
      title={`Traces / ${metrics.interval}`}
      legend={[
        { label: "ok", color: CHART.ok },
        { label: "error", color: CHART.error },
      ]}
    >
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} margin={{ top: 4, right: 4, left: -18, bottom: 0 }} barCategoryGap="25%">
          <CartesianGrid stroke={CHART.grid} strokeDasharray="0" vertical={false} />
          <XAxis dataKey="label" {...AXIS_PROPS} interval="preserveStartEnd" minTickGap={32} />
          <YAxis {...AXIS_PROPS} allowDecimals={false} />
          <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(19,19,22,0.04)" }} />
          <Bar dataKey="errors" name="error" stackId="t" fill={CHART.error} radius={[0, 0, 0, 0]} />
          <Bar dataKey="ok" name="ok" stackId="t" fill={CHART.ok} radius={[0, 0, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}

export function FeedbackChart({ metrics }: { metrics: MetricsOverview }) {
  const rows = toRows(metrics);
  const votes = metrics.total_feedback_negative + metrics.total_feedback_positive;

  const peak = rows.reduce((m, r) => Math.max(m, r.up, -r.down), 0);
  const bound = Math.max(4, Math.ceil(peak / 4) * 4);
  const ticks = [-bound, -bound / 2, 0, bound / 2, bound];

  return (
    <ChartFrame
      title={`End-user feedback / ${metrics.interval}`}
      legend={[
        { label: "down", color: CHART.down },
        { label: "up", color: CHART.up },
      ]}
    >
      {votes === 0 ? (
        <div className="flex h-full items-center justify-center">
          <p className="max-w-xs text-center text-2xs leading-relaxed text-ink-muted">
            No votes in this window. Call{" "}
            <code className="font-mono text-ink-faint">anvil.feedback(trace_id, -1)</code> when a
            user rejects an answer, and complaints show up here and in the inbox.
          </p>
        </div>
      ) : (
        <ResponsiveContainer width="100%" height="100%">
          {/*
            Not stacked, and not `stackOffset="sign"`. That combination looked
            right and rendered nothing: with an explicit symmetric domain,
            recharts emitted the negative bars as `<rect height="-44">`, and SVG
            silently drops a rect with negative height. The amber bars were
            *absent*, not short — which a screenshot at page scale reads as "the
            data is tiny" rather than "the mark is missing".

            Two plain bars need no stack: a negative value already draws downward
            from zero, and grouping them makes each separately hoverable.
          */}
          <BarChart data={rows} margin={{ top: 4, right: 4, left: -18, bottom: 0 }} barCategoryGap="30%" barGap={2}>
            <CartesianGrid stroke={CHART.grid} vertical={false} />
            <XAxis dataKey="label" {...AXIS_PROPS} interval="preserveStartEnd" minTickGap={32} />
            <YAxis
              {...AXIS_PROPS}
              domain={[-bound, bound]}
              ticks={ticks}
              allowDecimals={false}
              tickFormatter={(v: number) => String(Math.abs(v))}
            />
            <ReferenceLine y={0} stroke={CHART.axis} strokeWidth={1} />
            <Tooltip content={<ChartTooltip signed />} cursor={{ fill: "rgba(19,19,22,0.04)" }} />
            <Bar dataKey="down" name="down" fill={CHART.down} radius={[0, 0, 0, 0]} maxBarSize={26} />
            <Bar dataKey="up" name="up" fill={CHART.up} radius={[0, 0, 0, 0]} maxBarSize={26} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </ChartFrame>
  );
}

export function CostChart({ metrics }: { metrics: MetricsOverview }) {
  const rows = toRows(metrics);
  return (
    <ChartFrame title={`Cost / ${metrics.interval} (USD)`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={rows} margin={{ top: 4, right: 4, left: -10, bottom: 0 }}>
          <defs>
            <linearGradient id="costFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={CHART.cost} stopOpacity={0.25} />
              <stop offset="100%" stopColor={CHART.cost} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={CHART.grid} vertical={false} />
          <XAxis dataKey="label" {...AXIS_PROPS} interval="preserveStartEnd" minTickGap={32} />
          <YAxis
            {...AXIS_PROPS}
            tickFormatter={(v: number) => (v >= 0.01 || v === 0 ? `$${v.toFixed(2)}` : `$${v.toFixed(4)}`)}
            width={64}
          />
          <Tooltip content={<ChartTooltip money />} cursor={{ stroke: CHART.axis, strokeWidth: 1 }} />
          <Area
            type="monotone"
            dataKey="cost"
            name="cost"
            stroke={CHART.cost}
            strokeWidth={2}
            fill="url(#costFill)"
            dot={false}
            activeDot={{ r: 4, strokeWidth: 0 }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}
