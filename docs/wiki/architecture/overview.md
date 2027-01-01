# Anvil Architecture Overview (As-Built)

Anvil is a ~19.8k-LOC monorepo (excluding tests) implementing a self-hosted LLM observability and evaluation platform across three services (`apps/api`, `apps/worker`, `apps/web`), two SDKs (`sdks/python`, `sdks/typescript`), shared JSON schemas (`packages/shared`), and an optional observability stack (`infra/observability`).

## System Topology

```mermaid
flowchart LR
  subgraph app["Host Application"]
    sdk["Anvil SDK<br/>(Python / TS)"]
  end

  subgraph anvil["Anvil Stack"]
    api["FastAPI (apps/api)<br/>ingest · read · auth · evals"]
    redis[("Redis 7 (AOF)<br/>Streams + rate limits + registry")]
    worker["Worker (apps/worker)<br/>9 async loops"]
    pg[("PostgreSQL 16<br/>JSONB spans + pg_trgm")]
    web["Next.js 14 (apps/web)<br/>/api proxy + UI"]
  end

  sdk -- "POST /v1/ingest (202)" --> api
  api -- "XADD (no DB write)" --> redis
  redis -- "XREADGROUP + reclaim + DLQ" --> worker
  worker -- "explicit SQL upserts" --> pg
  api -- "keyset + trigram reads" --> pg
  web -- "same-origin /api" --> api
```

- **Ingestion decoupling (ADR-0002):** `apps/api` never writes traces or feedback to Postgres on the request path; it validates, normalizes, and `XADD`s to Redis Streams. `apps/worker` consumes via consumer groups, allowing horizontal worker replicas (`docker-compose.prod.yml` runs 2 replicas).
- **Schema contract (ADR-0014):** `packages/shared/trace-schema.json` and `packages/shared/graders.json` are synced into `apps/api` and `apps/worker` by `scripts/sync_schemas.py` so services remain independently packaged.

---

## 1. `apps/api` — FastAPI Service

- **Entrypoint (`anvil_api/main.py`):**
  - Lifespan task `_refresh_backlog_gauges()` polls Redis `XLEN` for `TRACES_STREAM` and `DLQ_STREAM` every 10s so Prometheus alerts can detect a dead worker (ADR-0009).
  - Installs unified `{"error": {"code", "message"}}` error envelope (`errors.py`) with request-ID correlation, CORS (`WEB_ORIGIN`), Prometheus `/metrics`, and optional OpenTelemetry (`tracing.py`).
- **Routers (`anvil_api/routers/`):**
  - `health.py` (`/healthz` checking Postgres + Redis)
  - `auth.py` (signup, login, logout, `/auth/me`; signed `itsdangerous` session cookie + `bcrypt` password hash)
  - `projects.py` (projects + `ak_...` API key lifecycle)
  - `ingest.py` (`POST /v1/ingest` batch validation, normalization, rate-limiting, `XADD` to Redis)
  - `traces.py` (keyset-paginated trace list, `pg_trgm` free-text search with 3-char minimum, trace detail + spans, batched trace deletion, overview metrics)
  - `datasets.py` (datasets, trace promotion copying payloads per ADR-0018, item CRUD)
  - `eval_runs.py` (grader catalog from `graders_catalog.json` + Redis worker announcement & `announced_judges_available`, run creation/cancel/results, statistical comparison via `services/analysis.py`)
  - `eval_schedules.py` (recurring dataset eval runs: UTC cron or `interval_hours`, `enabled`, `next_run_at`; shares run validation with `eval_runs.py`)
  - `prompts.py` (prompt registry: templates are archived, never deleted; versions are immutable and numbered under a row lock on the template)
  - `monitors.py` (cron-validated scheduled monitors, monitor scores/samples)
  - `alerts.py` (alert rules, webhook config, alert event history)
  - `feedback.py` (`POST /v1/feedback` queued to Redis, failure inbox query)
  - `usage.py` (monotonic `org_usage` monthly rollups + `RETENTION_DAYS` reporting)
- **Database Schema (`anvil_api/models/` & `alembic/versions/`):**
  - **Core:** `organizations`, `users`, `projects`, `api_keys`, `org_usage`
  - **Tracing:** `traces`, `spans`, `feedback`
  - **Evaluation:** `datasets`, `dataset_items`, `eval_runs`, `eval_schedules`, `eval_results`
  - **Prompts:** `prompt_templates`, `prompt_versions`
  - **Monitoring:** `alert_rules`, `alert_events`, `monitor_configs`, `monitor_scores`
- **Auth & Tenancy (`auth.py`, `deps.py`):**
  - Evaluates either session cookie or `Authorization: Bearer ak_...` (ADR-0021). `project_id` is always derived from the credential; cross-tenant access returns `404`.
  - API keys carry a scope (`ingest`, `read` or `full`) and an optional `expires_at`, both enforced in `auth.py`: an expired key returns `401`, a wrong scope returns `403`. Reading the alert webhook URL needs a `full` key or a session.
  - Fixed-window Redis rate limiting (`services/rate_limit.py`, ADR-0007) across auth, ingest, feedback, and dashboard reads.

---

## 2. `apps/worker` — Background Worker

- **Entrypoint (`anvil_worker/main.py`):**
  - Starts Prometheus metrics server (`:9101`), optional OTel tracing, and loads pricing resolvers, graders, and alert channels (built-ins + entry-point plugins unless `DEPLOYMENT_MODE=cloud`, ADR-0012).
  - Runs 9 concurrent asyncio loops with graceful `SIGINT`/`SIGTERM` drain:
    1. `Announcer` (`announce.py`) — publishes installed grader metadata and `judges_available()` to Redis (ADR-0023).
    2. `IngestConsumer` (`ingest_consumer.py`) — consumes trace batches via shared `StreamGroup` (`streams.py`) and `parse_uuid()` (`derive.py`) with tenant + monotonic completion guards (ADR-0003), merging of traces split over several batches (`merge_traces()` in `derive.py`), pending-entry reclaim, and DLQ after 5 failed deliveries; derives cost via `pricing.py`.
    3. `run_reaper` (`ingest_consumer.py`) — marks stale `in_progress` traces as `abandoned`.
    4. `FeedbackConsumer` (`feedback_consumer.py`) — consumes feedback events via shared `StreamGroup` (`streams.py`) and `parse_uuid()` (`derive.py`), retrying/deferring if the target trace has not yet landed in Postgres, then upserting per `(trace_id, user_ref)`.
    5. `EvalRunner` (`eval_runner.py`) — claims queued eval runs, sweeps up queued or orphaned runs left untouched for `eval_stale_run_s`, executes deterministic graders (`graders/deterministic.py`) and LLM judges (`graders/judges.py` via `providers.py`), handles heartbeats/reclaim, and optionally traces judge calls into an internal Anvil project (`dogfood.py`, ADR-0017).
    6. `EvalScheduler` (`eval_scheduler.py`) — creates runs for due `eval_schedules`, advancing `next_run_at` in the same row-locked transaction so replicas never start a slot twice. Missed slots collapse into one run; a slot that starts nothing records why in `last_error`.
    7. `Sampler` (`sampler.py`) — evaluates due `monitor_configs` on cron schedules and scores sampled traces.
    8. `Alerter` (`alerter.py`) — evaluates `alert_rules` and dispatches webhooks/plugin channels (`channels.py`).
    9. `Retention` (`retention.py`) — runs daily batched deletes when `RETENTION_DAYS` is set and computes monotonic `org_usage` rollups (ADR-0022).
- **SQL Ownership (`tables.py`):** Defines lightweight SQLAlchemy Core table references rather than importing `anvil_api.models` (ADR-0014).

---

## 3. `apps/web` — Next.js 14 Dashboard

- **Routing (`src/app/`):**
  - Auth: `/login`, `/signup`
  - Project-scoped (`/p/[projectId]/`): `traces`, `inbox` (failure inbox), `datasets`, `datasets/[datasetId]`, `evals`, `evals/new`, `evals/[runId]`, `evals/compare`, `monitors`, `alerts`, `settings`
  - Trace detail: `/traces/[traceId]`
- **Core UI & Data Layer:**
  - `src/lib/api.ts` & `src/lib/types.ts`: typed client targeting `/api` (rewritten by Next.js to `WEB_API_BASE_URL`).
  - `Sidebar.tsx`: responsive desktop `w-56` rail + mobile slide-over navigation drawer (`< md`).
  - `Waterfall.tsx` + `SpanDetail.tsx` + `lib/waterfall.ts`: timeline waterfall with orphan-tolerant nesting and span inspector.
  - `OverviewCharts.tsx` (Recharts), `TracesTable.tsx` (`@tanstack/react-virtual`), `UsagePanel.tsx`.
  - Feature components: `alerts/{CreateRuleForm,EventRow,WebhookPanel}.tsx`, `monitors/{CreateMonitorForm,MonitorCard}.tsx`, `landing/HeroWaterfall.tsx`, `evals/{AddToDataset,CompareAgainst,CompareTable,GraderPicker,ItemDiff,RunResults,RunStatus}.tsx`.

---

## 4. SDKs & Shared Tooling

- **Python SDK (`sdks/python/anvil_sdk/`):** `anvil-sdk` 0.1.0 on PyPI. Bounded background queue (`_client.py`), contextvar span tree (`_tracer.py`), wire normalization/truncation (`_wire.py`), LangChain callback (`langchain.py`), and `anvil` CLI (`cli.py` for `anvil eval run` CI gating).
- **TypeScript SDK (`sdks/typescript/src/`):** `@anvil/sdk` mirroring the Python client/tracer/wire contract using `AsyncLocalStorage`.
- **Verification:**
  - 5 unit/integration test suites (559 tests passing, 9 skipped).
  - `scripts/feature_sweep.py` (88 real-HTTP checks across all user-facing endpoints).
  - `scripts/loadtest_ingest.py`, `scripts/loadtest_reads.py`, and subsystem acceptance scripts.
