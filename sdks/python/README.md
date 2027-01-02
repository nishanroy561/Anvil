# anvil-sdk (Python)

Trace instrumentation for LLM apps. Spec: [`plan/sdk.md`](../../plan/sdk.md).

```bash
pip install anvil-sdk           # + [langchain] for the callback handler
# pip install "anvil-sdk[gemini]" for Google Gemini instrumentation
```

```python
import anvil_sdk as anvil

anvil.init(api_key="ak_...", base_url="http://localhost:8000")

with anvil.trace("answer_question", input=question) as t:
    with anvil.span("retrieve", type="retrieval") as s:
        s.output = search(question)
    with anvil.span("generate", type="llm") as s:
        s.end(output=answer, tokens_in=120, tokens_out=30)
    t.output = answer
```

LangChain apps need one line instead:

```python
from anvil_sdk.langchain import AnvilCallbackHandler

chain.invoke(question, config={"callbacks": [AnvilCallbackHandler()]})
```

Check API, database, and Redis health without an API key or session:

```bash
anvil health [--base-url http://localhost:8000]
```

Google Gemini apps can wrap the `google-genai` client:

```python
from google import genai
from anvil_sdk.gemini import wrap_gemini

client = wrap_gemini(genai.Client())
response = client.models.generate_content(model="gemini-2.5-flash", contents="Hi!")
```

The helper records model, prompt, output text, and token usage for
`generate_content` calls, including calls through `client.aio`.
## OpenAI Python client

`openai` is an optional dependency — install it separately (`pip install openai`)
and wrap your synchronous `OpenAI` client instance:

```python
import os

import anvil_sdk as anvil
from anvil_sdk.openai import wrap_openai
from openai import OpenAI

anvil.init(
    api_key=os.environ["ANVIL_API_KEY"],
    base_url=os.environ.get("ANVIL_BASE_URL", "http://localhost:8000"),
)

client = wrap_openai(OpenAI(api_key=os.environ["OPENAI_API_KEY"]))

response = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "user", "content": "Hello"}],
)
```

- Captures model (preferring `response.model` over the requested `model`),
  input messages, output text, and available `prompt_tokens` /
  `completion_tokens` usage.
- Instruments only the supplied client instance (never patches `OpenAI`
  globally). Repeated `wrap_openai(client)` calls are safe and idempotent.
- Traces synchronous `chat.completions.create(...)`, streaming or not. On
  `AsyncOpenAI` only `stream=True` calls are traced.
- See [Streaming](#streaming) for what a streamed span records.
- Configure `redact` on `anvil.init(...)` to scrub sensitive messages before
  traces leave your process.

## Streaming

`wrap_openai` and `wrap_gemini` (`generate_content_stream`), sync and async,
hand you each chunk as it arrives and record `ttft_ms`, the assembled text and
token counts on the span. `stream_completed` is `false` if you stopped early.

- OpenAI only reports token counts for a stream if you pass
  `stream_options={"include_usage": True}`.
- The span closes when the stream is exhausted, closed, or its loop is broken.
  A stream you never iterate or close is left `in_progress` inside a trace, and
  is not recorded outside one. `next(iter(stream))` counts as a break; to peek,
  use `next(stream)`.
- The stream you get back is a wrapper, so `isinstance` checks against the
  provider's stream class no longer match.

## Anthropic Python client

Install the optional provider SDK separately: `pip install anthropic`.

```python
from anthropic import Anthropic
from anvil_sdk.anthropic import wrap_anthropic

client = wrap_anthropic(Anthropic())
# After anvil.init(...), calls to client.messages.create(...) are traced.
```

- Records model, system and messages, text output, and token counts.
- Preserves responses and exceptions; wrapping is per-instance and idempotent.
- Supports synchronous, non-streaming calls. Async and streaming pass through.
- Configure redaction via anvil.init(...) before sending sensitive trace data.

## The guarantee

**This SDK never blocks or crashes your app** ([ADR-0013](../../plan/adr/0013-sdk-never-blocks-host.md)).
Traces go to a bounded in-memory queue and a background thread ships them. If
Anvil is slow, down, or misconfigured: the queue sheds its *oldest* entries,
counts them in `anvil.stats()`, and your request path never notices. Nothing in
this package raises into your code except exceptions your own functions raised.

## API

| | |
|---|---|
| `init(api_key, base_url, flush_interval=2.0, max_queue=1000, redact=None, before_send=None, redact_keys=None)` | Configure the global client |
| `trace(name, input=…, metadata=…, session_id=…, user_ref=…)` | Context manager; root of a unit of work |
| `span(name, type=…, input=…)` | Context manager; nests via `contextvars` |
| `@observe(type="llm")` | Decorator sugar — args in, return value out, exceptions marked |
| `start_trace(...)` / `start_span(...)` | Manual API for middleware and callbacks; call `.end(output=…)` |
| `feedback(trace_id, rating, comment=None, user_ref=None)` | End-user thumbs up/down (`-1` / `+1`) |
| `flush()` / `shutdown()` / `stats()` | Lifecycle and counters |

`trace.id` is a client-generated UUID exposed on the object — hand it to your
frontend so a thumbs-down can be attached to that exact trace later.

Span types: `llm`, `retrieval`, `tool`, `embedding`, `chain`, `custom`.

## feedback — closing the loop

Round-trip `trace.id` to your frontend, then send the vote back with it:

```python
@app.post("/ask")
def ask(body: AskRequest):
    handler = AnvilCallbackHandler(trace_name="ask")
    answer = chain.invoke(body.question, config={"callbacks": [handler]})
    return {"answer": answer, "trace_id": handler.trace.id}

@app.post("/feedback")
def feedback(body: FeedbackRequest):
    anvil.feedback(body.trace_id, -1, comment=body.comment, user_ref=body.user_id)
    return {"ok": True}
```

Two things worth knowing:

- **Call it as soon as the user clicks.** The vote routinely beats its own trace
  to Anvil's database; the server holds it and waits for the trace rather than
  rejecting the race. You never need to sleep first.
- **Pass `user_ref` if you have one.** With it, repeat votes upsert — one user
  toggling 👎 → 👍 replaces their row instead of leaving two contradictory ones.
  Without it, every call is an independent anonymous vote.

Fire-and-forget like everything else here: `feedback()` never blocks or raises,
and its own counters (`feedback_queued`/`feedback_sent`/`feedback_dropped`) are
separate from the trace ones so a busy trace queue can't hide a lost vote.

Downvoted traces show up in the dashboard's **failure inbox** — thumbs-down
traces not yet in any dataset — where one click turns a real failure into a test
case.

## redact — scrub PII before it leaves your process

```python
anvil.init(api_key=..., redact=scrub)

def scrub(obj):          # called for every trace *and* every span
    obj.input = mask(obj.input)
    return obj           # or None to drop the object entirely
```

Payloads are usually dicts and lists, not flat strings — walk them recursively.
`examples/demo-rag-app/demo/app.py` has a worked example. A hook that raises
causes the object to be **dropped rather than shipped un-scrubbed**.

### redact_keys — mask by key name

```python
anvil.init(api_key=..., redact_keys=["password", "authorization", "ssn"])
```

Values under these keys become `"[REDACTED]"` in every trace and span `input`,
`output`, `metadata` and `attributes`, at any depth. Matching ignores case but
needs the whole key: `token` does not match `access_token`. Only keys are
checked, so a secret inside a string (a prompt, a JSON string, an error message)
is not masked. Use `redact` or `before_send` for those.

### before_send — last look at the payload

```python
def before_send(payload):               # one trace as a dict, spans included
    if payload["name"] == "healthcheck":
        return None                     # don't send this trace
    payload["user_ref"] = None
    return payload

anvil.init(api_key=..., before_send=before_send)
```

It runs after `redact` and `redact_keys`, on a copy, so editing the payload never
changes your own objects. Keep the same fields: the server rejects ones it
doesn't know, so put extra data in `metadata`. If the hook raises or returns
something that isn't JSON, the trace is dropped and a warning is logged.

Fields over 100 KB are truncated to a preview before sending, mirroring the
server-side policy so large payloads degrade instead of 413ing.

## CLI

Install with `pip install 'anvil-sdk[cli]'` (PyYAML optional if `eval.yaml` is JSON).
Set `ANVIL_API_KEY` (and optionally `ANVIL_BASE_URL`, defaulting to `http://localhost:8000`)
or pass `--api-key` and `--base-url`:

```bash
# Discover dataset IDs and recent eval run IDs for a project
anvil datasets list --project <project-id>
anvil datasets list --project <project-id> --json

anvil evals list --project <project-id>
anvil evals list --project <project-id> --dataset <dataset-id> --limit 10 --json

# Run an evaluation and gate CI on thresholds / baseline regression
anvil eval run --dataset <dataset-id> --config eval.yaml --wait --min-score accuracy=0.8
```

### Keep the gate in `anvil.yml`

Put the thresholds next to the run they belong to, and CI only needs
`anvil eval run --wait`:

```yaml
dataset: <dataset-id>
target:
  mode: generate
  model: groq/llama-3.3-70b-versatile
  prompt_file: prompts/answer.txt
graders:
  - valid_json
  - name: accuracy
    config:
      threshold: 0.7

# The run fails if any of these is missed.
min_score:
  accuracy: 0.8
  valid_json: 1
max_p95_latency_ms: 2500
max_cost_usd: 0.50      # for the whole run
max_error_rate: 0.05    # 0 to 1
```

- `./anvil.yml` is used when you don't pass `--config`. Without that file, the CLI
  reads `./eval.yaml` as before. The limits work in both.
- A flag overrides the same value in the file and leaves the rest alone:
  `--min-score accuracy=0.9` changes `accuracy` and keeps `valid_json`.
- A malformed file, or a misspelled limit such as `max_cost`, exits with `3` before a
  run is created.

## Tests

```bash
pip install -e .[dev] && python -m pytest -q
```

Keyless: LLM calls use LangChain's fake models and the transport is mocked with
respx. Emitted payloads are validated against `packages/shared/trace-schema.json`,
the same schema the ingest endpoint enforces.

### Follow project traces

Run `anvil traces tail --project <id> --status error --model <model> --interval 2`.
Only the project is required. The CLI prints the most recent page, then polls
every two seconds by default and prints each new trace ID once. Press Ctrl+C to stop.

Trace reads require the dashboard session, unlike eval commands. Set
`ANVIL_SESSION` privately to the value of your `anvil_session` cookie and use
only your trusted Anvil instance (`ANVIL_BASE_URL`, default `http://localhost:8000`).
Use HTTPS outside localhost. Unset the variable when finished.
