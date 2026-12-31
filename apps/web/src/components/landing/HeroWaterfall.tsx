"use client";

import clsx from "clsx";
import { useEffect, useMemo, useRef, useState } from "react";

type SpanKind = "root" | "embedding" | "retrieval" | "error" | "retry" | "llm";
type FilterKind = "all" | "llm" | "retrieval" | "error";
type InspectorTab = "io" | "meta" | "cost";

interface DemoSpan {
  id: string;
  name: string;
  kind: SpanKind;
  kindLabel: string;
  depth: 0 | 1 | 2;
  startPct: number;
  widthPct: number;
  startMs: number;
  durationMs: number;
  durationText: string;
  status: "ok" | "error";
  isSlowest?: boolean;
  model: string;
  tokens: string;
  cost: string;
  input: string;
  output: string;
  metadata: Record<string, string>;
  costBreakdown: [string, string][];
}

interface DemoTrace {
  id: string;
  name: string;
  status: "ok" | "error";
  totalMs: number;
  durationLabel: string;
  costLabel: string;
  tokensLabel: string;
  ticks: string[];
  defaultSpanId: string;
  spans: DemoSpan[];
}

const SPAN_COLOR: Record<SpanKind, string> = {
  root: "#64748B",
  embedding: "#039855",
  retrieval: "#1570EF",
  error: "#D92D20",
  retry: "#DC6803",
  llm: "#3B76FF",
};

const TRACES: DemoTrace[] = [
  {
    id: "8f3a1c92",
    name: "answer_question",
    status: "ok",
    totalMs: 1840,
    durationLabel: "1.84 s",
    costLabel: "$0.0041",
    tokensLabel: "1.9k tok",
    ticks: ["0", "370ms", "740ms", "1.1s", "1.5s", "1.8s"],
    defaultSpanId: "s8",
    spans: [
      {
        id: "s1",
        name: "answer_question",
        kind: "root",
        kindLabel: "ROOT",
        depth: 0,
        startPct: 0,
        widthPct: 100,
        startMs: 0,
        durationMs: 1840,
        durationText: "1.84 s",
        status: "ok",
        model: "pipeline",
        tokens: "1,900 total",
        cost: "$0.00410",
        input: JSON.stringify(
          {
            question: "How do I rotate my Anvil API key without dropping traces?",
            user_id: "usr_91f2a",
            env: "production",
          },
          null,
          2,
        ),
        output: JSON.stringify(
          {
            answer:
              "Create a secondary key in Settings → API Keys, roll your app config, and revoke the old key after buffered spans flush (~5s).",
            citations: ["docs/auth#key-rotation", "docs/sdk#buffering"],
          },
          null,
          2,
        ),
        metadata: {
          "trace.id": "8f3a1c92",
          "sdk.version": "anvil-sdk 0.4.2 (python)",
          "service.name": "docs-assistant-api",
          "pii.redaction": "enabled (0 matches)",
          "http.route": "POST /v1/answer",
        },
        costBreakdown: [
          ["embed_query (text-embedding-3-small)", "$0.00001"],
          ["rerank (cohere-rerank-v3)", "$0.00020"],
          ["gpt-4o (1,420 in · 480 out)", "$0.00389"],
          ["Total rolled-up trace cost", "$0.00410"],
        ],
      },
      {
        id: "s2",
        name: "embed_query",
        kind: "embedding",
        kindLabel: "EMBEDDING",
        depth: 1,
        startPct: 1,
        widthPct: 7,
        startMs: 18,
        durationMs: 128,
        durationText: "128 ms",
        status: "ok",
        model: "text-embedding-3-small",
        tokens: "112 in",
        cost: "$0.00001",
        input: '"How do I rotate my Anvil API key without dropping traces?"',
        output: "vector[1536] · norm=1.000 · dims=1536",
        metadata: {
          provider: "openai",
          model: "text-embedding-3-small",
          dimensions: "1536",
          cache_hit: "false",
        },
        costBreakdown: [
          ["Input tokens (112 @ $0.02 / 1M)", "$0.000002"],
          ["Rounded span cost", "$0.00001"],
        ],
      },
      {
        id: "s3",
        name: "vector_search",
        kind: "retrieval",
        kindLabel: "RETRIEVAL",
        depth: 1,
        startPct: 9,
        widthPct: 13,
        startMs: 165,
        durationMs: 241,
        durationText: "241 ms",
        status: "ok",
        model: "pgvector",
        tokens: "12 chunks",
        cost: "$0.00000",
        input: JSON.stringify({ index: "anvil_docs_v4", top_k: 12, filter: { lang: "en" } }, null, 2),
        output: JSON.stringify(
          [
            { id: "docs/auth#key-rotation", score: 0.914 },
            { id: "docs/sdk#buffering", score: 0.882 },
            { id: "docs/docker#env-vars", score: 0.791 },
          ],
          null,
          2,
        ),
        metadata: {
          "db.system": "postgres + pgvector",
          "index.type": "hnsw (ef_search=64)",
          "docs.returned": "12",
        },
        costBreakdown: [["Self-hosted Postgres vector query", "$0.00000"]],
      },
      {
        id: "s4",
        name: "rerank",
        kind: "retrieval",
        kindLabel: "RETRIEVAL",
        depth: 2,
        startPct: 17,
        widthPct: 8,
        startMs: 312,
        durationMs: 147,
        durationText: "147 ms",
        status: "ok",
        model: "cohere-rerank-v3",
        tokens: "12 → 4 docs",
        cost: "$0.00020",
        input: "query + 12 candidate chunks (avg 310 tokens each)",
        output: "Top 4 chunks retained (cutoff score >= 0.82)",
        metadata: {
          provider: "cohere",
          model: "rerank-english-v3.0",
          top_n: "4",
        },
        costBreakdown: [["1 search unit ($2.00 / 1k searches)", "$0.00020"]],
      },
      {
        id: "s5",
        name: "fetch_user_context",
        kind: "error",
        kindLabel: "ERROR",
        depth: 1,
        startPct: 9,
        widthPct: 6,
        startMs: 165,
        durationMs: 110,
        durationText: "error",
        status: "error",
        model: "redis-profile",
        tokens: "—",
        cost: "$0.00000",
        input: JSON.stringify({ user_id: "usr_91f2a", timeout_ms: 100 }, null, 2),
        output:
          "TimeoutError: Redis connection pool exhausted after 100ms\n  at fetch_user_context (app/context.py:42)\n  → automatically retried by tenacity (attempt 2/3)",
        metadata: {
          "error.type": "TimeoutError",
          "retry.attempt": "1",
          "retry.scheduled": "true (+18ms backoff)",
          "upstream.host": "redis.internal:6379",
        },
        costBreakdown: [["Internal service call (failed)", "$0.00000"]],
      },
      {
        id: "s6",
        name: "fetch_user_context (retry)",
        kind: "retry",
        kindLabel: "RETRY",
        depth: 1,
        startPct: 16,
        widthPct: 5,
        startMs: 294,
        durationMs: 92,
        durationText: "92 ms",
        status: "ok",
        model: "redis-profile",
        tokens: "—",
        cost: "$0.00000",
        input: JSON.stringify({ user_id: "usr_91f2a", attempt: 2 }, null, 2),
        output: JSON.stringify({ plan: "self-hosted", sdk: "python", org_role: "admin" }, null, 2),
        metadata: {
          "retry.attempt": "2",
          recovered_from: "s5 (fetch_user_context)",
          "cache.hit": "true",
        },
        costBreakdown: [["Internal retry call (succeeded)", "$0.00000"]],
      },
      {
        id: "s7",
        name: "build_prompt",
        kind: "root",
        kindLabel: "PROMPT",
        depth: 1,
        startPct: 25,
        widthPct: 4,
        startMs: 460,
        durationMs: 71,
        durationText: "71 ms",
        status: "ok",
        model: "template-v3",
        tokens: "1,420 tok",
        cost: "$0.00000",
        input: "4 reranked docs + user_context + system_prompt (docs_qa_v3)",
        output: "Assembled 3 chat messages (1,420 prompt tokens, within 8k budget)",
        metadata: {
          "prompt.template": "docs_qa_v3",
          "prompt.tokens": "1420",
          "context.chunks": "4",
        },
        costBreakdown: [["Local prompt rendering", "$0.00000"]],
      },
      {
        id: "s8",
        name: "gpt-4o",
        kind: "llm",
        kindLabel: "LLM",
        depth: 1,
        startPct: 30,
        widthPct: 68,
        startMs: 552,
        durationMs: 1250,
        durationText: "1.25 s",
        status: "ok",
        isSlowest: true,
        model: "gpt-4o",
        tokens: "1,420 / 480",
        cost: "$0.00389",
        input:
          "[system] Answer using only the verified Anvil documentation below. Cite section paths.\n[user] How do I rotate my Anvil API key without dropping traces?\n[context] 4 chunks attached (docs/auth#key-rotation, docs/sdk#buffering...)",
        output:
          "Create a secondary key under Settings → API Keys, deploy your service with the new ANVIL_API_KEY, and revoke the previous key once the SDK's async buffer finishes draining (default flush interval: 5s). No in-flight spans are dropped.",
        metadata: {
          provider: "openai",
          model: "gpt-4o-2024-08-06",
          temperature: "0.1",
          ttft_ms: "318 ms",
          finish_reason: "stop",
        },
        costBreakdown: [
          ["Prompt tokens: 1,420 @ $2.50 / 1M", "$0.00355"],
          ["Completion tokens: 480 @ $10.00 / 1M", "$0.00480 × cached 0.07"],
          ["Net span cost (prompt cache hit)", "$0.00389"],
        ],
      },
    ],
  },
  {
    id: "4c91b0e7",
    name: "support_agent_refund",
    status: "ok",
    totalMs: 2610,
    durationLabel: "2.61 s",
    costLabel: "$0.0118",
    tokensLabel: "4.2k tok",
    ticks: ["0", "520ms", "1.0s", "1.6s", "2.1s", "2.6s"],
    defaultSpanId: "t2_s6",
    spans: [
      {
        id: "t2_s1",
        name: "support_agent_refund",
        kind: "root",
        kindLabel: "ROOT",
        depth: 0,
        startPct: 0,
        widthPct: 100,
        startMs: 0,
        durationMs: 2610,
        durationText: "2.61 s",
        status: "ok",
        model: "agent",
        tokens: "4,210 total",
        cost: "$0.01180",
        input: JSON.stringify({ ticket_id: "tkt_4901", request: "Charged twice on invoice #9914" }, null, 2),
        output: JSON.stringify({ action: "refund_issued", refund_id: "re_3Q8x9L", amount_usd: 49.0 }, null, 2),
        metadata: { "trace.id": "4c91b0e7", "agent.steps": "2", "user.tier": "pro" },
        costBreakdown: [
          ["gpt-4o (plan_tools)", "$0.00410"],
          ["gpt-4o (compose_reply)", "$0.00770"],
          ["Total trace cost", "$0.01180"],
        ],
      },
      {
        id: "t2_s2",
        name: "policy_retrieval",
        kind: "retrieval",
        kindLabel: "RETRIEVAL",
        depth: 1,
        startPct: 2,
        widthPct: 9,
        startMs: 52,
        durationMs: 235,
        durationText: "235 ms",
        status: "ok",
        model: "pgvector",
        tokens: "5 policies",
        cost: "$0.00000",
        input: "duplicate charge refund eligibility window",
        output: "Matched policy: AUTO_REFUND_DUPLICATE_UNDER_100USD",
        metadata: { "docs.returned": "5", "db.system": "pgvector" },
        costBreakdown: [["Self-hosted vector lookup", "$0.00000"]],
      },
      {
        id: "t2_s3",
        name: "gpt-4o (plan_tools)",
        kind: "llm",
        kindLabel: "LLM",
        depth: 1,
        startPct: 12,
        widthPct: 27,
        startMs: 313,
        durationMs: 705,
        durationText: "705 ms",
        status: "ok",
        model: "gpt-4o",
        tokens: "1,640 / 118",
        cost: "$0.00410",
        input: "Ticket #4901 + refund policy context + 3 tool schemas",
        output: 'tool_call: stripe.lookup_charge(invoice="9914")',
        metadata: { provider: "openai", finish_reason: "tool_calls", temperature: "0" },
        costBreakdown: [
          ["Prompt: 1,640 tok", "$0.00292"],
          ["Completion: 118 tok", "$0.00118"],
        ],
      },
      {
        id: "t2_s4",
        name: "stripe.lookup_charge",
        kind: "retry",
        kindLabel: "TOOL",
        depth: 2,
        startPct: 40,
        widthPct: 11,
        startMs: 1044,
        durationMs: 288,
        durationText: "288 ms",
        status: "ok",
        model: "stripe-api",
        tokens: "—",
        cost: "$0.00000",
        input: JSON.stringify({ invoice: "9914" }, null, 2),
        output: JSON.stringify({ duplicate_detected: true, charges: ["ch_1a", "ch_1b"], amount: 4900 }, null, 2),
        metadata: { "http.status": "200", "tool.name": "stripe.lookup_charge" },
        costBreakdown: [["External tool call", "$0.00000"]],
      },
      {
        id: "t2_s5",
        name: "stripe.create_refund",
        kind: "retry",
        kindLabel: "TOOL",
        depth: 2,
        startPct: 52,
        widthPct: 10,
        startMs: 1357,
        durationMs: 262,
        durationText: "262 ms",
        status: "ok",
        model: "stripe-api",
        tokens: "—",
        cost: "$0.00000",
        input: JSON.stringify({ charge: "ch_1b", reason: "duplicate" }, null, 2),
        output: JSON.stringify({ id: "re_3Q8x9L", status: "succeeded" }, null, 2),
        metadata: { "idempotency.key": "tkt_4901_dup", "http.status": "200" },
        costBreakdown: [["External tool call", "$0.00000"]],
      },
      {
        id: "t2_s6",
        name: "gpt-4o (compose_reply)",
        kind: "llm",
        kindLabel: "LLM",
        depth: 1,
        startPct: 63,
        widthPct: 36,
        startMs: 1644,
        durationMs: 942,
        durationText: "942 ms",
        status: "ok",
        isSlowest: true,
        model: "gpt-4o",
        tokens: "2,120 / 332",
        cost: "$0.00770",
        input: "Conversation history + Stripe refund receipt re_3Q8x9L ($49.00)",
        output:
          "We confirmed the duplicate $49.00 charge on invoice #9914 and issued refund re_3Q8x9L. Funds settle in 3–5 business days.",
        metadata: { provider: "openai", ttft_ms: "274 ms", finish_reason: "stop" },
        costBreakdown: [
          ["Prompt: 2,120 tok", "$0.00438"],
          ["Completion: 332 tok", "$0.00332"],
        ],
      },
    ],
  },
  {
    id: "e207d4a1",
    name: "sql_analyst_query",
    status: "error",
    totalMs: 940,
    durationLabel: "940 ms",
    costLabel: "$0.0023",
    tokensLabel: "1.1k tok",
    ticks: ["0", "190ms", "380ms", "560ms", "750ms", "940ms"],
    defaultSpanId: "t3_s4",
    spans: [
      {
        id: "t3_s1",
        name: "sql_analyst_query",
        kind: "root",
        kindLabel: "ROOT",
        depth: 0,
        startPct: 0,
        widthPct: 100,
        startMs: 0,
        durationMs: 940,
        durationText: "940 ms",
        status: "error",
        model: "pipeline",
        tokens: "1,110 total",
        cost: "$0.00230",
        input: JSON.stringify({ question: "Clear test orders from staging_orders and show revenue" }, null, 2),
        output: "Blocked by sql_guardrail_check: mutating statement (DELETE) rejected in read-only analyst mode.",
        metadata: { "trace.id": "e207d4a1", "guardrail.status": "blocked" },
        costBreakdown: [["claude-3.5-sonnet", "$0.00230"]],
      },
      {
        id: "t3_s2",
        name: "schema_retrieval",
        kind: "retrieval",
        kindLabel: "RETRIEVAL",
        depth: 1,
        startPct: 2,
        widthPct: 18,
        startMs: 18,
        durationMs: 169,
        durationText: "169 ms",
        status: "ok",
        model: "schema-index",
        tokens: "6 tables",
        cost: "$0.00000",
        input: "Relevant tables for orders and revenue",
        output: "orders, staging_orders, line_items, invoices",
        metadata: { "tables.matched": "4" },
        costBreakdown: [["Local schema cache", "$0.00000"]],
      },
      {
        id: "t3_s3",
        name: "claude-3.5-sonnet",
        kind: "llm",
        kindLabel: "LLM",
        depth: 1,
        startPct: 22,
        widthPct: 62,
        startMs: 206,
        durationMs: 583,
        durationText: "583 ms",
        status: "ok",
        isSlowest: true,
        model: "claude-3-5-sonnet",
        tokens: "890 / 220",
        cost: "$0.00230",
        input: "Generate SQL to answer user request using attached schema.",
        output: "DELETE FROM staging_orders WHERE is_test = true;\nSELECT SUM(total_cents)/100.0 FROM orders;",
        metadata: { provider: "anthropic", ttft_ms: "210 ms", finish_reason: "end_turn" },
        costBreakdown: [
          ["Prompt: 890 tok", "$0.00110"],
          ["Completion: 220 tok", "$0.00120"],
        ],
      },
      {
        id: "t3_s4",
        name: "sql_guardrail_check",
        kind: "error",
        kindLabel: "ERROR",
        depth: 1,
        startPct: 85,
        widthPct: 13,
        startMs: 799,
        durationMs: 122,
        durationText: "error",
        status: "error",
        model: "sqlglot-ast",
        tokens: "—",
        cost: "$0.00000",
        input: "DELETE FROM staging_orders WHERE is_test = true;",
        output:
          "GuardrailViolation: Disallowed AST node `exp.Delete` detected.\nOnly read-only SELECT statements are permitted on analyst role.",
        metadata: { "error.type": "GuardrailViolation", "rule.id": "READ_ONLY_SQL" },
        costBreakdown: [["Local AST check", "$0.00000"]],
      },
    ],
  },
];

function spanMatches(span: DemoSpan, filter: FilterKind, query: string): boolean {
  if (filter !== "all") {
    if (filter === "error" && span.status !== "error" && span.kind !== "error") return false;
    if (filter === "llm" && span.kind !== "llm") return false;
    if (filter === "retrieval" && span.kind !== "retrieval" && span.kind !== "embedding") return false;
  }
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const hay = `${span.name} ${span.model} ${span.kindLabel} ${span.input} ${span.output}`.toLowerCase();
  return hay.includes(q);
}

export function HeroWaterfall() {
  const [traceIdx, setTraceIdx] = useState(0);
  const [selectedSpanId, setSelectedSpanId] = useState(TRACES[0].defaultSpanId);
  const [filter, setFilter] = useState<FilterKind>("all");
  const [search, setSearch] = useState("");
  const [insTab, setInsTab] = useState<InspectorTab>("io");
  const [replayKey, setReplayKey] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);

  const trace = TRACES[traceIdx] ?? TRACES[0];

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const activeTag = document.activeElement?.tagName;
      if (e.key === "/" && activeTag !== "INPUT" && activeTag !== "TEXTAREA") {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (e.key === "Escape" && document.activeElement === searchRef.current) {
        setSearch("");
        setFilter("all");
        searchRef.current?.blur();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const matchedSpans = useMemo(
    () => trace.spans.filter((s) => spanMatches(s, filter, search)),
    [trace, filter, search],
  );

  const selectedSpan = useMemo(() => {
    const exact = trace.spans.find((s) => s.id === selectedSpanId);
    if (exact && (matchedSpans.length === 0 || matchedSpans.some((s) => s.id === exact.id))) {
      return exact;
    }
    return matchedSpans[0] ?? trace.spans[0];
  }, [trace, selectedSpanId, matchedSpans]);

  const slowestSpan = useMemo(
    () => trace.spans.find((s) => s.isSlowest) ?? trace.spans[trace.spans.length - 1],
    [trace],
  );

  const proportionGroups = useMemo(() => {
    const childSpans = trace.spans.filter((s) => s.depth > 0);
    const groups: { key: SpanKind; label: string; color: string; ms: number }[] = [
      { key: "llm", label: "LLM", color: SPAN_COLOR.llm, ms: 0 },
      { key: "retrieval", label: "Retrieval", color: SPAN_COLOR.retrieval, ms: 0 },
      { key: "embedding", label: "Embed", color: SPAN_COLOR.embedding, ms: 0 },
      { key: "retry", label: "Tool/Retry", color: SPAN_COLOR.retry, ms: 0 },
      { key: "error", label: "Error", color: SPAN_COLOR.error, ms: 0 },
      { key: "root", label: "Prompt", color: SPAN_COLOR.root, ms: 0 },
    ];
    let sum = 0;
    for (const s of childSpans) {
      const g = groups.find((x) => x.key === s.kind) ?? groups[groups.length - 1];
      g.ms += s.durationMs;
      sum += s.durationMs;
    }
    return groups
      .filter((g) => g.ms > 0)
      .map((g) => ({
        ...g,
        pctExact: sum > 0 ? (g.ms / sum) * 100 : 0,
        pctRound: sum > 0 ? Math.round((g.ms / sum) * 100) : 0,
      }));
  }, [trace]);

  const isFiltering = filter !== "all" || search.trim().length > 0;
  const spanPct = ((selectedSpan.durationMs / trace.totalMs) * 100).toFixed(1);
  const spanEndMs = selectedSpan.startMs + selectedSpan.durationMs;

  function handleSelectTrace(idx: number) {
    setTraceIdx(idx);
    setSelectedSpanId(TRACES[idx].defaultSpanId);
    setFilter("all");
    setSearch("");
    setInsTab("io");
    setReplayKey((k) => k + 1);
  }

  return (
    <div id="workbench" className="min-w-0 overflow-hidden border border-[#E5E7EB] bg-white">
      {/* Top Trace Tabs + Live URL Pill (v1 layout on pure-white hairline system) */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E5E7EB] bg-[#F4F4F6] px-4 py-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5" role="tablist" aria-label="Sample traces">
          {TRACES.map((t, idx) => {
            const active = idx === traceIdx;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => handleSelectTrace(idx)}
                className={clsx(
                  "inline-flex items-center gap-2 border px-2.5 py-1.5 font-mono text-[11.5px] transition-colors",
                  active
                    ? "border-[#D1D5DB] bg-white font-medium text-[#0B1015]"
                    : "border-transparent bg-transparent text-[#595D60] hover:bg-white/60 hover:text-[#0B1015]",
                )}
              >
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ backgroundColor: t.status === "error" ? SPAN_COLOR.error : "#039855" }}
                  aria-hidden="true"
                />
                <span>{t.name}</span>
                <span className="hidden text-[11px] text-[#6B7280] sm:inline">#{t.id}</span>
              </button>
            );
          })}
        </div>

        <div className="hidden items-center gap-2 border border-[#E5E7EB] bg-white px-2.5 py-1 font-mono text-[11px] text-[#595D60] md:inline-flex">
          <span className="h-1.5 w-1.5 rounded-full bg-[#039855]" aria-hidden="true" />
          <span>anvil.local/traces/{trace.id}</span>
        </div>
      </div>

      {/* Trace Summary + Search + Filter + Slowest + Replay Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E5E7EB] bg-white px-4 py-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2.5">
          <span className="font-mono text-[13.5px] font-semibold text-[#0B1015]">{trace.name}</span>
          <span
            className={clsx(
              "inline-flex items-center px-2 py-0.5 font-mono text-[10.5px] font-semibold uppercase tracking-wider",
              trace.status === "error"
                ? "bg-[#FEF2F2] text-[#D92D20]"
                : "bg-[#ECFDF5] text-[#039855]",
            )}
          >
            {trace.status}
          </span>
          <div className="inline-flex items-center gap-2 font-mono text-[11.5px] tabular-nums text-[#595D60]">
            <span>{trace.durationLabel}</span>
            <span className="text-[#D1D5DB]">·</span>
            <span>{trace.costLabel}</span>
            <span className="text-[#D1D5DB]">·</span>
            <span>{trace.tokensLabel}</span>
          </div>
        </div>

        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <label className="relative inline-flex items-center">
            <span className="sr-only">Filter spans</span>
            <input
              ref={searchRef}
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search spans, models..."
              autoComplete="off"
              className="w-[175px] border border-[#E5E7EB] bg-[#F4F4F6] py-1 pl-2.5 pr-7 font-mono text-[11px] text-[#0B1015] placeholder:text-[#6B7280] transition-colors focus:border-[#3B76FF] focus:bg-white focus:outline-none sm:w-[205px]"
            />
            <kbd className="pointer-events-none absolute right-2 border border-[#E5E7EB] bg-white px-1 font-mono text-[10px] text-[#6B7280]">
              /
            </kbd>
          </label>

          <div
            className="inline-flex overflow-hidden border border-[#E5E7EB] bg-[#F4F4F6]"
            role="group"
            aria-label="Filter spans by kind"
          >
            {(
              [
                ["all", "All"],
                ["llm", "LLM"],
                ["retrieval", "Retrieval"],
                ["error", "Errors"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setFilter(key)}
                className={clsx(
                  "border-r border-[#E5E7EB] px-2.5 py-1 font-mono text-[11px] transition-colors last:border-r-0",
                  filter === key
                    ? "bg-[#0B1015] text-white"
                    : "bg-transparent text-[#595D60] hover:bg-white hover:text-[#0B1015]",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => {
              setFilter("all");
              setSearch("");
              setSelectedSpanId(slowestSpan.id);
              setInsTab("io");
            }}
            className="inline-flex items-center border border-[#3B76FF]/35 bg-[#EEF4FF] px-2.5 py-1 font-mono text-[11px] font-medium text-[#3B76FF] transition-colors hover:bg-[#3B76FF] hover:text-white"
            title="Jump to slowest span"
          >
            Slowest: {slowestSpan.name}
          </button>

          <button
            type="button"
            onClick={() => setReplayKey((k) => k + 1)}
            className="inline-flex items-center gap-1 border border-[#E5E7EB] bg-white px-2.5 py-1 font-mono text-[11px] text-[#595D60] transition-colors hover:border-[#0B1015] hover:text-[#0B1015]"
            title="Replay trace timeline"
          >
            ▶ Replay
          </button>
        </div>
      </div>

      {/* Split Body: Left Waterfall Table + Proportion Footer | Right Span Inspector */}
      <div className="grid min-w-0 grid-cols-1 divide-y divide-[#E5E7EB] lg:grid-cols-[minmax(0,1.48fr)_minmax(320px,1fr)] lg:divide-x lg:divide-y-0">
        {/* Left: Waterfall Pane */}
        <div className="flex min-w-0 flex-col bg-white">
          <div className="flex-1 overflow-x-auto">
            <div className="min-w-[600px]">
              {/* Waterfall Header Row */}
              <div
                className="grid h-8 grid-cols-[248px_minmax(260px,1fr)_74px] items-center border-b border-[#E5E7EB] bg-[#F4F4F6] font-mono text-[10.5px] uppercase tracking-wider text-[#595D60]"
                aria-hidden="true"
              >
                <div className="px-3.5">
                  {isFiltering
                    ? `${matchedSpans.length} / ${trace.spans.length} SPANS`
                    : `${trace.spans.length} SPANS`}
                </div>
                <div
                  className="flex h-full items-center justify-between border-x border-[#E5E7EB] px-2"
                  style={{
                    backgroundImage: "linear-gradient(to right, #E5E7EB 1px, transparent 1px)",
                    backgroundSize: "20% 100%",
                  }}
                >
                  {trace.ticks.map((tick) => (
                    <span key={tick} className="whitespace-nowrap text-[10px] text-[#6B7280]">
                      {tick}
                    </span>
                  ))}
                </div>
                <div className="px-3 text-right">DURATION</div>
              </div>

              {/* Waterfall Rows */}
              <div role="listbox" aria-label="Trace spans" className="flex flex-col">
                {matchedSpans.length === 0 ? (
                  <div className="px-5 py-10 text-center font-mono text-[12px] text-[#6B7280]">
                    No spans match the current filter. Press Esc or click &quot;All&quot; to reset.
                  </div>
                ) : (
                  trace.spans.map((span, idx) => {
                    const isMatch = spanMatches(span, filter, search);
                    const isSelected = span.id === selectedSpan.id;
                    const color = SPAN_COLOR[span.kind];
                    const branch = span.depth === 2 ? "└" : span.depth === 1 ? "├" : "";
                    return (
                      <button
                        key={`${replayKey}-${span.id}`}
                        type="button"
                        role="option"
                        aria-selected={isSelected}
                        onClick={() => setSelectedSpanId(span.id)}
                        className={clsx(
                          "relative grid min-h-[41px] w-full grid-cols-[248px_minmax(260px,1fr)_74px] items-center border-b border-[#F3F4F6] text-left transition-colors",
                          isSelected ? "bg-[#EEF4FF]/70" : "hover:bg-[#F4F4F6]/60",
                          !isMatch && "opacity-30",
                        )}
                      >
                        {isSelected && (
                          <span
                            className="absolute inset-y-0 left-0 w-[3px] bg-[#3B76FF]"
                            aria-hidden="true"
                          />
                        )}

                        {/* Label Column with Tree Connectors */}
                        <div
                          className={clsx(
                            "flex min-w-0 items-center gap-1.5 pr-2.5 font-mono text-[11.5px]",
                            span.depth === 0 && "pl-3.5",
                            span.depth === 1 && "pl-5",
                            span.depth === 2 && "pl-8",
                          )}
                        >
                          {branch && (
                            <span className="shrink-0 select-none text-[11px] text-[#CBD5E1]" aria-hidden="true">
                              {branch}
                            </span>
                          )}
                          <span
                            className="h-[7px] w-[7px] shrink-0 rounded-[1.5px]"
                            style={{ backgroundColor: color }}
                            aria-hidden="true"
                          />
                          <span
                            className={clsx(
                              "truncate",
                              span.status === "error"
                                ? "font-medium text-[#D92D20]"
                                : "text-[#0B1015]",
                            )}
                            title={span.name}
                          >
                            {span.name}
                          </span>
                          {span.isSlowest && (
                            <span className="ml-auto shrink-0 bg-[#EEF4FF] px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-[#3B76FF]">
                              slowest
                            </span>
                          )}
                        </div>

                        {/* Timeline Bar Track */}
                        <div
                          className="relative flex h-[41px] items-center border-x border-[#E5E7EB]"
                          style={{
                            backgroundImage: "linear-gradient(to right, #F3F4F6 1px, transparent 1px)",
                            backgroundSize: "20% 100%",
                          }}
                        >
                          <span
                            className={clsx(
                              "hero-bar absolute rounded-[2px]",
                              span.depth === 0 ? "h-[7px] opacity-30" : span.isSlowest ? "h-[16px]" : "h-[14px]",
                            )}
                            style={{
                              left: `${span.startPct}%`,
                              width: `${Math.max(span.widthPct, 2)}%`,
                              backgroundColor: color,
                              outline: span.isSlowest ? "1.5px solid #3B76FF" : undefined,
                              outlineOffset: span.isSlowest ? "2px" : undefined,
                              animationDelay: `${idx * 55}ms`,
                            }}
                          />
                        </div>

                        {/* Duration Column */}
                        <div
                          className={clsx(
                            "px-3 text-right font-mono text-[11.5px] tabular-nums whitespace-nowrap",
                            span.status === "error"
                              ? "font-semibold text-[#D92D20]"
                              : span.isSlowest
                                ? "font-semibold text-[#3B76FF]"
                                : "text-[#595D60]",
                          )}
                        >
                          {span.durationText}
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          </div>

          {/* Latency Proportion Bar + Breakdown Legend (v1 signature footer) */}
          <div className="flex flex-col gap-2 border-t border-[#E5E7EB] bg-[#F4F4F6] px-4 py-2.5">
            <div className="flex h-1.5 gap-0.5 overflow-hidden bg-[#E5E7EB]" aria-hidden="true">
              {proportionGroups.map((g) => (
                <div
                  key={g.key}
                  className="h-full transition-all duration-300"
                  style={{ width: `${g.pctExact.toFixed(1)}%`, backgroundColor: g.color }}
                />
              ))}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] text-[#595D60]">
              <div className="flex flex-wrap items-center gap-3.5">
                {proportionGroups.map((g) => (
                  <span key={g.key} className="inline-flex items-center gap-1.5">
                    <span
                      className="h-[7px] w-[7px] rounded-[1.5px]"
                      style={{ backgroundColor: g.color }}
                      aria-hidden="true"
                    />
                    <span>
                      {g.label} {g.pctRound}%
                    </span>
                  </span>
                ))}
              </div>
              <span className="text-[#6B7280]">Click any span to inspect I/O &amp; cost</span>
            </div>
          </div>
        </div>

        {/* Right: Live Span Inspector (v1 structure on crisp pure-white system) */}
        <aside className="flex min-w-0 flex-col bg-white" aria-label="Selected span details">
          <div className="border-b border-[#E5E7EB] px-4 py-3.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="m-0 break-all font-mono text-[13.5px] font-semibold text-[#0B1015]">
                {selectedSpan.name}
              </h3>
              <span
                className="shrink-0 border border-[#E5E7EB] bg-[#F4F4F6] px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider"
                style={{ color: SPAN_COLOR[selectedSpan.kind] }}
              >
                {selectedSpan.kindLabel}
              </span>
            </div>
            <p className="mt-1.5 font-mono text-[11px] tabular-nums text-[#6B7280]">
              +{selectedSpan.startMs.toLocaleString()} ms → {spanEndMs.toLocaleString()} ms · {spanPct}% of trace
            </p>
          </div>

          {/* 3-Column KPI Strip */}
          <div className="grid grid-cols-3 divide-x divide-[#E5E7EB] border-b border-[#E5E7EB] bg-white">
            <div className="min-w-0 px-3.5 py-2.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">
                Model / Target
              </div>
              <div className="mt-1 truncate font-mono text-[12px] font-medium text-[#0B1015]">
                {selectedSpan.model}
              </div>
            </div>
            <div className="min-w-0 px-3.5 py-2.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">
                Tokens
              </div>
              <div className="mt-1 truncate font-mono text-[12px] font-medium tabular-nums text-[#0B1015]">
                {selectedSpan.tokens}
              </div>
            </div>
            <div className="min-w-0 px-3.5 py-2.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">
                Span Cost
              </div>
              <div className="mt-1 truncate font-mono text-[12px] font-medium tabular-nums text-[#0B1015]">
                {selectedSpan.cost}
              </div>
            </div>
          </div>

          {/* Inspector Tabs */}
          <div className="flex border-b border-[#E5E7EB] bg-white px-3" role="tablist" aria-label="Span inspector view">
            {(
              [
                ["io", "Input / Output"],
                ["meta", "Metadata"],
                ["cost", "Cost"],
              ] as const
            ).map(([tab, label]) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={insTab === tab}
                onClick={() => setInsTab(tab)}
                className={clsx(
                  "border-b-2 px-3 py-2 font-mono text-[11.5px] transition-colors",
                  insTab === tab
                    ? "border-[#3B76FF] font-medium text-[#0B1015]"
                    : "border-transparent text-[#595D60] hover:text-[#0B1015]",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Inspector Body */}
          <div className="flex min-w-0 flex-1 flex-col gap-3.5 p-4 font-mono text-[11.5px] leading-relaxed">
            {insTab === "io" && (
              <>
                <div className="min-w-0">
                  <div className="mb-1.5 flex items-center justify-between text-[10px] uppercase tracking-wider text-[#6B7280]">
                    <span>Input</span>
                    <span className="tabular-nums">{selectedSpan.durationText}</span>
                  </div>
                  <pre className="max-h-[145px] overflow-auto whitespace-pre-wrap break-words border border-[#E5E7EB] bg-[#F4F4F6]/60 p-3 text-[#0B1015]">
                    {selectedSpan.input}
                  </pre>
                </div>
                <div className="min-w-0">
                  <div className="mb-1.5 flex items-center justify-between text-[10px] uppercase tracking-wider text-[#6B7280]">
                    <span>{selectedSpan.status === "error" ? "Exception & Recovery" : "Output"}</span>
                    <span>{selectedSpan.status.toUpperCase()}</span>
                  </div>
                  <pre
                    className={clsx(
                      "max-h-[145px] overflow-auto whitespace-pre-wrap break-words border p-3",
                      selectedSpan.status === "error"
                        ? "border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]"
                        : "border-[#E5E7EB] bg-[#F4F4F6]/60 text-[#0B1015]",
                    )}
                  >
                    {selectedSpan.output}
                  </pre>
                </div>
              </>
            )}

            {insTab === "meta" && (
              <div className="min-w-0">
                <div className="mb-1.5 flex items-center justify-between text-[10px] uppercase tracking-wider text-[#6B7280]">
                  <span>Span Attributes</span>
                  <span>{Object.keys(selectedSpan.metadata).length} keys</span>
                </div>
                <dl className="divide-y divide-[#E5E7EB] border border-[#E5E7EB] bg-white">
                  {Object.entries(selectedSpan.metadata).map(([k, v]) => (
                    <div key={k} className="flex items-center justify-between gap-3 px-3 py-2">
                      <dt className="text-[#595D60]">{k}</dt>
                      <dd className="truncate font-medium text-[#0B1015]">{v}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}

            {insTab === "cost" && (
              <div className="min-w-0">
                <div className="mb-1.5 flex items-center justify-between text-[10px] uppercase tracking-wider text-[#6B7280]">
                  <span>Cost Accounting</span>
                  <span>USD</span>
                </div>
                <dl className="divide-y divide-[#E5E7EB] border border-[#E5E7EB] bg-white">
                  {selectedSpan.costBreakdown.map(([k, v], i) => (
                    <div key={k} className="flex items-center justify-between gap-3 px-3 py-2">
                      <dt className="text-[#595D60]">{k}</dt>
                      <dd
                        className={clsx(
                          "shrink-0 tabular-nums",
                          i === selectedSpan.costBreakdown.length - 1
                            ? "font-semibold text-[#3B76FF]"
                            : "font-medium text-[#0B1015]",
                        )}
                      >
                        {v}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
