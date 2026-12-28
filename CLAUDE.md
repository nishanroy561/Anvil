# CLAUDE.md

See [`AGENTS.md`](AGENTS.md) for the repository map, architectural invariants, and verification commands.

- **Frontend heads-up:** Before making changes under `apps/web/`, tell the user what you intend to change and wait for confirmation.

## Health Stack

- typecheck: make typecheck
- lint: uvx ruff check apps/api apps/worker sdks/python examples/demo-rag-app examples/plugin-example scripts
- test: make test
- deadcode: make deadcode
