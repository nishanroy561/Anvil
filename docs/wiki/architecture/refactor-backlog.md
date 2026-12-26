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

### P0 — Health Baseline Cleanup (Completed)

- **Batch P0-1 (`3c8de85`): Python Ruff lint sweep (`188` findings → `0`)** — **DONE.**
- **Batch P0-2 (`950bde3`): TypeScript dead-code cleanup (`15` `knip` findings → `0`)** — **DONE.**

---

### P1 — Architecture Deepening & Observed UX/DX Fixes (Completed)

- **Batch P1-1 (`cdf7d0b`): Extract `StreamGroup` & `parse_uuid` in `apps/worker`** — **DONE.**
- **Batch P1-2 (`20f7149`): Split `apps/api/anvil_api/routers/monitors.py` into `monitors.py` + `alerts.py`** — **DONE.**
- **Batch P1-3 (`cd0cbdb`): Propagate LLM judge availability to grader picker** — **DONE.**
- **Batch P1-4 (`fb015f3`): Fix responsive overflow in `Waterfall.tsx` and `TracesTable.tsx`** — **DONE.**

---

### P2 — Targeted Modularity & Packaging Polish (As-Needed)

- **Batch P2-1: Worker test-runner self-contained dev recipe** — **DONE** (updated `Makefile` `test-worker` and `test-demo` to use `uv run` with explicit editable deps).
- **Batch P2-2: Decompose large Next.js page components (`>400` LOC)** — **DONE** (extracted `MonitorCard`, `CreateMonitorForm`, `WebhookPanel`, `CreateRuleForm`, `EventRow`, `RunResults`, `CompareAgainst`, `CompareTable`, `ItemDiff`, and `HeroWaterfall`).
- **Batch P2-3: Post-v1 packaging & product docs (`STATUS.md`)** — **DOCS DONE** (added [ADR-0024](../../../plan/adr/0024-versioning-and-deprecation-policy.md), [RELEASING.md](../../../RELEASING.md), and [OPERATIONS.md](../../../OPERATIONS.md)). Remaining user-owned decisions: choose an owned npm scope for `sdks/typescript` and settle hosted showcase demo vs. ADR-0019.
