import { describe, it, expect, beforeEach, afterEach } from "vitest";
import { wrapOpenAI, setClient, trace } from "../src/index.js";
import type { Trace } from "../src/wire.js";

describe("wrapOpenAI", () => {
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

  it("traces chat.completions.create with model, messages, output text, and tokens", async () => {
    const fakeResponse = {
      id: "chatcmpl_123",
      model: "gpt-4o-mini",
      choices: [{ message: { role: "assistant", content: "Hello from mocked OpenAI!" } }],
      usage: { prompt_tokens: 28, completion_tokens: 9 },
    };

    const client = {
      chat: {
        completions: {
          create: async (_params: unknown) => fakeResponse,
        },
      },
    };

    expect(wrapOpenAI(client)).toBe(client);

    const result = await trace("ask-openai", async () => {
      return client.chat.completions.create({
        model: "gpt-4o-mini",
        messages: [{ role: "user", content: "Hi" }],
      });
    });

    expect(result).toBe(fakeResponse);
    expect(submitted).toHaveLength(1);

    const t = submitted[0]!;
    expect(t.model).toBe("gpt-4o-mini");
    expect(t.spans).toHaveLength(1);

    const s = t.spans[0]!;
    expect(s.type).toBe("llm");
    expect(s.attributes.model).toBe("gpt-4o-mini");
    expect(s.input).toEqual({
      messages: [{ role: "user", content: "Hi" }],
    });
    expect(s.output).toBe("Hello from mocked OpenAI!");
    expect(s.tokensIn).toBe(28);
    expect(s.tokensOut).toBe(9);
  });

  it("handles missing usage and structured content parts cleanly", async () => {
    const fakeResponse = {
      model: "gpt-4o",
      choices: [
        {
          message: {
            content: [
              { type: "text", text: "Part one. " },
              { type: "text", text: "Part two." },
            ],
          },
        },
      ],
    };

    const client = {
      chat: {
        completions: {
          create: async (_params: unknown) => fakeResponse,
        },
      },
    };

    wrapOpenAI(client);

    const result = await client.chat.completions.create({
      model: "gpt-4o",
      messages: [{ role: "user", content: "Split" }],
    });

    expect(result).toBe(fakeResponse);
    expect(submitted).toHaveLength(1);
    const s = submitted[0]!.spans[0]!;
    expect(s.output).toBe("Part one. Part two.");
    expect(s.tokensIn).toBeNull();
    expect(s.tokensOut).toBeNull();
  });

  it("propagates errors thrown by client.chat.completions.create", async () => {
    const client = {
      chat: {
        completions: {
          create: async (_params: unknown) => {
            throw new Error("OpenAI API failure");
          },
        },
      },
    };

    wrapOpenAI(client);

    await expect(
      client.chat.completions.create({
        model: "gpt-4o-mini",
        messages: [{ role: "user", content: "Hi" }],
      }),
    ).rejects.toThrow("OpenAI API failure");

    expect(submitted).toHaveLength(1);
    expect(submitted[0]!.spans[0]!.status).toBe("error");
  });

  it("swallows instrumentation errors and still returns response (ADR-0013)", async () => {
    const fakeResponse = {
      model: "gpt-4o-mini",
      choices: [{ message: { content: "Safe response" } }],
      usage: { prompt_tokens: 4, completion_tokens: 2 },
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
      chat: {
        completions: {
          create: async (_params: unknown) => fakeResponse,
        },
      },
    };

    wrapOpenAI(client);

    const result = await client.chat.completions.create({
      model: "gpt-4o-mini",
      messages: [{ role: "user", content: "Test" }],
    });

    expect(result).toBe(fakeResponse);
  });
});
