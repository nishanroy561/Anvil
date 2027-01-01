/**
 * Optional wrapper for `@anthropic-ai/sdk` clients.
 *
 * Uses structural types so `@anthropic-ai/sdk` is never a required dependency.
 * Per ADR-0013, instrumentation errors are swallowed and never block or alter
 * the caller's response.
 */

import { currentTrace, span } from "./tracer.js";
import type { Span } from "./wire.js";

interface AnthropicMessageParams {
  model?: string;
  system?: unknown;
  messages?: unknown;
  [key: string]: unknown;
}

interface AnthropicContentBlock {
  type?: string;
  text?: string;
  [key: string]: unknown;
}

interface AnthropicMessageResponse {
  model?: string;
  content?: AnthropicContentBlock[] | unknown;
  usage?: {
    input_tokens?: number | null;
    output_tokens?: number | null;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

export interface AnthropicClientLike {
  messages: {
    create: (params: AnthropicMessageParams, ...args: unknown[]) => Promise<AnthropicMessageResponse>;
  };
}

function extractOutputText(content: unknown): string | null {
  if (!Array.isArray(content)) return null;
  const parts: string[] = [];
  for (const block of content) {
    if (
      block &&
      typeof block === "object" &&
      (block as AnthropicContentBlock).type === "text" &&
      typeof (block as AnthropicContentBlock).text === "string"
    ) {
      parts.push((block as AnthropicContentBlock).text!);
    }
  }
  return parts.length > 0 ? parts.join("") : null;
}

/**
 * Wrap an Anthropic SDK client so `client.messages.create` calls are traced as
 * `type: "llm"` spans. Returns the same client instance.
 */
export function wrapAnthropic<T extends AnthropicClientLike>(client: T): T {
  const originalCreate = client.messages.create.bind(client.messages);

  client.messages.create = async (
    params: AnthropicMessageParams,
    ...args: unknown[]
  ): Promise<AnthropicMessageResponse> => {
    const model = typeof params?.model === "string" ? params.model : undefined;
    const input = {
      ...(params?.system !== undefined ? { system: params.system } : {}),
      ...(params?.messages !== undefined ? { messages: params.messages } : {}),
    };

    return await span(
      "anthropic.messages.create",
      {
        type: "llm",
        input,
        attributes: model ? { model } : {},
      },
      async (active: Span) => {
        const response = await originalCreate(params, ...args);

        try {
          const responseModel = typeof response?.model === "string" ? response.model : model;
          if (responseModel) {
            active.attributes.model = responseModel;
            const parentTrace = currentTrace();
            if (parentTrace && !parentTrace.model) {
              parentTrace.model = responseModel;
            }
          }

          const outputText = extractOutputText(response?.content);
          const tokensIn =
            typeof response?.usage?.input_tokens === "number"
              ? response.usage.input_tokens
              : null;
          const tokensOut =
            typeof response?.usage?.output_tokens === "number"
              ? response.usage.output_tokens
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