# ADR-0025: Traces can be deleted by id or by user

Status: Accepted · Date: 2027-01 · Spec: ../ingestion.md

## Context
[architecture.md](../architecture.md) §8 kept delete-by-`user_ref` out of v1, which left `RETENTION_DAYS` as the only way to remove a trace. That doesn't help when one user asks for their data to be erased, or when a test run has filled a project with noise.

## Decision
`POST /v1/projects/{id}/traces/delete` takes either `trace_ids` or `user_ref`, never both. Leaving both out is an error, so no request can empty a project by accident.

- One request deletes at most 500 traces. For a user with more, `has_more` is true and the caller repeats the request.
- It needs a dashboard session, like the other trace routes. `ak_` keys are handed to apps and CI jobs, and a leaked one shouldn't be able to destroy traces, whatever its scope.
- Spans, feedback and monitor scores go with the trace. Dataset items stay, with `source_trace_id` set to null, as they do under retention.

## Consequences
Erasing everything about a user takes more than this endpoint:

- Dataset items hold a copy of the trace's input, output and metadata, and eval results can quote it. Those have to be deleted separately.
- Feedback a user left on somebody else's trace stays.
- A trace still waiting in the ingest stream is stored after the delete, so repeat the request once ingestion has caught up.

`org_usage` counts never go down (ADR-0022), but traces deleted before the daily rollup has counted them are never added.

## Alternatives considered
- **`DELETE` with a request body.** Some clients and proxies drop the body, and 500 ids don't fit in a URL.
- **Deleting all of a user's traces in one request.** One large transaction holds locks that ingestion needs, which is why retention also works in batches.
- **Deleting the dataset items too.** Datasets are curated and meant to outlive their traces, and eval results refer to their items.
