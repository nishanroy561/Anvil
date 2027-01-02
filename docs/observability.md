# Self-Observability Walkthrough (Prometheus, Grafana & Tempo)

Anvil ships an optional self-observability stack under [`infra/observability/`](../infra/observability/) with **Prometheus**, **Grafana**, **Tempo**, and an **OpenTelemetry Collector** so you can monitor Anvil's own ingestion pipeline, worker health, evaluation runs, and API latency.

---

## 1. Starting the Observability Stack

From the repository root, start Anvil together with the `observability` Compose profile:

```bash
make up-obs
```

If `make` is unavailable (for example, on Windows), run the underlying command from [`Makefile`](../Makefile) directly:

```powershell
$env:OTEL_EXPORTER_OTLP_ENDPOINT="http://otel-collector:4317"
docker compose --profile observability up -d --build --wait
```

Once healthy, the observability endpoints are available locally:

| Service | URL | Notes |
|---|---|---|
| **Prometheus** | `http://localhost:9090` | Scrapes `api:8000/metrics` and `worker:9101` every `15s` |
| **Grafana** | `http://localhost:3001` | Anonymous viewer enabled (`3000` is used by `web`) |
| **Tempo** | `http://localhost:3200` | Loopback-only (`127.0.0.1:3200`) trace query API |
| **OTel Collector** | `localhost:4317` (gRPC), `localhost:4318` (HTTP) | Receives OTLP traces from `api` and `worker` and exports to Tempo |

To stop the stack without deleting volumes, run `make down` (or `docker compose down`).

---

## 2. Key `/metrics` Exported by `apps/api` and `apps/worker`

Prometheus configuration lives in [`infra/observability/prometheus.yml`](../infra/observability/prometheus.yml):

- **`anvil-api`** scrapes `api:8000/metrics` (defined in [`apps/api/anvil_api/metrics.py`](../apps/api/anvil_api/metrics.py)).
- **`anvil-worker`** uses `dns_sd_configs` (`worker` on port `9101`, defined in [`apps/worker/anvil_worker/metrics.py`](../apps/worker/anvil_worker/metrics.py)) so every worker replica is discovered and labeled with its own `instance`.

### API Metrics (`apps/api`)

Backlog gauges live on the API so a dead worker cannot hide a growing queue:

| Metric | Type | Description |
|---|---|---|
| `anvil_stream_depth` | Gauge | Current `XLEN` of `ingest:traces` (backpressure engages above `INGEST_HIGH_WATER`, default `80000`) |
| `anvil_dlq_depth` | Gauge | Current `XLEN` of `ingest:dlq` |
| `anvil_ingest_traces_accepted_total` | Counter (`project`) | Traces accepted for ingestion |
| `anvil_ingest_rejected_total` | Counter (`cause`) | Ingest requests rejected |
| `anvil_ingest_truncated_fields_total` | Counter | Oversized payload fields truncated at ingest |
| `anvil_ratelimit_rejections_total` | Counter (`scope`) | Rate-limit rejections |
| `anvil_feedback_accepted_total` | Counter (`project`) | Feedback submissions queued |
| `anvil_feedback_rejected_total` | Counter (`cause`) | Feedback submissions rejected |
| `http_requests_total` | Counter (`status`) | HTTP request count used for 5xx error-rate alerting |
| `http_request_duration_seconds` | Histogram | HTTP request latency |

### Worker Metrics (`apps/worker`)

| Metric | Type | Description |
|---|---|---|
| `anvil_consumer_lag` | Gauge | Entries pending for the `persisters` Redis consumer group |
| `anvil_traces_persisted_total` | Counter | Traces written to PostgreSQL |
| `anvil_spans_persisted_total` | Counter | Spans written to PostgreSQL |
| `anvil_persist_batch_seconds` | Histogram | Wall time to persist one batch |
| `anvil_dlq_messages_total` | Counter | Messages routed to the dead-letter queue |
| `anvil_reclaimed_messages_total` | Counter | Pending entries reclaimed from a dead consumer |
| `anvil_abandoned_traces_total` | Counter | Stale `in_progress` traces marked abandoned |
| `anvil_eval_items_total` | Counter | Dataset items scored |
| `anvil_eval_runs_total` | Counter (`status`) | Eval runs reaching a terminal state (filter `status="failed"` for eval failures) |
| `anvil_feedback_persisted_total` | Counter | Feedback rows written to PostgreSQL |
| `anvil_feedback_deferred_total` | Counter | Feedback rows deferred while waiting for trace persistence |
| `anvil_feedback_deferred_depth` | Gauge | Feedback rows currently waiting for a trace |
| `anvil_feedback_dropped_total` | Counter (`cause`) | Feedback rows discarded |
| `anvil_monitor_samples_total` | Counter | Live traces sampled and scored by monitors |
| `anvil_alerts_fired_total` | Counter (`metric`) | Alert events opened |
| `anvil_alerts_resolved_total` | Counter (`metric`) | Alert events resolved |
| `anvil_alert_delivery_failures_total` | Counter | Fired alerts that failed delivery to a channel |
| `anvil_retention_traces_deleted_total` | Counter | Traces removed by the retention sweep |

---

## 3. Sample Prometheus Alert Rules

Built-in alert rules are loaded from [`infra/observability/alerts.yml`](../infra/observability/alerts.yml). Below are the core rules covering stream lag, DLQ growth, worker health, and API 5xx errors, plus a sample rule for failed eval runs:

```yaml
groups:
  - name: anvil-ingestion
    rules:
      - alert: IngestStreamAboveHighWater
        expr: anvil_stream_depth > 80000
        for: 2m
        labels:
          severity: critical
        annotations:
          summary: "Ingest stream depth above high-water for 2m (backpressure engaged)"

      - alert: IngestDLQNotEmpty
        expr: anvil_dlq_depth > 0
        for: 1m
        labels:
          severity: warning
        annotations:
          summary: "Poison messages present in ingest DLQ"

      - alert: IngestConsumerLagGrowing
        expr: delta(anvil_consumer_lag[5m]) > 0 and anvil_consumer_lag > 1000
        for: 5m
        labels:
          severity: critical
        annotations:
          summary: "Consumer lag growing for 5m — worker stuck?"

      - alert: WorkerTargetDown
        expr: up{job="anvil-worker"} == 0
        for: 1m
        labels:
          severity: critical
        annotations:
          summary: "A worker metrics target is down ({{ $labels.instance }})"

  - name: anvil-evals
    rules:
      - alert: EvalRunFailuresDetected
        expr: increase(anvil_eval_runs_total{status="failed"}[15m]) > 0
        for: 1m
        labels:
          severity: warning
        annotations:
          summary: "One or more eval runs failed in the last 15m"
```

See [Incident runbooks](../OPERATIONS.md#incident-runbooks) in `OPERATIONS.md` for step-by-step diagnosis and remediation of each built-in alert.

---

## 4. Verifying Prometheus & Grafana Dashboards

1. **Check Prometheus targets:**
   Open `http://localhost:9090/targets` and confirm both `anvil-api` (`api:8000`) and `anvil-worker` (`worker:9101`) show state **`UP`**.
2. **Check loaded alert rules:**
   Open `http://localhost:9090/alerts` to verify the `anvil-ingestion` and `anvil-api` rule groups from [`infra/observability/alerts.yml`](../infra/observability/alerts.yml) are active.
3. **Verify Grafana datasources & dashboard:**
   - Open `http://localhost:3001` (anonymous Viewer access is enabled in [`docker-compose.yml`](../docker-compose.yml)).
   - Under **Connections → Data sources**, confirm **Prometheus** (default, `http://prometheus:9090`) and **Tempo** (`http://tempo:3200`) are provisioned from [`datasources.yml`](../infra/observability/grafana/provisioning/datasources/datasources.yml).
   - Under **Dashboards → Anvil**, open **Anvil Ingestion** (provisioned from [`anvil-ingestion.json`](../infra/observability/grafana/dashboards/anvil-ingestion.json) via [`dashboards.yml`](../infra/observability/grafana/provisioning/dashboards/dashboards.yml)) and verify the four panels render:
     - **Stream depth vs high-water** (`anvil_stream_depth`)
     - **Accepted traces /s** (`anvil_ingest_traces_accepted_total`)
     - **Rejections by cause /s** (`anvil_ingest_rejected_total`)
     - **Consumer lag / DLQ depth** (`anvil_consumer_lag`, `anvil_dlq_depth`)
4. **Verify Tempo traces (optional):**
   Send a request to `http://localhost:8000/healthz` or ingest a trace, then query Tempo in Grafana **Explore** (select the **Tempo** datasource) to confirm spans from `anvil-api` and `anvil-worker` arrive via [`otel-collector.yml`](../infra/observability/otel-collector.yml) and [`tempo.yml`](../infra/observability/tempo.yml).


### Open the infrastructure trace from Anvil

Configure `NEXT_PUBLIC_OTEL_TRACE_URL_TEMPLATE` with an HTTP(S) URL
containing the `{trace_id}` placeholder.

Example: `http://localhost:3200/api/traces/{trace_id}`.

For local development, set the variable in `apps/web/.env.local`
and restart the development server.

For Docker Compose, set it in the root `.env` and rebuild the web service.

The variable is public and must not contain credentials. The link is
hidden if the template or OpenTelemetry trace ID is unavailable.
