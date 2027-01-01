/** Built-in composable redaction helpers (key masking, PII scrubbing, chaining). */

import { afterEach, describe, expect, it } from "vitest";

import * as anvil from "../src/index.js";
import { fakeServer, sentTraces, validateBatch } from "./helpers.js";

afterEach(() => anvil.setClient(null));

describe("createKeyRedactor", () => {
  it("masks matching keys case-insensitively without mutating host objects", async () => {
    const server = fakeServer({
      redact: anvil.createKeyRedactor(["apiKey", "Authorization", "password"]),
    });
    server.respond(new Response(null, { status: 202 }));

    const input = {
      APIKEY: "ak_live_supersecret123",
      nested: {
        authorization: "Bearer eyJhbGciOiJIUzI1NiJ9",
        items: [{ Password: "hunter2", keep: "visible" }],
      },
    };
    const meta = { apiKey: "ak_meta_secret", region: "us-east-1" };

    await anvil.trace("login", { input, metadata: meta }, async (t) => {
      await anvil.span("auth", { type: "tool", attributes: { Password: "pw" } }, (s) => {
        s.output = { apiKey: "ak_span_secret", ok: true };
      });
      t.output = { ok: true };
    });
    await server.client.flush();

    const traces = sentTraces(server);
    validateBatch(traces);
    expect(traces).toHaveLength(1);
    expect(traces[0].input).toEqual({
      APIKEY: "[REDACTED]",
      nested: {
        authorization: "[REDACTED]",
        items: [{ Password: "[REDACTED]", keep: "visible" }],
      },
    });
    expect(traces[0].metadata).toEqual({ apiKey: "[REDACTED]", region: "us-east-1" });
    expect(traces[0].spans[0].attributes).toEqual({ Password: "[REDACTED]" });
    expect(traces[0].spans[0].output).toEqual({ apiKey: "[REDACTED]", ok: true });

    // Host objects must stay untouched.
    expect(input.APIKEY).toBe("ak_live_supersecret123");
    expect(input.nested.authorization).toBe("Bearer eyJhbGciOiJIUzI1NiJ9");
    expect(input.nested.items[0].Password).toBe("hunter2");
    expect(meta.apiKey).toBe("ak_meta_secret");
  });

  it("supports custom replacement strings and handles shared/circular refs", () => {
    const shared = { secret: "top-secret", safe: "ok" };
    const circular: Record<string, unknown> = { a: shared, b: shared };
    circular.self = circular;

    const t = anvil.startTrace("circ", { input: circular });
    const hook = anvil.createKeyRedactor(["secret"], "***");
    const scrubbed = hook(t) as anvil.Trace;

    expect(scrubbed).not.toBe(t);
    expect(scrubbed.input).toEqual({
      a: { secret: "***", safe: "ok" },
      b: { secret: "***", safe: "ok" },
      self: "[Circular]",
    });
    expect(shared.secret).toBe("top-secret");
  });
});

describe("createPiiRedactor", () => {
  it("masks emails, bearer/API tokens, and Luhn-valid credit cards", async () => {
    const server = fakeServer({
      redact: anvil.createPiiRedactor(),
    });
    server.respond(new Response(null, { status: 202 }));

    const validCard = "4111 1111 1111 1111";
    const nonLuhnNumber = "4111 1111 1111 1112";
    const payload = {
      prompt: "Contact alice@example.com with Bearer abcdef123456, ak_live_12345678, or sk-proj_abcdef12",
      card: validCard,
      orderId: nonLuhnNumber,
    };

    await anvil.trace(
      "support",
      { input: payload, userRef: "alice@example.com" },
      async (t) => {
        await anvil.span("call", { type: "llm" }, (s) => {
          s.end({ error: "failed for key sk-secretvalue999" });
        });
        t.output = "sent to bob@company.org";
      },
    );
    await server.client.flush();

    const traces = sentTraces(server);
    validateBatch(traces);
    const wire = JSON.stringify(traces[0]);
    expect(wire).not.toContain("alice@example.com");
    expect(wire).not.toContain("bob@company.org");
    expect(wire).not.toContain("abcdef123456");
    expect(wire).not.toContain("ak_live_12345678");
    expect(wire).not.toContain("sk-proj_abcdef12");
    expect(wire).not.toContain("sk-secretvalue999");
    expect(wire).not.toContain(validCard);
    expect(traces[0].input.prompt).toContain("Bearer [REDACTED]");
    expect(traces[0].input.orderId).toBe(nonLuhnNumber);
    expect(traces[0].user_ref).toBe("[REDACTED]");
    expect(traces[0].spans[0].error).toBe("failed for key [REDACTED]");

    // Host object untouched.
    expect(payload.card).toBe(validCard);
    expect(payload.prompt).toContain("alice@example.com");
  });

  it("supports toggling built-in detectors and custom patterns without mutating regex lastIndex", () => {
    const customRe = /SSN-\d{3}-\d{2}-\d{4}/g;
    customRe.lastIndex = 5;
    const hook = anvil.createPiiRedactor({
      emails: false,
      tokens: false,
      creditCards: false,
      replacement: "<MASK>",
      patterns: [customRe],
    });

    const t = anvil.startTrace("custom", {
      input: "email=keep@example.com id=SSN-123-45-6789",
    });
    const scrubbed = hook(t) as anvil.Trace;
    expect(scrubbed.input).toBe("email=keep@example.com id=<MASK>");
    expect(customRe.lastIndex).toBe(5);
  });
});

describe("composeRedactors", () => {
  it("chains hooks in order and preserves trace when all keep it", async () => {
    const server = fakeServer({
      redact: anvil.composeRedactors(
        anvil.createKeyRedactor(["secret"]),
        anvil.createPiiRedactor(),
      ),
    });
    server.respond(new Response(null, { status: 202 }));

    await anvil.trace(
      "chained",
      { input: { secret: "raw", note: "reach me@example.com" } },
      async (t) => {
        t.output = "done";
      },
    );
    await server.client.flush();

    const traces = sentTraces(server);
    validateBatch(traces);
    expect(traces[0].input).toEqual({ secret: "[REDACTED]", note: "reach [REDACTED]" });
  });

  it("drops the trace if any hook returns false, null, undefined, or throws", async () => {
    for (const drop of [
      () => false as const,
      () => null,
      () => undefined,
      () => {
        throw new Error("boom");
      },
    ]) {
      const server = fakeServer({
        redact: anvil.composeRedactors(anvil.createKeyRedactor(["k"]), drop),
      });
      await anvil.trace("dropped", { input: { k: "v" } }, async () => undefined);
      expect(server.client.pending).toHaveLength(0);
    }
  });

  it("drops only the offending span when a hook returns false/null on a span", async () => {
    const server = fakeServer({
      redact: anvil.composeRedactors(
        anvil.createKeyRedactor(["secret"]),
        (obj) => (obj instanceof anvil.Span && obj.name === "drop-me" ? false : obj),
      ),
    });
    server.respond(new Response(null, { status: 202 }));

    await anvil.trace("partial", { input: { secret: "x" } }, async () => {
      await anvil.span("keep-me", { type: "tool" }, () => undefined);
      await anvil.span("drop-me", { type: "tool" }, () => undefined);
    });
    await server.client.flush();

    const traces = sentTraces(server);
    validateBatch(traces);
    expect(traces).toHaveLength(1);
    expect(traces[0].spans.map((s: any) => s.name)).toEqual(["keep-me"]);
  });
});
