# Contributing to Anvil

Thank you for wanting to contribute to **Anvil**! Whether you are fixing a typo,
reporting a bug, building a plugin grader, or shipping a core feature for
**SWoC Season 7** or **ECWoC'27**, this guide is built to get you from a fresh
clone to a clean, review-ready pull request without guesswork.

> **New here?** Start with [`DEMO.md`](DEMO.md) to see the product loop in 5
> minutes, then browse [`docs/wiki/index.md`](docs/wiki/index.md) for the
> as-built architecture.

---

## Table of Contents

1. [Ground Rules & Expectations](#1-ground-rules--expectations)
2. [Ways to Contribute](#2-ways-to-contribute)
3. [Finding an Issue & Writing Actionable Reports](#3-finding-an-issue--writing-actionable-reports)
4. [Local Setup — Your First Green Run](#4-local-setup--your-first-green-run)
5. [Repository Map & Where to Start Reading](#5-repository-map--where-to-start-reading)
6. [Making Changes — Conventions & Playbooks](#6-making-changes--conventions--playbooks)
7. [Invariants You Must Not Break](#7-invariants-you-must-not-break)
8. [Submitting a Pull Request & Code Review](#8-submitting-a-pull-request--code-review)

---

## 1. Ground Rules & Expectations

- **Be respectful and constructive.** Follow our
  [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md): critique code, ideas, and
  tradeoffs — never people. Assume good intent when asking or answering
  questions.
- **No silent passes or guesswork.** Anvil's core philosophy is honesty about what
  is verified ([ADR-0008](plan/adr/0008-small-n-statistics.md)). Run the checks
  before opening a PR and report what you actually tested.
- **Security vulnerabilities:** Do **not** open a public GitHub issue for
  security bugs (auth bypass, tenant leakage, secret exposure). Follow
  [`SECURITY.md`](SECURITY.md) to report privately.

---

## 2. Ways to Contribute

Meaningful contributions go far beyond writing core backend or frontend code:

| Area | Examples of high-value contributions |
|---|---|
| **Bug reports & triage** | Reproducing edge cases, narrowing down failing queries or UI glitches, verifying fixes |
| **Documentation & examples** | Improving guides, adding real-world app examples under [`examples/`](examples/), fixing outdated snippets |
| **UI/UX & accessibility** | Polishing responsive layouts, keyboard navigation, contrast, and empty/error states in [`apps/web/`](apps/web/) |
| **Plugins & integrations** | Writing custom graders or alert channels ([`PLUGINS.md`](PLUGINS.md)), or SDK adapters ([`sdks/`](sdks/)) |
| **Core platform & tests** | API endpoints, worker reliability, Postgres/Redis queries, regression tests, and benchmarks |

### Non-code contributions (no code changes required)

If you want to contribute without writing application code, pick a bounded task below and start from the linked file or workflow:

- **Setup & walkthrough verification:** Follow [`DEMO.md`](DEMO.md) and [Section 4](#4-local-setup--your-first-green-run) on Windows, Linux, or macOS (Docker-only is enough) and open a bug report for any missing prerequisite, broken command, or OS difference.
- **Docs & link review:** Check [`README.md`](README.md), [`DEMO.md`](DEMO.md), [`PLUGINS.md`](PLUGINS.md), [`OPERATIONS.md`](OPERATIONS.md), and [`docs/wiki/`](docs/wiki/index.md) for outdated commands, unclear steps, or broken links.
- **Error-message clarity:** Review user-facing error messages in [`apps/api/anvil_api/`](apps/api/anvil_api/) or [`sdks/python/anvil_sdk/cli.py`](sdks/python/anvil_sdk/cli.py) and propose clearer wording with actionable next steps.
- **Bug triage & reproduction:** Pick an open bug on [GitHub Issues](https://github.com/nishanroy561/Anvil/issues), try reproducing it on `main`, and comment with your environment and narrowed steps.
- **Accessibility & UX testing:** Walk through key dashboard flows in [`apps/web/`](apps/web/) with keyboard-only navigation, browser zoom, or a screen reader. When filing feedback, share the **task you attempted**, **expected vs. actual behavior**, and **browser / OS / assistive technology** if relevant — you are never required to disclose a disability.

**Smallest setup needed:** For typos, broken links, or small doc clarifications, click the **Edit (pencil) icon** directly on GitHub to open a PR without cloning the repo. Docs-only PRs do **not** need to run `make typecheck`, `make lint`, `make deadcode`, or `make test` — just verify formatting and relative links.

**Where to ask questions:** Open a question on [GitHub Issues](https://github.com/nishanroy561/Anvil/issues), join the [Anvil Discord](https://discord.gg/H3UG2Uv9C), or reach out in the ECWoC'27 Discord / WhatsApp group before spending time on a larger change.

**Review standards & credit:** Non-code contributions are reviewed with the same care and respect as code PRs. Contributors are credited through GitHub commit/PR history and release notes; maintainers will never publish personal details beyond what you choose to share on GitHub.

---

## 3. Finding an Issue & Writing Actionable Reports

### Picking an issue

> **Rule — Get assigned first:** Comment **`/claim`** (or **`/assign`**) on an
> unassigned issue to auto-assign yourself before writing code or opening a PR
> (limit: **2** open assigned issues at a time; comment **`/unclaim`** or
> **`/unassign`** anytime to release, and idle claims with no open PR
> auto-release after **7 days**).

- Look for issues labeled **`swoc-7`**, **`woc-2027`**, **`good first issue`**,
  or **`help wanted`** on
  [GitHub Issues](https://github.com/nishanroy561/Anvil/issues).
- If an issue is unclear, ask specific questions in the issue thread before
  writing code.

### Filing a great issue

Use the templates in [`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/config.yml):

- **Bug reports ([`bug_report.yml`](.github/ISSUE_TEMPLATE/bug_report.yml)):**
  Include exact reproduction steps, expected vs. actual behavior, logs/status
  codes, and your OS / Docker / Python / Node versions.
- **Feature requests ([`feature_request.yml`](.github/ISSUE_TEMPLATE/feature_request.yml)):**
  Describe the problem first, the affected area (`apps/api`, `apps/worker`,
  `apps/web`, `sdks/*`, `plugins`, `docs`), and your proposed solution.

---

## 4. Local Setup — Your First Green Run

### Supported starting point

- **Runtimes & tools:** Python ≥ 3.11, Node.js ≥ 20, Docker with Compose v2, and
  [`uv`](https://docs.astral.sh/uv/) (used by `make test-worker` and
  `make test-demo`).
- **OS note:** Verified on macOS and Linux. On Windows where `make` may be
  absent, copy the underlying commands from [`Makefile`](Makefile) and run them
  directly.

You only need the tools for the area you are changing:

| What you are working on | Required tools | Optional / not needed |
|---|---|---|
| **Docs / Markdown only** | Git | Docker, Python, Node.js not needed |
| **Python SDK (`sdks/python/`)** | Python ≥ 3.11 | Docker not needed |
| **TypeScript SDK (`sdks/typescript/`)** | Node.js ≥ 20 (`npm ci`) | Docker not needed |
| **Dashboard (`apps/web/`)** | Node.js ≥ 20 (`npm ci`) | Docker needed only for live API data |
| **API / Worker / Full stack** | Docker Compose v2 + Python ≥ 3.11 + Node.js ≥ 20 | `make up-obs` (Prometheus/Grafana/Tempo) is optional |

### Configuration without secrets

Copy [`.env.example`](.env.example) to `.env` in the **repository root**. All
local defaults work out of the box with **no external API keys** — automated
tests mock LLM calls (`FakeListChatModel` / `respx`), and `make seed` creates a
local-only demo login (`demo@anvil.dev` / `demo1234`).

- Optional variables: `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GROQ_API_KEY`
  (only for manual LLM judge runs), and `RETENTION_DAYS` (unset = keep forever).
- **Never paste `.env` contents, `ak_...` API keys, or provider keys into
  issues, screenshots, or commits.**

### Option A — Full stack in Docker (fastest sanity check)

Run from the **repository root**:

```bash
# 1. Fork https://github.com/nishanroy561/Anvil/fork on GitHub, then clone your fork:
git clone https://github.com/<your-username>/Anvil.git
cd Anvil
git remote add upstream https://github.com/nishanroy561/Anvil.git
cp .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m anvil_api.seed
```

**How to recognize a successful run:**
1. `curl -sf http://localhost:8000/healthz` returns `{"db":true,"redis":true}`.
2. Opening **<http://localhost:3000>** lets you sign in with `demo@anvil.dev` /
   `demo1234` and view **Demo Project**.

### Option B — Host-side development (best for coding & tests)

1. **Start backing services** from the **repository root**:
   ```bash
   make up-svc
   ```
2. **Install Python packages** (in their respective directories):
   ```bash
   cd apps/api && pip install -e ".[dev]"
   cd ../worker && pip install -e ".[dev]"
   cd ../../sdks/python && pip install -e ".[dev]"
   cd ../..
   ```
3. **Install JS/TS dependencies** using committed lockfiles (`npm ci`):
   ```bash
   cd apps/web && npm ci
   cd ../../sdks/typescript && npm ci
   cd ../..
   ```
4. **Apply migrations and seed demo data** from the **repository root**:
   ```bash
   make migrate
   make seed
   ```
5. **Start the processes** in separate terminals from the **repository root**:
   ```bash
   make api       # :8000 (uvicorn --reload)
   make worker    # background worker
   make web       # :3000 (next dev)
   ```

### Your first check (smallest relevant command)

All tests build an isolated `anvil_test` database and use Redis DB 15, so
**dev data is never touched**. Run the smallest check for your change first:

| Check | Command (from repo root unless noted) | What it verifies |
|---|---|---|
| **Fast unit test (API)** | `cd apps/api && pytest tests/test_smoke.py -q` | Single-file API smoke test |
| **Python SDK unit tests** | `cd sdks/python && pytest -q` | Queue, tracer, wire schema (no Docker needed) |
| **TypeScript SDK unit tests** | `cd sdks/typescript && npm test` | Vitest suite (no Docker needed) |
| **Linter (Python)** | `uvx ruff check <path>` (or `make lint`) | Style & imports via root [`ruff.toml`](ruff.toml) |
| **Typecheck (JS/TS)** | `make typecheck` | `tsc --noEmit` in `apps/web` + `sdks/typescript` |
| **Dead code** | `make deadcode` | `knip` (JS/TS) + `vulture` (Python) |
| **Full test suite** | `make test` | All 5 suites (`api`, `worker`, `sdk-py`, `sdk-ts`, `demo`) |
| **Production web build** | `make build-web` | Next.js production bundle (`apps/web`) |

### Common setup issues

- **Port already in use (`5432`, `6379`, `8000`, `3000`):** Stop local Postgres/Redis or an older container (`docker compose ps`, `docker compose down`).
- **Tests report `services unavailable` and skip:** Start Postgres and Redis first with `make up-svc` from the repository root.
- **LLM judges appear disabled in the Eval UI:** Expected on the default worker image; rebuild with `WORKER_EXTRAS=[judges,otel] docker compose up -d --build worker` only if testing live judges.

For production reverse-proxy, backup, and incident troubleshooting, see
[`DEPLOY.md`](DEPLOY.md) and [`OPERATIONS.md`](OPERATIONS.md).

---

## 5. Repository Map & Where to Start Reading

```
apps/api/         FastAPI: auth, ingest, traces, datasets, evals, monitors, alerts, feedback, usage
apps/worker/      Asyncio worker: Redis Stream consumers, reaper, eval runner, sampler, alerter, retention
apps/web/         Next.js 14 App Router + Tailwind dashboard
sdks/python/      anvil-sdk (PyPI) + LangChain callback + `anvil` CLI
sdks/typescript/  @anvil/sdk TypeScript client & tracer
packages/shared/  Canonical JSON schemas (synced into API and worker via scripts/sync_schemas.py)
examples/         demo-rag-app · ci-gate · plugin-example
docs/wiki/        As-built architecture overview, engineering log, and refactor backlog
plan/             Subsystem specs and 24 Architecture Decision Records (ADRs)
scripts/          Acceptance, load-test, schema-sync, and HTTP feature-sweep scripts
infra/            Prometheus / Grafana / Tempo / OTel Collector configs
```

**Best 5 files to read first:**

1. [`apps/api/anvil_api/errors.py`](apps/api/anvil_api/errors.py) — unified API error envelope.
2. [`apps/api/anvil_api/routers/ingest.py`](apps/api/anvil_api/routers/ingest.py) — rate limit → validation → backpressure → `XADD` layering.
3. [`apps/worker/anvil_worker/ingest_consumer.py`](apps/worker/anvil_worker/ingest_consumer.py) — `StreamGroup`, guarded upserts, reclaim, and DLQ.
4. [`apps/api/anvil_api/services/analysis.py`](apps/api/anvil_api/services/analysis.py) — honest statistical comparison (`inconclusive` rules, ADR-0008).
5. [`apps/api/tests/conftest.py`](apps/api/tests/conftest.py) — `tenant_factory`, `anvil_test` DB, and Redis DB 15 fixtures.

---

## 6. Making Changes — Conventions & Playbooks

### Branching & Commits

- Always branch from `upstream/main` using a clear prefix: `feat/...`, `fix/...`,
  `refactor/...`, `docs/...`, `chore/...`, then push to your fork (`origin`) and
  open a PR targeting `nishanroy561/Anvil:main`:
  ```bash
  git fetch upstream
  git checkout -b feat/your-change upstream/main
  # ... make changes and commit ...
  git push -u origin feat/your-change
  ```
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`,
  `fix:`, `refactor:`, `docs:`, `chore:`).

### General Python & API Rules

- **Formatting & lint:** Root [`ruff.toml`](ruff.toml) (`line-length = 100`,
  `target-version = "py311"`). Run `make lint` before committing.
- **Async throughout:** Never block the event loop in `apps/api` or
  `apps/worker`.
- **No cross-service imports:** `apps/api` must never import `apps/worker` and
  vice versa ([ADR-0014](plan/adr/0014-worker-owns-its-write-sql.md)). Shared
  schemas live in `packages/shared/` and sync via
  [`scripts/sync_schemas.py`](scripts/sync_schemas.py).
- **Error envelope:** Always raise `HTTPException` with
  `detail={"code": "...", "message": "..."}` via
  [`apps/api/anvil_api/errors.py`](apps/api/anvil_api/errors.py).
- **Rate limiting:** New unauthenticated or cost-driving routes need a Redis
  fixed-window limit ([`rate_limit.py`](apps/api/anvil_api/services/rate_limit.py))
  and documentation in `.env.example`.
- **Logging:** Use `logging.getLogger(__name__)` — never `print`.

### Testing Rules

Every new API feature should include:
1. A **happy-path test**.
2. A **tenancy test** proving another tenant receives `404` (never `403`).
3. An **error-shape test** verifying `{"error": {"code", "message"}}`.
4. A **rate-limit test** if the route is rate-limited.

### Subsystem Playbooks

- **Adding an API endpoint:** Add the route under
  [`apps/api/anvil_api/routers/`](apps/api/anvil_api/routers/) (note: monitors
  live in `monitors.py`, alert rules/events/webhooks live in `alerts.py`), add
  Pydantic schemas under [`schemas/`](apps/api/anvil_api/schemas/), register new
  routers in [`main.py`](apps/api/anvil_api/main.py), resolve project ownership
  via `owned_project()` in [`deps.py`](apps/api/anvil_api/deps.py), and return
  `503` if Redis is unavailable.
- **Changing the DB schema:** Update models in
  [`apps/api/anvil_api/models/`](apps/api/anvil_api/models/), generate a **new**
  Alembic migration (`cd apps/api && python -m alembic revision --autogenerate -m "..."`),
  never edit `0001_initial_schema.py`, verify on a clean DB (`make clean && make up-svc && make migrate`),
  and update [`apps/worker/anvil_worker/tables.py`](apps/worker/anvil_worker/tables.py)
  if the worker queries the table.
- **Writing a grader or plugin:** Follow [`PLUGINS.md`](PLUGINS.md). Built-in
  graders live in [`apps/worker/anvil_worker/graders/`](apps/worker/anvil_worker/graders/);
  update [`packages/shared/graders.json`](packages/shared/graders.json) and run
  `scripts/sync_schemas.py` to sync API and worker catalogs.
- **Modifying worker consumers:** Use `StreamGroup` from
  [`apps/worker/anvil_worker/streams.py`](apps/worker/anvil_worker/streams.py),
  `transaction()` from [`db.py`](apps/worker/anvil_worker/db.py), and
  implement `stop()` for graceful `SIGINT`/`SIGTERM` draining.
- **Modifying the frontend (`apps/web/`):** Use the same-origin `/api` proxy
  (never hard-code `localhost:8000`), keep components focused under
  `src/components/`, ensure `min-w-0` / responsive layouts on both `1440x900`
  and `390x844`, and verify `make typecheck`, `make deadcode`, and
  `make build-web`.
- **Modifying SDKs (`sdks/`):** Preserve the prime directive — **never block or
  crash the host app** ([ADR-0013](plan/adr/0013-sdk-never-blocks.md)). If
  `redact` raises, drop the payload rather than shipping un-scrubbed data.

---

## 7. Invariants You Must Not Break

| Invariant | Where it lives | Why |
|---|---|---|
| Wrong password & unknown email return byte-identical `401` | `test_auth.py` | No user enumeration |
| Every error response uses `{"error": {"code", "message"}}` | `test_error_envelope.py` | Consistent client parsing |
| Cross-tenant reads/writes return `404`, never `403` | `test_tenancy.py` | Tenant isolation |
| Ingest never writes to Postgres on the request path | `test_ingest.py` | Burst absorption ([ADR-0002](plan/adr/0002-redis-streams-for-buffer-and-jobs.md)) |
| Dataset items copy payloads; `source_trace_id` is `SET NULL` | `test_datasets.py` | Datasets outlive retention |
| Eval `item_ids` snapshot is frozen at run start | `eval_runner.py` | Reproducible comparisons |
| `updated_at` on `eval_runs` is the heartbeat/reclaim signal | `eval_runner.py` | No separate lease table |
| Usage rollups are monotonic (`GREATEST`) | `retention.py` | Survive retention recompute |
| Comparison returns `inconclusive` for *n* < 30 or zero-straddling CI | `test_analysis.py` | No false confidence |
| SDKs swallow all internal exceptions before caller sees them | `sdks/python/tests/` | Host app safety |
| Grader errors are item-level (`null` mean if all error), never `0` | `graders/__init__.py` | Honest scoring |
| Accepted ADRs in [`plan/adr/`](plan/adr/README.md) are immutable | `plan/adr/` | Supersede with a new ADR |

> **Protected paths:** Changes to workflows, initial migration `0001`, `auth.py`,
> `deps.py`, `streams.py`, `packages/shared/`, Docker Compose files, and
> `plan/adr/` require maintainer review per
> [`.github/CODEOWNERS`](.github/CODEOWNERS).

---

## 8. Submitting a Pull Request & Code Review

1. Open pull requests targeting `main`. Keep PRs small, focused on one issue,
   and free of unrelated edits (discuss large architectural or UI changes in an
   issue before implementing).
2. Fill out [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md)
   and link the issue (`Closes #<number>`).
3. Confirm every check passes before requesting review (docs-only PRs can mark code/test checks `N/A` and verify Markdown formatting and links instead):
   - [ ] `make typecheck` passes (`apps/web` + `sdks/typescript`)
   - [ ] `make lint` passes (`ruff` over every Python tree)
   - [ ] `make deadcode` passes (`knip` + `vulture`)
   - [ ] `make test` passes (all 5 suites)
   - [ ] `make build-web` passes (if touching `apps/web/`)
   - [ ] New endpoint: tenancy (`404`), error-shape, and rate-limit tests added
   - [ ] Schema/wire change: new Alembic migration / `scripts/sync_schemas.py` run
   - [ ] Any protected-path changes ([`.github/CODEOWNERS`](.github/CODEOWNERS)) called out

### What to expect in review

- **Scope and behavior first:** Maintainers check whether the PR solves the scoped
  problem and fits Anvil's invariants before line-level polish. If an approach
  cannot be accepted, we will say so early rather than asking you to polish
  work that won't land.
- **Requirements vs. suggestions:** Blocking concerns will be labeled clearly
  with the reason (for example, a bug consequence or broken invariant). Optional
  improvements will be marked as optional/nitpicks, and automated checks
  (`ruff`, `tsc`, `knip`, `vulture`) handle mechanical style rules.
- **Coherent review rounds:** Feedback is grouped into coherent rounds;
  reviewers examine tests and behavior directly (a passing build is evidence,
  not proof).
- **Sustainable expectations:** Maintainers review on a best-effort schedule
  without fixed SLA guarantees. If your PR has not received a review after
  **5–7 days**, leave a polite follow-up comment on the PR thread. PRs inactive
  for **14+ days** after changes are requested may be closed with thanks so
  another contributor can pick up the issue.

#### Review checklist (used by maintainers on every PR and issue)

- [ ] The change solves a supported, scoped problem.
- [ ] Important behavior, edge cases, and Anvil invariants are checked.
- [ ] Blocking concerns include reasons.
- [ ] Suggestions are distinguishable from requirements.
- [ ] Documentation changes match the implementation.
- [ ] The author knows the next step.

Thank you for helping make **Anvil** better!
