/** Unit tests for `@anvil/sdk/testing` offline collector and trajectory assertions. */

import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

import * as anvil from "../src/index.js";
import {
  InMemorySpanCollector,
  MockLLMReplay,
  assertMaxLlmCalls,
  assertNoRetryLoop,
  assertSpanOrder,
  assertToolCalled,
} from "../src/testing.js";
import { validateBatch } from "./helpers.js";

afterEach(() => anvil.setClient(null));

describe("InMemorySpanCollector", () => {
  it("captures nested traces, spans, attributes, and filters by type offline", async () => {
    const collector = new InMemorySpanCollector();
    const sentinel = {} as anvil.AnvilClient;
    anvil.setClient(sentinel);

    await collector.run(async () => {
      expect(anvil.getClient()).toBe(collector);
      await anvil.trace("agent-run", { input: { q: "weather" } }, async (t) => {
        await anvil.span(
          "plan",
          { type: "chain", attributes: { "agent.name": "planner" } },
          async (plan) => {
            await anvil.span("lookup", { type: "tool", input: { city: "berlin" } }, (tool) => {
              tool.end({ output: "20C", attributes: { cacheHit: true } });
            });
            plan.output = "planned";
          },
        );
        await anvil.span("answer", { type: "llm" }, (llm) => {
          llm.end({ output: "20C in Berlin", tokensIn: 10, tokensOut: 5 });
        });
        t.output = "20C in Berlin";
      });

      anvil.feedback({ traceId: collector.traces[0]!.id, rating: 1 });
      await anvil.flush();
    });

    expect(anvil.getClient()).toBe(sentinel);
    expect(collector.traces).toHaveLength(1);
    expect(collector.spans).toHaveLength(3);
    validateBatch(collector.traces.map((t) => t.toWire()));

    expect(collector.spansOfType("tool").map((s) => s.name)).toEqual(["lookup"]);
    expect(collector.spansOfType("llm").map((s) => s.name)).toEqual(["answer"]);
    expect(collector.spansOfType("retrieval")).toEqual([]);

    const copied = collector.traces;
    copied.pop();
    expect(collector.traces).toHaveLength(1);

    collector.clear();
    expect(collector.traces).toEqual([]);
    expect(collector.spans).toEqual([]);
  });

  it("captures errors and restores the previous client when fn throws", async () => {
    const collector = new InMemorySpanCollector();
    const sentinel = {} as anvil.AnvilClient;
    anvil.setClient(sentinel);

    await expect(
      collector.run(async () => {
        await anvil.trace("failing-run", async () => {
          await anvil.span("broken-tool", { type: "tool" }, () => {
            throw new Error("boom");
          });
        });
      }),
    ).rejects.toThrow("boom");

    expect(anvil.getClient()).toBe(sentinel);
    expect(collector.traces[0]?.status).toBe("error");
    expect(collector.spans[0]?.status).toBe("error");
    expect(collector.spans[0]?.error).toContain("boom");
  });

  it("ignores null submits and supports shutdown()", async () => {
    const collector = new InMemorySpanCollector();
    collector.submit(null as unknown as anvil.Trace);
    expect(collector.traces).toEqual([]);
    await expect(collector.shutdown()).resolves.toBeUndefined();
  });
});

describe("trajectory assertions", () => {
  it("assertToolCalled validates presence and call-count bounds", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("tools", async () => {
        await anvil.span("search", { type: "tool", input: { q: "a" } }, () => undefined);
        await anvil.span("search", { type: "tool", input: { q: "b" } }, () => undefined);
        await anvil.span("fetch", { type: "tool" }, () => undefined);
        await anvil.span("search", { type: "llm" }, () => undefined);
      });
    });

    expect(() => assertToolCalled(collector, "search")).not.toThrow();
    expect(() => assertToolCalled(collector.traces[0]!, "search", { minCalls: 2, maxCalls: 2 })).not.toThrow();
    expect(() => assertToolCalled(collector.spans, "fetch", { maxCalls: 1 })).not.toThrow();

    expect(() => assertToolCalled(collector, "missing")).toThrow(/missing.*at least 1/);
    expect(() => assertToolCalled(collector, "search", { minCalls: 3 })).toThrow(/at least 3.*got 2/);
    expect(() => assertToolCalled(collector, "search", { maxCalls: 1 })).toThrow(/at most 1.*got 2/);
    expect(() => assertToolCalled(collector, "search", { minCalls: 2, maxCalls: 1 })).toThrow(/maxCalls/);
  });

  it("assertSpanOrder checks ordered subsequences including duplicates", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("ordered", async () => {
        await anvil.span("retrieve", { type: "retrieval" }, () => undefined);
        await anvil.span("grade", { type: "custom" }, () => undefined);
        await anvil.span("search", { type: "tool" }, () => undefined);
        await anvil.span("synthesize", { type: "llm" }, () => undefined);
      });
    });

    expect(() => assertSpanOrder(collector, [])).not.toThrow();
    expect(() => assertSpanOrder(collector, ["retrieve", "search", "synthesize"])).not.toThrow();
    expect(() => assertSpanOrder(collector, ["retrieve", "synthesize"])).not.toThrow();

    expect(() => assertSpanOrder(collector, ["synthesize", "retrieve"])).toThrow(/out of order/);
    expect(() => assertSpanOrder(collector, ["search", "search"])).toThrow(/missing or out of order/);
  });

  it("assertNoRetryLoop flags consecutive identical calls regardless of key order", async () => {
    const collector = new InMemorySpanCollector();
    const circular: Record<string, unknown> = { a: 1 };
    circular.self = circular;

    await collector.run(async () => {
      await anvil.trace("retries", async () => {
        await anvil.span("search", { type: "tool", input: { a: 1, b: 2 } }, () => undefined);
        await anvil.span("search", { type: "tool", input: { b: 2, a: 1 } }, () => undefined);
        await anvil.span("search", { type: "tool", input: { a: 1, b: 2 } }, () => undefined);
        await anvil.span("other", { type: "tool", input: circular }, () => undefined);
      });
    });

    expect(() => assertNoRetryLoop(collector)).toThrow(/Retry loop detected.*search.*3 consecutive/);
    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 3 })).not.toThrow();
    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 1 })).toThrow(/max allowed: 1/);
    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 0 })).toThrow(/positive integer/);
  });

  it("assertNoRetryLoop passes when inputs differ or spans alternate", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("no-loop", async () => {
        await anvil.span("search", { type: "tool", input: { q: "first" } }, () => undefined);
        await anvil.span("search", { type: "tool", input: { q: "second" } }, () => undefined);
        await anvil.span("search", { type: "tool", input: { q: "first" } }, () => undefined);
      });
    });

    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 1 })).not.toThrow();
  });

  it("assertNoRetryLoop distinguishes Date, RegExp, URL, Map, Set, and custom toJSON inputs", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("builtins", async () => {
        await anvil.span("check", { type: "tool", input: new Date("2026-01-01T00:00:00Z") }, () => undefined);
        await anvil.span("check", { type: "tool", input: new Date("2026-01-02T00:00:00Z") }, () => undefined);
        await anvil.span("check", { type: "tool", input: /alpha/gi }, () => undefined);
        await anvil.span("check", { type: "tool", input: /beta/g }, () => undefined);
        await anvil.span("check", { type: "tool", input: new URL("https://a.example") }, () => undefined);
        await anvil.span("check", { type: "tool", input: new URL("https://b.example") }, () => undefined);
        await anvil.span("check", { type: "tool", input: new Set([1, 2]) }, () => undefined);
        await anvil.span("check", { type: "tool", input: new Set([1, 3]) }, () => undefined);
        await anvil.span("check", { type: "tool", input: new Map([["k", 1]]) }, () => undefined);
        await anvil.span("check", { type: "tool", input: new Map([["k", 2]]) }, () => undefined);
        await anvil.span("check", { type: "tool", input: { toJSON: () => ({ id: 1 }) } }, () => undefined);
        await anvil.span("check", { type: "tool", input: { toJSON: () => ({ id: 2 }) } }, () => undefined);
      });
    });

    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 1 })).not.toThrow();
  });

  it("assertNoRetryLoop treats shared non-circular references as equal to inlined copies", async () => {
    const collector = new InMemorySpanCollector();
    const shared = { x: 1 };
    const selfToJSON: { toJSON?: () => unknown } = {};
    selfToJSON.toJSON = () => selfToJSON;

    await collector.run(async () => {
      await anvil.trace("shared-refs", async () => {
        await anvil.span("lookup", { type: "tool", input: { a: shared, b: shared } }, () => undefined);
        await anvil.span("lookup", { type: "tool", input: { a: { x: 1 }, b: { x: 1 } } }, () => undefined);
        await anvil.span("loop-json", { type: "tool", input: selfToJSON }, () => undefined);
      });
    });

    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 1 })).toThrow(
      /Retry loop detected.*lookup.*2 consecutive/,
    );
    expect(() => assertNoRetryLoop(collector, { maxConsecutive: 2 })).not.toThrow();
  });

  it("assertMaxLlmCalls counts only llm spans", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("llm-budget", async () => {
        await anvil.span("draft", { type: "llm" }, () => undefined);
        await anvil.span("tool-call", { type: "tool" }, () => undefined);
        await anvil.span("refine", { type: "llm" }, () => undefined);
      });
    });

    expect(() => assertMaxLlmCalls(collector, 2)).not.toThrow();
    expect(() => assertMaxLlmCalls(collector, 1)).toThrow(/at most 1 LLM call.*got 2.*draft, refine/);
    expect(() => assertMaxLlmCalls(collector, -1)).toThrow(/non-negative integer/);
  });
});

describe("MockLLMReplay", () => {
  it("replays sequential responses, supports reset(), and throws when exhausted", async () => {
    const replay = new MockLLMReplay(["first", "second"]);
    expect(replay.call("p1")).toBe("first");
    expect(await replay.callAsync("p2")).toBe("second");
    expect(replay.callCount).toBe(2);
    expect(() => replay.call("p3")).toThrow(/exhausted.*call #3/);

    replay.reset();
    expect(replay.callCount).toBe(0);
    expect(replay.call("again")).toBe("first");
  });

  it("matches keyed prompt substrings and throws on unmatched prompts", () => {
    const replay = new MockLLMReplay({
      weather: { tempC: 20 },
      greeting: "hello",
    });
    expect(replay.call("Check the weather in Berlin")).toEqual({ tempC: 20 });
    expect(replay.call("Send a greeting")).toBe("hello");
    expect(() => replay.call("unknown request")).toThrow(/no matching response.*unknown request/);
  });

  it("round-trips JSON fixtures via saveFixture() and fromFixture()", () => {
    const dir = mkdtempSync(join(tmpdir(), "anvil-replay-"));
    try {
      const fixturePath = join(dir, "nested", "llm-fixture.json");
      const recorder = new MockLLMReplay();
      expect(recorder.record("summarize Q1", "Q1 up 12%")).toBe("Q1 up 12%");
      expect(recorder.recorded).toEqual([{ match: "summarize Q1", response: "Q1 up 12%" }]);
      recorder.saveFixture(fixturePath);

      const loaded = MockLLMReplay.fromFixture(fixturePath);
      expect(loaded.call("Please summarize Q1 revenue")).toBe("Q1 up 12%");
      expect(() => loaded.call("other")).toThrow(/no matching response/);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("integrates directly with InMemorySpanCollector via fromCollector()", async () => {
    const collector = new InMemorySpanCollector();
    await collector.run(async () => {
      await anvil.trace("agent-replay", async () => {
        await anvil.span("draft", { type: "llm", input: "draft email" }, (s) => {
          s.output = "Hello team";
        });
        await anvil.span("tool", { type: "tool", input: "ignored" }, (s) => {
          s.output = "tool-out";
        });
        await anvil.span("refine", { type: "llm", input: "refine tone" }, (s) => {
          s.output = "Dear team,";
        });
      });
    });

    const replay = MockLLMReplay.fromCollector(collector);
    expect(replay.call("Please draft email")).toBe("Hello team");
    expect(replay.call("Please refine tone")).toBe("Dear team,");
    expect(replay.callCount).toBe(2);

    const mixedCollector = new InMemorySpanCollector();
    await mixedCollector.run(async () => {
      await anvil.trace("mixed-replay", async () => {
        await anvil.span("s1", { type: "llm", input: { prompt: "structured" } }, (s) => {
          s.output = "resp-1";
        });
        await anvil.span("s2", { type: "llm", input: "plain" }, (s) => {
          s.output = "resp-2";
        });
      });
    });
    const seqReplay = MockLLMReplay.fromCollector(mixedCollector);
    expect(seqReplay.call("ignored-1")).toBe("resp-1");
    expect(seqReplay.call("ignored-2")).toBe("resp-2");
    expect(() => seqReplay.call("ignored-3")).toThrow(/exhausted/);
  });
});
