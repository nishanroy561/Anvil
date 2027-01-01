/**
 * Trace/span scoping via AsyncLocalStorage and the observe() wrapper.
 *
 * Instrumentation failures are swallowed, while host-code errors are recorded
 * and re-thrown.
 */

import { AsyncLocalStorage } from "node:async_hooks";
import { createRequire } from "node:module";

import { Span, Trace, type SpanType, type TraceInit } from "./wire.js";
import { getClient } from "./index.js";

const INVALID_TRACE_ID = "0".repeat(32);
const INVALID_SPAN_ID = "0".repeat(16);

interface OtelSpanContext {
  traceId?: unknown;
  spanId?: unknown;
}

interface OtelApi {
  trace?: {
    getActiveSpan?: () => { spanContext?: () => OtelSpanContext | undefined } | undefined;
  };
  isSpanContextValid?: (ctx: OtelSpanContext) => boolean;
}

let cachedOtelApi: OtelApi | null | undefined;

function loadOtelApi(): OtelApi | null {
  if (cachedOtelApi !== undefined) return cachedOtelApi;
  try {
    const require = createRequire(import.meta.url);
    cachedOtelApi = (require("@opentelemetry/api") as OtelApi) ?? null;
  } catch {
    cachedOtelApi = null;
  }
  return cachedOtelApi;
}

function readOtelContext(): { trace_id: string; span_id: string } | null {
  try {
    const api = loadOtelApi();
    const ctx = api?.trace?.getActiveSpan?.()?.spanContext?.();
    if (!ctx) return null;
    if (typeof api?.isSpanContextValid === "function" && !api.isSpanContextValid(ctx)) {
      return null;
    }
    const { traceId, spanId } = ctx;
    if (
      typeof traceId !== "string" ||
      typeof spanId !== "string" ||
      traceId.length === 0 ||
      spanId.length === 0 ||
      traceId === INVALID_TRACE_ID ||
      spanId === INVALID_SPAN_ID
    ) {
      return null;
    }
    return { trace_id: traceId, span_id: spanId };
  } catch {
    return null;
  }
}

function attachOtelMetadata(traceObj: Trace): void {
  try {
    if (traceObj.metadata.otel !== undefined) return;
    const otel = readOtelContext();
    if (otel) traceObj.metadata.otel = otel;
  } catch {
  }
}

interface Scope {
  trace: Trace | null;
  span: Span | null;
}

const storage = new AsyncLocalStorage<Scope>();

export function currentTrace(): Trace | null {
  return storage.getStore()?.trace ?? null;
}

export function currentSpan(): Span | null {
  return storage.getStore()?.span ?? null;
}

function describe(error: unknown): string {
  if (error instanceof Error) return `${error.name}: ${error.message}`.slice(0, 2000);
  return String(error).slice(0, 2000);
}

function ship(trace: Trace): void {
  try {
    getClient()?.submit(trace);
  } catch {
  }
}

export interface TraceOptions extends Omit<TraceInit, "name"> {}

export interface SpanOptions {
  type?: SpanType;
  input?: unknown;
  attributes?: Record<string, unknown>;
}

/**
 * Root of a unit of work. `t.id` is a client-generated UUID exposed for feedback
 * round-tripping.
 */
export async function trace<T>(
  name: string,
  options: TraceOptions,
  fn: (trace: Trace) => T | Promise<T>,
): Promise<T>;
export async function trace<T>(name: string, fn: (trace: Trace) => T | Promise<T>): Promise<T>;
export async function trace<T>(
  name: string,
  optionsOrFn: TraceOptions | ((trace: Trace) => T | Promise<T>),
  maybeFn?: (trace: Trace) => T | Promise<T>,
): Promise<T> {
  const options = typeof optionsOrFn === "function" ? {} : optionsOrFn;
  const fn = (typeof optionsOrFn === "function" ? optionsOrFn : maybeFn)!;
  const obj = new Trace({ name, ...options });
  attachOtelMetadata(obj);

  return storage.run({ trace: obj, span: null }, async () => {
    try {
      const result = await fn(obj);
      if (obj.endedAt === null) obj.end({ status: "ok" });
      return result;
    } catch (error) {
      obj.metadata.error ??= describe(error);
      if (obj.endedAt === null) obj.end({ status: "error" });
      throw error;
    } finally {
      ship(obj);
    }
  });
}

/**
 * A step inside a trace, nesting under any active span.
 * With no active trace, creates a single-span trace so standalone calls are
 * still recorded.
 */
export async function span<T>(
  name: string,
  options: SpanOptions,
  fn: (span: Span) => T | Promise<T>,
): Promise<T>;
export async function span<T>(name: string, fn: (span: Span) => T | Promise<T>): Promise<T>;
export async function span<T>(
  name: string,
  optionsOrFn: SpanOptions | ((span: Span) => T | Promise<T>),
  maybeFn?: (span: Span) => T | Promise<T>,
): Promise<T> {
  const options = typeof optionsOrFn === "function" ? {} : optionsOrFn;
  const fn = (typeof optionsOrFn === "function" ? optionsOrFn : maybeFn)!;
  const scope = storage.getStore();

  if (!scope?.trace) {
    return trace(name, { input: options.input }, async (t) => {
      const result = await span(name, options, fn);
      t.output = t.spans[0]?.output ?? null;
      return result;
    });
  }

  const obj = new Span({ ...options, name, parentSpanId: scope.span?.id ?? null });
  scope.trace.spans.push(obj);

  return storage.run({ trace: scope.trace, span: obj }, async () => {
    try {
      const result = await fn(obj);
      if (obj.endedAt === null) obj.end({ status: "ok" });
      return result;
    } catch (error) {
      obj.error = describe(error);
      if (obj.endedAt === null) obj.end({ status: "error" });
      throw error;
    }
  });
}

/**
 * Manual API for code that cannot wrap a callback (middleware, event handlers).
 * Call `.end({ output })` to close and submit.
 */
export function startTrace(name: string, options: TraceOptions = {}): Trace {
  const obj = new Trace({ name, ...options });
  attachOtelMetadata(obj);
  obj.onEnd = ship;
  return obj;
}

/** Manual counterpart to `span()`; attaches to an explicitly passed trace. */
export function startSpan(parent: Trace, name: string, options: SpanOptions = {}): Span {
  const obj = new Span({ ...options, name, parentSpanId: null });
  parent.spans.push(obj);
  return obj;
}

/** Wrap a function so each call records a span around its execution. */
export function observe<A extends unknown[], R>(
  fn: (...args: A) => R | Promise<R>,
  options: { name?: string; type?: SpanType; captureInput?: boolean; captureOutput?: boolean } = {},
): (...args: A) => Promise<R> {
  const spanName = options.name ?? fn.name ?? "anonymous";
  return async (...args: A): Promise<R> =>
    span(
      spanName,
      {
        type: options.type ?? "custom",
        input: options.captureInput === false ? null : args.length === 1 ? args[0] : args,
      },
      async (active) => {
        const result = await fn(...args);
        if (options.captureOutput !== false) active.output = result;
        return result;
      },
    );
}
