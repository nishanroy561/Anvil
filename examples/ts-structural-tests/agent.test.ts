/**
 * Glass-box structural tests for a TypeScript LLM agent using
 * `@anvil/sdk/testing` (`InMemorySpanCollector`, `MockLLMReplay`, and
 * trajectory assertions).
 *
 * Runs completely offline with zero network calls or live LLM API keys.
 */

import { describe, expect, it } from "vitest";

import * as anvil from "@anvil/sdk";
import {
  InMemorySpanCollector,
  MockLLMReplay,
  assertMaxLlmCalls,
  assertNoRetryLoop,
  assertSpanOrder,
  assertToolCalled,
} from "@anvil/sdk/testing";

interface OrderRecord {
  orderId: string;
  status: string;
  eta: string;
}

const ORDER_DB: Record<string, OrderRecord> = {
  "ORD-42": { orderId: "ORD-42", status: "Out for delivery", eta: "Today by 6 PM" },
};

async function lookupOrder(orderId: string): Promise<OrderRecord | null> {
  return anvil.span(
    "lookup_order",
    { type: "tool", input: { orderId } },
    async (toolSpan) => {
      const record = ORDER_DB[orderId] ?? null;
      toolSpan.end({ output: record ?? { error: "not_found" } });
      return record;
    },
  );
}

/**
 * Minimal multi-step support agent instrumented with Anvil spans:
 *   1. `plan` (llm) decides which order ID to inspect.
 *   2. `lookup_order` (tool) fetches the structured order record.
 *   3. `synthesize` (llm) drafts the final customer reply.
 */
async function runSupportAgent(
  question: string,
  llm: MockLLMReplay,
): Promise<string> {
  return anvil.trace("support-agent", { input: { question } }, async (rootTrace) => {
    const orderId = await anvil.span(
      "plan",
      { type: "llm", input: question, attributes: { model: "mock-replay" } },
      async (planSpan) => {
        const decision = String(await llm.callAsync(question));
        planSpan.end({ output: decision, tokensIn: 18, tokensOut: 6 });
        return decision;
      },
    );

    const record = await lookupOrder(orderId);

    const answer = await anvil.span(
      "synthesize",
      {
        type: "llm",
        input: { question, record },
        attributes: { model: "mock-replay" },
      },
      async (synthSpan) => {
        const prompt = record
          ? `Summarize order ${record.orderId}: ${record.status} (${record.eta})`
          : `Explain that order ${orderId} was not found`;
        const reply = String(await llm.callAsync(prompt));
        synthSpan.end({ output: reply, tokensIn: 24, tokensOut: 16 });
        return reply;
      },
    );

    rootTrace.output = answer;
    return answer;
  });
}

describe("glass-box structural tests for support-agent", () => {
  it("verifies tool invocation, span order, retry safety, and LLM budget", async () => {
    const collector = new InMemorySpanCollector();
    const replay = new MockLLMReplay([
      "ORD-42",
      "Your order ORD-42 is out for delivery and should arrive today by 6 PM.",
    ]);

    const answer = await collector.run(() =>
      runSupportAgent("Where is my order ORD-42?", replay),
    );

    expect(answer).toContain("ORD-42");
    expect(answer).toContain("out for delivery");
    expect(replay.callCount).toBe(2);

    expect(collector.traces).toHaveLength(1);
    expect(collector.traces[0]?.status).toBe("ok");

    assertToolCalled(collector, "lookup_order", { minCalls: 1, maxCalls: 1 });
    assertSpanOrder(collector, ["plan", "lookup_order", "synthesize"]);
    assertNoRetryLoop(collector);
    assertMaxLlmCalls(collector, 2);
  });

  it("supports prompt-keyed MockLLMReplay fixtures deterministically", async () => {
    const collector = new InMemorySpanCollector();
    const replay = new MockLLMReplay({
      "Where is my order ORD-42?": "ORD-42",
      "Out for delivery": "Order ORD-42 is on its way (ETA: Today by 6 PM).",
    });

    const answer = await collector.run(() =>
      runSupportAgent("Where is my order ORD-42?", replay),
    );

    expect(answer).toContain("ETA: Today by 6 PM");
    assertToolCalled(collector, "lookup_order", { minCalls: 1, maxCalls: 1 });
    assertSpanOrder(collector, ["plan", "lookup_order", "synthesize"]);
    assertNoRetryLoop(collector);
  });

  it("catches a runaway tool retry loop with assertNoRetryLoop", async () => {
    const collector = new InMemorySpanCollector();

    await collector.run(async () => {
      await anvil.trace("stuck-agent", async () => {
        // Simulate a buggy agent retrying the exact same tool call 3 times.
        await lookupOrder("ORD-999");
        await lookupOrder("ORD-999");
        await lookupOrder("ORD-999");
      });
    });

    assertToolCalled(collector, "lookup_order", { minCalls: 3 });
    expect(() => assertNoRetryLoop(collector)).toThrow(/Retry loop detected.*lookup_order/);
  });

  it("catches missing tools and broken span ordering", async () => {
    const collector = new InMemorySpanCollector();
    const replay = new MockLLMReplay(["Guessed without checking the database."]);

    await collector.run(async () => {
      await anvil.trace("shortcut-agent", async () => {
        await anvil.span("synthesize", { type: "llm" }, async (s) => {
          s.end({ output: String(await replay.callAsync("shortcut")) });
        });
        await anvil.span("plan", { type: "llm" }, (s) => {
          s.end({ output: "late-plan" });
        });
      });
    });

    expect(() => assertToolCalled(collector, "lookup_order")).toThrow(
      /Expected tool "lookup_order" to be called at least 1 time/,
    );
    expect(() => assertSpanOrder(collector, ["plan", "synthesize"])).toThrow(
      /missing or out of order/,
    );
  });
});
