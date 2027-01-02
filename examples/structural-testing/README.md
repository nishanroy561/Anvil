# Structural Testing for LLM Agents

This example demonstrates how to write fast, deterministic structural tests for LLM-based agents using Anvil's Python SDK.

Structural testing verifies the execution structure of an agent, including its traces, spans, execution order, and parent-child relationships, without requiring a live LLM provider or external database.

## How It Works

This example combines three components:

- **FakeListChatModel:** Mocks LLM responses so tests produce predictable outputs without making external API calls.
- **RunnableLambda:** Wraps the agent logic into a LangChain runnable.
- **InMemorySpanCollector:** Captures Anvil traces and spans in memory without network requests or background threads.

The test verifies that:
1. The agent returns the expected mocked response.
2. Exactly one trace is captured.
3. The trace completes successfully.
4. The expected chain and LLM spans are created.
5. The LLM span is correctly nested under the root chain span.
6. The LLM span contains the expected response.

## Installation

Python 3.11 or later is recommended.

From the repository root:

```bash
cd examples/structural-testing

python3 -m venv .venv
source .venv/bin/activate

pip install -e ../../sdks/python -e ".[dev]"
```

## Run Tests

Run the structural test using:

```bash
pytest -v
```

No API keys, running Anvil backend, database, or live LLM provider are required.

## Structural Tests vs Dataset Evaluations

Structural tests and dataset evaluations complement each other.

**Structural tests** focus on how an agent executes:
- Whether expected tools and LLM calls occur.
- Whether spans have correct parent-child relationships.
- Whether traces complete successfully.
- Whether execution follows the expected trajectory.

**Dataset evaluations** focus on what an agent produces:
- Answer correctness.
- Response quality.
- Expected outputs for representative inputs.
- Regression detection across evaluation datasets.

Structural tests provide fast feedback during development, while dataset evaluations help assess the quality of agent outputs.

## CI Integration

Structural tests can run as part of the normal Python SDK test suite and CI pipeline.

They provide deterministic checks that can catch instrumentation and execution-structure regressions before merging changes.

They can complement existing Anvil dataset evaluation gates rather than replace them.

No database migrations or external services are required.
