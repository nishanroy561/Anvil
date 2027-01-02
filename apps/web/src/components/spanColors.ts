import type { SpanType } from "@/lib/types";

export const SPAN_COLORS: Record<SpanType, string> = {
  llm: "#7C3AED",
  retrieval: "#1570EF",
  tool: "#DC6803",
  embedding: "#039855",
  chain: "#64748B",
  custom: "#DD2590",
  agent: "#4338CA",
  handoff: "#0F6B63",
  guardrail: "#9F1239",
};
