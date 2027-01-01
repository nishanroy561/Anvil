import type { SpanType } from "@/lib/types";
import { SPAN_COLORS } from "./spanColors";

type AgentSpanType = "agent" | "handoff" | "guardrail";

function isAgentSpanType(type: SpanType): type is AgentSpanType {
  return type === "agent" || type === "handoff" || type === "guardrail";
}

function SpanIcon({ type }: { type: AgentSpanType }) {
  return (
    <svg
      viewBox="0 0 16 16"
      className="h-3 w-3 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {type === "agent" ? (
        <>
          <rect x="2.5" y="5" width="11" height="8" rx="2" />
          <path d="M8 2v3M5.5 8.5h.5m4 0h.5M6 11h4" />
        </>
      ) : type === "handoff" ? (
        <path d="M2 5h12m-3-3 3 3-3 3M14 11H2m3-3-3 3 3 3" />
      ) : (
        <path d="M8 1.5 13 4v4c0 3-2 5-5 6.5C5 13 3 11 3 8V4l5-2.5ZM5.5 8 7 9.5l3.5-3.5" />
      )}
    </svg>
  );
}

export function SpanTypeBadge({ type, compact = false }: { type: SpanType; compact?: boolean }) {
  const color = SPAN_COLORS[type] ?? SPAN_COLORS.custom;

  if (!isAgentSpanType(type)) {
    return compact ? (
      <span className="h-2 w-2 shrink-0 rounded-sm" style={{ background: color }} aria-hidden="true" />
    ) : (
      <span>{type}</span>
    );
  }

  return (
    <span
      className="inline-flex shrink-0 items-center gap-0.5 rounded border px-1 font-mono text-2xs"
      style={{ color, borderColor: color }}
      title={type}
    >
      <SpanIcon type={type} />
      <span className={compact ? "sr-only sm:not-sr-only" : undefined}>{type}</span>
    </span>
  );
}
