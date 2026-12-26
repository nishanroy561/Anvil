# Refactor Backlog & Architecture Audit

- **Review commit:** `30dfdf8` (`main`; backup branch `pre-unslop-backup` at `e2f4129`)
- **Audit date:** 2026-12-26
- **Scope:** `apps/api`, `apps/worker`, `apps/web`, `sdks/python`, `sdks/typescript`, `examples/`, `scripts/`
- **Design principles applied:** Deep modules & clean seams (`codebase-design`), verified first-party callers & full-change net accounting (`deslop-shared-libs`), ADR-0014 (`apps/worker` never imports `anvil_api`), and `CLAUDE.md` (user heads-up before editing `apps/web/`).

---

## 1. `deslop-shared-libs` Audit (Shared-Code Opportunities)

| # | Candidate | Verified Callers | Est. Impl (Rem / Add / Saved) | Est. Total w/ Tests | Reliability Benefit | Top 3? |
|---|---|---|---|---|---|---|
| 1 | `StreamGroup` consumer-group + reclaim + DLQ helper in `apps/worker/anvil_worker/streams.py` | `IngestConsumer` (`ingest_consumer.py:165-257`), `FeedbackConsumer` (`feedback_consumer.py:249-349`), `EvalRunner._ensure_group` (`eval_runner.py:271-285`) | ~145–160 / ~75–90 / **~55–75** | ~145–160 / ~105–130 / **~20–45** | Single source of truth for `xpending_range` poison check, `xclaim` reclaim, and DLQ `xrange` → `xadd` → `xack` → `xdel` | **#1** |
| 2 | `parse_uuid()` helper in `apps/worker/anvil_worker/derive.py` | `_as_uuid` in `ingest_consumer.py:72-78` and `feedback_consumer.py:55-59` | ~13 / ~7 / **~6** | ~13 / ~7 / **~6** | Uniform UUID coercion alongside `parse_ts()` | **#2** |

### Ranked Recommendations

1. **Extract `StreamGroup` into `apps/worker/anvil_worker/streams.py`**
   - **Callers:** `IngestConsumer` (`ensure_group`, `read_batch`, `reclaim_pending`, `_dead_letter`), `FeedbackConsumer` (`ensure_group`, `read_batch`, `reclaim_pending`, `_dead_letter_message`), and `EvalRunner._ensure_group`.
   - **Smallest contract:** `StreamGroup(redis, stream, group, consumer, dlq_stream=DLQ_STREAM, max_deliveries=..., dlq_maxlen=..., on_dead_letter=...)` exposing `ensure_group()`, `read_batch(count, block_ms)`, `reclaim_pending(count, idle_ms)`, and `dead_letter_message(message_id, reason, extra_fields)`.
   - **Main risk / blast radius:** `IngestConsumer` increments `DLQ_MESSAGES` and writes `{"payload", "reason", "original_id"}`, whereas `FeedbackConsumer` increments `FEEDBACK_DROPPED.labels(cause=reason)` and writes `{"payload", "reason", "stream"}`. Preserving `on_dead_letter` and `extra_fields` keeps Prometheus series and DLQ payloads backward-compatible; a bug here affects all stream consumers simultaneously.

2. **Extract `parse_uuid()` into `apps/worker/anvil_worker/derive.py`**
   - **Callers:** `ingest_consumer.py:_as_uuid` and `feedback_consumer.py:_as_uuid`.
   - **Main risk:** `ingest_consumer._as_uuid` fast-paths `isinstance(value, uuid.UUID)` while `feedback_consumer._as_uuid` stringifies first; keep the `isinstance` fast-path in `derive.parse_uuid`.

### Explicitly Rejected Extractions

- **Cross-service `streams.py` sharing (`apps/api` ↔ `apps/worker`):** Rejected by ADR-0014 (services are independently packaged and deployed).
- **Periodic worker loop base class (`alerter.py`, `sampler.py`, `retention.py`, `announce.py`):** Rejected as a shallow abstraction (~10 lines per loop with distinct backoff and error-handling semantics; fails the deletion test).
- **API tenant-scoping helper:** Already solved cleanly by `apps/api/anvil_api/deps.py:owned_project()`.

---

## 2. Prioritized Refactor Plan (Small, Safe Batches)

### P0 — Health Baseline Cleanup (Zero Behavior Change)

- **Batch P0-1: Python Ruff lint sweep (`188` findings → `0`)**
  - **Scope:** `apps/api`, `apps/worker`, `sdks/python`, `examples/demo-rag-app`, `examples/plugin-example`, `scripts/`.
  - **Breakdown:** `67 UP045`, `47 I001`, `35 UP017`, `10 UP035`, `7 B904`, `6 UP006`, `6 SIM105`, `2 UP037`, `2 UP015`, `2 UP041`, `2 B007`, `1 SIM117`, `1 B905` (`168` auto-fixable via `ruff check --fix`, `20` manual).
  - **Verify:** `uvx ruff check ...` exits `0` + all 4 Python test suites pass.

- **Batch P0-2: TypeScript dead-code cleanup (`15` `knip` findings → `0`)**
  - **Sub-batch A (`sdks/typescript`):** Un-export internal constants/helpers (`DEFAULT_BASE_URL`, `MAX_BATCH`, `BACKOFF_BASE_MS` in `src/client.ts`; `newId`, `coerce`, `truncateField` in `src/wire.ts`) while keeping `src/index.ts` exports unchanged.
  - **Sub-batch B (`apps/web` — requires user heads-up per `CLAUDE.md`):** Remove or un-export `TruncationNotice` (`src/components/JsonView.tsx`), `createProject`/`traceQueryString` (`src/lib/api.ts`), and 6 unused exported types (`UsageMonth`, `TimeBucket`, `GraderSummary`, `EvalRunSummary`, `InconclusiveReason`, `ScoreBucket` in `src/lib/types.ts`).
  - **Verify:** `make typecheck`, `make deadcode` (`0` findings), `sdks/typescript` `npm test`, `apps/web` `npm run build`.

---

### P1 — Architecture Deepening & Observed UX/DX Fixes

- **Batch P1-1: Extract `StreamGroup` & `parse_uuid` in `apps/worker`**
  - **Scope:** `anvil_worker/streams.py`, `anvil_worker/derive.py`, `anvil_worker/ingest_consumer.py`, `anvil_worker/feedback_consumer.py`, `anvil_worker/eval_runner.py`.
  - **Verify:** `apps/worker` full pytest suite (`215+` tests) + `scripts/feature_sweep.py`.

- **Batch P1-2: Split `apps/api/anvil_api/routers/monitors.py` (`420` LOC) along domain seam**
  - **Scope:** Move alert rules, webhook config, and alert events into `anvil_api/routers/alerts.py` (registered in `main.py`), leaving `monitors.py` focused solely on scheduled monitors and monitor scores/samples.
  - **Verify:** `apps/api` pytest suite (`218` tests) + `scripts/feature_sweep.py` (`88/88`).

- **Batch P1-3: Propagate LLM judge availability to grader picker**
  - **Scope:** Extend `apps/worker/anvil_worker/announce.py` (ADR-0023) to report `[judges]` provider SDK availability, expose `available` in `apps/api/anvil_api/services/graders_catalog.py`, and disable unavailable judges with a clear hint in `apps/web/src/components/evals/GraderPicker.tsx` *(requires user heads-up)*.
  - **Verify:** `apps/api` + `apps/worker` tests + browser check of `/evals/new`.

- **Batch P1-4: Fix responsive overflow in Trace Detail waterfall & Traces table** *(requires user heads-up)*
  - **Scope:** `apps/web/src/components/Waterfall.tsx` (eliminate right-edge clipping/horizontal scrollbar at `980px`–`1280px` via `min-w-0` and responsive bar scaling) and `apps/web/src/components/TracesTable.tsx` (prevent `TIME` two-line wrap and horizontal overflow at `980px`).
  - **Verify:** `make typecheck`, `apps/web` `npm run build`, live browser verification at `980px` and `1280x900`.

---

### P2 — Targeted Modularity & Packaging Polish (As-Needed)

- **Batch P2-1: Worker test-runner self-contained dev recipe**
  - **Scope:** Document/add a clean `make test-worker` / `pyproject.toml` test-dependency recipe so `apps/worker` tests run reliably outside a shared API+SDK virtualenv.
- **Batch P2-2: Decompose large Next.js page components (`>400` LOC) when next touched** *(requires user heads-up)*
  - **Candidates:** `monitors/page.tsx` (464), `alerts/page.tsx` (443), `evals/[runId]/page.tsx` (437), `evals/compare/page.tsx` (407), `app/page.tsx` (404). Extract form/table subcomponents only when actively modifying each page.
- **Batch P2-3: Post-v1 packaging & product decisions (`STATUS.md`)**
  - Rename `@anvil/sdk` npm scope before publishing; settle hosted showcase demo vs. ADR-0019; add SemVer/release/ops docs if launching publicly.
