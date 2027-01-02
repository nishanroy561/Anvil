# Operating Anvil

This runbook covers ongoing backups, upgrades, scaling, and incident response for a single-host Docker Compose deployment. For initial setup, see [DEPLOY.md](DEPLOY.md).

## Backup and restore

Postgres (`pgdata` volume) holds all durable state: users, projects, datasets, eval runs, monitors, and ingested traces. Redis (`redisdata` volume) buffers in-flight streams.

### Postgres

Take a custom-format dump for `pg_restore`:

```bash
docker compose exec -T postgres pg_dump -U anvil -Fc anvil > anvil-$(date +%F).dump
```

To restore into a running Postgres instance, stop `api` and `worker` first so no writes land mid-restore:

```bash
docker compose stop api worker
docker compose exec -T postgres pg_restore -U anvil -d anvil --clean --if-exists < anvil-YYYY-MM-DD.dump
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --wait
```

If you prefer plain compressed SQL:

```bash
docker compose exec -T postgres pg_dump -U anvil anvil | gzip > anvil-$(date +%F).sql.gz
```

Restore plain SQL into a fresh `pgdata` volume with `gunzip -c anvil-YYYY-MM-DD.sql.gz | docker compose exec -T postgres psql -U anvil -d anvil`, then run `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --wait`.

### Redis AOF

`docker-compose.yml` starts Redis with `--appendonly yes` backed by the `redisdata` volume at `/data`. Losing Redis drops at most the unpersisted traces in `ingest:traces`. If you need to preserve in-flight streams before host maintenance, compact the AOF and copy the volume:

```bash
docker compose exec redis redis-cli BGREWRITEAOF
docker compose stop redis
docker run --rm -v anvil_redisdata:/data:ro -v "$(pwd)":/backup alpine tar czf /backup/redisdata-$(date +%F).tgz -C /data .
docker compose start redis
```

### Backup verification drill

Verify backups on a schedule by restoring into a temporary Postgres container and confirming schema and row counts:

```bash
docker run -d --name anvil-restore-test -e POSTGRES_USER=anvil -e POSTGRES_PASSWORD=anvil -e POSTGRES_DB=anvil postgres:16
sleep 3
docker exec -i anvil-restore-test pg_restore -U anvil -d anvil < anvil-YYYY-MM-DD.dump
docker exec anvil-restore-test psql -U anvil -d anvil -c "SELECT count(*) FROM traces; SELECT count(*) FROM datasets; SELECT count(*) FROM users;"
docker rm -f anvil-restore-test
```

## Upgrade runbook

Migrations are forward-only and there is no automatic rollback. Always back up Postgres before upgrading.

1. Pull the new code:

   ```bash
   git pull
   ```

2. Back up Postgres:

   ```bash
   docker compose exec -T postgres pg_dump -U anvil -Fc anvil > anvil-pre-upgrade-$(date +%F).dump
   ```

3. Build the updated images. Remember that `WEB_API_BASE_URL` is a build argument (Next.js freezes `rewrites()` during `next build`), so pass `--build-arg WEB_API_BASE_URL=<url>` if your API is not at `http://api:8000`:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml build
   ```

4. Run the one-shot `migrate` service (`alembic upgrade head`):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm migrate
   ```

5. Restart `worker` before `api` and `web` so consumers understand any new message fields before traffic resumes:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-deps --wait worker
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-deps --wait api web
   ```

6. Verify that all containers are healthy and `/healthz` returns `200`:

   ```bash
   docker compose ps
   curl -fsS http://localhost:8000/healthz
   ```

## Scaling notes

- **Worker replicas.** `docker-compose.prod.yml` runs 2 `worker` replicas (`deploy.replicas: 2`, `2g` memory limit each). Both share the `persisters` Redis consumer group, process disjoint messages, and reclaim pending entries from a dead peer after `reclaim_idle_ms` (60000 ms). Prometheus discovers all replicas via DNS (`job="anvil-worker"` on port `9101`). Scale up with `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --scale worker=4`.
- **Redis memory and stream bounds.** `INGEST_HIGH_WATER` (default `80000`) engages ingest backpressure before `INGEST_STREAM_MAXLEN` (default `100000`) trims `ingest:traces`. The feedback stream uses `feedback_stream_maxlen` (`100000`), the dead-letter queue uses `dlq_maxlen` (`10000`), and deferred feedback retries cap at `FEEDBACK_DEFERRED_MAX` (`50000`). Keep enough RAM on the host for Redis to hold peak stream depth plus AOF overhead.
- **Postgres disk sizing and retention.** Traces with spans take roughly 80 MB per 50k traces. Leave `RETENTION_DAYS` unset to retain everything, or set it to a number of days so the worker deletes older traces daily in 5k-row batches (`RETENTION_BATCH_SIZE=5000`, `RETENTION_BATCH_SLEEP_S=0.5`). Datasets keep their own copy of inputs and outputs and are not deleted by retention.

## Incident runbooks

Alert rules live in `infra/observability/alerts.yml`. Backlog gauges (`anvil_stream_depth`, `anvil_dlq_depth`) are exported by `api` so a dead worker cannot hide a growing queue. For setup, metrics reference, and Grafana verification, see [docs/observability.md](docs/observability.md).

### `IngestDLQNotEmpty` (warning)

- **Trigger:** `anvil_dlq_depth > 0` for 1m. Related counters: `anvil_dlq_messages_total`, `anvil_feedback_dropped_total`.
- **Cause:** Poison messages in `ingest:dlq` exceeded `max_deliveries` (5) or failed persistence, or deferred feedback exceeded `FEEDBACK_RETRY_WINDOW_S` (600s).
- **Diagnose:**

  ```bash
  docker compose exec redis redis-cli XRANGE ingest:dlq - + COUNT 10
  docker compose logs --tail=100 worker
  ```

- **Remediate:** Fix the underlying bug (for example, a schema mismatch or unmigrated column). Once inspected, remove resolved entries with `XDEL ingest:dlq <id>` or clear the stream with `DEL ingest:dlq`.

### `IngestConsumerLagGrowing` and `IngestStreamAboveHighWater` (critical)

- **Trigger:** `delta(anvil_consumer_lag[5m]) > 0 and anvil_consumer_lag > 1000` for 5m (`IngestConsumerLagGrowing`), or `anvil_stream_depth > 80000` for 2m (`IngestStreamAboveHighWater`).
- **Cause:** A stuck worker is delivering messages without acking them, Postgres writes are slow (check `anvil_persist_batch_seconds`), or ingest volume exceeds worker throughput. Note that `anvil_consumer_lag` freezes when a worker dies, so a dead worker triggers `WorkerTargetDown` plus `IngestStreamAboveHighWater` instead.
- **Diagnose:**

  ```bash
  docker compose ps
  docker compose exec redis redis-cli XINFO GROUPS ingest:traces
  docker compose logs --tail=100 worker
  ```

- **Remediate:** Restart a stuck worker (`docker compose restart worker`), scale worker replicas (`--scale worker=4`), or check Postgres disk space and lock contention.

### `WorkerTargetDown` (critical)

- **Trigger:** `up{job="anvil-worker"} == 0` for 1m.
- **Cause:** A worker container exited, was OOM-killed (the `2g` limit in `docker-compose.prod.yml` is most often hit during judged evals), or stopped serving metrics on port `9101`.
- **Diagnose:**

  ```bash
  docker compose ps
  docker compose logs --tail=100 worker
  ```

- **Remediate:** Bring the worker back with `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d worker`. Surviving replicas reclaim pending entries after `reclaim_idle_ms` (60s). If OOM-killed during judged evals, lower `EVAL_ITEM_CONCURRENCY` (default `5`) or raise the worker memory limit.

### `ApiHighErrorRate` (critical)

- **Trigger:** `sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m])) > 0.01` for 5m. Latency is recorded in `http_request_duration_seconds` and `http_request_duration_highr_seconds`.
- **Cause:** Postgres or Redis is unreachable (`/healthz` returns `503`), an unhandled exception in `api`, or DB connection exhaustion.
- **Diagnose:**

  ```bash
  curl -i http://localhost:8000/healthz
  docker compose ps
  docker compose logs --tail=100 api
  ```

- **Remediate:** Restore `postgres` or `redis` health if `/healthz` fails, verify `.env` settings (`SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`), and restart `api` if needed (`docker compose restart api`).
