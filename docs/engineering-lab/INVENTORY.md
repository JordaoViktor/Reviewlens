# Baseline Inventory (Phase 0)

Inspected 2026-12-22 on the existing repository (commit `afbf30d`). Classification:

- **Implemented**: code exists in the repository.
- **Verified**: executed successfully in this fresh baseline run.
- **Unverified**: implemented but not executable in this environment.
- **Proposed**: lab work not yet present.

## Stack and structure

| Area | Path | Notes |
|---|---|---|
| API / domain | `apps/api/src/reviewlens` | FastAPI modular monolith, Python 3.12, SQLAlchemy async, Pydantic v2 |
| Worker / jobs | `apps/api/src/reviewlens/jobs` | Transactional outbox, PostgreSQL jobs with leases, optional Celery/Redis |
| Review pipeline | `apps/api/src/reviewlens/review` | Diff parser, immutable snapshots, evidence validation, redaction, gate |
| Scanners | `apps/api/src/reviewlens/scanners` | Built-ins plus subprocess adapters; optional remote scanner service |
| Agents | `apps/api/src/reviewlens/agents` | LangGraph graph, fake provider, Ollama provider, candidate validation |
| GitHub | `apps/api/src/reviewlens/infrastructure/github.py` | GitHub App client (JWT + installation tokens), snapshot fetch, fake client |
| Publishing | `apps/api/src/reviewlens/publishing` | Signed previews, idempotent `COMMENT` publication, reconciliation |
| MCP | `apps/api/src/reviewlens/mcp` | Read-only stdio server over HTTP API with scoped token |
| Web | `apps/web` | Next.js 16 / React 19 / Tailwind / Monaco / TanStack Query |
| Scanner assets | `apps/scanner` | Trusted configs, Semgrep rules, ESLint package |
| Contracts | `packages/contracts` | Generated OpenAPI JSON and TypeScript schema |
| Evals | `evals` | 12 synthetic v1 cases, labels, runner and report |
| Infra | `infra` | Prometheus, Grafana dashboard/provisioning, OTel collector config |
| CI | `.github/workflows/ci.yml` | Backend/frontend/contracts/E2E/scanner image/self-scan/dependency audit |
| Docs | `docs` | Architecture, verification, GitHub App, evaluation, threat model, ADRs, runbooks |

## Implemented feature inventory

| Capability | Status | Evidence |
|---|---|---|
| Fixture PR ingestion, bounded unified-diff import, verified GitHub webhook | Implemented / mostly verified | `demo-review` + tests; GitHub webhook with fake client tested, live untested |
| Exact base/head snapshot fetch and strict diff parsing | Implemented | Unit/integration tests; live GitHub fetch unverified |
| Deterministic scanners: Python AST, JS/TS basic rules, built-in secrets, Ruff, Bandit, Gitleaks, ESLint adapter, Semgrep adapter | Implemented / partial locally | Ruff/Bandit/Gitleaks run; Semgrep and ESLint CLI unavailable locally; adapters report `unavailable`/partial |
| LangGraph review agents with fake and Ollama providers | Implemented | Fake path verified; Ollama server not running at baseline |
| Evidence validation, redaction, fingerprinting, deterministic gate | Implemented / verified | Unit, security and demo tests |
| Durable queue, transactional outbox, leases, retries, reconciler, retention purge | Implemented / verified | Integration and security tests |
| Human-approved COMMENT publication, anchor validation, reconciliation | Implemented / verified against fake client | Live GitHub publication unverified |
| Multi-workspace auth, CSRF, rate limits, audit trail | Implemented / verified | Integration and security tests |
| Read-only MCP stdio tools | Implemented / verified | Integration test with real stdio handshake |
| Evaluation harness (fake, optional Ollama) | Implemented / fake verified | `eval-fake` 12 cases, invariants passed |
| Next.js dashboard (review, diff, triage, import, settings, evaluations) | Implemented / verified | Vitest 16, Playwright 3, production build |
| Prometheus metrics endpoint and worker metrics | Implemented / partially verified | `/metrics` code and tests; collector scraping not exercised |
| OpenTelemetry tracing | Implemented / unverified | Configured when endpoint set; no collector run |
| Compose demo + observability profile | Implemented / unverified | Docker daemon unavailable |
| Celery/Redis broker | Implemented / unverified | Redis binary now present but not started; default Postgres path verified |
| GitHub App installation discovery and repository allowlist | **Not present (gap)** | Only pre-associated installations and repo sync exist |
| Read-only GitHub mode labeling in API/UI | **Partial (gap)** | `demo_mode` exposed; no explicit resolved GitHub mode/diagnostics |
| Go-specific scanner coverage | **Proposed** | No Go rules; generic JS/Python only |
| OTLP trace context propagation through API/outbox/worker/scanner | **Partial** | Span helper exists; end-to-end propagation unverified |
| Redacted log shipping to Elasticsearch/Kibana, Jaeger, alerts | **Proposed/unverified** | Only Prometheus/Grafana/collector config present |

## Runtime environment observed

| Tool | Observed |
|---|---|
| Python / uv | 3.12.16 / uv 0.13.16 |
| Node / pnpm | v24.22.2 / 12.29.0 |
| PostgreSQL | 14.22, accepting connections on localhost:5432 |
| Docker client | 28.3.0; daemon NOT reachable with `--extension` (Docker Desktop socket absent) |
| Gitleaks | 8.30.1 installed |
| Semgrep | not installed |
| Redis | binary present at `/opt/homebrew/bin/redis-server`; unavailable historically, checked at Phase 2 |
| Ollama | binary present; server not running (`ollama list` connection error) |
| kubectl | installed |
| kind / k3d / terraform | not installed |
| Playwright Chromium | available for E2E run |

## Database / schema

- Migration head: `665a4898622a` (initial), applied to an isolated `reviewlens_baseline` database.
- 21 tables: `users`, `workspaces`, `memberships`, `sessions`, `api_tokens`, `installations`,
  `repositories`, `pull_requests`, `webhook_deliveries`, `policies`, `review_runs`, `outbox_events`,
  `jobs`, `scanner_runs`, `agent_runs`, `findings`, `finding_actions`, `review_publications`,
  `audit_events`, `evaluation_runs`, `alembic_version`.
- Existing tables already carry provenance-friendly fields (`review_runs.source`, `input_ref`,
  `scanner_runs`, `agent_runs`, `evaluation_runs`) reusable for later phases.
- User databases were not touched: baseline used fresh `reviewlens_baseline`,
  `reviewlens_baseline_test`; E2E uses its documented disposable `reviewlens_e2e`.

## Metric and endpoint inventory

- Health: `GET /healthz`, `GET /readyz` (database, broker, scanner availability, LLM metadata).
- Metrics: `GET /metrics` (optional bearer token), `GET` to worker internal port `WORKER_METRICS_PORT`.
- Existing Prometheus metrics: HTTP requests/latency, webhook events, outbox lag, queue age, active jobs,
  stage duration, lease recoveries, scanner outcomes, LLM outcomes, findings, publication attempts,
  gate outcomes, purge outcomes, retained artifacts.
- API route surface: auth, me/workspace switch, repositories/settings/disconnect/sync/policy/demo
  import, pull-request listing, review request/detail/files/findings/decisions/cancel, publication
  preview/publish/list, analytics, evaluations, webhook ingress.
- Frontend routes: `/login`, `/`, `/repositories`, `/repositories/[id]/pull-requests`, `/reviews/[id]`,
  `/evaluations`, `/settings`.

## Existing documentation claims checked

- `docs/verification.md` claims 120 backend tests; actual collection is 119 (all passing). Recorded as a
  documentation drift, not a failure.
- README/demos/offline path reproduce successfully.
- Claims that Compose, live GitHub, live publishing, Semgrep, OTel export and Celery/Redis are unverified
  remain accurate in this environment.
