# Releasing Anvil

Anvil versions the platform, the Python SDK, and the TypeScript SDK independently under Semantic Versioning (`MAJOR.MINOR.PATCH`). See [ADR-0024](plan/adr/0024-versioning-and-deprecation-policy.md) for compatibility promises and deprecation windows.

## Tag conventions

| Artifact | Git tag | Package or target |
|---|---|---|
| Platform (API, worker, web, migrations) | `vX.Y.Z` | Docker Compose / self-hosted stack |
| Python SDK | `sdk-py-vX.Y.Z` | `anvil-sdk` on PyPI |
| TypeScript SDK | `sdk-ts-vX.Y.Z` | `sdks/typescript` (npm scope pending) |

## Python SDK release checklist

Pushing a `sdk-py-v*` tag triggers [`.github/workflows/publish-sdk.yml`](.github/workflows/publish-sdk.yml), which verifies tag parity, runs `pytest`, builds with `python -m build` and `twine check`, and publishes to PyPI via Trusted Publishing (no stored API token).

1. Bump `version` in [`sdks/python/pyproject.toml`](sdks/python/pyproject.toml) and `__version__` in [`sdks/python/anvil_sdk/__init__.py`](sdks/python/anvil_sdk/__init__.py) to the same `X.Y.Z` value.
2. Merge the version bump to `main`.
3. Create and push the matching tag:
	```bash
	git tag sdk-py-vX.Y.Z
	git push origin sdk-py-vX.Y.Z
	```
4. Approve the `pypi` environment deployment in GitHub Actions once the `build` job passes.
5. Verify the published artifact in a clean virtual environment:
	```bash
	python -m venv /tmp/anvil-verify
	/tmp/anvil-verify/bin/pip install --no-cache-dir anvil-sdk==X.Y.Z
	/tmp/anvil-verify/bin/python -c "import anvil_sdk; assert anvil_sdk.__version__ == 'X.Y.Z'"
	rm -rf /tmp/anvil-verify
	```

## TypeScript SDK status

`sdks/typescript/package.json` currently declares `@anvil/sdk`, which belongs to another publisher on npm (see [`STATUS.md`](STATUS.md)). Automated npm publishing (`sdk-ts-vX.Y.Z`) stays disabled until an owned npm scope is chosen and updated across `sdks/typescript/package.json`, the READMEs, and onboarding snippets.

## Platform release checklist

Run all static checks, test suites, and the live HTTP sweep against a running Postgres and Redis stack before tagging:

1. Run typechecks across the web app and TypeScript SDK:
	```bash
	make typecheck
	```
2. Run the Python linter across all Python packages and scripts:
	```bash
	uvx ruff check apps/api apps/worker sdks/python examples/demo-rag-app examples/plugin-example scripts
	```
3. Run dead-code checks (`knip` and `vulture`):
	```bash
	make deadcode
	```
4. Run all five test suites (requires Postgres and Redis via `make up-svc`):
	```bash
	make test
	```
5. Run the live HTTP breadth sweep against the running Compose stack:
	```bash
	uv run --with httpx --with asyncpg python scripts/feature_sweep.py
	```
6. Create and push the platform tag:
	```bash
	git tag vX.Y.Z
	git push origin vX.Y.Z
	```
7. Document migration notes for self-hosters in the release notes. Alembic migrations in `apps/api/alembic/` are forward-only; state whether `cd apps/api && python -m alembic upgrade head` adds nullable columns safe for rolling worker restarts or requires draining workers first.
