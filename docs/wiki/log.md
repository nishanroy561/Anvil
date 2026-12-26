# Engineering Log

## 2026-12-26 — Baseline Verification, Health Audit & Wiki Scaffold

- **Backup branch created:** `pre-unslop-backup` at `e2f4129` (prior to any baseline or refactor edits).
- **Practical Docker Compose verification (`e2f4129`):**
  - `docker compose up -d --build --wait`: all 5 runtime services (`postgres`, `redis`, `api`, `worker`, `web`) healthy; `migrate` exited 0; `GET /healthz` returned `{"db":true,"redis":true}`.
  - Seeded demo account (`demo@anvil.dev` / `demo1234`) and ingested 20 RAG traces via `examples/demo-rag-app` (`17 ok`, `3 error`, `0 dropped`).
  - `scripts/feature_sweep.py`: **88/88** HTTP checks passed against the live compose stack.
  - Browser walkthrough at `http://localhost:3000`: login, traces list, nested span waterfall, overview, failure inbox, datasets, evals, monitors, alerts, and settings all loaded with **0 console errors** and **0 4xx/5xx API errors**. Noted two responsive overflow issues (Trace Detail waterfall pane at `980px`/`1280px`; Traces table at `980px`).
- **Health baseline configured & committed (`30dfdf8`):**
  - Added root `ruff.toml`, `vulture` + `respx` dev deps, `knip` + `typecheck`/`deadcode` scripts, `Makefile` `deadcode` target, and `CLAUDE.md` `## Health Stack`.
  - Baseline metrics:
    - Typecheck (`tsc --noEmit`): **0 errors** (`apps/web`, `sdks/typescript`).
    - Tests: **557 passed, 9 skipped, 0 failed** across all 5 suites (`apps/api` 218, `apps/worker` 215 + 9 skipped, `sdks/python` 76, `examples/demo-rag-app` 9, `sdks/typescript` 39).
    - Lint (`ruff check` with root `ruff.toml`): **188 findings** across 6 Python trees.
    - Dead code: `vulture` **0 findings**; `knip` **15 unused exports/types** (`apps/web`: 9, `sdks/typescript`: 6).
- **Wiki scaffolded (`7ca580e`):** Created `AGENTS.md`, `docs/raw/README.md`, and `docs/wiki/` (`index.md`, `log.md`, `architecture/overview.md`, `architecture/refactor-backlog.md`).
- **P0–P2 refactor batches executed on `main`:**
  - `3c8de85` **Batch P0-1:** Resolved all 188 Ruff lint findings across all 6 Python trees (`ruff check` exits 0).
  - `950bde3` **Batch P0-2:** Removed 15 unused TypeScript exports/types (`knip` and `vulture` exit 0).
  - `cdf7d0b` **Batch P1-1:** Extracted shared `StreamGroup`, `make_consumer_name()`, and `parse_uuid()` in `apps/worker` (`ingest_consumer.py`, `feedback_consumer.py`, `eval_runner.py`).
  - `20f7149` **Batch P1-2:** Split alert rules, alert events, and webhook routes out of `monitors.py` into `apps/api/anvil_api/routers/alerts.py`.
  - `cd0cbdb` **Batch P1-3:** Propagated `[judges]` provider SDK availability via `announce.py` (ADR-0023) → `graders_catalog.py` → `GraderPicker.tsx` (disables unavailable LLM judges with rebuild hint).
  - `fb015f3` **Batch P1-4:** Fixed responsive overflow in `Waterfall.tsx` and `TracesTable.tsx` (`980px`–`1280px`).
  - `64b1f44` **Batch P2-1:** Updated `Makefile` `test-worker` and `test-demo` to be self-contained via `uv run`.
  - `f689d8e` **Unslop & comment-sicko pass:** Removed section dividers, narrating comments, and prose bloat across 98 files (`-1,949` net lines).
  - `1984330` **Batch P2-2:** Decomposed the 5 largest Next.js page files (`monitors`, `alerts`, `evals/[runId]`, `evals/compare`, `app/page.tsx`) into 10 focused subcomponents under `apps/web/src/components/`.
  - **Batch P2-3 (docs):** Added SemVer/deprecation ADR (`plan/adr/0024-versioning-and-deprecation-policy.md`), `RELEASING.md`, and `OPERATIONS.md` (backup/restore, upgrade, scaling, and incident runbooks).
- **QA, Design Review & Benchmark (`1440x900` & `390x844`):**
  - Audited all routes on `http://localhost:3000`: 0 console errors, 0 HTTP 4xx/5xx API errors, full Datasets CRUD verified.
  - Fixed mobile (`390x844`) responsive sidebar drawer (`Sidebar.tsx`, `layout.tsx`), button `whitespace-nowrap` (`globals.css`, `CopyButton`), `Reveal.tsx` mount/scroll visibility, `TracesTable.tsx` row hit-box (`display: contents` -> `grid`), `Waterfall.tsx` mobile sizing/overflow, `traces/[traceId]/page.tsx` stacked split pane, and `settings`/`datasets` overflow.
  - Re-verified all fixed pages in live browser at `1440x900` and `390x844` with 0 console/API errors and 0 page-level horizontal overflow.
