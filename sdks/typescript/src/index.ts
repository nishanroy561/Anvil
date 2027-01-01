/**
 * Anvil TypeScript SDK — trace instrumentation for LLM apps (Node 18+).
 *
 * Prime directive (ADR-0013): never blocks or crashes the host app. Traces are
 * queued in memory and shipped in the background; when full, the queue sheds
 * its oldest entries and counts them (`anvil.stats()`).
 *
 * Wire format: packages/shared/trace-schema.json.
 */

import { AnvilClient, type ClientOptions, type FeedbackInput } from "./client.js";

export const VERSION = "0.1.0";

export { AnvilClient } from "./client.js";
export type { ClientOptions, FeedbackInput, Stats } from "./client.js";
export {
  composeRedactors,
  createKeyRedactor,
  createPiiRedactor,
} from "./redact.js";
export type { PiiRedactorOptions } from "./redact.js";
export {
  currentSpan,
  currentTrace,
  observe,
  span,
  startSpan,
  startTrace,
  trace,
} from "./tracer.js";
export { wrapGemini } from "./gemini.js";
export type {
  GeminiGenerateContentParameters,
  GeminiGenerateContentResponse,
  GeminiLike,
  GeminiUsageMetadata,
} from "./gemini.js";
export { wrapOpenAI } from "./openai.js";
export type { OpenAIClientLike } from "./openai.js";
export { MAX_FIELD_BYTES, Span, Trace } from "./wire.js";
export type { RedactHook, SpanType, Status } from "./wire.js";

let client: AnvilClient | null = null;

/**
 * Configure the global client.
 *
 * `redact` runs over every trace and span before shipping; return the object
 * to keep it or null to drop it. If `redact` throws, the object is dropped
 * rather than shipped un-scrubbed.
 */
export function init(options: ClientOptions): AnvilClient | null {
  try {
    void client?.shutdown();
    client = new AnvilClient(options);
    return client;
  } catch (error) {
    console.warn("anvil: init failed; tracing disabled", error);
    client = null;
    return null;
  }
}

export function getClient(): AnvilClient | null {
  return client;
}

/** Point the module-level API at a specific client. Mainly for tests. */
export function setClient(next: AnvilClient | null): void {
  client = next;
}

/**
 * Attach an end-user thumbs up/down to a trace (-1 down, +1 up).
 *
 * Safe to call before the trace reaches Anvil; the server queues feedback
 * until the trace arrives.
 */
export function feedback(input: FeedbackInput): void {
  client?.feedback(input);
}

/** Best-effort synchronous send of everything queued. */
export async function flush(): Promise<void> {
  await client?.flush();
}

export async function shutdown(): Promise<void> {
  await client?.shutdown();
  client = null;
}

/** Queue/send/drop counters. `dropped` > 0 means the queue shed oldest entries. */
export function stats(): Record<string, number> {
  return client ? { ...client.stats } : {};
}
export { wrapAnthropic, type AnthropicClientLike } from "./anthropic.js";