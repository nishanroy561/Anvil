"use client";

import { useMemo } from "react";
import { formatCost, formatDuration, formatTokens, shortId } from "@/lib/format";
import type { Span } from "@/lib/types";
import { JsonView } from "./JsonView";
import { StatusBadge } from "./StatusBadge";
import { CopyButton } from "./ui";
import { SPAN_COLORS } from "./spanColors";
import { SpanTypeBadge } from "./SpanTypeBadge";

function formatJson(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? String(value);
}

function Section({
  title,
  children,
  action,
}: {
  title: string;
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <section className="border-b border-line px-4 py-3 last:border-b-0">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-faint">
          {title}
        </h3>
        {action}
      </div>
      {children}
    </section>
  );
}

function PromptTemplate({ template }: { template: string }) {
  const parts = template.split(/(\{[a-zA-Z0-9_]+\})/g);
  return (
    <pre className="whitespace-pre-wrap break-words font-mono text-2xs leading-relaxed text-ink">
      {parts.map((part, i) =>
        /^\{[a-zA-Z0-9_]+\}$/.test(part) ? (
          <mark key={i} className="rounded bg-ember/20 px-0.5 text-ember">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </pre>
  );
}

function isChunk(v: unknown): v is { text: string; metadata?: Record<string, unknown> } {
  return typeof v === "object" && v !== null && typeof (v as Record<string, unknown>).text === "string";
}

function Chunks({ output }: { output: unknown }) {
  if (!Array.isArray(output) || !output.every(isChunk)) return <JsonView value={output} />;
  return (
    <ol className="flex flex-col gap-2">
      {output.map((chunk, i) => (
        <li key={i} className="border border-line bg-iron-850 p-2.5">
          <div className="mb-1.5 flex items-center gap-2 font-mono text-2xs text-ink-faint">
            <span className="text-span-retrieval">#{i + 1}</span>
            {chunk.metadata &&
              Object.entries(chunk.metadata).map(([k, v]) => (
                <span key={k}>
                  {k}={String(v)}
                </span>
              ))}
          </div>
          <p className="whitespace-pre-wrap text-2xs leading-relaxed text-ink">{chunk.text}</p>
        </li>
      ))}
    </ol>
  );
}

function buildCurlSnippet(span: Span): string {
  const trace = {
    id: span.trace_id,
    name: span.name,
    status: span.status,
    started_at: span.started_at,
    ...(span.ended_at !== null ? { ended_at: span.ended_at } : {}),
    spans: [
      {
        id: span.id,
        ...(span.parent_span_id !== null
          ? { parent_span_id: span.parent_span_id }
          : {}),
        name: span.name,
        type: span.type,
        status: span.status,
        input: span.input,
        output: span.output,
        ...(span.attributes !== null ? { attributes: span.attributes } : {}),
        tokens_in: span.tokens_in,
        tokens_out: span.tokens_out,
        error: span.error,
        started_at: span.started_at,
        ended_at: span.ended_at,
      },
    ],
  };

  const payload = JSON.stringify({ traces: [trace] });
  const shellPayload = payload.replace(/'/g, "'\\''");
  const baseUrl =
    typeof window !== "undefined" ? `${window.location.origin}/api` : "https://your-anvil-host/api";

  return [
    "curl '" + baseUrl + "/v1/ingest/traces' \\",
    "  --header 'Authorization: Bearer ak_YOUR_API_KEY' \\",
    "  --header 'Content-Type: application/json' \\",
    "  --data-raw '" + shellPayload + "'",
  ].join("\n");
}

export function SpanDetail({ span }: { span: Span }) {
  const attrs = span.attributes ?? {};
  const template = typeof attrs.template === "string" ? attrs.template : null;
  const restAttrs = Object.fromEntries(Object.entries(attrs).filter(([k]) => k !== "template"));

  const spanJson = useMemo(() => formatJson(span), [span]);
  const curlSnippet = useMemo(() => buildCurlSnippet(span), [span]);
  const inputJson = useMemo(() => formatJson(span.input), [span.input]);
  const outputJson = useMemo(() => formatJson(span.output), [span.output]);
  const attrsJson = useMemo(() => formatJson(restAttrs), [restAttrs]);

  return (
    <div className="flex h-full flex-col overflow-y-auto">
      <div className="border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <span
            className="h-2.5 w-2.5 shrink-0 rounded-sm"
            style={{ background: SPAN_COLORS[span.type] ?? SPAN_COLORS.custom }}
            aria-hidden="true"
          />
          <h2 className="min-w-0 flex-1 truncate font-display text-sm font-semibold">
            {span.name}
          </h2>
          <StatusBadge status={span.status} />
        </div>

        <div className="mt-1.5 flex flex-wrap items-center gap-2 font-mono text-2xs text-ink-faint">
          <SpanTypeBadge type={span.type} />
          <span>·</span>
          <span title={span.id}>{shortId(span.id)}</span>
          <CopyButton value={span.id} label="Copy span ID" />
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-2.5">
          <CopyButton
            value={spanJson}
            label="Copy span JSON"
            text="JSON"
            className="border border-line bg-iron-850 px-2.5 py-1 hover:border-ember/35 hover:bg-[#EEF4FF] hover:text-ember"
          />
          <CopyButton
            value={curlSnippet}
            label="Copy reproducible cURL"
            text="cURL"
            className="border border-line bg-iron-850 px-2.5 py-1 hover:border-ember/35 hover:bg-[#EEF4FF] hover:text-ember"
          />
        </div>
      </div>

      <Section title="Timing & usage">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 font-mono text-2xs">
          <div className="flex justify-between">
            <dt className="text-ink-muted">duration</dt>
            <dd className="text-ink">
              {span.ended_at
                ? formatDuration(Date.parse(span.ended_at) - Date.parse(span.started_at))
                : "still running…"}
            </dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-ink-muted">cost</dt>
            <dd className="text-ink">{formatCost(span.cost_usd)}</dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-ink-muted">tokens in</dt>
            <dd className="text-ink">{formatTokens(span.tokens_in)}</dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-ink-muted">tokens out</dt>
            <dd className="text-ink">{formatTokens(span.tokens_out)}</dd>
          </div>
        </dl>
      </Section>

      {span.error && (
        <Section title="Error">
          <pre className="whitespace-pre-wrap break-words border border-status-error/30 bg-status-error/5 p-2.5 font-mono text-2xs leading-relaxed text-status-error">
            {span.error}
          </pre>
        </Section>
      )}

      {template && (
        <Section title="Prompt template">
          <PromptTemplate template={template} />
        </Section>
      )}

      <Section
        title="Input"
        action={<CopyButton value={inputJson} label="Copy input" />}
      >
        <JsonView value={span.input} />
      </Section>

      <Section
        title={span.type === "retrieval" ? "Retrieved chunks" : "Output"}
        action={<CopyButton value={outputJson} label="Copy output" />}
      >
        {span.type === "retrieval" ? <Chunks output={span.output} /> : <JsonView value={span.output} />}
      </Section>

      {Object.keys(restAttrs).length > 0 && (
        <Section
          title="Attributes"
          action={<CopyButton value={attrsJson} label="Copy attributes" />}
        >
          <JsonView value={restAttrs} />
        </Section>
      )}
    </div>
  );
}
