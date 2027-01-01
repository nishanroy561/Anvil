/**
 * Optional wrapper for the official `openai` Node SDK client.
 *
 * Uses structural types so `openai` is never a required dependency.
 * Per ADR-0013, instrumentation errors are swallowed and never block or alter
 * the caller's response.
 */

import { currentTrace, span } from "./tracer.js";
import type { Span } from "./wire.js";

interface OpenAIChatParams {
  model?: string;
  messages?: unknown;
  [key: string]: unknown;
}

interface OpenAIContentPart {
  type?: string;
  text?: string;
  [key: string]: unknown;
}

interface OpenAIChatChoice {
  message?: {
    content?: string | OpenAIContentPart[] | null;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

interface OpenAIChatResponse {
  model?: string;
  choices?: OpenAIChatChoice[] | unknown;
  usage?: {
    prompt_tokens?: number | null;
    completion_tokens?: number | null;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

export interface OpenAIClientLike {
  chat: {
    completions: {
      create: (
        params: OpenAIChatParams,
        ...args: unknown[]
      ) => Promise<OpenAIChatResponse>;
    };
  };
}

function extractOutputText(choices: unknown): string | null {
  if (!Array.isArray(choices) || choices.length === 0) return null;
  const content = (choices[0] as OpenAIChatChoice)?.message?.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return null;
  const parts: string[] = [];
  for (const part of content) {
    if (
      part &&
      typeof part === "object" &&
      typeof (part as OpenAIContentPart).text === "string"
    ) {
      parts.push((part as OpenAIContentPart).text!);
    }
  }
  return parts.length > 0 ? parts.join("") : null;
}

/**
 * Wrap an OpenAI SDK client so `client.chat.completions.create` calls are
 * traced as `type: "llm"` spans. Returns the same client instance.
 */
export function wrapOpenAI<T extends OpenAIClientLike>(client: T): T {
  const originalCreate = client.chat.completions.create.bind(
    client.chat.completions,
  );

  client.chat.completions.create = async (
    params: OpenAIChatParams,
    ...args: unknown[]
  ): Promise<OpenAIChatResponse> => {
    const model = typeof params?.model === "string" ? params.model : undefined;
    const input =
      params?.messages !== undefined ? { messages: params.messages } : {};

    return await span(
      "openai.chat.completions.create",
      {
        type: "llm",
        input,
        attributes: model ? { model } : {},
      },
      async (active: Span) => {
        const response = await originalCreate(params, ...args);

        try {
          const responseModel =
            typeof response?.model === "string" ? response.model : model;
          if (responseModel) {
            active.attributes.model = responseModel;
            const parentTrace = currentTrace();
            if (parentTrace && !parentTrace.model) {
              parentTrace.model = responseModel;
            }
          }

          const outputText = extractOutputText(response?.choices);
          const tokensIn =
            typeof response?.usage?.prompt_tokens === "number"
              ? response.usage.prompt_tokens
              : null;
          const tokensOut =
            typeof response?.usage?.completion_tokens === "number"
              ? response.usage.completion_tokens
              : null;

          active.end({
            output: outputText,
            tokensIn,
            tokensOut,
            status: "ok",
          });
        } catch {
          // ADR-0013: swallow instrumentation errors so the caller's response is untouched.
        }

        return response;
      },
    );
  };

  return client;
}
