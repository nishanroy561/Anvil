/**
 * Instrumentation for Google's `@google/genai` client.
 *
 * The types below describe only the parts of the client this file reads, so
 * the SDK has no runtime or type dependency on `@google/genai`.
 *
 * ADR-0013: a failure in this file must never change what the caller gets.
 * Provider errors are re-thrown as they are; errors from recording are dropped.
 */

import { span } from "./tracer.js";
import type { Span } from "./wire.js";

export interface GeminiUsageMetadata {
  promptTokenCount?: number | null;
  candidatesTokenCount?: number | null;
}

export interface GeminiGenerateContentResponse {
  /** A getter on the real client; joins the text parts of the first candidate. */
  readonly text?: string | null;
  candidates?: {
    avgLogprobs?: number | null;
    content?: { parts?: { text?: string | null }[] | null } | null;
  }[] | null;
  usageMetadata?: GeminiUsageMetadata | null;
}

export interface GeminiGenerateContentParameters {
  model: string;
  contents: unknown;
}

export interface GeminiLike {
  models: {
    generateContent(params: GeminiGenerateContentParameters): Promise<GeminiGenerateContentResponse>;
  };
}

const WRAPPED = Symbol.for("anvil.wrapGemini");

function outputText(response: GeminiGenerateContentResponse): string | null {
  const text = response.text;
  if (typeof text === "string") return text;
  const parts = response.candidates?.[0]?.content?.parts ?? [];
  const joined = parts.map((part) => (typeof part?.text === "string" ? part.text : "")).join("");
  return joined || null;
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function confidence(
  response: GeminiGenerateContentResponse,
): { mean_logprob: number; mean_confidence: number } | null {
  try {
    const meanLogprob = response?.candidates?.[0]?.avgLogprobs;
    if (
      typeof meanLogprob !== "number" ||
      !Number.isFinite(meanLogprob) ||
      meanLogprob > 0
    ) {
      return null;
    }
    const meanConfidence = Math.exp(meanLogprob);
    if (!Number.isFinite(meanConfidence)) return null;
    return { mean_logprob: meanLogprob, mean_confidence: meanConfidence };
  } catch {
    return null;
  }
}

function record(active: Span, response: GeminiGenerateContentResponse): void {
  let output: string | null = null;
  let tokensIn: number | null = null;
  let tokensOut: number | null = null;
  try {
    output = outputText(response);
  } catch {
    // Output extraction is independent from confidence and token extraction.
  }
  try {
    const usage = response?.usageMetadata;
    tokensIn = count(usage?.promptTokenCount);
    tokensOut = count(usage?.candidatesTokenCount);
  } catch {
    // Token extraction is best effort.
  }
  const llmConfidence = confidence(response);
  try {
    active.end({
      output,
      tokensIn,
      tokensOut,
      ...(llmConfidence ? { attributes: { "llm.confidence": llmConfidence } } : {}),
    });
  } catch {
    // Recording is best effort; the caller still gets the response.
  }
}

/**
 * Record each `client.models.generateContent` call as an `llm` span: the model,
 * the `contents` sent, the text returned, token counts and latency.
 *
 * Wraps the client in place and returns it. Calling it again on the same client
 * does nothing, so calls are never recorded twice.
 *
 * ```ts
 * const ai = anvil.wrapGemini(new GoogleGenAI({ apiKey }));
 * const res = await ai.models.generateContent({ model: "gemini-2.5-flash", contents: "Hi" });
 * ```
 */
export function wrapGemini<C extends GeminiLike>(client: C): C {
  try {
    const models = client.models;
    const original = models.generateContent;
    if (typeof original !== "function" || (original as unknown as Record<symbol, unknown>)[WRAPPED]) {
      return client;
    }
    const call = original.bind(models);

    const instrumented = async (params: GeminiGenerateContentParameters) => {
      // Set inside the span callback, so kept on an object TypeScript doesn't narrow.
      const state: { outcome: "pending" | "ok" | "failed"; response?: GeminiGenerateContentResponse } = {
        outcome: "pending",
      };
      let model: unknown = null;
      let input: unknown = null;
      try {
        model = params?.model ?? null;
        input = params?.contents ?? null;
      } catch {
        // Unreadable parameters are still passed on untouched below.
      }

      try {
        return await span(
          "gemini.generateContent",
          { type: "llm", input, attributes: typeof model === "string" ? { model } : {} },
          async (active) => {
            let response: GeminiGenerateContentResponse;
            try {
              response = await call(params);
            } catch (error) {
              state.outcome = "failed";
              throw error;
            }
            state.outcome = "ok";
            state.response = response;
            record(active, response);
            return response;
          },
        );
      } catch (error) {
        if (state.outcome === "failed") throw error;
        if (state.outcome === "ok") return state.response as GeminiGenerateContentResponse;
        // Tracing failed before the provider was called: make the call untraced.
        return call(params);
      }
    };

    Object.defineProperty(instrumented, WRAPPED, { value: true });
    models.generateContent = instrumented as typeof original;
  } catch {
    // Leave the client as it was.
  }
  return client;
}
