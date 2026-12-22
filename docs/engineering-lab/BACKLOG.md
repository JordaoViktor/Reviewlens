# Phased Backlog and Dependency Map

## Phase 0 — Audit and baseline

- [x] Inspect README, architecture, verification, GitHub App, evaluation docs, ADRs, Makefile, Compose,
      CI, manifests, source tree, schema, endpoints and metrics.
- [x] Run baseline on isolated databases: bootstrap, migrations, seed, demo-review, lint, typecheck,
      backend tests, frontend tests, E2E, fake evaluation, contract drift check.
- [x] Record environment/tool availability and code-vs-doc drift.
- [x] Record release/rollback checklist (`RELEASE-ROLLBACK.md`).

Dependencies: local Python/Node/PostgreSQL toolchain only.

## Phase 1 — Real GitHub read-only integration

- [x] Resolved mode contract (`DEMO` vs `GITHUB_READ_ONLY` vs publishing) without new required flags.
- [x] Safe config validation (`PUBLISHING_ENABLED` requires `GITHUB_ENABLED`; demo cannot enable GitHub).
- [x] Repository allowlist (`GITHUB_ALLOWED_REPOSITORIES`) enforced on webhook, discovery and sync.
- [x] GitHub App installation/repository discovery + owner-authenticated sync endpoint.
- [x] Read-only PR import/update through existing repository sync and review request flow.
- [x] Provenance/read-only mode exposed through `/me`, `/readyz`, repository/review UI labels.
- [x] Mock-transport tests for installation discovery, allowlist denial, cross-workspace isolation,
      pagination, invalid HMAC, replay/duplicate/out-of-order delivery, stale head, disabled installation,
      expired/refreshed token and rate limits.
- [x] Go scanner coverage check: document partial coverage and safe unavailable reporting; no untrusted
      build scripts or dependency installation.
- [ ] Owner GitHub App registration, selected-repo installation and HTTPS webhook tunnel.
- [ ] Two live read-only PR review records (GoBench + DocuMind) with evidence anchors.
- [x] Operational runbook and diagnostics.

Dependencies: Phase 0; owner provides App ID, private key path (never in chat), webhook secret, selected
repo installation and tunnel approval. Live items are blocked until then; mock work is complete.

## Phase 2 — DevOps and observability foundation

- [x] Compose configuration validated syntactically (`config --quiet`); runtime blocked on Docker daemon.
- [x] Added hardening/limits/log rotation/healthchecks and `logs` profile with Elasticsearch/Kibana/OTel log collector; retained `observability` profile.
- [x] OpenTelemetry context propagation API → outbox → worker → scanner/LLM; real local mock OTLP export verified; Jaeger/Prometheus/Grafana/ES/Kibana runtime blocked.
- [x] Added metrics for queue depth/oldest age, worker outcomes/retries, DB latency, LLM latency/timeouts, scanner duration, review outcomes with bounded labels.
- [x] Extended CI with migration cycle, observability config validation, Compose validation and API/web/scanner image builds; remote GitHub Actions run unverified.
- [x] Docker runtime gate: Compose run, real Prometheus/Jaeger/Grafana/Elasticsearch/Kibana, alert trigger/recovery, scanner egress test, screenshots captured.
- [ ] Remote GitHub Actions run (no push authorized; local equivalents passed).

Dependencies: Phase 0; Docker daemon for runtime acceptance.

## Phase 3 — LLMOps

- Version prompt/graph/model provenance per run; instrument node timing/tokens/validation/triage.
- Extend versioned eval fixtures (Go, sanitized real-code diffs, multilingual, injection, fabricated
  evidence, stale anchors, scanner outages); held-out set; report limitations.
- Local traces/eval UI; quality/latency/usage dashboard; rollback/canary config.

Dependencies: Phase 1 provenance patterns; optional local Ollama for real runs.

## Phase 4 — MLOps

- [x] `needs_extra_review` label rubric, deterministic pre-review features and versioned dataset (`needs-review-v1`).
- [x] Leakage-safe grouped splits (dev train / held-out test) with group-overlap assertion.
- [x] Logistic regression vs DummyClassifier baseline with scikit-learn, reproducible seed, metrics and invariants.
- [x] Local MLflow tracking (sqlite store, params/metrics/artifacts; no cloud/paid) and local registry.
- [x] Explicit CLI/Make promotion and rollback only; no automatic promotion or retraining.
- [x] Stdlib-only bounded advisory worker inference with unavailable/disabled fallback; coverage + Prometheus/Grafana.
- [x] Explainable mean-shift drift report and documented rollback criteria.
- [ ] Real production labels and a larger dataset for a non-synthetic quality claim (owner data needed).

Dependencies: existing review/DB/job boundaries; human labels for any real promotion.

## Phase 5 — AIOps

- [x] Additive incident domain/tables + migration; Alertmanager webhook ingestion with validation, redaction and dedupe.
- [x] Conflicting alert updates audited; firing/resolved transitions; workspace scoping and token validation.
- [x] Bounded read-only telemetry provider (Prometheus allowlist, queue aggregate, optional Elasticsearch/Jaeger/PulseAPI) with missing markers and strict windows.
- [x] Minute-bucket deterministic anomaly baseline (never incidents) and LangGraph diagnostic graph with schema-validated evidence-linked hypotheses.
- [x] Validator rejects unknown services/evidence/out-of-window/action claims; AI unavailable fallback to deterministic baseline.
- [x] Operator approval/dismiss flow with audit trail; no auto-remediation; `/incidents` dashboard/API.
- [x] Synthetic replay evaluation (baseline vs fake AI vs unsupported adversarial AI) with accuracy/evidence/FP/MTTA/MTTR proxies and invariants.
- [ ] Live Alertmanager→webhook Compose ingestion and live optional PulseAPI telemetry run (config/mocks verified; not run live).

Dependencies: Phase 2 real telemetry; PulseAPI local run for cross-project verification.

## Phase 6 — Kubernetes / Nginx / Terraform

- [x] Local kind cluster + kustomize manifests: probes, resources, non-root/read-only hardening, secrets, network policies, migrate/seed Jobs with wait-for-schema.
- [x] Nginx reverse proxy (non-root, read-only, headers, body cap) via NodePort 18080; API/web/webhooks health routing validated.
- [x] Local Terraform study target (kubernetes provider, local kind context): namespace/ConfigMap/ResourceQuota; init/validate/fmt/plan/apply verified; no cloud/paid.
- [x] Rollout and rollback validated via script; scanner egress/API isolation verified in K8s.
- [x] Docs/evidence and local kind/Terraform scope documented.

Dependencies: container images from Phase 2; local cluster tooling.

## Phase 7 — Portfolio evidence and optional publication

- [x] Portfolio index, reproducible quickstarts, phase evidence matrix, demo script, limitations and owner publication checklist.
- [x] Real local-stack screenshots captured for review/evaluations/incidents plus existing observability screenshots.
- [x] Draft PR/portfolio summary prepared with honest unverified/live-blocked items.
- [ ] External publication / GitHub live publishing on selected repos: requires explicit owner approval; not executed.
- [ ] Optional live GitHub read-only records, Ollama model comparison, live Alertmanager Compose ingestion (owner/runtime prerequisites).

Dependencies: Phases 1–6; explicit owner authorization for publication.
