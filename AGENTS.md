# AGENTS.md — Anvil

Anvil is a self-hosted, MIT-licensed LLM observability and evaluation platform (**trace → user complaint → dataset → score & compare → CI gate**, plus scheduled live-traffic monitors).

## Reading Order

1. `docs/wiki/index.md` — current architecture overview, refactor backlog, and recent log.
2. `STATUS.md` — session handoff, verified state, and open product decisions.
3. `plan.md` — phase order, acceptance criteria, and edge-case checklist.
4. `plan/adr/README.md` — 23 Architecture Decision Records (settled decisions; do not relitigate Accepted ADRs).

## Repository Map

| Path | Purpose |
|---|---|
| `apps/api/` | FastAPI service (`anvil_api`): auth, ingest, query/read APIs, datasets, eval runs, monitors, feedback, usage, Prometheus `/metrics`. |
| `apps/worker/` | Asyncio worker (`anvil_worker`): Redis Stream consumers, stale-trace reaper, eval runner + graders/judges, monitor sampler, alerter, retention. |
| `apps/web/` | Next.js 14 App Router + Tailwind dashboard, proxying `/api/*` to `apps/api`. |
| `sdks/python/` | `anvil-sdk` (published on PyPI) + LangChain callback + `anvil` CLI for CI gating. |
| `sdks/typescript/` | `@anvil/sdk` TypeScript client + tracer. |
| `packages/shared/` | Canonical JSON schemas (`trace-schema.json`, `graders.json`), synced into `apps/api` and `apps/worker` via `scripts/sync_schemas.py`. |
| `examples/` | `demo-rag-app/` (instrumented FastAPI RAG demo + seeder), `ci-gate/` (GitHub Actions workflow), `plugin-example/` (grader + alert channel). |
| `scripts/` | End-to-end acceptance scripts (`feature_sweep.py`, `loadtest_ingest.py`, `loadtest_reads.py`, etc.). |
| `infra/observability/` | Optional Prometheus, Grafana, Tempo, and OTel Collector configs. |

## Non-Negotiable Architectural Invariants

1. **Tenant isolation:** `project_id` always comes from the resolved credential (session cookie or `ak_...` API key), never from a request body. Cross-tenant reads return **404**, never 403.
2. **Async ingest path:** `POST /v1/ingest` pushes to Redis Streams (`XADD`) and never writes to Postgres on the request path (ADR-0002).
3. **Worker owns Postgres writes:** `apps/worker` persists via explicit SQL (`anvil_worker/tables.py`) with tenant + monotonic completion guards and has no dependency on `anvil_api` (ADR-0003, ADR-0014).
4. **Honest evaluation:** Recorded output (`metadata.recorded_output`) is kept separate from `expected_output` (ADR-0018); small-*n* (<30 paired items) or zero-straddling comparisons return `inconclusive` (ADR-0008); errored items are excluded from means (`null` if all error).
5. **SDK safety:** SDKs emit traces once at completion into a bounded non-blocking queue and never crash the host app (ADR-0013, ADR-0015).
6. **UTC everywhere:** Store and bucket in UTC; timezone rendering is frontend-only.
7. **Keyless mocked tests:** Automated tests mock all LLM calls (`FakeListChatModel` / `respx`).
8. **Frontend heads-up:** Per `CLAUDE.md`, ask the user before making changes under `apps/web/`.

## Health & Verification Commands

- **Typecheck:** `make typecheck` (`apps/web` + `sdks/typescript`)
- **Lint:** `uvx ruff check apps/api apps/worker sdks/python examples/demo-rag-app examples/plugin-example scripts`
- **Tests:** `make test` (all 5 suites; requires Postgres + Redis via `make up-svc` or `docker compose up -d --wait`)
- **Dead code:** `make deadcode` (`knip` for JS/TS + `vulture` for Python)
- **Live HTTP breadth sweep:** `uv run --with httpx --with asyncpg python scripts/feature_sweep.py`
