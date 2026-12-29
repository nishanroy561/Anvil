# Minimal FastAPI + `anvil-sdk` Example

A minimal (< 60-line) standalone FastAPI application demonstrating how to
instrument an existing Python web service with [`anvil-sdk`](../../sdks/python/):

- `@anvil.observe` to wrap the request pipeline in a root trace and span
- `anvil.span` to record nested `retrieval` and `llm` steps
- `anvil.current_trace()` to return the client-generated `trace_id` to the caller
- `anvil.feedback()` to submit end-user thumbs-up (`1`) / thumbs-down (`-1`) feedback
- FastAPI `lifespan` (`try`/`finally`) to initialize (`anvil.init`) and cleanly shut down (`anvil.shutdown`)

## Mock Generation vs. Real LLM Inference

This example uses a deterministic in-memory FAQ lookup (`FAQ` in [`app.py`](app.py))
instead of calling a live LLM provider:

- **No LLM provider keys** (OpenAI, Anthropic, Google, etc.) are required.
- No fabricated token counts or costs are reported.
- To connect a real LLM, replace the body of the `generate` span in [`app.py`](app.py)
  with your model client call and record real usage from the provider response.

## Prerequisites & Install

Python ≥ 3.11 is required. From the **repository root**, enter
`examples/fastapi-minimal/` and install the local `anvil-sdk` checkout and this
example's dependencies in an isolated virtual environment:

**bash / zsh:**

```bash
cd examples/fastapi-minimal
python -m venv .venv
source .venv/bin/activate
pip install -e ../../sdks/python -e .
```

**Windows PowerShell:**

```powershell
cd examples/fastapi-minimal
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ..\..\sdks\python -e .
```

*(Outside this repository, install from PyPI with `pip install anvil-sdk fastapi uvicorn pydantic`.)*

## Configure Local Anvil Credentials

- **Without `ANVIL_API_KEY` (offline mode):** The app still runs, executes
  `@anvil.observe` and `anvil.span` locally, and returns a client-generated
  `trace_id` from `POST /ask`. However, the SDK client is not initialized, so
  no telemetry is sent to Anvil and `POST /feedback` returns `"status": "disabled"`.
- **With a valid `ANVIL_API_KEY` (live telemetry):** Traces and feedback are
  submitted to the SDK's non-blocking background queue and shipped asynchronously
  to the local Anvil backend at `http://localhost:8000`.

To generate a valid local `ak_...` project API key, start Anvil from the
repository root (see [DEMO.md](../../DEMO.md)):

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m anvil_api.seed
```

Copy the printed `ak_...` key (shown once) and set it in your shell — do **not**
commit keys or `.env` files:

**bash / zsh:**

```bash
export ANVIL_API_KEY="ak_..."
export ANVIL_BASE_URL="http://localhost:8000"
```

**Windows PowerShell:**

```powershell
$env:ANVIL_API_KEY = "ak_..."
$env:ANVIL_BASE_URL = "http://localhost:8000"
```

## Run the Example App

From `examples/fastapi-minimal/` (with your virtual environment activated), run
on port `8100` so it does not conflict with the Anvil API on `:8000` or the
Anvil dashboard on `:3000`:

```bash
uvicorn app:app --port 8100
```

## Try the Endpoints

### 1. Ask a question (`POST /ask`)

**bash / zsh:**

```bash
curl -s http://localhost:8100/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "How long do refunds take?"}'
```

**Windows PowerShell:**

```powershell
$ask = Invoke-RestMethod -Method Post -Uri http://localhost:8100/ask `
  -ContentType "application/json" `
  -Body '{"question": "How long do refunds take?"}'
$ask
```

Example response:

```json
{
  "answer": "Refunds return to your original payment method in 5-7 business days.",
  "trace_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

### 2. Submit feedback (`POST /feedback`)

Use the `trace_id` returned by `POST /ask` and a `rating` of `1` (thumbs-up) or
`-1` (thumbs-down). Ratings outside `-1` and `1` are rejected with HTTP `422`.

**bash / zsh:**

```bash
curl -s http://localhost:8100/feedback \
  -H "Content-Type: application/json" \
  -d '{"trace_id": "<trace_id>", "rating": -1, "comment": "Too brief", "user_ref": "user-1"}'
```

**Windows PowerShell:**

```powershell
$body = @{ trace_id = $ask.trace_id; rating = -1; comment = "Too brief"; user_ref = "user-1" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8100/feedback `
  -ContentType "application/json" `
  -Body $body
```

Example response when `ANVIL_API_KEY` is configured:

```json
{
  "status": "submitted",
  "trace_id": "550e8400-e29b-41d4-a716-446655440000",
  "rating": -1
}
```

Example response when `ANVIL_API_KEY` is unset (telemetry disabled):

```json
{
  "status": "disabled",
  "trace_id": "550e8400-e29b-41d4-a716-446655440000",
  "rating": -1
}
```

When configured, `anvil.feedback()` performs best-effort, non-blocking
submission to the SDK's bounded in-memory queue for background delivery (it does
not block the request path or guarantee backend delivery on the HTTP response).

## View Telemetry in Anvil

When running with a valid `ANVIL_API_KEY` against local Anvil (`http://localhost:8000`):

1. Open the dashboard at <http://localhost:3000> and sign in (`demo@anvil.dev` / `demo1234` for seeded local dev).
2. Open **Traces** to inspect the `ask` trace waterfall with its nested `retrieve` and `generate` spans.
3. Open **Failure Inbox** to see traces that received a `-1` rating and promote them to a dataset.
