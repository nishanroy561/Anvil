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
- **Wiki scaffolded:** Created `AGENTS.md`, `docs/raw/README.md`, and `docs/wiki/` (`index.md`, `log.md`, `architecture/overview.md`, `architecture/refactor-backlog.md`).
