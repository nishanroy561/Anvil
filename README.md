<div align="center">
  <img src="./docs/anvil-icon.svg" alt="Anvil logo" width="120" height="120" />
  <h1>Anvil</h1>
  <p>
    Self-hosted observability and evaluation for LLM features in production.<br />
    Trace every AI request, promote real user complaints into regression datasets, score prompt and model changes with honest statistics, and gate pull requests in CI.
  </p>
  <p>
    <strong><a href="DEMO.md">5-minute demo</a></strong> ·
    <strong><a href="#use-anvil-on-a-real-project">Use on a real project</a></strong> ·
    <strong><a href="https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3Awoc-2027">ECWoC'27 issues</a></strong> ·
    <strong><a href="CONTRIBUTING.md">Contributing guide</a></strong> ·
    <strong><a href="https://discord.gg/H3UG2Uv9C">Join Discord</a></strong>
  </p>
  <p>
    <a href="https://pypi.org/project/anvil-sdk/"><img src="https://img.shields.io/pypi/v/anvil-sdk?label=PyPI%20anvil-sdk&logo=pypi&logoColor=white&style=flat-square" alt="PyPI - anvil-sdk" /></a>
    <a href="apps/api/"><img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white&style=flat-square" alt="FastAPI" /></a>
    <a href="apps/web/"><img src="https://img.shields.io/badge/Next.js-14-000000?logo=nextdotjs&logoColor=white&style=flat-square" alt="Next.js" /></a>
    <a href="apps/api/alembic/"><img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white&style=flat-square" alt="PostgreSQL" /></a>
    <a href="apps/worker/"><img src="https://img.shields.io/badge/Redis-7%20Streams-DC382D?logo=redis&logoColor=white&style=flat-square" alt="Redis" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green?style=flat-square" alt="License: MIT" /></a>
    <a href="https://www.winterofcode.xyz"><img src="https://img.shields.io/badge/ECWoC'27-Participating%20Project-10b981?style=flat-square" alt="ECWoC'27" /></a>
    <a href="https://www.swoc.in"><img src="https://img.shields.io/badge/SWoC-Season%207-2563EB?style=flat-square" alt="SWoC Season 7" /></a>
    <a href="https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3Awoc-2027"><img src="https://img.shields.io/github/issues/nishanroy561/Anvil/woc-2027?label=woc-2027%20issues&color=7057ff&style=flat-square" alt="woc-2027 issues" /></a>
    <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen?style=flat-square" alt="PRs welcome" /></a>
    <a href="https://discord.gg/H3UG2Uv9C"><img src="https://img.shields.io/badge/Discord-Join%20Community-5865F2?logo=discord&logoColor=white&style=flat-square" alt="Discord" /></a>
  </p>
</div>

> **Participating in SWoC Season 7 & ECWoC'27!** Look for issues labeled [`SWoC27`](https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3ASWoC27) or [`woc-2027`](https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3Awoc-2027), read [CONTRIBUTING.md](CONTRIBUTING.md) and the [engineering wiki](docs/wiki/index.md), and run the entire test suite locally without any LLM API keys (`docker compose up -d postgres redis` + `make test`).

---

## Preview

### Trace waterfall & span inspector
![A trace waterfall with the span detail panel open](./docs/screenshots/trace-waterfall.jpg)

### Traces list & failure inbox
<table width="100%">
  <tr>
    <td width="50%"><img src="./docs/screenshots/traces-list.jpg" alt="Traces list with filters, latency, cost, and feedback badges" /></td>
    <td width="50%"><img src="./docs/screenshots/failure-inbox.jpg" alt="Failure inbox showing downvoted traces awaiting promotion to datasets" /></td>
  </tr>
</table>

### Usage & retention
![Usage rollups and retention window panel](./docs/screenshots/usage-panel.jpg)

---

## Why Anvil

When you ship an LLM feature, you hit the same three problems in order:

1. **It broke and you cannot see why.** The answer is wrong, but the failure is buried inside a chain — retrieval returned the wrong chunk, the prompt template dropped a variable, or the model ignored context.
2. **You changed the prompt and do not know if it helped.** Testing five examples by hand looks better, so you ship — and two weeks later another case silently regresses.
3. **Your users know about failures you don't.** Someone got a bad answer in production and clicked thumbs-down, and that exact edge case is missing from your eval suite.

Anvil closes that loop: **trace → user complaint → dataset → score & compare → CI gate**, with your test suite growing directly from observed production failures.

| Capability | What it does |
|---|---|
| **Trace Waterfalls** | Full execution tree per request: retrieval chunks, prompts, models, tokens, per-step latency, and computed USD cost |
| **Failure Inbox** | Triage queue of thumbs-down traces not yet in a dataset; drains as you promote |
| **Datasets** | Promote real traces; items copy their payloads so they outlive trace retention ([ADR-0018](plan/adr/0018-recorded-output-is-kept-apart-from-expected-output.md)) |
| **Graders** | 8 deterministic checks + 7 LLM judges, or [write your own plugin](PLUGINS.md) |
| **Honest Comparisons** | Paired bootstrap and exact McNemar — explicitly reports `inconclusive` when *n* < 30 or confidence intervals cross zero ([ADR-0008](plan/adr/0008-small-n-statistics.md)) |
| **CI Gate** | `anvil eval run` CLI with threshold exit codes for GitHub Actions ([example workflow](examples/ci-gate/)) |
| **Scheduled Evals** | Re-run a dataset eval on a UTC cron or every *n* hours (`/v1/eval-schedules`) to catch silent upstream model drift |
| **Prompt Registry** | Named prompts with immutable numbered versions and a diff between any two (`/v1/projects/{id}/prompts`) |
| **Live Monitors** | Sample and score live traffic on a cron schedule; alert on drift, cost, or latency via webhooks |
| **Self-Observability** | Built-in Prometheus metrics, Grafana dashboards, and OpenTelemetry tracing into Tempo |

> **Two opinions worth knowing about:** Anvil is MIT-licensed and complete with no paid tiers or usage quotas ([ADR-0019](plan/adr/0019-fully-open-source-no-commercial-tiers.md)), and it refuses to fake confidence — comparisons return `inconclusive` on small *n* (<30) or zero-straddling CIs, missing grader config keys are rejected at run creation, and errored graders report `mean: null` instead of `0`.

---

## Quickstart

**Prerequisites:** Docker (Docker Desktop, OrbStack, or Docker Engine with Compose v2) and Git.

```bash
git clone https://github.com/nishanroy561/Anvil.git
cd Anvil
cp .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m anvil_api.seed
```

1. `docker compose up -d --build --wait` starts Postgres and Redis, applies Alembic migrations (`migrate`), and waits until `api`, `worker`, and `web` are **healthy**.
2. `anvil_api.seed` prints a demo project ID and an API key (`ak_...`, shown once).
3. Open **<http://localhost:3000>** and sign in with `demo@anvil.dev` / `demo1234`.

Want to see the whole loop in 5 minutes? Follow **[`DEMO.md`](DEMO.md)** from a seeded RAG trace all the way to a CI gate.

---

## Use Anvil on a Real Project

### 1. Create a project & API key

Sign in at **<http://localhost:3000>**, open **Settings → API keys**, create a key (e.g. `production`), and copy the `ak_...` secret (shown once).

### 2. Install the SDK

```bash
# Python (published on PyPI)
pip install anvil-sdk
pip install "anvil-sdk[langchain]"   # LangChain callback handler
pip install "anvil-sdk[cli]"         # `anvil` CLI for CI gating
```

```bash
# TypeScript / Node.js 18+ (from local checkout while npm scope is finalized)
npm install /path/to/Anvil/sdks/typescript
```

### 3. Configure & instrument your app

```bash
export ANVIL_API_KEY="ak_..."
export ANVIL_BASE_URL="http://localhost:8000"   # or https://anvil.your-domain.com
```

**Python (`@anvil.observe` + PII redaction):**

```python
import anvil_sdk as anvil

anvil.init(
    redact=lambda text: text.replace("@", "[redacted]") if isinstance(text, str) else text,
)

@anvil.observe(type="llm", name="answer_question")
def answer(question: str) -> str:
    with anvil.span("retrieve", type="retrieval", input=question):
        docs = search_kb(question)
    return call_llm(question, docs)
```

**Python (LangChain callback):**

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

- **Kill-safe by design ([ADR-0013](plan/adr/0013-sdk-never-blocks.md)).** Traces go to a bounded in-memory queue flushed in the background; if Anvil is down or slow, the SDK drops the oldest entries, counts them in `anvil.stats()`, and never blocks or crashes your app.

### 4. Wire end-user feedback

```python
anvil.feedback(
    trace_id,
    -1,
    comment="It said 5 days, but my refund took three weeks",
    user_ref=user.id,
)
```

If a vote arrives before its trace finishes persisting, the worker defers and retries it until the trace lands, then surfaces it in **Failure Inbox** (`/inbox`).

### 5. Enable LLM judges (optional)

The 8 deterministic graders (`valid_json`, `contains`, `not_contains`, `length_bounds`, `exact_match`, `citation_present`, `regex_match`, `starts_with_or_ends_with`) work out of the box. To enable the 7 LLM judges (`accuracy`, `hallucination`, `tone`, `custom`, `mast_failure_classifier`, `trail_issue_localizer`, `pairwise_judge`):

```bash
# Add ANTHROPIC_API_KEY, GOOGLE_API_KEY, or GROQ_API_KEY to .env, then rebuild the worker:
WORKER_EXTRAS=[judges,otel] docker compose up -d --build worker
```

The worker announces judge SDK availability over Redis ([ADR-0023](plan/adr/0023-worker-announces-its-grader-registry-over-redis.md)); the UI automatically disables judges with a hint until the worker is built with `[judges]`.

### 6. Gate pull requests in CI

```bash
anvil eval run \
  --dataset user-reported \
  --config examples/ci-gate/eval.yaml \
  --min-score contains=0.90
```

See [`examples/ci-gate/`](examples/ci-gate/) for a complete GitHub Actions workflow.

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

- **No DB writes on the ingest path ([ADR-0002](plan/adr/0002-redis-streams-for-buffer-and-jobs.md)).** `POST /v1/ingest` pushes to Redis Streams (`XADD`), absorbing bursts without Postgres contention.
- **Worker-owned writes ([ADR-0003](plan/adr/0003-idempotent-ingestion-guarded-upserts.md), [ADR-0014](plan/adr/0014-worker-owns-its-write-sql.md)).** `apps/worker` persists via explicit SQL with tenant and monotonic completion guards, pending-entry reclaim, and a DLQ after 5 failed deliveries.
- **Tenant isolation.** `project_id` always resolves from the credential (session cookie or `ak_...` key), never from a request body; cross-tenant reads return `404`.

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
| [`docs/methodology.md`](docs/methodology.md) | Research and statistical methodology: bootstrap CIs, McNemar/Wilcoxon, `MIN_N = 30`, recorded-vs-expected separation, anytime-valid drift, and structural agent testing |
| [`plan/`](plan/) | Subsystem specs and [25 Architecture Decision Records](plan/adr/README.md) |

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

All automated tests mock LLM calls and run without external API keys:

| Command | Purpose |
|---|---|
| `make typecheck` | Run `tsc --noEmit` across `apps/web` and `sdks/typescript` |
| `make lint` | Run `ruff check` across all 6 Python trees |
| `make deadcode` | Run `knip` (JS/TS) and `vulture` (Python) |
| `make test` | Run all 5 test suites (`api`, `worker`, `sdk-py`, `sdk-ts`, `demo`) |
| `make build-web` | Build the production Next.js bundle |
| `uv run --with httpx --with asyncpg python scripts/feature_sweep.py` | Run 88 live HTTP checks against the running Compose stack |

---

## Deployment & Operations

For single-host production deployments, use the production Compose overlay (two worker replicas, non-root containers, healthchecks, unpublished DB ports, mandatory `SECRET_KEY`):

```bash
cp .env.example .env
# Set SECRET_KEY, WEB_ORIGIN, FORWARDED_ALLOW_IPS, and Postgres password
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
```

- **[`DEPLOY.md`](DEPLOY.md)** — Reverse proxy setup, `SECRET_KEY`, `FORWARDED_ALLOW_IPS`, `WEB_API_BASE_URL` build arg, and DB password hardening.
- **[`OPERATIONS.md`](OPERATIONS.md)** — Postgres & Redis AOF backups/restores, upgrade order, scaling notes, and incident runbooks.
- **[`docs/observability.md`](docs/observability.md)** — Prometheus, Grafana, and Tempo observability walkthrough, `/metrics` reference, and sample alert rules.
- **[`RELEASING.md`](RELEASING.md)** — SemVer policy ([ADR-0024](plan/adr/0024-versioning-and-deprecation-policy.md)) and PyPI Trusted Publishing checklist.

---

## Contributing — SWoC Season 7 & ECWoC'27

Anvil is a participating open-source project in **SWoC Season 7 (Social Winter of Code)** and **ECWoC'27 (Elite Coders Winter of Code '27)**. Look for issues labeled [`SWoC27`](https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3ASWoC27) or [`woc-2027`](https://github.com/nishanroy561/Anvil/issues?q=is%3Aissue+is%3Aopen+label%3Awoc-2027) to get started, and join the [Anvil Discord](https://discord.gg/H3UG2Uv9C) for questions and discussion; contributions of all sizes are welcome.

1. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`docs/wiki/`](docs/wiki/index.md) to understand the codebase invariants.
2. **Comment `/claim` (or `/assign`) on an unassigned issue** to auto-assign yourself (max **2** open issues at a time; comment `/unclaim` or `/unassign` anytime to release).
3. Fork the repository and branch from `main` (`git checkout -b feat/your-feature`).
4. Verify `make typecheck && make lint && make deadcode && make test` passes before opening a PR.

### Great Areas to Contribute

- **Custom Graders & Alert Channels:** Build plugins using [`PLUGINS.md`](PLUGINS.md) and [`examples/plugin-example/`](examples/plugin-example/).
- **SDK Integrations:** Add instrumentation adapters (OpenAI Agents SDK, LlamaIndex, Vercel AI SDK) while keeping non-blocking safety ([ADR-0013](plan/adr/0013-sdk-never-blocks.md)).
- **Dashboard & Eval UX:** Improve trace filtering, comparison charts, or mobile polish in [`apps/web/`](apps/web/).
- **Benchmarks & Examples:** Expand ingestion/query benchmarks or add real-world example apps under [`examples/`](examples/).

Maintained by **Nishan Roy** ([@nishanroy561](https://github.com/nishanroy561)).

## License

MIT — see [LICENSE](LICENSE).
