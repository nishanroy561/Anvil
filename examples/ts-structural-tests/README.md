# TypeScript Structural Testing for LLM Agents

This example demonstrates fast, deterministic glass-box structural testing for TypeScript LLM agents using Vitest and `@anvil/sdk/testing`.

Structural tests assert *how* an agent executes — which tools were called, in what order, without retry loops, and within an LLM call budget — without requiring live LLM API keys, a running Anvil backend, or a database.

## How It Works

This example combines three pieces from `@anvil/sdk/testing`:

- **`InMemorySpanCollector`**: Replaces the global Anvil client inside `collector.run(...)` to capture completed traces and spans in memory with zero network I/O.
- **`MockLLMReplay`**: Replays scripted LLM responses sequentially or by prompt substring match so tests are 100% deterministic.
- **Trajectory assertions**:
  - `assertToolCalled` verifies required tools were invoked within call-count bounds.
  - `assertSpanOrder` verifies spans executed in the expected sequence (`plan -> lookup_order -> synthesize`).
  - `assertNoRetryLoop` detects consecutive identical tool/LLM calls with equivalent inputs.
  - `assertMaxLlmCalls` enforces an upper bound on LLM calls per run.

## Setup & Run

Node.js 18 or later is required.

From the repository root, first build the local TypeScript SDK so its compiled `dist/` exports are available:

```bash
cd sdks/typescript
npm install
npm run build
```

Then install and run the structural test example:

```bash
cd ../../examples/ts-structural-tests
npm install
npm run typecheck
npm test
```

No API keys, running Anvil services, or external network requests are needed to run the suite.

## What `agent.test.ts` Demonstrates

1. **Happy-path trajectory verification**: Runs a multi-step support agent (`plan -> lookup_order -> synthesize`) with `InMemorySpanCollector` and sequential `MockLLMReplay`, then checks `assertToolCalled`, `assertSpanOrder`, `assertNoRetryLoop`, and `assertMaxLlmCalls`.
2. **Prompt-keyed replay**: Demonstrates matching responses by prompt substring using an object map passed to `MockLLMReplay`.
3. **Retry-loop detection**: Shows `assertNoRetryLoop` failing when an agent repeats the same tool call consecutively.
4. **Missing tool & wrong order detection**: Shows `assertToolCalled` and `assertSpanOrder` catching structural regressions when an agent skips a tool or runs steps out of order.
