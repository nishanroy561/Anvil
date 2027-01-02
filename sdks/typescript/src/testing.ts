/**
 * Offline testing utilities and structural trajectory assertions for Anvil
 * TypeScript agents (`@anvil/sdk/testing`).
 *
 * Works with Vitest, Jest, and Node's built-in test runner with zero network I/O
 * and no test-framework runtime dependency.
 */

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import type { AnvilClient } from "./client.js";
import { getClient, setClient } from "./index.js";
import { Trace, type Span, type SpanType } from "./wire.js";

export type SpanSource = InMemorySpanCollector | Trace | readonly Span[];

export interface ToolCalledOptions {
  /** Minimum number of matching tool calls required. Defaults to `1`. */
  minCalls?: number;
  /** Optional upper bound on matching tool calls. */
  maxCalls?: number;
}

export interface NoRetryLoopOptions {
  /** Maximum consecutive identical calls allowed before failing. Defaults to `2`. */
  maxConsecutive?: number;
}

/**
 * In-memory drop-in replacement for `AnvilClient` that captures completed
 * traces and spans offline with zero timers or network calls.
 */
export class InMemorySpanCollector {
  private readonly captured: Trace[] = [];

  /** Capture a finished trace in memory. Never blocks, never throws. */
  submit(trace: Trace): void {
    try {
      if (!trace) return;
      this.captured.push(trace);
    } catch {
      // Preserve ADR-0013 never-throw contract.
    }
  }

  /** Shallow copy of captured traces in submission order. */
  get traces(): Trace[] {
    return [...this.captured];
  }

  /** Flattened spans across all captured traces in capture order. */
  get spans(): Span[] {
    return this.captured.flatMap((t) => t.spans);
  }

  /** Captured spans whose `type` matches `type`. */
  spansOfType(type: SpanType): Span[] {
    return this.spans.filter((s) => s.type === type);
  }

  /** Discard all captured traces and spans. */
  clear(): void {
    this.captured.length = 0;
  }

  /** No-op for compatibility with `AnvilClient`. */
  feedback(_input?: unknown): void {
    // Intentionally offline.
  }

  /** No-op for compatibility with `AnvilClient`. */
  async flush(): Promise<void> {
    // Intentionally offline.
  }

  /** No-op for compatibility with `AnvilClient`. */
  async shutdown(): Promise<void> {
    // Intentionally offline.
  }

  /**
   * Run `fn` with this collector installed as the active global client, always
   * restoring the previous client afterwards even if `fn` throws.
   */
  async run<T>(fn: () => T | Promise<T>): Promise<T> {
    const previous = getClient();
    setClient(this as unknown as AnvilClient);
    try {
      return await fn();
    } finally {
      setClient(previous);
    }
  }
}

function extractSpans(source: SpanSource): readonly Span[] {
  if (source instanceof InMemorySpanCollector) return source.spans;
  if (source instanceof Trace) return source.spans;
  return source;
}

function canonicalize(value: unknown, seen: WeakSet<object>): unknown {
  if (typeof value === "bigint") return value.toString();
  if (typeof value === "function") return `[Function ${value.name || "anonymous"}]`;
  if (typeof value !== "object" || value === null) return value;
  if (value instanceof Date) {
    return { __type: "Date", value: Number.isNaN(value.getTime()) ? "Invalid Date" : value.toISOString() };
  }
  if (value instanceof RegExp) return { __type: "RegExp", value: value.toString() };
  if (value instanceof URL) return { __type: "URL", value: value.toString() };
  if (seen.has(value)) return "[Circular]";
  seen.add(value);
  try {
    if (Array.isArray(value)) return value.map((item) => canonicalize(item, seen));
    if (value instanceof Set) {
      const items = [...value].map((item) => canonicalize(item, seen));
      items.sort((a, b) => (JSON.stringify(a) ?? "").localeCompare(JSON.stringify(b) ?? ""));
      return { __type: "Set", values: items };
    }
    if (value instanceof Map) {
      const entries = [...value.entries()].map(([k, v]) => [
        canonicalize(k, seen),
        canonicalize(v, seen),
      ] as const);
      entries.sort((a, b) => (JSON.stringify(a[0]) ?? "").localeCompare(JSON.stringify(b[0]) ?? ""));
      return { __type: "Map", entries };
    }
    const maybeToJSON = (value as { toJSON?: unknown }).toJSON;
    if (typeof maybeToJSON === "function") {
      return canonicalize(maybeToJSON.call(value), seen);
    }
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
      sorted[key] = canonicalize((value as Record<string, unknown>)[key], seen);
    }
    return sorted;
  } finally {
    seen.delete(value);
  }
}

function spanSignature(span: Span): string {
  let serializedInput: string;
  try {
    serializedInput = JSON.stringify(canonicalize(span.input, new WeakSet())) ?? "undefined";
  } catch {
    serializedInput = String(span.input);
  }
  return `${span.type}\0${span.name}\0${serializedInput}`;
}

/**
 * Assert that a tool span named `toolName` was recorded within the expected
 * call-count bounds (default: at least 1 call).
 */
export function assertToolCalled(
  source: SpanSource,
  toolName: string,
  options: ToolCalledOptions = {},
): void {
  const minCalls = options.minCalls ?? 1;
  const maxCalls = options.maxCalls;
  if (minCalls < 0 || !Number.isInteger(minCalls)) {
    throw new Error(`assertToolCalled: minCalls must be a non-negative integer, got ${minCalls}`);
  }
  if (maxCalls !== undefined && (maxCalls < 0 || !Number.isInteger(maxCalls))) {
    throw new Error(`assertToolCalled: maxCalls must be a non-negative integer, got ${maxCalls}`);
  }
  if (maxCalls !== undefined && maxCalls < minCalls) {
    throw new Error(
      `assertToolCalled: maxCalls (${maxCalls}) must be >= minCalls (${minCalls})`,
    );
  }

  const toolSpans = extractSpans(source).filter((s) => s.type === "tool");
  const matches = toolSpans.filter((s) => s.name === toolName).length;
  const observed = toolSpans.map((s) => s.name).join(", ") || "(none)";

  if (matches < minCalls) {
    throw new Error(
      `Expected tool "${toolName}" to be called at least ${minCalls} time(s), ` +
        `got ${matches}. Observed tool spans: [${observed}]`,
    );
  }
  if (maxCalls !== undefined && matches > maxCalls) {
    throw new Error(
      `Expected tool "${toolName}" to be called at most ${maxCalls} time(s), ` +
        `got ${matches}. Observed tool spans: [${observed}]`,
    );
  }
}

/**
 * Assert that the span names in `expectedOrder` appear as an ordered
 * subsequence of the captured spans (unrelated intermediate spans are allowed).
 */
export function assertSpanOrder(source: SpanSource, expectedOrder: readonly string[]): void {
  if (expectedOrder.length === 0) return;

  const actualNames = extractSpans(source).map((s) => s.name);
  let cursor = 0;

  for (const name of actualNames) {
    if (name === expectedOrder[cursor]) {
      cursor += 1;
      if (cursor === expectedOrder.length) return;
    }
  }

  throw new Error(
    `Expected span order [${expectedOrder.join(" -> ")}], missing or out of order at ` +
      `"${expectedOrder[cursor]}". Observed spans: [${actualNames.join(", ") || "(none)"}]`,
  );
}

/**
 * Assert that no span repeats consecutively with the same `type`, `name`, and
 * canonicalized `input` more than `maxConsecutive` times (default: `2`).
 */
export function assertNoRetryLoop(
  source: SpanSource,
  options: NoRetryLoopOptions = {},
): void {
  const maxConsecutive = options.maxConsecutive ?? 2;
  if (maxConsecutive < 1 || !Number.isInteger(maxConsecutive)) {
    throw new Error(
      `assertNoRetryLoop: maxConsecutive must be a positive integer, got ${maxConsecutive}`,
    );
  }

  const spans = extractSpans(source);
  let prevSig: string | null = null;
  let runLength = 0;

  for (const span of spans) {
    const sig = spanSignature(span);
    if (sig === prevSig) {
      runLength += 1;
    } else {
      prevSig = sig;
      runLength = 1;
    }
    if (runLength > maxConsecutive) {
      throw new Error(
        `Retry loop detected: span "${span.name}" (type "${span.type}") repeated ` +
          `${runLength} consecutive times with identical input (max allowed: ${maxConsecutive})`,
      );
    }
  }
}

/** Assert that at most `maxCalls` LLM spans were recorded. */
export function assertMaxLlmCalls(source: SpanSource, maxCalls: number): void {
  if (maxCalls < 0 || !Number.isInteger(maxCalls)) {
    throw new Error(`assertMaxLlmCalls: maxCalls must be a non-negative integer, got ${maxCalls}`);
  }

  const llmSpans = extractSpans(source).filter((s) => s.type === "llm");
  if (llmSpans.length > maxCalls) {
    const names = llmSpans.map((s) => s.name).join(", ");
    throw new Error(
      `Expected at most ${maxCalls} LLM call(s), got ${llmSpans.length}. LLM spans: [${names}]`,
    );
  }
}

export interface ReplayEntry {
  /** Optional prompt substring matcher. When omitted, matches sequentially. */
  match?: string;
  response: unknown;
}

export interface ReplayFixture {
  version: 1;
  entries: ReplayEntry[];
}

function isReplayEntryArray(input: unknown): input is readonly ReplayEntry[] {
  return (
    Array.isArray(input) &&
    input.every(
      (item) =>
        typeof item === "object" &&
        item !== null &&
        "response" in item &&
        (item.match === undefined || typeof item.match === "string"),
    )
  );
}

/**
 * Deterministic offline record/replay helper for LLM calls in Vitest, Jest, or
 * Node test suites. Pairs cleanly with `InMemorySpanCollector`.
 */
export class MockLLMReplay {
  private readonly entries: ReplayEntry[] = [];
  private readonly recordedEntries: ReplayEntry[] = [];
  private cursor = 0;
  private calls = 0;
  private readonly sequentialMode: boolean;

  constructor(
    responses?: readonly unknown[] | Record<string, unknown> | readonly ReplayEntry[],
  ) {
    if (responses === undefined) {
      this.sequentialMode = true;
      return;
    }
    if (Array.isArray(responses)) {
      if (responses.length > 0 && isReplayEntryArray(responses)) {
        this.entries = responses.map((entry) => ({
          ...(entry.match !== undefined ? { match: entry.match } : {}),
          response: entry.response,
        }));
        this.sequentialMode = this.entries.every((entry) => entry.match === undefined);
      } else {
        this.entries = responses.map((response) => ({ response }));
        this.sequentialMode = true;
      }
      return;
    }
    this.entries = Object.entries(responses).map(([match, response]) => ({ match, response }));
    this.sequentialMode = false;
  }

  /** Total number of replay calls executed since construction or `reset()`. */
  get callCount(): number {
    return this.calls;
  }

  /** Shallow copy of entries captured via `record()`. */
  get recorded(): ReplayEntry[] {
    return this.recordedEntries.map((entry) => ({ ...entry }));
  }

  /** Reset sequential cursor and call count. */
  reset(): void {
    this.cursor = 0;
    this.calls = 0;
  }

  /** Return the next matching scripted response, or throw if exhausted / unmatched. */
  call(prompt: string): unknown {
    if (this.sequentialMode) {
      if (this.cursor >= this.entries.length) {
        throw new Error(
          `MockLLMReplay exhausted: received call #${this.calls + 1} with only ` +
            `${this.entries.length} scripted response(s)`,
        );
      }
      const entry = this.entries[this.cursor]!;
      this.cursor += 1;
      this.calls += 1;
      return entry.response;
    }

    const matched = this.entries.find(
      (entry) => entry.match !== undefined && prompt.includes(entry.match),
    );
    if (!matched) {
      const keys = this.entries.map((entry) => entry.match ?? "<any>").join(", ") || "(none)";
      throw new Error(
        `MockLLMReplay found no matching response for prompt ${JSON.stringify(prompt)}. ` +
          `Available matchers: [${keys}]`,
      );
    }
    this.calls += 1;
    return matched.response;
  }

  /** Async wrapper around `call()` for async LLM client stubs. */
  async callAsync(prompt: string): Promise<unknown> {
    return this.call(prompt);
  }

  /** Record a prompt/response pair for later fixture serialization and return `response`. */
  record(prompt: string, response: unknown): unknown {
    this.recordedEntries.push({ match: prompt, response });
    return response;
  }

  /** Serialize recorded entries (if any) or configured entries into a versioned fixture object. */
  toFixture(): ReplayFixture {
    const source = this.recordedEntries.length > 0 ? this.recordedEntries : this.entries;
    return {
      version: 1,
      entries: source.map((entry) => ({ ...entry })),
    };
  }

  /** Write the replay fixture to disk as formatted JSON (creating parent directories if needed). */
  saveFixture(filePath: string): void {
    mkdirSync(dirname(filePath), { recursive: true });
    writeFileSync(filePath, `${JSON.stringify(this.toFixture(), null, 2)}\n`, "utf8");
  }

  /** Load and validate a replay fixture JSON file created by `saveFixture()`. */
  static fromFixture(filePath: string): MockLLMReplay {
    const parsed = JSON.parse(readFileSync(filePath, "utf8")) as Partial<ReplayFixture>;
    if (parsed.version !== 1 || !isReplayEntryArray(parsed.entries)) {
      throw new Error(`Invalid MockLLMReplay fixture in ${filePath}`);
    }
    return new MockLLMReplay(parsed.entries);
  }

  /** Build a `MockLLMReplay` from `llm` spans captured in an `InMemorySpanCollector`. */
  static fromCollector(collector: InMemorySpanCollector): MockLLMReplay {
    const llmSpans = collector.spansOfType("llm");
    const allStringInputs = llmSpans.every((llmSpan) => typeof llmSpan.input === "string");
    const entries: ReplayEntry[] = llmSpans.map((llmSpan) => ({
      ...(allStringInputs ? { match: llmSpan.input as string } : {}),
      response: llmSpan.output,
    }));
    return new MockLLMReplay(entries);
  }
}
