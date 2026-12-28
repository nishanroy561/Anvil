# Anvil

**Self-hosted observability and evaluation for LLM features in production.** Trace
every AI request, turn real user complaints into regression datasets, score
prompt and model changes with honest statistics, and gate pull requests in CI.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![PyPI - anvil-sdk](https://img.shields.io/pypi/v/anvil-sdk?label=PyPI%20anvil-sdk)](https://pypi.org/project/anvil-sdk/)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Node 20+](https://img.shields.io/badge/node-20%2B-blue)
[![ECWoC'27](https://img.shields.io/badge/ECWoC'27-Participating%20Project-10b981)](https://www.winterofcode.xyz)

[Quickstart](#quickstart) · [Use on a Real Project](#use-anvil-on-a-real-project) · [Architecture](#architecture) · [Local Development](#local-development) · [Deployment & Ops](#deployment--operations) · [Contributing & ECWoC'27](#contributing--ecwoc27)

---

Self-hosted, MIT-licensed, and complete. There is no paid tier, no usage quota,
and no hosted upsell — `docker compose up` gives you the entire platform
([ADR-0019](plan/adr/0019-fully-open-source-no-commercial-tiers.md)).

![A trace waterfall with the span detail panel open](docs/screenshots/trace-waterfall.jpg)

---

## Why Anvil

When you ship an LLM feature, you hit the same three problems in order:

1. **It broke and you cannot see why.** The answer is wrong, but the failure is
   buried inside a chain — retrieval returned the wrong chunk, the prompt
   template dropped a variable, or the model ignored context. Standard logs only
   show the final input and output.
2. **You changed the prompt and do not know if it helped.** Testing five examples
   by hand looks better, so you ship — and two weeks later another case
   silently regresses.
3. **Your users know about failures you don't.** Someone got a bad answer in
   production and clicked thumbs-down, and that exact edge case is missing from
   your eval suite.

Anvil closes that loop: **trace → user complaint → dataset → score & compare →
CI gate**, with your test suite growing directly from observed production
failures.

## What You Get

| Capability | What it does |
|---|---|
| **Trace Waterfalls** | Full execution tree per request: retrieval chunks, prompts, models, tokens, per-step latency, and computed USD cost |
| **Failure Inbox** | Triage queue of thumbs-down traces not yet in a dataset; drains as you promote |
| **Datasets** | Promote real traces; items copy their payloads so they outlive trace retention ([ADR-0018](plan/adr/0018-recorded-output-is-kept-apart-from-expected-output.md)) |
| **Graders** | 6 deterministic checks + 4 LLM judges, or [write your own plugin](PLUGINS.md) |
| **Honest Comparisons** | Paired bootstrap and exact McNemar — explicitly reports `inconclusive` when *n* < 30 or confidence intervals cross zero ([ADR-0008](plan/adr/0008-small-n-statistics.md)) |
| **CI Gate** | `anvil eval run` CLI with threshold exit codes for GitHub Actions ([example workflow](examples/ci-gate/)) |
| **Live Monitors** | Sample and score live traffic on a cron schedule; alert on drift, cost, or latency via webhooks |
| **Self-Observability** | Built-in Prometheus metrics, Grafana dashboards, and OpenTelemetry tracing into Tempo |

![The traces list with filters and the feedback column](docs/screenshots/traces-list.jpg)

![The failure inbox](docs/screenshots/failure-inbox.jpg)

### Two Opinions Worth Knowing About

- **It tells you when it cannot tell you anything.** Comparisons return
  `inconclusive` for fewer than 30 paired items, for confidence intervals
  straddling zero, and for tautological self-comparisons
  ([ADR-0008](plan/adr/0008-small-n-statistics.md)).
- **Silent passes are treated as bugs.** Missing grader config keys are rejected
  at run creation, `--min-score` targeting an absent grader fails the gate, and
  fully errored graders report `mean: null` rather than `0`.

---

## Quickstart

**Prerequisites:** Docker (Docker Desktop, OrbStack, or Docker Engine with
Compose v2) and Git.

```bash
git clone https://github.com/nishanroy561/Anvil.git
cd Anvil
cp .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m anvil_api.seed
```

1. `docker compose up -d --build --wait` starts Postgres, Redis, runs Alembic
   migrations (`migrate`), and waits until `api`, `worker`, and `web` are all
   **healthy**.
2. `anvil_api.seed` prints a demo project ID and an API key (`ak_...`, shown
   once).
3. Open **<http://localhost:3000>** and sign in with `demo@anvil.dev` /
   `demo1234`.

Want to see the full workflow in action? Follow **[`DEMO.md`](DEMO.md)** for a
5-minute walkthrough from a seeded RAG trace to a CI gate.

---

## Use Anvil on a Real Project

Follow these steps to wire your own Python or TypeScript LLM application into
Anvil.

### 1. Create a Project & API Key

1. Open **<http://localhost:3000>** (or your deployed Anvil URL) and sign in.
2. Go to **Settings → API keys** and create a new key (e.g., `production`).
3. Save the generated `ak_...` key — it is displayed only once.

### 2. Install the SDK

**Python** (published on [PyPI](https://pypi.org/project/anvil-sdk/)):

```bash
pip install anvil-sdk

# Optional extras:
pip install "anvil-sdk[langchain]"   # LangChain callback handler
pip install "anvil-sdk[cli]"         # `anvil` CLI for CI gating
```

**TypeScript / Node.js (18+):**

The TypeScript SDK lives in [`sdks/typescript/`](sdks/typescript/) (`@anvil/sdk`,
currently installed locally from source while npm scope publishing is finalized):

```bash
npm install /path/to/Anvil/sdks/typescript
```

### 3. Configure & Instrument Your App

Set your environment variables (defaults to `http://localhost:8000` if
`ANVIL_BASE_URL` is omitted):

```bash
export ANVIL_API_KEY="ak_..."
export ANVIL_BASE_URL="http://localhost:8000"   # or https://anvil.your-domain.com
```

**Python (`@anvil.observe` + PII redaction):**

```python
import anvil_sdk as anvil

anvil.init(
    # Reads ANVIL_API_KEY and ANVIL_BASE_URL from env automatically
    redact=lambda text: text.replace("@", "[redacted]") if isinstance(text, str) else text,
)

@anvil.observe(type="llm", name="answer_question")
def answer(question: str) -> str:
    with anvil.span("retrieve", type="retrieval", input=question):
        docs = search_kb(question)
    return call_llm(question, docs)
```

**Python (LangChain one-liner):**

```python
from anvil_sdk.langchain import AnvilCallbackHandler

handler = AnvilCallbackHandler(trace_name="ask", user_ref=user.id)
result = chain.invoke(question, config={"callbacks": [handler]})
return {"answer": result, "trace_id": handler.trace.id}
```

**TypeScript:**

```ts
import * as anvil from "@anvil/sdk";

anvil.init({
  apiKey: process.env.ANVIL_API_KEY!,
  baseUrl: process.env.ANVIL_BASE_URL ?? "http://localhost:8000",
});

await anvil.trace("ask", { input: question }, async (t) => {
  const docs = await anvil.span("retrieve", { type: "retrieval" }, () => search(question));
  t.output = await anvil.span("generate", { type: "llm" }, () => llm(docs));
});
```

> **Kill-safe by design ([ADR-0013](plan/adr/0013-sdk-never-blocks.md)):**
> Traces are queued in a bounded in-memory buffer and flushed in the background.
> If Anvil is down, slow, or unreachable, the SDK drops the oldest queued items,
> records them in `anvil.stats()`, and never blocks or crashes your application.

### 4. Wire End-User Feedback

Return `trace_id` to your frontend and send thumbs-up / thumbs-down votes:

```python
anvil.feedback(
    trace_id,
    -1,
    comment="It said 5 days, but my refund took three weeks",
    user_ref=user.id,
)
```

Feedback is safe to send immediately — if the vote arrives before its trace
finishes persisting, Anvil's worker defers and retries it until the trace lands,
then surfaces it in **Failure Inbox** (`/inbox`).

### 5. Enable LLM Judges (Optional)

The 6 deterministic graders (`valid_json`, `contains`, `not_contains`,
`length_bounds`, `exact_match`, `citation_present`) work out of the box. To
enable the 4 LLM judges (`accuracy`, `hallucination`, `tone`, `custom`):

```bash
# 1. Add at least one provider key to .env:
#    ANTHROPIC_API_KEY=... | GOOGLE_API_KEY=... | GROQ_API_KEY=...
# 2. Rebuild the worker with the [judges] extra:
WORKER_EXTRAS=[judges,otel] docker compose up -d --build worker
```

The worker announces judge SDK availability over Redis
([ADR-0023](plan/adr/0023-worker-announces-its-grader-registry-over-redis.md));
the UI automatically disables LLM judges with a hint until the worker is built
with `[judges]`.

### 6. Gate Pull Requests in CI

Promote failed traces into a dataset from the UI, then run evaluations from CI
using the `anvil` CLI:

```bash
anvil eval run \
  --dataset user-reported \
  --config examples/ci-gate/eval.yaml \
  --min-score contains=0.90
```

See [`examples/ci-gate/`](examples/ci-gate/) for a complete GitHub Actions
workflow that fails PRs on score regressions.

---

## Architecture

```mermaid
flowchart LR
  subgraph yours["Your application"]
    sdk["Anvil SDK<br/>Python / TypeScript"]
  end

  subgraph anvil["Anvil"]
    api["FastAPI<br/>ingest + read APIs"]
    redis[("Redis Streams<br/>buffer + job queue")]
    worker["Worker<br/>persist · evals · monitors<br/>alerts · retention"]
    pg[("PostgreSQL 16<br/>JSONB spans, trigram search")]
    web["Next.js dashboard"]
  end

  ci["CI: anvil eval run"]

  sdk -- "batched, non-blocking" --> api
  api -- "XADD — no DB write<br/>on the request path" --> redis
  redis -- "consumer group,<br/>guarded upserts" --> worker
  worker --> pg
  api --> pg
  web -- "same-origin /api proxy" --> api
  ci --> api
```

**Core architectural boundary:** `POST /v1/ingest` pushes batches to Redis
Streams (`XADD`) and never writes to Postgres on the request path
([ADR-0002](plan/adr/0002-redis-streams-for-buffer-and-jobs.md)). The worker
owns all Postgres writes via explicit SQL with tenant and monotonic completion
guards, pending-entry reclaim on worker crash, and a dead-letter queue after 5
failed deliveries ([ADR-0003](plan/adr/0003-idempotent-ingestion-guarded-upserts.md),
[ADR-0014](plan/adr/0014-worker-owns-its-write-sql.md)).

### Repository Map

| Path | Purpose |
|---|---|
| [`apps/api/`](apps/api/) | FastAPI service: auth, ingest, traces, datasets, evals, monitors, alerts, feedback, usage, `/metrics` |
| [`apps/worker/`](apps/worker/) | Asyncio worker: Redis Stream consumers, stale-trace reaper, eval runner, sampler, alerter, retention |
| [`apps/web/`](apps/web/) | Next.js 14 App Router + Tailwind dashboard |
| [`sdks/python/`](sdks/python/) | `anvil-sdk` (PyPI), LangChain callback, and `anvil` CLI |
| [`sdks/typescript/`](sdks/typescript/) | `@anvil/sdk` TypeScript client & tracer |
| [`packages/shared/`](packages/shared/) | Canonical JSON schemas (`trace-schema.json`, `graders.json`) |
| [`examples/`](examples/) | [`demo-rag-app/`](examples/demo-rag-app/), [`ci-gate/`](examples/ci-gate/), [`plugin-example/`](examples/plugin-example/) |
| [`scripts/`](scripts/) | End-to-end acceptance, load-test, and HTTP feature-sweep scripts |
| [`infra/observability/`](infra/observability/) | Optional Prometheus, Grafana, Tempo, and OTel Collector configs |
| [`docs/wiki/`](docs/wiki/index.md) | As-built architecture overview, engineering log, and refactor backlog |
| [`plan/`](plan/) | Subsystem specifications and [24 Architecture Decision Records](plan/adr/README.md) |

---

## Local Development

Run backing services in Docker and services natively on your host:

```bash
make up-svc          # Start Postgres + Redis
make migrate         # Apply Alembic migrations
make seed            # Create demo@anvil.dev / demo1234 + API key
make api             # FastAPI on :8000
make worker          # Background worker
make web             # Next.js dashboard on :3000
```

### Verification & Quality Gates

All automated test suites mock LLM calls and run without external API keys:

```bash
make typecheck       # tsc --noEmit (apps/web + sdks/typescript)
make lint            # ruff check across all 6 Python trees
make deadcode        # knip (JS/TS) + vulture (Python)
make test            # All 5 test suites (api, worker, sdk-py, sdk-ts, demo)
make build-web       # Production Next.js build

# Live HTTP breadth check (88 checks against running compose stack)
uv run --with httpx --with asyncpg python scripts/feature_sweep.py
```

---

## Deployment & Operations

For single-host production deployments, use the production Compose overlay (two
worker replicas, non-root containers, healthchecks, unpublished DB ports,
mandatory `SECRET_KEY`):

```bash
cp .env.example .env
# Set SECRET_KEY, WEB_ORIGIN, FORWARDED_ALLOW_IPS, and Postgres password
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

- **[`DEPLOY.md`](DEPLOY.md)** — Reverse proxy setup, `SECRET_KEY`, `FORWARDED_ALLOW_IPS`, `WEB_API_BASE_URL` build arg, and DB password hardening.
- **[`OPERATIONS.md`](OPERATIONS.md)** — Postgres & Redis AOF backups/restores, zero-downtime upgrade order, scaling notes, and incident runbooks.
- **[`RELEASING.md`](RELEASING.md)** — SemVer policy ([ADR-0024](plan/adr/0024-versioning-and-deprecation-policy.md)) and PyPI Trusted Publishing checklist.

---

## Contributing & ECWoC'27

Anvil is a participating open-source project in **ECWoC'27 (Elite Coders Winter
of Code '27)** — contribution period begins **January 16, 2027**. Look for
issues labeled **`woc-2027`** to get started; contributions of all sizes are
welcome.

### How to Contribute

1. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and the [`docs/wiki/`](docs/wiki/index.md)
   architecture overview to understand the codebase invariants.
2. Fork the repository and create a branch from `main`:
   ```bash
   git checkout -b feat/your-feature
   ```
3. Make your changes cleanly (follow [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md)).
4. Verify everything passes before opening a PR:
   ```bash
   make typecheck && make lint && make deadcode && make test
   ```
5. Open a pull request against `main` with a clear description and test evidence.

### Great Areas to Contribute

- **Custom Graders & Alert Channels:** Build and test new plugins using [`PLUGINS.md`](PLUGINS.md) and [`examples/plugin-example/`](examples/plugin-example/).
- **SDK Integrations:** Add lightweight instrumentation adapters (e.g., OpenAI Agents SDK, LlamaIndex, Vercel AI SDK) while preserving non-blocking safety ([ADR-0013](plan/adr/0013-sdk-never-blocks.md)).
- **Dashboard & Eval UX:** Improve trace filtering, comparison visualizations, or mobile responsiveness in [`apps/web/`](apps/web/).
- **Benchmarks & Examples:** Expand reproducible ingestion/query benchmarks or add real-world example apps under [`examples/`](examples/).

Maintained by **Nishan Roy** ([@nishanroy561](https://github.com/nishanroy561)).

## License

MIT — see [LICENSE](LICENSE).
