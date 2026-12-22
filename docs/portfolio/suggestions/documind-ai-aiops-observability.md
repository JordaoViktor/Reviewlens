# Suggested low-risk change — DocuMind AI observability + AIOps integration (Markdown only)

**Status:** proposal only — **not applied**. No files were changed in `JordaoViktor/documind-ai`.
Target repository: `JordaoViktor/documind-ai` (local path examined read-only: `marlin/`).
Related ReviewLens synthetic incident: `Elevated latency observed for JordaoViktor/documind-ai`
(local replay evidence, not a real DocuMind outage).

**Risk classification:** low — documentation + local observability/alerting configuration only.
No application logic, schema, auth, retrieval, LLM or document processing behavior changes.

## Why this proposal exists

ReviewLens already emits low-cardinality Prometheus text metrics at `GET /metrics`
(`apps/api/src/documind/api/health.py`, `documind_http_requests_total`,
`documind_ingestion_jobs_total`, `documind_events_total`; disabled with `METRICS_ENABLED=false`).
DocuMind has a JSON-lines logging contract and `GET /health/live` / `/health/ready`, plus an ingestion
runbook (`docs/runbooks/ingestion.md`), but the local repository does not yet include a Prometheus
scrape/alert configuration or an Alertmanager → AIOps runbook. A local synthetic latency incident
in ReviewLens showed how a low-risk follow-up can be documented without changing runtime code.

## Proposed files (none exist in DocuMind yet; add only after owner review)

### 1. `infra/observability/prometheus.yml` (proposal)

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 30s

rule_files:
  - /etc/prometheus/documind-alerts.yml

alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager:9093"]

scrape_configs:
  - job_name: documind-api
    metrics_path: /metrics
    static_configs:
      - targets: ["host.docker.internal:8000"] # local native API; use service DNS in container deployments
```

### 2. `infra/observability/documind-alerts.yml` (proposal)

Use only existing low-cardinality metric labels; keep thresholds local/illustrative and review with the
owner before treating them as SLOs.

```yaml
groups:
  - name: documind-local-observability
    rules:
      - alert: DocuMindApiDown
        expr: up{job="documind-api"} == 0
        for: 1m
        labels:
          severity: critical
          service: documind-api
        annotations:
          summary: DocuMind API scrape target is down
          description: Prometheus cannot scrape /metrics from DocuMind API for at least 1 minute.

      - alert: DocuMindHigh5xxRate
        expr: >-
          sum(rate(documind_http_requests_total{status=~"5.."}[5m]))
          / clamp_min(sum(rate(documind_http_requests_total[5m])), 1) > 0.05
        for: 5m
        labels:
          severity: warning
          service: documind-api
        annotations:
          summary: DocuMind 5xx ratio above 5%
          description: Local illustrative threshold; confirm with measured load before promotion.

      - alert: DocuMindIngestionJobFailures
        expr: increase(documind_ingestion_jobs_total{outcome=~"failed.*|error|dead"}[15m]) > 0
        for: 2m
        labels:
          severity: warning
          service: documind-api
        annotations:
          summary: DocuMind ingestion job failures detected
          description: Verify that metrics.py records terminal job outcomes (failed/retry-exhausted) for this label set.
```

> Note: `Metrics.record_job`/`record_event` exist in `apps/api/src/documind/infrastructure/metrics.py`;
> these rules assume terminal job outcomes are emitted. If they are not wired at the worker call sites,
> add a small follow-up code change separately (medium risk) rather than treating the alert as active.

### 3. Alertmanager route (proposal)

`infra/observability/alertmanager.yml`:

```yaml
route:
  receiver: reviewlens-aiops
  group_by: [alertname, service]
  group_wait: 10s
  group_interval: 1m
  repeat_interval: 4h

receivers:
  - name: reviewlens-aiops
    webhook_configs:
      - url: http://host.docker.internal:8000/webhooks/alertmanager
        send_resolved: true
        http_config:
          authorization:
            type: Bearer
            credentials: <AIOPS_WEBHOOK_TOKEN from ignored local env>
```

ReviewLens local configuration example (never commit a real token):

```dotenv
AIOPS_WEBHOOK_TOKEN=<local token>
AIOPS_PROMETHEUS_URL=http://host.docker.internal:9090
AIOPS_ELASTICSEARCH_URL=
AIOPS_JAEGER_URL=
AIOPS_WINDOW_MAX_MINUTES=120
```

When the Alertmanager service runs inside the DocuMind compose network and ReviewLens runs on the
host, use the configured host gateway (`host.docker.internal` on Docker Desktop) or a loopback tunnel;
do not expose the webhook publicly.

### 4. `docs/runbooks/aiops.md` (proposal)

```markdown
# Runbook — AIOps / observability triage

## Signals
- Metrics: `GET /metrics` (`documind_http_requests_total`, `documind_ingestion_jobs_total`,
  `documind_events_total`); low-cardinality only.
- Health: `GET /health/live` (liveness; no external dependency) and `GET /health/ready`
  (config/model metadata only; never secrets).
- Logs: JSON lines with `request_id`/`job_id`; never log document text, prompts, tokens or signed URLs.
- Alerts: Alertmanager webhook with low-cardinality labels:
  `alertname`, `service=documind-api`, `severity`.

## First checks (read-only)
1. Confirm the alert window and whether `DocuMindApiDown` is still firing.
2. Check `GET /health/live`, `GET /health/ready`, then `/metrics` from the Prometheus host.
3. Query logs by `request_id` or `job_id` during the bounded incident window; redact tokens and document text.
4. For ingestion failures, follow `docs/runbooks/ingestion.md` (queued/processing stuck, failed
   `safe_error_code`, lease expiration, `make reconcile`). Do not retry permanent failures.
5. Record whether Prometheus/Alertmanager/ReviewLens AIOps are unavailable; show missing telemetry as
   missing rather than guessing.

## Low-risk changes proposed here
- Add local Prometheus scrape config, alert rules and this runbook (documentation/config only).
- If ReviewLens produces a low-risk Markdown suggestion, review it and open a normal PR; no automatic
  apply, no auto-remediation, no restart/delete/scale action.
- Rollback: revert the documentation/config commit; nothing is applied automatically.

## Approval
Human owner review required. Verify in local environment first (Prometheus target up, one alert firing
and resolving, redaction check on logs, no public exposure).
```

## Optional compose snippet (proposal, only after review)

Add an `observability` profile to `infra/compose.yaml` with pinned images and loopback-only ports,
mounting the two files above. Do not add cloud/paid services. Keep the existing minimal Redis-only
default profile unchanged.

## Validation plan after manual adoption

1. Start Prometheus/Alertmanager locally and confirm `targets` shows `documind-api` `up`.
2. Trigger a controlled local `DocuMindApiDown` alert (stop the API briefly), verify Alertmanager
   delivers to ReviewLens AIOps, then restore and verify resolution.
3. Run a ReviewLens incident analysis and confirm evidence windows/IDs and missing markers are shown;
   approve/dismiss only records operator review.
4. Run DocuMind `make lint`, `make test`, `make test-integration` (as applicable) before opening a PR.
5. Do not run `terraform apply`, do not publish comments externally, do not post alerts to shared channels.

## Explicitly out of scope

- No changes to DocuMind application code, retrieval/LLM behavior, database schema, auth or data.
- No secrets committed; no production/public exposure; no auto-remediation; no paid tracking/model APIs.
