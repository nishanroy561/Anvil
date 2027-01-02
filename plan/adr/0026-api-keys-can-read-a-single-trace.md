# ADR-0026 — API keys can read a single trace

Status: Accepted · Date: 2027-01 · Spec: [../ingestion.md](../ingestion.md) §5

## Context
ADR-0021 kept trace routes session-only because nothing needed them from a terminal or CI.
`anvil traces get <trace_id>` (issue #99) now does, and the CLI holds only an API key.

## Decision
`GET /v1/traces/{trace_id}` accepts a session **or** an API key, using the same `Caller` and
`owned_project()` as ADR-0021. Trace listing and metrics stay session-only.

## Consequences
A `read` or `full` key can read the inputs and outputs of any trace in its own project, if the
caller knows the trace id. An `ingest` key gets 403. Another project's trace is still a 404.

## Alternatives considered
- Log in with email and password from the CLI: rejected in ADR-0021.
- A separate read-only token type: more to mint and revoke, for one read route.
