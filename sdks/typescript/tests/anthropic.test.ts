import { describe, it, expect, beforeEach, afterEach } from "vitest";
import { wrapAnthropic, setClient, trace } from "../src/index.js";
import type { Trace } from "../src/wire.js";

describe("wrapAnthropic", () => {
  const submitted: Trace[] = [];

  beforeEach(() => {
    submitted.length = 0;
    setClient({
      submit: (t: Trace) => {
        submitted.push(t);
      },
      feedback: () => {},
      flush: async () => {},
      shutdown: async () => {},
      stats: {},
    } as never);
  });

  afterEach(() => {
    setClient(null);
  });

  it("traces messages.create with model, input, output text, and tokens", async () => {
    const fakeResponse = {
      id: "msg_123",
      model: "claude-3-5-sonnet-latest",
      content: [{ type: "text", text: "Hello from mocked Claude!" }],
      usage: { input_tokens: 42, output_tokens: 17 },
    };

    const client = {
      messages: {
        create: async (_params: unknown) => fakeResponse,
      },
    };

    wrapAnthropic(client);

    const result = await trace("ask-claude", async () => {
      return client.messages.create({
        model: "claude-3-5-sonnet-latest",
        system: "You are concise.",
        messages: [{ role: "user", content: "Hi" }],
      });
    });

    expect(result).toBe(fakeResponse);
    expect(submitted).toHaveLength(1);

    const t = submitted[0]!;
    expect(t.model).toBe("claude-3-5-sonnet-latest");
    expect(t.spans).toHaveLength(1);

    const s = t.spans[0]!;
    expect(s.type).toBe("llm");
    expect(s.attributes.model).toBe("claude-3-5-sonnet-latest");
    expect(s.input).toEqual({
      system: "You are concise.",
      messages: [{ role: "user", content: "Hi" }],
    });
    expect(s.output).toBe("Hello from mocked Claude!");
    expect(s.tokensIn).toBe(42);
    expect(s.tokensOut).toBe(17);
  });

  it("propagates errors thrown by client.messages.create", async () => {
    const client = {
      messages: {
        create: async (_params: unknown) => {
          throw new Error("Anthropic API failure");
        },
      },
    };

    wrapAnthropic(client);

    await expect(
      client.messages.create({
        model: "claude-3-5-sonnet-latest",
        messages: [{ role: "user", content: "Hi" }],
      }),
    ).rejects.toThrow("Anthropic API failure");

    expect(submitted).toHaveLength(1);
    expect(submitted[0]!.spans[0]!.status).toBe("error");
  });

  it("swallows instrumentation errors and still returns response (ADR-0013)", async () => {
    const fakeResponse = {
      model: "claude-3-5-sonnet-latest",
      content: [{ type: "text", text: "Safe response" }],
      usage: { input_tokens: 5, output_tokens: 3 },
    };

    setClient({
      submit: () => {
        throw new Error("tracer submit boom");
      },
      feedback: () => {},
      flush: async () => {},
      shutdown: async () => {},
      stats: {},
    } as never);

    const client = {
      messages: {
        create: async (_params: unknown) => fakeResponse,
      },
    };

    wrapAnthropic(client);

    const result = await client.messages.create({
      model: "claude-3-5-sonnet-latest",
      messages: [{ role: "user", content: "Test" }],
    });

    expect(result).toBe(fakeResponse);
  });
});