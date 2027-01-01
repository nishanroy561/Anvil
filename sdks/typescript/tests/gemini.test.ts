/** wrapGemini(): spans for @google/genai calls, using a fake client and no key. */

import { afterEach, describe, expect, it, vi } from "vitest";

import * as anvil from "../src/index.js";
import type { GeminiGenerateContentParameters, GeminiGenerateContentResponse } from "../src/index.js";
import { fakeServer, validateBatch, type FakeServer } from "./helpers.js";

let server: FakeServer;

function queued(s: FakeServer): any[] {
  return s.client.pending as any[];
}

/** A client shaped like `new GoogleGenAI()`, with `text` as a getter like the real response. */
function fakeGemini(
  reply: (params: GeminiGenerateContentParameters) => Promise<GeminiGenerateContentResponse>,
) {
  return { models: { generateContent: vi.fn(reply) } };
}

function response(text: string, promptTokenCount = 12, candidatesTokenCount = 5) {
  return {
    candidates: [{ content: { parts: [{ text }] } }],
    usageMetadata: { promptTokenCount, candidatesTokenCount },
    get text() {
      return this.candidates[0].content.parts.map((p) => p.text).join("");
    },
  };
}

afterEach(() => anvil.setClient(null));

describe("wrapGemini", () => {
  it("records model, input, output text and token counts as an llm span", async () => {
    server = fakeServer();
    const reply = response("Hello there");
    const ai = anvil.wrapGemini(fakeGemini(async () => reply));

    const result = await anvil.trace("chat", async () =>
      ai.models.generateContent({ model: "gemini-2.5-flash", contents: "Say hello" }),
    );

    expect(result).toBe(reply);
    const batch = queued(server);
    validateBatch(batch);
    const [llm] = batch[0].spans;
    expect(llm).toMatchObject({
      name: "gemini.generateContent",
      type: "llm",
      status: "ok",
      input: "Say hello",
      output: "Hello there",
      tokens_in: 12,
      tokens_out: 5,
      attributes: { model: "gemini-2.5-flash" },
    });
  });

  it("measures the provider call's latency", async () => {
    server = fakeServer();
    const ai = anvil.wrapGemini(
      fakeGemini(() => new Promise((resolve) => setTimeout(() => resolve(response("late")), 40))),
    );

    await anvil.trace("chat", () => ai.models.generateContent({ model: "m", contents: "x" }));

    const [llm] = queued(server)[0].spans;
    const elapsed = Date.parse(llm.ended_at) - Date.parse(llm.started_at);
    expect(elapsed).toBeGreaterThanOrEqual(30);
  });

  it("passes the caller's parameters through unchanged", async () => {
    server = fakeServer();
    const gemini = fakeGemini(async () => response("ok"));
    const provider = gemini.models.generateContent;
    const ai = anvil.wrapGemini(gemini);
    const params = { model: "gemini-2.5-pro", contents: [{ role: "user", parts: [{ text: "hi" }] }] };

    await ai.models.generateContent(params);

    expect(provider).toHaveBeenCalledTimes(1);
    expect(provider.mock.calls[0][0]).toBe(params);
  });

  it("falls back to candidate parts when the response has no text getter", async () => {
    server = fakeServer();
    const ai = anvil.wrapGemini(
      fakeGemini(async () => ({
        candidates: [{ content: { parts: [{ text: "Hel" }, { text: "lo" }] } }],
      })),
    );

    await anvil.trace("chat", () => ai.models.generateContent({ model: "m", contents: "x" }));

    const [llm] = queued(server)[0].spans;
    expect(llm.output).toBe("Hello");
    expect(llm.tokens_in).toBeNull();
    expect(llm.tokens_out).toBeNull();
  });

  it("marks the span as an error and re-throws the provider's error", async () => {
    server = fakeServer();
    const failure = new Error("429 RESOURCE_EXHAUSTED");
    const ai = anvil.wrapGemini(
      fakeGemini(async () => {
        throw failure;
      }),
    );

    await expect(
      anvil.trace("chat", () => ai.models.generateContent({ model: "m", contents: "x" })),
    ).rejects.toBe(failure);

    const batch = queued(server);
    validateBatch(batch);
    expect(batch[0].spans[0]).toMatchObject({ status: "error", error: "Error: 429 RESOURCE_EXHAUSTED" });
  });

  it("records a standalone call as its own trace", async () => {
    server = fakeServer();
    const ai = anvil.wrapGemini(fakeGemini(async () => response("solo")));

    await ai.models.generateContent({ model: "m", contents: "x" });

    const batch = queued(server);
    validateBatch(batch);
    expect(batch[0].spans[0]).toMatchObject({ type: "llm", output: "solo" });
  });

  it("returns the response even when reading it for the span throws", async () => {
    server = fakeServer();
    const awkward = {
      get text(): string {
        throw new Error("no text");
      },
      get usageMetadata(): never {
        throw new Error("no usage");
      },
    };
    const ai = anvil.wrapGemini(fakeGemini(async () => awkward));

    const result = await anvil.trace("chat", () =>
      ai.models.generateContent({ model: "m", contents: "x" }),
    );

    expect(result).toBe(awkward);
  });

  it("works with tracing turned off", async () => {
    anvil.setClient(null);
    const reply = response("no client");
    const ai = anvil.wrapGemini(fakeGemini(async () => reply));

    await expect(ai.models.generateContent({ model: "m", contents: "x" })).resolves.toBe(reply);
  });

  it("wraps a client only once", async () => {
    server = fakeServer();
    const gemini = fakeGemini(async () => response("once"));

    const ai = anvil.wrapGemini(anvil.wrapGemini(gemini));
    await anvil.trace("chat", () => ai.models.generateContent({ model: "m", contents: "x" }));

    expect(queued(server)[0].spans).toHaveLength(1);
  });

  it("leaves objects that are not Gemini clients alone", () => {
    const odd = { models: {} } as any;
    expect(anvil.wrapGemini(odd)).toBe(odd);
    expect(odd.models).toEqual({});
  });
});
