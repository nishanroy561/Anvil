# ADR-0024: Independent SemVer and deprecation policy

Status: Accepted · Date: 2026-12 · Spec: ../../RELEASING.md

## Context
Anvil ships three artifacts with different release cadences and upgrade paths: the self-hosted platform (API, worker, web UI, and database migrations), the Python SDK (`anvil-sdk` on PyPI), and the TypeScript SDK (`@anvil/sdk`). Coupling all three to a single version number forces pointless SDK releases on backend patches and blocks hotfixing an SDK without tagging the platform. Self-hosters, plugin authors, and SDK callers also need explicit rules for what breaks, how long deprecated surfaces stay supported, and how rolling upgrades behave.

## Decision
The platform and each SDK follow Semantic Versioning (`MAJOR.MINOR.PATCH`) independently, using distinct git tag prefixes (`vX.Y.Z` for the platform, `sdk-py-vX.Y.Z` for Python, and `sdk-ts-vX.Y.Z` for TypeScript).

Compatibility and deprecation rules apply by surface:

- **Wire format (`/v1/ingest`, `packages/shared/trace-schema.json`).** Additive optional fields ship in a `MINOR` release. Breaking changes require a new endpoint version (`/v2/ingest`) with at least one `MINOR` release cycle of overlap before `/v1/ingest` is removed.
- **SDK public APIs (`anvil_sdk` and TypeScript SDK).** Deprecated symbols emit a warning for at least one `MINOR` release and a minimum of 90 days before removal in a `MAJOR` release.
- **Plugin entry-point contracts (`anvil.graders`, `anvil.alert_channels`, `anvil.pricing`, ADR-0012).** Interfaces stay backward-compatible across a `MAJOR` release. Breaking changes require either a new entry-point group version or a `MAJOR` platform bump.
- **Database schema (`apps/api/alembic/`).** Migrations are forward-only. New columns start nullable or with defaults so running workers tolerate schema changes during rolling restarts.

## Consequences
Each package releases on its own schedule without waiting for the rest of the repository. SDKs and self-hosted deployments can drift across `MINOR` versions safely as long as `/v1/ingest` and plugin contracts remain compatible. Maintainers must keep `packages/shared/trace-schema.json` synced into `apps/api` and `apps/worker`, track deprecation dates in release notes, and verify rolling-upgrade tolerance before merging Alembic migrations.

## Alternatives considered
- **Monorepo lockstep versioning.** Forces unnecessary PyPI and npm publishes whenever the API or web UI changes.
- **CalVer (`YYYY.MM.DD`).** Communicates release date rather than API or wire compatibility to SDK consumers and self-hosters.
- **Rolling back Alembic migrations on failed deploys.** Destructive on large trace tables; forward-only additive migrations with rolling-tolerant workers avoid downtime and data loss.
