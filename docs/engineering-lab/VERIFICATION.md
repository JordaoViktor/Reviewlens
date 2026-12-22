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

## Phase 3 verification

Commands run after Phase 3 implementation on 2026-12-22:

| Command | Result |
|---|---|
| `ruff check src tests` / `mypy src` | Passed (77 source files) |
| `pytest -o addopts=--strict-markers` | **140 passed** in 26.00s (6 new LLMOps/evaluation API tests) |
| `pnpm lint` / `pnpm typecheck` / `pnpm test` / `pnpm build` | Clean; 16 tests passed; 8 routes |
| Migration cycle on disposable `reviewlens_phase3` DB | upgrade head → downgrade base → upgrade head passed; head `9b2f4c7e1a10` |
| `make test-e2e` | 3 Playwright tests passed (12.5s) |
| `make eval-prompts` (v2, prompt v1 & v2, fake) | Both invariants passed; static TP=19 FP=0 FN=8 F1=0.8261; static+fake AI TP=24 FP=0 FN=3 F1=0.9412; anchor/evidence=1.0 |
| `--provider ollama --dataset v2 --prompt-version v2 --no-store` | Gracefully skipped AI (`unreachable`); static metrics and invariants passed; exit 0 |
| API integration tests | `POST /evaluations/run` v1/v2 stored, list hides cases, detail returns case outputs, prompt hashes differ |

Phase 3 implementation evidence:
- Versioned prompt bundles v1/v2 with pinned versions (`2026-01-v1`, `2026-12-v2`), SHA-256 hashes,
  graph version `2026-12-graph-v1`, deterministic canary selection and rollback config.
- AgentRun migration `9b2f4c7e1a10` adds prompt_hash, input/output token estimates, schema failure and
  validation error counts; API/TS contracts and review UI display provenance.
- Graph instrumentation records token estimates, schema failures, provider timeouts, validation
  rejections and advisory-only triage metadata; new Prometheus token/schema/validation metrics and
  Grafana panels 17–18.
- v2 dataset (19 cases) adds Go security/rename-delete, pt-BR Python/TS, sanitized realistic patterns,
  multilingual injection/fabricated-evidence/stale-anchor trap and large-context/degraded-LLM case; v1
  preserved. Reports include per-split/per-locale, schema failure rate, LLM timeouts, tokens, cost
  basis (0 local/fake), failure modes and per-case outputs.
- Owners can run synthetic evaluation from API/UI, inspect per-case outputs, and compare prompt/dataset/
  provider runs; UI shows prompt hash, graph version, failure modes, split/locale metrics and cost.

Docker/Compose runtime follow-up (stack rebuilt with Phase 3):
- Found and fixed container path bug: `evaluate_dataset` assumed host directory depth and API image did
  not include `evals/`. Added robust `resolve_evals_root` candidates + `REVIEWLENS_EVALS_DIR` support
  and `COPY evals ./evals` in `apps/api/Dockerfile`.
- Rebuilt Compose stack; `POST /api/v1/evaluations/run` (v2, prompt v2) returned 201 with 19 stored
  cases, prompt hash, graph version, triage policy, token/cost/failure-mode fields; list hid cases and
  detail returned all 19 case outputs. Review request returned new AgentRun provenance fields
  (prompt version/hash, input/output tokens, schema/validation counts).
- All 15 Compose services healthy after rebuild (migration `9b2f4c7e1a10` applied).

Limitations / pending:
- Real local Ollama prompt comparison requires starting Ollama and pulling a model; not run to avoid
  unrequested downloads. Fake provider does not read prompts, so v1/v2 fake metrics are identical.
- Go Semgrep fixtures intentionally report `scanner_unavailable` when Semgrep is absent; never a false pass.

## Phase 4 verification

Commands run after Phase 4 implementation on 2026-12-22:

| Command | Result |
|---|---|
| `uv sync --all-groups --extra mlops` | Resolved 174 packages; scikit-learn 1.10.0 + mlflow 3.19.0 installed locally |
| `make ml-dataset` / CLI `dataset --dataset v2` | 19 rows, 12 dev / 7 held-out, 7 positives / 12 negatives, digest `6334de1beb9f30c5…`; committed `mlops/datasets/needs-review-v1.json` |
| `mlops.cli train --seed 42` | Candidate `needs-review-logreg-6334de1b-s42`; local MLflow run logged (sqlite store); dummy F1 0.0 vs logistic F1 0.6667, ROC-AUC 0.9167; invariants passed |
| Registry promote/promote/rollback with seed-7 candidate | active/previous updated correctly; active model file written; rollback restored seed-42 model |
| `mlops.cli drift` | Mean-shift drift detected on shifted features (3+ drifted); same rows not drifted; advisory only |
| `pytest tests/unit/test_mlops.py tests/integration/test_mlops_api.py` | Passed: feature/label leakage, committed digest, reproducible coefficients/metrics, MLflow run+artifact, manual promotion/rollback, advisory inference fallback, drift, worker coverage with unavailable/available model |
| `ruff` / `mypy` | Passed (86 source files) |

Implementation evidence:
- New `reviewlens.mlops` package: deterministic features, versioned dataset builder, local MLflow
  tracking, registry with explicit promotion/rollback, stdlib-only advisory inference, mean-shift drift.
- DB/config: ML advisory settings (`ML_ADVISORY_ENABLED`, `ML_MODEL_PATH`, `ML_REGISTRY_PATH`,
  `MLFLOW_TRACKING_URI`); review coverage stores `ml_advisory`; Prometheus ML counters/histogram and
  Grafana panel 19.
- No automatic promotion/retraining/rollback; no paid tracking or model APIs; no source/prompt content
  used as features or logged by the MLOps path.

Pending/blocked:
- Real per-repository production labels and a larger, less synthetic dataset (owner data needed).
- Local MLflow UI inspection is possible with `mlflow ui --backend-store-uri sqlite:///...`; not started
  here to avoid extra long-running services.

## Phase 5 verification

Commands run after Phase 5 implementation on 2026-12-22:

| Command | Result |
|---|---|
| `ruff` / `mypy` | Passed (95 source files) |
| `pytest -o addopts=--strict-markers` | **156 passed** in 31.17s (8 new AIOps unit/integration tests) |
| `pnpm lint` / `typecheck` / `test` / `build` | Clean; 16 tests; 8 routes including `/incidents` |
| `make test-e2e` | 3 Playwright tests passed (13.6s) |
| Migration cycle on disposable `reviewlens_phase5` DB | upgrade → downgrade → upgrade passed; head `c4e8a1f2b7d9` |
| `make aiops-eval` | 5 replay incidents; baseline accuracy 1.0, evidence validity 1.0, FP 0; fake AI same; adversarial interpreter 5 rejections; invariants passed |
| `docker compose --profile demo --profile observability --profile logs config --quiet` | Exit 0; Alertmanager service/config and Prometheus alerting added |

Phase 5 implementation evidence:
- AIOps domain/tables (`incidents`, `incident_alerts`, `incident_evidence`, `incident_hypotheses`),
  migration `c4e8a1f2b7d9`.
- Alertmanager webhook ingestion with validation, redaction, dedupe, conflict audit, firing/resolved
  transitions, workspace token/workload bounds.
- Bounded read-only telemetry provider (Prometheus allowlisted queries, queue DB aggregate, optional
  Elasticsearch/Jaeger/PulseAPI adapters) with explicit missing-evidence markers and strict windows.
- Minute-bucket anomaly baseline (never incidents), LangGraph diagnostic workflow with schema/evidence/
  window/action validation, deterministic fallback and AI-unavailable handling.
- Operator approve/dismiss flow with audit trail and `remediation_executed=false`; no auto-remediation.
- `/incidents` dashboard + API, contracts regenerated; Alertmanager/Prometheus Compose config.
- Replay evaluation comparing deterministic baseline, fake AI and unsupported adversarial AI.

Not verified at runtime: live Alertmanager→webhook Compose ingestion and live PulseAPI/Elasticsearch/
Jaeger telemetry collection (configs/adapter code tested with mocks/replay; no fabricated evidence).

## Phase 6 verification

| Command / check | Result |
|---|---|
| `kind --version` / `helm version` / `terraform version` | kind 0.33.0, helm 4.3.3, terraform 1.17.3 installed locally; kubectl existing |
| `kind create cluster --config infra/k8s/kind-config.yaml` | Cluster `reviewlens` Ready (kindest/node:v1.37.0) |
| `make k8s-images` equivalent builds + kind load | api/dispatcher/worker/web/scanner phase6 images built and loaded |
| `kubectl apply -k infra/k8s/base` | Namespace/config/secret/services/deployments/jobs/network policies applied; policy warnings for postgres/redis baseline only |
| Startup fixes | NetworkPolicy default-deny blocked migrate/seed egress initially; added migrate/seed to app-egress + wait-for-schema initContainers; re-applied; migrate/seed Jobs Completed |
| `kubectl -n reviewlens get pods` | api, web, scanner, worker, dispatcher, nginx, postgres, redis Running/Ready; jobs Completed |
| Nginx through host 18080 | `/healthz` 200 JSON, `/login` 200 HTML, `/api/v1/me` 401, security headers present |
| K8s end-to-end review | Login via Nginx, request 202, run completed with gate fail, 6 findings, 4 AI agents (worker→scanner policy works) |
| Scanner isolation | external egress and api egress blocked by NetworkPolicy; read-only rootfs/capDrop/no-new-privs verified |
| `scripts/k8s-rollout-check.sh` | web rollout v2 succeeded; rollback succeeded; APP_RELEASE cleared; Nginx `/login` 200 after rollback; revision history updated |
| `terraform -chdir=infra/terraform/kind validate/fmt/plan/apply` | Valid; plan 3 add; apply created local namespace/ConfigMap/ResourceQuota; outputs local-only; subsequent plan exit 0 no diff |
| Backend/frontend/E2E regression | 156 backend tests, 16 frontend tests, 3 E2E passed earlier in this branch (Phase 5); no code changes in Phase 6 except docs/scripts/infra |

No cloud infrastructure, public exposure, registry push or paid resource was created. Local kind cluster
and Terraform study namespace remain running locally for inspection.

## Phase 7 verification

| Check | Result |
|---|---|
| Portfolio docs | `docs/portfolio/README.md`, `QUICKSTARTS.md`, `EVIDENCE-MATRIX.md`, `DEMO-SCRIPT.md`, `PUBLICATION.md` created from actual phase commands/results |
| Real screenshots | Captured from running local kind+Nginx UI (`portfolio-review.png`, `portfolio-evaluations.png`, `portfolio-incidents.png`) plus prior Compose observability stack screenshots (`observability-*.png`); no invented dashboards |
| UI data seeded for screenshots | Owner login via Nginx; v2 fake evaluation run (201, stored); Alertmanager webhook incident ingested and analyzed (missing telemetry markers shown, approval pending) |
| External publication | Not performed; `PUBLICATION.md` checklist and draft PR summary prepared for owner review/approval |
