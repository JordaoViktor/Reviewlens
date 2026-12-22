# Phase 2 — DevOps and Observability Runbook

## Compose profiles

| Profile | Services | Purpose |
|---|---|---|
| `demo` (default for `make up`) | postgres, redis, api, dispatcher, worker, scanner, web | Offline demo; no observability load |
| `observability` | prometheus, grafana, otel-collector, jaeger | Metrics, dashboards, OTLP traces |
| `logs` | elasticsearch, kibana, otel-collector-logs | Redacted JSON log shipping and search |

Commands:

```bash
make up                      # minimum offline demo
make up-observability        # demo + Prometheus/Grafana/OTel/Jaeger
make up-logs                 # above + Elasticsearch/Kibana log pipeline
```

Local endpoints are loopback-only (`127.0.0.1`): API 8000, web 3000, Prometheus 9090,
Grafana 3001, Jaeger UI 16686, Kibana 5601. Host ports are overridable with `API_PORT`,
`WEB_PORT`, `PROMETHEUS_PORT`, `GRAFANA_PORT`, `JAEGER_UI_PORT` and `KIBANA_PORT` when another
local stack already uses a port. Do not expose these through a public proxy. The scanner remains on
the internal-only `scanner-net` network with read-only root filesystem, dropped capabilities,
no-new-privileges, memory/CPU/PID limits and no host mounts. `.env` is copied from `.env.example` and
contains placeholders (`CHANGE_ME`) which override Compose's demo fallback; use the value configured
in `.env` for Grafana/PostgreSQL local credentials.

## Instrumentation implemented

- **HTTP**: request count by bounded route template/status class and latency histogram; no raw IDs or
  query strings in metric labels. Server spans (`http.request`) extract incoming W3C trace context.
- **Propagation**: outbox events carry bounded W3C `traceparent`/`tracestate` metadata; Job payloads
  preserve them; workers attach `job.process` to the originating trace; remote scanner requests and
  Ollama HTTP calls forward trace headers; the scanner service extracts the incoming context.
- **Trace spans**: `review.fetch`, `review.scanning`, `review.ai`, `review.validate`, per-agent
  `llm.<agent>.review`, `scanner.remote_request`/`scanner.remote_scan`, and `job.process`.
- **Queue/worker**: queue depth and oldest job age gauges (refreshed by worker/dispatcher loops),
  worker job outcomes (succeeded/retry/failed/cancelled/lease_recovered), job retries, outbox retries.
- **Review/scanner/LLM**: review terminal outcomes (completed/partial/failed), scanner outcome counts
  and duration histograms, LLM calls/latency by bounded provider/outcome, database statement latency
  by bounded operation keyword only.
- **Logs**: structured JSON to stderr and optional `LOG_FILE_PATH`; every message/exception/string extra
  is redacted; trace_id/span_id included when a span is active.
- **Collector**: OTLP traces → Jaeger via OTLP gRPC; app JSON log files → filelog JSON parser → Elasticsearch;
  Kibana reads that index. Prometheus scrapes API `/metrics` and worker `:9100/metrics`.
- **Prometheus alerts**: `infra/prometheus/alerts.yml` (API down, 5xx error ratio, latency, queue depth,
  oldest job age, local LLM latency, publication unknown). Grafana provisioning exposes the dashboard.

## Illustrative local SLOs and alert thresholds

These are local demo baselines, not production guarantees.

| Objective | Threshold | Test conditions / caveat |
|---|---|---|
| API non-LLM availability | 99% over 5m; alert on >5% 5xx | Local demo traffic, not a load guarantee |
| API non-LLM latency | p95 < 500 ms | Measured on local loopback demo requests; validate under load |
| Queue backlog | depth <= 5 jobs, oldest age <= 60 s for 2m | Single local worker with fake provider |
| LLM latency | p95 > 30 s informational alert | Local Ollama on CPU/Metal; historical ~237s/case on 2 synthetic cases |
| Publication unknown | any increase in 15m | Requires operator reconciliation; never blind retry |

## Local verification evidence (2026-12-22)

Because the Docker daemon is unavailable, the container runtime gate is blocked. The following was
verified without containers:

| Check | Result |
|---|---|
| `docker compose --profile demo --profile observability --profile logs config --quiet` | Exit 0 |
| YAML/JSON parsing of collector, Prometheus, alerts, dashboard, CI workflow | Passed |
| Backend tests including new observability unit tests | 134 passed |
| Migration cycle (`upgrade head` → `downgrade base` → `upgrade head`) on disposable DB | Passed |
| Native API + embedded worker on disposable `reviewlens_phase2` DB, real fixture review | Completed; 6 findings, gate fail |
| Scraped `GET /metrics` after real run | Real samples recorded for HTTP requests/latency, scanner outcomes/duration, LLM calls/latency, gate outcomes, queue depth/oldest age, worker succeeded, DB latency by operation, review outcomes |
| JSON log file sample | Valid JSON lines; included trace_id/span_id; no demo password/session secret/token found |
| Local mock OTLP HTTP collector + API/worker run | 59 protobuf spans captured; one trace linked API request → `job.process` → `review.fetch/scanning/ai/validate` and four `llm.*.review` spans |

Real log sample excerpt (redacted JSON): `review_completed` with `stage=validate`, `status=completed`,
and `trace_id` present. No raw source snippets or credentials are emitted.

## Docker runtime validation completed (2026-12-22)

Docker Desktop was started and the full `demo + observability + logs` profile was run locally with
`JAEGER_UI_PORT=16687 PROMETHEUS_PORT=19090 GRAFANA_PORT=13001 make up-logs` (port overrides avoided
conflicts with another local stack). Results:

| Check | Result |
|---|---|
| Compose build and startup | All 15 services built/ran; compose `migrate` one-shot applies Alembic before API/worker; API/web/worker/scanner/ES healthy |
| Compose build failure found and fixed | Corepack attempted to download mismatched pnpm and failed in web/scanner build; Dockerfiles now install pinned `pnpm@12.29.0` via npm and web runtime runs `./node_modules/.bin/next` |
| Fresh DB startup failure found and fixed | Worker/dispatcher raced before migrations; added `migrate` service and `service_completed_successfully` dependencies |
| Real Compose review | Seed + review request succeeded; worker processed via remote scanner service; run `completed`, gate `fail`, 6 findings, 4 AI agents completed |
| Prometheus | Targets `reviewlens-api` and `reviewlens-worker` both `up`; 7 alert rules loaded; metric samples include HTTP, queue, worker, review, LLM, scanner and DB latency |
| Alert trigger + recovery | `docker compose stop api` → `ReviewLensApiDown` transitioned `pending` (~45s) → `firing` (~105s); `docker compose start api` → `healthy` and alert cleared to `inactive/ok` (~30s later) |
| Grafana | Health 200; dashboard `ReviewLens operations` loaded with 16 panels; Prometheus datasource health `OK` |
| Jaeger | Services include `reviewlens-api`, `reviewlens-worker`, `reviewlens-dispatcher`; trace query for worker returned linked `job.process` + review/LLM spans |
| Logs → Elasticsearch/Kibana | `reviewlens-logs` index populated; entries include `Body`, `@timestamp`, `Attributes.trace_id`; log collector timestamp layout fixed (`gotime`) and no new parse errors after recreate; Kibana available 8.17.4 and data view `reviewlens-logs*` created |
| Redaction | Sampled ES/log records contained no demo password, session secret or GitHub token; JSON logs include trace/span IDs |
| Scanner isolation | `ReadonlyRootfs=true`, `User=10001:10001`, `CapDrop=ALL`, `no-new-privileges`, memory/CPU/PID limits; egress test from scanner resolved no external host and could not reach `api:8000` |
| Stack hardening inspection | API/worker/web run as `app`/`node` with dropped caps and no-new-privileges; memory limits applied |
| Screenshots from running stack | `docs/screenshots/observability-grafana.png`, `-prometheus-targets.png`, `-prometheus-alerts.png`, `-jaeger.png`, `-kibana.png` |

Remaining unverified at Phase 2 gate:

- Remote GitHub Actions execution for new CI steps (workflow validated locally; no push triggered).
- No cloud deployment, publication or paid model calls were added.

## Follow-up

1. Run the updated workflow on GitHub Actions once the owner authorizes a branch push; local
   equivalent checks passed.
2. Add a log-rotation/retention test if running long-lived local demos; current Compose uses bounded
   `json-file` (10 MiB × 3) per container plus the named JSON log volume.
