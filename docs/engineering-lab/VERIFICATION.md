# Verification Log

All commands below were executed on 2026-12-22 in the working tree (macOS arm64). Secrets from the
caller environment were not used. Baseline databases were freshly created (`reviewlens_baseline`,
`reviewlens_baseline_test`); existing user databases (`reviewlens`, `reviewlens_test`, etc.) were not
reset. E2E uses the repository's own disposable `reviewlens_e2e` script.

## Phase 0 baseline

| Command | Result |
|---|---|
| `make bootstrap` | Passed; created `.env` from `.env.example` (ignored); tool versions uv 0.13.16, Node v24.22.2, pnpm 12.29.0 |
| `uv sync --all-groups` (`apps/api`) | Passed; 120 packages installed |
| `pnpm install --frozen-lockfile` (`apps/web`) | Passed; lockfile current |
| `createdb reviewlens_baseline` + `alembic upgrade head` | Passed; initial migration `665a4898622a`, 21 tables |
| `python -m reviewlens.cli seed` | Passed; 3 repositories, 5 fixture PRs |
| `python -m reviewlens.cli demo-review` | Passed; status `completed`, gate `fail`, 6 findings (4 high/1 medium/1 low), 4 AI agents completed; Ruff/Bandit/Gitleaks completed, Semgrep/ESLint unavailable, js_basic skipped as no JS files |
| `ruff check src tests` | Passed |
| `mypy src` | Passed; 74 source files |
| `pytest` (isolated test DB, `-o addopts=--strict-markers`) | **119 passed** in 22.07s (docs claim 120 — drift noted) |
| `pnpm lint` (`apps/web`) | Passed |
| `pnpm typecheck` | Passed |
| `pnpm test` | 16 passed (4 files) |
| `make test-e2e` | Build succeeded (8 routes); 3 Playwright tests passed in 13.3s |
| `python -m reviewlens.evaluation.cli --provider fake --results-dir ../../evals/results --no-store` | 12 cases; static P=1.0 R=0.7222 F1=0.8387; static+fake-AI P=1.0 R=1.0 F1=1.0; anchor/evidence=1.0; invariants passed |
| `make check-contracts` | Passed; generated OpenAPI/TS artifacts unchanged |

## Environment checks

| Check | Result |
|---|---|
| PostgreSQL | 14.22 accepting connections |
| Docker daemon | Unavailable (`Cannot connect to the Docker daemon`) |
| Redis server binary | Present (not started) |
| Semgrep | Not installed |
| Gitleaks | 8.30.1 present, ran in demo |
| Ollama | Binary present; server not running (`could not connect`) |
| kubectl | Present; kind/k3d/terraform absent |

## Unverified / skipped (not failures, not passes)

- Docker Compose demo/observability stack, scanner container isolation and Grafana provisioning.
- Real GitHub App API calls, installation webhook from GitHub, live PR fetch and live COMMENT publication.
- Celery+Redis transport (default PostgreSQL broker verified).
- Semgrep binary and ESLint CLI (adapters report unavailable/partial rather than false pass).
- OpenTelemetry collector export and Jaeger/Prometheus/Grafana runtime.
- Local Ollama model evaluation at baseline (server not running); historical 2-case result not re-run.
- Go-specific scanner coverage (not implemented; Phase 1 documents coverage boundaries).

## Phase 1 verification

Commands run after implementation on 2026-12-22:

| Command | Result |
|---|---|
| `ruff check src tests` (`apps/api`) | Passed |
| `mypy src` | Passed; 75 source files |
| `pytest -o addopts=--strict-markers` (isolated DB) | **130 passed** in 23.46s (119 baseline + 11 Phase 1 tests) |
| `pnpm lint` / `pnpm typecheck` | Passed |
| `pnpm test` | 16 passed |
| `pnpm build` | Passed (8 routes) |
| `make test-e2e` | 3 Playwright tests passed in 11.1s |
| `python -m reviewlens.evaluation.cli --provider fake --no-store` | 12 cases; invariants passed; same reported metrics as baseline |
| `python -m reviewlens.cli demo-review` | Passed; status `completed`, gate `fail`, 6 findings, 4 AI agents |
| `make contracts` | OpenAPI and TypeScript contracts regenerated for new GitHub endpoints/fields |

Phase 1 mock coverage added:

- Config modes (`demo`, `github_read_only`, `github_publish`, `local`), allowlist parsing (JSON/comma),
  and rejection of `PUBLISHING_ENABLED` without `GITHUB_ENABLED`.
- GitHub App installation and selected-repository discovery via mock HTTP transport.
- Workspace-owner discovery sync with allowlist filtering, idempotent re-sync, default policy creation,
  audit event, and cross-workspace non-reassignment.
- Webhook and repository-sync rejection for non-allowlisted repositories (no client call / no review run).
- `/api/v1/me` and `/readyz` expose resolved GitHub mode and read-only diagnostics.
- Go language detection, Go Semgrep rules with metadata, Go scanner applicability, and gate behavior
  marking Go reviews inconclusive when required Semgrep is unavailable.
- Offline demo seed remains unchanged (3 repositories, 5 fixture PRs).

Blocked live verification (owner action required; not claimed as passing):

- Provide GitHub App credentials/installation and HTTPS tunnel; run the checklist in
  `RUNBOOK-github-read-only.md`.
- Create two real read-only review records (GoBench + DocuMind) with anchors.
- `make check-contracts` was run after regeneration; it reports a diff only because the new contract
  artifacts are uncommitted in this worktree (re-running generation is deterministic). It will pass
  after the owner commits.

## Phase 2 verification

Commands run after Phase 2 implementation on 2026-12-22:

| Command | Result |
|---|---|
| `ruff check src tests` / `mypy src` | Passed (75 source files) |
| `pytest -o addopts=--strict-markers` | **134 passed** in 23.62s (4 new observability tests) |
| `pnpm lint` / `pnpm typecheck` / `pnpm test` | Clean; 16 tests passed |
| `python -m reviewlens.evaluation.cli --provider fake --no-store` | Invariants passed; 12 cases |
| `docker compose --profile demo --profile observability --profile logs config --quiet` | Exit 0 |
| YAML/JSON parse of observability configs + dashboard + CI workflow | Passed |
| Migration cycle on disposable DB | Passed: upgrade head → downgrade base → upgrade head |
| Native API/worker run on disposable `reviewlens_phase2` DB | Review completed; real `/metrics` samples captured |
| Local mock OTLP HTTP collector run | 59 spans exported; request → job → review/LLM spans share trace id |
| Log redaction check on sampled JSON log/metrics | No demo password, session secret or token found |

Captured metric samples included `reviewlens_http_requests_total`/latency, scanner outcomes and
duration, LLM calls/latency, gate outcomes, queue depth/oldest age, worker job outcomes, DB query
latency by operation, and review terminal outcomes.

Blocked at Phase 2 gate (not claimed as passing): Docker Compose runtime, Prometheus/Grafana/Jaeger
containers, Elasticsearch/Kibana ingestion, remote scanner network egress test, and remote GitHub
Actions execution. See `OBSERVABILITY.md` for details and follow-up steps.

## Phase 2 Docker runtime validation (follow-up)

Docker Desktop was started; the full stack was built and run with:

```bash
JAEGER_UI_PORT=16687 PROMETHEUS_PORT=19090 GRAFANA_PORT=13001 make up-logs
```

Results:

- All Compose services built; `migrate` applied schema once; api/web/worker/scanner/ES healthy.
- Found and fixed two real startup issues: Dockerfiles used unpinned Corepack pnpm (fixed to
  `pnpm@12.29.0` via npm), and dispatcher/worker raced before migrations (fixed with `migrate` service
  dependencies).
- Seeded demo workspace and completed a review through the Compose API + remote scanner service:
  `completed`, gate `fail`, 6 findings, 4 AI agents completed.
- Prometheus targets `reviewlens-api` and `reviewlens-worker` both `up`; 7 alert rules loaded.
- Triggered and recovered `ReviewLensApiDown`: pending ~45s → firing ~105s after stopping API;
  recovered to `inactive/ok` ~30s after restarting healthy API.
- Grafana dashboard `ReviewLens operations` has 16 panels; Prometheus datasource health OK.
- Jaeger shows `reviewlens-api`, `reviewlens-worker`, `reviewlens-dispatcher` services and worker
  traces with `job.process` and review/LLM spans.
- Elasticsearch `reviewlens-logs` index populated with redacted JSON logs (Body, @timestamp,
  trace_id); Kibana available and data view created; parser timestamp layout fixed.
- Scanner isolation verified: read-only rootfs, uid 10001, dropped capabilities, no-new-privileges,
  memory/CPU/PID limits, no DNS/external egress and no access to api:8000 from scanner network.
- Screenshots captured from running stack into `docs/screenshots/observability-*.png`.
- Log collector auth/metrics: `otel-collector-logs` now starts cleanly after removing unsupported
  `retry_on_failure` key and using Go time layout for both `+00:00` and `Z` timestamps.

Remaining: remote GitHub Actions run not triggered (no push); all local equivalents passed.
