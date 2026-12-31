"use client";

import clsx from "clsx";
import { useMemo, useState } from "react";

type SpanType = "chain" | "embedding" | "retrieval" | "tool" | "llm";
type FilterKind = "all" | "llm" | "retrieval" | "error";
type InspectorTab = "io" | "meta" | "cost";

interface DemoSpan {
  id: string;
  name: string;
  type: SpanType;
  depth: number;
  left: number;
  width: number;
  duration: string;
  offsetRange: string;
  share: string;
  model: string;
  tokens: string;
  cost: string;
  status: "ok" | "error";
  hot?: boolean;
  input: string;
  output: string;
  metadata: Record<string, string>;
}

interface DemoTrace {
  id: string;
  shortId: string;
  name: string;
  status: "ok" | "error";
  duration: string;
  cost: string;
  tokens: string;
  ticks: [string, string, string, string, string];
  defaultSpanId: string;
  spans: DemoSpan[];
}

const DEMO_TRACES: DemoTrace[] = [
  {
    id: "8f3a1c92",
    shortId: "#8f3a1c92",
    name: "answer_question",
    status: "ok",
    duration: "1.84 s",
    cost: "$0.0041",
    tokens: "1.9k tok",
    ticks: ["0", "460ms", "920ms", "1.38s", "1.84s"],
    defaultSpanId: "gpt-4o",
    spans: [
      {
        id: "root",
        name: "answer_question",
        type: "chain",
        depth: 0,
        left: 0,
        width: 100,
        duration: "1.84 s",
        offsetRange: "+0 ms → 1,840 ms",
        share: "100% of trace",
        model: "pipeline",
        tokens: "1,900 total",
        cost: "$0.00410",
        status: "ok",
        input: "How do I rotate my Anvil API key without dropping traces?",
        output:
          "Create a second key in Project Settings, roll workers to the new key, then revoke the old key after the client buffer drains.",
        metadata: {
          route: "POST /v1/answer",
          env: "production",
          sdk: "anvil-sdk@0.4.2",
          retries: "1 recovered",
        },
      },
      {
        id: "embed",
        name: "embed_query",
        type: "embedding",
        depth: 1,
        left: 1,
        width: 7,
        duration: "128 ms",
        offsetRange: "+18 ms → 146 ms",
        share: "7.0% of trace",
        model: "text-embedding-3-small",
        tokens: "18 / 0",
        cost: "$0.00001",
        status: "ok",
        input: "How do I rotate my Anvil API key without dropping traces?",
        output: "vector[1536] · norm=1.000",
        metadata: {
          provider: "openai",
          dimensions: "1536",
          cache: "miss",
        },
      },
      {
        id: "vector",
        name: "vector_search",
        type: "retrieval",
        depth: 1,
        left: 9,
        width: 13,
        duration: "241 ms",
        offsetRange: "+165 ms → 406 ms",
        share: "13.1% of trace",
        model: "pgvector",
        tokens: "—",
        cost: "$0.00000",
        status: "ok",
        input: "top_k=12 · filter={namespace: 'docs'}",
        output: "12 chunks returned · top cosine=0.89 (docs/auth#key-rotation)",
        metadata: {
          index: "docs_hnsw_v3",
          top_k: "12",
          hits: "12",
        },
      },
      {
        id: "rerank",
        name: "rerank",
        type: "retrieval",
        depth: 2,
        left: 17,
        width: 8,
        duration: "147 ms",
        offsetRange: "+312 ms → 459 ms",
        share: "8.0% of trace",
        model: "bge-reranker-v2",
        tokens: "—",
        cost: "$0.00012",
        status: "ok",
        input: "12 candidate chunks",
        output: "Top 4 kept: docs/auth#key-rotation, docs/sdk#buffering",
        metadata: {
          kept: "4 / 12",
          threshold: "0.72",
        },
      },
      {
        id: "ctx-err",
        name: "fetch_user_context",
        type: "tool",
        depth: 1,
        left: 9,
        width: 6,
        duration: "110 ms",
        offsetRange: "+165 ms → 275 ms",
        share: "6.0% of trace",
        model: "profile-svc",
        tokens: "—",
        cost: "$0.00000",
        status: "error",
        input: "GET /internal/users/usr_91f2/plan",
        output: "HTTP 503 Service Unavailable (upstream reset)",
        metadata: {
          attempt: "1 of 2",
          error_code: "UPSTREAM_503",
          recovered: "yes (see retry)",
        },
      },
      {
        id: "ctx-retry",
        name: "fetch_user_context (retry)",
        type: "tool",
        depth: 1,
        left: 16,
        width: 5,
        duration: "92 ms",
        offsetRange: "+295 ms → 387 ms",
        share: "5.0% of trace",
        model: "profile-svc",
        tokens: "—",
        cost: "$0.00000",
        status: "ok",
        input: "GET /internal/users/usr_91f2/plan (retry #1)",
        output: '{"plan":"self-hosted","region":"us-east"}',
        metadata: {
          attempt: "2 of 2",
          backoff_ms: "20",
          status: "200 OK",
        },
      },
      {
        id: "prompt",
        name: "build_prompt",
        type: "chain",
        depth: 1,
        left: 25,
        width: 4,
        duration: "71 ms",
        offsetRange: "+460 ms → 531 ms",
        share: "3.9% of trace",
        model: "template:rag_v4",
        tokens: "1,420 prompt",
        cost: "$0.00000",
        status: "ok",
        input: "4 verified chunks + user context + citation policy",
        output: "Compiled 1,420-token system+user message",
        metadata: {
          template: "rag_answer_v4",
          pii_redacted: "0 fields",
        },
      },
      {
        id: "gpt-4o",
        name: "gpt-4o",
        type: "llm",
        depth: 1,
        left: 30,
        width: 68,
        duration: "1.25 s",
        offsetRange: "+552 ms → 1,802 ms",
        share: "67.9% of trace",
        model: "gpt-4o-2024-11-20",
        tokens: "1,420 / 480",
        cost: "$0.00397",
        status: "ok",
        hot: true,
        input:
          "[system] Answer using only verified Anvil docs. Cite section paths.\n[user] How do I rotate my Anvil API key without dropping traces?\n[context] 4 chunks (docs/auth#key-rotation, docs/sdk#buffering...)",
        output:
          "Generate a replacement key under Project Settings → API Keys, deploy it to your app, and keep both keys active until the SDK ring buffer flushes (typically < 30s). Then revoke the old key.",
        metadata: {
          provider: "openai",
          ttft: "284 ms",
          finish_reason: "stop",
          eval_score: "groundedness 1.00",
        },
      },
    ],
  },
  {
    id: "4c91b0e7",
    shortId: "#4c91b0e7",
    name: "support_agent_refund",
    status: "ok",
    duration: "1.12 s",
    cost: "$0.0024",
    tokens: "1.2k tok",
    ticks: ["0", "280ms", "560ms", "840ms", "1.12s"],
    defaultSpanId: "claude-sonnet",
    spans: [
      {
        id: "r-root",
        name: "support_agent_refund",
        type: "chain",
        depth: 0,
        left: 0,
        width: 100,
        duration: "1.12 s",
        offsetRange: "+0 ms → 1,120 ms",
        share: "100% of trace",
        model: "agent",
        tokens: "1,210 total",
        cost: "$0.00240",
        status: "ok",
        input: "Order #88412 arrived damaged — can I get a refund?",
        output: "Approved instant refund of $48.00 to original card; confirmation sent.",
        metadata: {
          route: "POST /v1/support/triage",
          policy: "refund_v2",
          ci_gate: "pass (0.96)",
        },
      },
      {
        id: "order-lookup",
        name: "lookup_order",
        type: "tool",
        depth: 1,
        left: 3,
        width: 18,
        duration: "204 ms",
        offsetRange: "+34 ms → 238 ms",
        share: "18.2% of trace",
        model: "orders-api",
        tokens: "—",
        cost: "$0.00000",
        status: "ok",
        input: "order_id='88412'",
        output: '{"status":"delivered","amount":48.00,"days_since":2}',
        metadata: {
          eligible: "true",
          window_days: "30",
        },
      },
      {
        id: "policy-rag",
        name: "fetch_refund_policy",
        type: "retrieval",
        depth: 1,
        left: 22,
        width: 15,
        duration: "168 ms",
        offsetRange: "+246 ms → 414 ms",
        share: "15.0% of trace",
        model: "pgvector",
        tokens: "—",
        cost: "$0.00000",
        status: "ok",
        input: "damaged item refund auto-approval cap",
        output: "Orders under $75 within 14 days qualify for instant refund.",
        metadata: {
          top_score: "0.93",
          chunks: "2",
        },
      },
      {
        id: "claude-sonnet",
        name: "claude-sonnet-4",
        type: "llm",
        depth: 1,
        left: 39,
        width: 59,
        duration: "662 ms",
        offsetRange: "+436 ms → 1,098 ms",
        share: "59.1% of trace",
        model: "claude-sonnet-4",
        tokens: "940 / 270",
        cost: "$0.00240",
        status: "ok",
        hot: true,
        input: "Order #88412 ($48, delivered 2d ago) + policy snippet → draft decision.",
        output:
          "Issue full refund ($48.00) via issue_refund(order_id='88412') and reply with 3–5 business day settlement notice.",
        metadata: {
          provider: "anthropic",
          ttft: "198 ms",
          tool_calls: "1 (issue_refund)",
        },
      },
    ],
  },
  {
    id: "e207d4a1",
    shortId: "#e207d4a1",
    name: "sql_analyst_query",
    status: "error",
    duration: "940 ms",
    cost: "$0.0018",
    tokens: "980 tok",
    ticks: ["0", "235ms", "470ms", "705ms", "940ms"],
    defaultSpanId: "sql-exec",
    spans: [
      {
        id: "s-root",
        name: "sql_analyst_query",
        type: "chain",
        depth: 0,
        left: 0,
        width: 100,
        duration: "940 ms",
        offsetRange: "+0 ms → 940 ms",
        share: "100% of trace",
        model: "agent",
        tokens: "980 total",
        cost: "$0.00180",
        status: "error",
        input: "Show MRR churn by cohort for Q4.",
        output: "Promoted to dataset `sql-regressions` after read-only guard blocked DDL.",
        metadata: {
          dataset_promoted: "sql-regressions#42",
          guardrail: "readonly_sql_v1",
        },
      },
      {
        id: "schema-fetch",
        name: "load_table_schema",
        type: "retrieval",
        depth: 1,
        left: 2,
        width: 14,
        duration: "132 ms",
        offsetRange: "+18 ms → 150 ms",
        share: "14.0% of trace",
        model: "catalog",
        tokens: "—",
        cost: "$0.00000",
        status: "ok",
        input: "tables=['subscriptions','invoices']",
        output: "2 DDL schemas (38 columns)",
        metadata: {
          cache: "hit",
        },
      },
      {
        id: "sql-llm",
        name: "gpt-4o-mini",
        type: "llm",
        depth: 1,
        left: 18,
        width: 58,
        duration: "545 ms",
        offsetRange: "+169 ms → 714 ms",
        share: "58.0% of trace",
        model: "gpt-4o-mini",
        tokens: "790 / 190",
        cost: "$0.00180",
        status: "ok",
        hot: true,
        input: "Generate read-only Postgres query for Q4 cohort churn.",
        output: "CREATE TEMP TABLE tmp_cohorts AS SELECT ...; SELECT * FROM tmp_cohorts;",
        metadata: {
          provider: "openai",
          finish_reason: "stop",
        },
      },
      {
        id: "sql-exec",
        name: "execute_readonly_sql",
        type: "tool",
        depth: 1,
        left: 78,
        width: 20,
        duration: "188 ms",
        offsetRange: "+733 ms → 921 ms",
        share: "20.0% of trace",
        model: "postgres-ro",
        tokens: "—",
        cost: "$0.00000",
        status: "error",
        input: "CREATE TEMP TABLE tmp_cohorts AS SELECT ...",
        output: "ERROR: cannot execute CREATE TABLE in a read-only transaction",
        metadata: {
          sqlstate: "25006",
          action: "promoted_to_dataset",
        },
      },
    ],
  },
];

const SPAN_HEX: Record<SpanType, string> = {
  llm: "#3B76FF",
  retrieval: "#0F766E",
  tool: "#B45309",
  embedding: "#4B5563",
  chain: "#9CA3AF",
};

const ERROR_HEX = "#DC2626";

const SPAN_BADGE: Record<SpanType, string> = {
  llm: "LLM",
  retrieval: "RET",
  tool: "TOOL",
  embedding: "EMB",
  chain: "ROOT",
};

export function HeroWaterfall() {
  const [traceId, setTraceId] = useState<string>(DEMO_TRACES[0].id);
  const [filter, setFilter] = useState<FilterKind>("all");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("io");
  const [selectedSpanId, setSelectedSpanId] = useState<string>(DEMO_TRACES[0].defaultSpanId);

  const trace = useMemo(
    () => DEMO_TRACES.find((t) => t.id === traceId) ?? DEMO_TRACES[0],
    [traceId],
  );

  const visibleSpans = useMemo(() => {
    if (filter === "all") return trace.spans;
    if (filter === "error") return trace.spans.filter((s) => s.status === "error");
    return trace.spans.filter((s) => s.type === filter);
  }, [trace, filter]);

  const selectedSpan = useMemo(
    () => trace.spans.find((s) => s.id === selectedSpanId) ?? trace.spans[0],
    [trace, selectedSpanId],
  );

  const slowestSpan = useMemo(
    () => trace.spans.find((s) => s.hot) ?? trace.spans[trace.spans.length - 1],
    [trace],
  );

  function handleSelectTrace(next: DemoTrace) {
    setTraceId(next.id);
    setFilter("all");
    setSelectedSpanId(next.defaultSpanId);
    setInspectorTab("io");
  }

  return (
    <div className="min-w-0 overflow-hidden rounded-lg border border-[#E5E7EB] bg-white">
      {/* Trace selector strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E7EB] bg-[#F4F4F6] px-3 py-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5" role="tablist" aria-label="Sample traces">
          {DEMO_TRACES.map((t) => {
            const active = t.id === trace.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => handleSelectTrace(t)}
                className={clsx(
                  "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 font-mono text-[11px] transition-colors",
                  active
                    ? "border-[#D1D5DB] bg-white font-medium text-[#0B1015]"
                    : "border-transparent bg-transparent text-[#595D60] hover:bg-white/70 hover:text-[#0B1015]",
                )}
              >
                <span
                  className={clsx(
                    "h-1.5 w-1.5 rounded-full",
                    t.status === "error" ? "bg-[#DC2626]" : "bg-[#059669]",
                  )}
                  aria-hidden="true"
                />
                <span>{t.name}</span>
                <span className="hidden text-[#6B7280] sm:inline">{t.shortId}</span>
              </button>
            );
          })}
        </div>
        <span className="hidden font-mono text-[11px] text-[#6B7280] md:inline">
          anvil.local/traces/{trace.id}
        </span>
      </div>

      {/* Trace summary & filters */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[#E5E7EB] bg-white px-4 py-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="font-mono text-[13px] font-semibold text-[#0B1015]">{trace.name}</span>
          <span
            className={clsx(
              "inline-flex items-center rounded px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase",
              trace.status === "error"
                ? "bg-[#FEF2F2] text-[#DC2626]"
                : "bg-[#ECFDF5] text-[#047857]",
            )}
          >
            {trace.status}
          </span>
          <span className="font-mono text-[11px] tabular-nums text-[#595D60]">
            {trace.duration} · {trace.cost} · {trace.tokens}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1">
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
                "rounded-md border px-2 py-1 font-mono text-[11px] transition-colors",
                filter === key
                  ? "border-[#0B1015] bg-[#0B1015] text-white"
                  : "border-[#E5E7EB] bg-white text-[#595D60] hover:bg-[#F4F4F6] hover:text-[#0B1015]",
              )}
            >
              {label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => {
              setFilter("all");
              setSelectedSpanId(slowestSpan.id);
              setInspectorTab("io");
            }}
            className="rounded-md border border-[#BFDBFE] bg-[#EEF4FF] px-2 py-1 font-mono text-[11px] font-medium text-[#2563EB] transition-colors hover:bg-[#DBEAFE]"
          >
            Slowest: {slowestSpan.name}
          </button>
        </div>
      </div>

      {/* Main split workbench: Waterfall + Live Span Inspector */}
      <div className="grid min-w-0 grid-cols-1 divide-y divide-[#E5E7EB] lg:grid-cols-[minmax(0,1.25fr)_minmax(0,0.95fr)] lg:divide-x lg:divide-y-0">
        {/* Waterfall list */}
        <div className="min-w-0 bg-white">
          <div
            className="grid grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)_64px] items-center border-b border-[#E5E7EB] bg-[#FAFAFB] px-3 py-1.5 font-mono text-[10px] uppercase tracking-wider text-[#6B7280]"
            aria-hidden="true"
          >
            <span>{visibleSpans.length} spans</span>
            <div className="flex justify-between px-1">
              {trace.ticks.map((tick, idx) => (
                <span key={tick} className={idx % 2 === 1 ? "hidden sm:inline" : ""}>
                  {tick}
                </span>
              ))}
            </div>
            <span className="text-right">Time</span>
          </div>

          <div role="listbox" aria-label="Trace spans" className="divide-y divide-[#F3F4F6]">
            {visibleSpans.length === 0 ? (
              <div className="px-4 py-8 text-center font-mono text-[12px] text-[#6B7280]">
                No spans match this filter.
              </div>
            ) : (
              visibleSpans.map((s) => {
                const isSelected = s.id === selectedSpan.id;
                const barColor = s.status === "error" ? ERROR_HEX : SPAN_HEX[s.type];
                return (
                  <button
                    key={s.id}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    onClick={() => setSelectedSpanId(s.id)}
                    className={clsx(
                      "grid w-full min-w-0 grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)_64px] items-center gap-2 px-3 py-2 text-left transition-colors",
                      isSelected ? "bg-[#EEF4FF]" : "hover:bg-[#F9FAFB]",
                    )}
                  >
                    <div
                      className="flex min-w-0 items-center gap-1.5"
                      style={{ paddingLeft: s.depth * 10 }}
                    >
                      <span
                        className="h-2 w-2 shrink-0 rounded-[2px]"
                        style={{ backgroundColor: barColor }}
                        aria-hidden="true"
                      />
                      <span
                        className={clsx(
                          "truncate font-mono text-[11.5px]",
                          s.status === "error"
                            ? "font-medium text-[#DC2626]"
                            : isSelected
                              ? "font-semibold text-[#0B1015]"
                              : "text-[#0B1015]",
                        )}
                        title={s.name}
                      >
                        {s.name}
                      </span>
                    </div>

                    <div className="relative h-2.5 min-w-0 rounded-[2px] bg-[#F4F4F6]">
                      <span
                        className="hero-bar absolute inset-y-0 rounded-[2px]"
                        style={{
                          left: `${s.left}%`,
                          width: `${Math.max(s.width, 3)}%`,
                          backgroundColor: barColor,
                          opacity: s.depth === 0 ? 0.25 : 1,
                        }}
                      />
                    </div>

                    <span
                      className={clsx(
                        "text-right font-mono text-[11px] tabular-nums",
                        s.status === "error"
                          ? "font-medium text-[#DC2626]"
                          : s.hot
                            ? "font-semibold text-[#3B76FF]"
                            : "text-[#595D60]",
                      )}
                    >
                      {s.status === "error" ? "error" : s.duration}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Live Span Inspector */}
        <div className="flex min-w-0 flex-col bg-[#FAFAFB]">
          <div className="flex items-start justify-between gap-2 border-b border-[#E5E7EB] bg-white px-4 py-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="truncate font-mono text-[13px] font-semibold text-[#0B1015]">
                  {selectedSpan.name}
                </span>
                <span className="rounded bg-[#F4F4F6] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[#595D60]">
                  {SPAN_BADGE[selectedSpan.type]}
                </span>
              </div>
              <p className="mt-1 font-mono text-[11px] text-[#6B7280]">
                {selectedSpan.offsetRange} · {selectedSpan.share}
              </p>
            </div>
            <span className="shrink-0 font-mono text-[12px] font-semibold tabular-nums text-[#0B1015]">
              {selectedSpan.duration}
            </span>
          </div>

          <div className="grid grid-cols-3 divide-x divide-[#E5E7EB] border-b border-[#E5E7EB] bg-white">
            <div className="min-w-0 px-3 py-2">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">Target</div>
              <div className="mt-0.5 truncate font-mono text-[11.5px] font-medium text-[#0B1015]">
                {selectedSpan.model}
              </div>
            </div>
            <div className="min-w-0 px-3 py-2">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">Tokens</div>
              <div className="mt-0.5 truncate font-mono text-[11.5px] font-medium tabular-nums text-[#0B1015]">
                {selectedSpan.tokens}
              </div>
            </div>
            <div className="min-w-0 px-3 py-2">
              <div className="font-mono text-[10px] uppercase tracking-wider text-[#6B7280]">Cost</div>
              <div className="mt-0.5 truncate font-mono text-[11.5px] font-medium tabular-nums text-[#0B1015]">
                {selectedSpan.cost}
              </div>
            </div>
          </div>

          <div className="flex border-b border-[#E5E7EB] bg-white px-2">
            {(
              [
                ["io", "Input / Output"],
                ["meta", "Metadata"],
                ["cost", "Latency & Cost"],
              ] as const
            ).map(([tab, label]) => (
              <button
                key={tab}
                type="button"
                onClick={() => setInspectorTab(tab)}
                className={clsx(
                  "border-b-2 px-2.5 py-2 font-mono text-[11px] transition-colors",
                  inspectorTab === tab
                    ? "border-[#3B76FF] font-medium text-[#0B1015]"
                    : "border-transparent text-[#595D60] hover:text-[#0B1015]",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="min-w-0 flex-1 space-y-3 p-4 font-mono text-[11.5px] leading-relaxed">
            {inspectorTab === "io" && (
              <>
                <div className="min-w-0">
                  <div className="mb-1 text-[10px] uppercase tracking-wider text-[#6B7280]">Input</div>
                  <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded-md border border-[#E5E7EB] bg-white p-2.5 text-[#0B1015]">
                    {selectedSpan.input}
                  </pre>
                </div>
                <div className="min-w-0">
                  <div className="mb-1 text-[10px] uppercase tracking-wider text-[#6B7280]">Output</div>
                  <pre
                    className={clsx(
                      "overflow-x-auto whitespace-pre-wrap break-words rounded-md border p-2.5",
                      selectedSpan.status === "error"
                        ? "border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]"
                        : "border-[#E5E7EB] bg-white text-[#0B1015]",
                    )}
                  >
                    {selectedSpan.output}
                  </pre>
                </div>
              </>
            )}

            {inspectorTab === "meta" && (
              <dl className="divide-y divide-[#E5E7EB] rounded-md border border-[#E5E7EB] bg-white">
                {Object.entries(selectedSpan.metadata).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between gap-3 px-3 py-2">
                    <dt className="text-[#6B7280]">{k}</dt>
                    <dd className="truncate font-medium text-[#0B1015]">{v}</dd>
                  </div>
                ))}
              </dl>
            )}

            {inspectorTab === "cost" && (
              <div className="space-y-2 rounded-md border border-[#E5E7EB] bg-white p-3">
                <div className="flex justify-between gap-3">
                  <span className="text-[#6B7280]">Span duration</span>
                  <span className="font-medium tabular-nums text-[#0B1015]">{selectedSpan.duration}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span className="text-[#6B7280]">Share of trace</span>
                  <span className="font-medium tabular-nums text-[#0B1015]">{selectedSpan.share}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span className="text-[#6B7280]">Tokens (in / out)</span>
                  <span className="font-medium tabular-nums text-[#0B1015]">{selectedSpan.tokens}</span>
                </div>
                <div className="flex justify-between gap-3 border-t border-[#E5E7EB] pt-2">
                  <span className="text-[#6B7280]">Estimated cost</span>
                  <span className="font-semibold tabular-nums text-[#3B76FF]">{selectedSpan.cost}</span>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
