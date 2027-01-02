# Minimal TypeScript example

Create a trace with a nested LLM span and submit a thumbs-up to local Anvil.
The response is simulated, so no external LLM API key is required.

## Run locally

Prerequisites are Node.js 20+, npm, and Docker Compose v2. From the repository root:

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m anvil_api.seed
npm ci --prefix sdks/typescript
npm run build --prefix sdks/typescript
npm ci --prefix examples/ts-minimal
```

The seed command prints a local project API key (`ak_...`) on the first run.
If the demo data already exists, sign in to the dashboard and create a key under
Settings → API keys. Set the key in your shell without committing it. In Bash:

```bash
export ANVIL_API_KEY="<your-local-anvil-key>"
npm run typecheck --prefix examples/ts-minimal
npm start --prefix examples/ts-minimal
```

In PowerShell, use `Copy-Item .env.example .env` for the first setup command and
`$env:ANVIL_API_KEY = "<your-local-anvil-key>"` to set the key. Optionally set
`ANVIL_BASE_URL` to override `http://localhost:8000`.

The output includes the trace ID and counters with `sent: 1` and
`feedbackSent: 1` when both requests are accepted. Open the [dashboard](http://localhost:3000)
and find the trace in Traces. The SDK flushes before exiting so the short-lived
process can deliver both requests.

See the [TypeScript SDK guide](../../sdks/typescript/README.md) for the API.
When finished, stop the local stack with `docker compose down`.
