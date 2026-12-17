# Operations

## Local native mode

- PostgreSQL runs natively; `make migrate` and `make seed` prepare the demo.
- Run the API with `EMBEDDED_WORKER=true` for a single-process demo, or run `make dispatcher` and
  `make worker` separately.
- The worker exposes Prometheus metrics on `WORKER_METRICS_PORT` (default 9100).

## Docker Compose demo

```bash
make bootstrap
make up                 # demo profile: postgres, redis, api, dispatcher, worker, scanner, web
make up-observability   # adds prometheus (127.0.0.1:9090), grafana (127.0.0.1:3001), otel, jaeger
```

Only web (3000), API (8000) and observability ports bind to `127.0.0.1`. Database, broker and scanner
ports stay internal. The scanner joins an internal-only network with no external egress.

Broker mode defaults to the durable PostgreSQL queue. Set `BROKER_MODE=celery` to use the provided
Celery tasks with Redis (not verified in the local environment; see `docs/verification.md`).

## Health, metrics and logs

- `GET /healthz` — liveness, no third-party dependency.
- `GET /readyz` — database readiness plus scanner/LLM degraded status.
- `GET /metrics` — Prometheus metrics; set `METRICS_TOKEN` to require a bearer token.
- Structured JSON logs include request/run IDs, stage, duration and status; secrets and full diffs are
  never logged.
- In-process sliding-window rate limits apply to login, webhooks, review/preview requests, publish and
  read-only API/MCP tokens (`WEBHOOK_RATE_LIMIT_PER_MINUTE`, `REVIEW_RATE_LIMIT_PER_MINUTE`,
  `PUBLISH_RATE_LIMIT_PER_MINUTE`, `READ_TOKEN_RATE_LIMIT_PER_MINUTE`). Single-node only; use a shared
  limiter for multi-replica deployments.
- Policy `retention_days` is applied per run during retention purge, falling back to
  `REVIEW_RETENTION_DAYS`; `MAX_DIFF_BYTES` bounds imported and fetched diffs.

## Maintenance

- `make reconcile` recovers expired job leases, fails exhausted jobs, marks orphaned stuck runs and
  purges expired artifacts/sessions.
- Retention defaults to 30 days (`REVIEW_RETENTION_DAYS`). Policy revisions may set their own retention.
- Back up PostgreSQL with `pg_dump` and restore with `pg_restore`; see
  `docs/runbooks/restore.md`. Ephemeral artifacts can be regenerated for GitHub/fixture runs and are
  purged on schedule.
- Rotate `APP_SESSION_SECRET`/`PREVIEW_SIGNING_KEY`, GitHub webhook secret and installation tokens
  using your secret manager; restart workers after rotation.

## Runbooks

- `docs/runbooks/stuck-jobs.md`
- `docs/runbooks/webhook-errors.md`
- `docs/runbooks/publish-unknown.md`
- `docs/runbooks/restore.md`
