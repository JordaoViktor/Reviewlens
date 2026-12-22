# Implementation Status

Updated 2026-12-22.

## Current phase

- Phase 0: **Complete**.
- Phase 1: **Mock/contract implementation complete; live verification blocked on owner GitHub App setup**.
- Phase 2: **Code/config/local + Docker Compose runtime validation complete; only remote GitHub Actions run remains unverified**.
- Phase 3: **Code/config/tests/fake-eval complete; real local-Ollama model comparison pending server/model**.
- Phase 4: **Code/config/tests/local MLflow + advisory inference complete; production labels/larger dataset pending**.
- Phase 5: **Code/config/tests/replay evaluation complete; live Alertmanager→webhook Compose ingestion not run after environment issue**.
- Phase 6: **Complete locally (kind, kustomize, Nginx, Terraform study target, rollout/rollback verified)**.
- Phase 7: **Portfolio evidence/docs/screenshots complete; external publication awaits explicit owner approval (not performed)**.

## Concluído (completed)

- Baseline audit, inventory, dependency map, verification log and release/rollback checklist in
  `docs/engineering-lab/`.
- Baseline executed on isolated databases: migrations (21 tables), seed, demo-review, lint, typecheck,
  119 backend tests, 16 frontend tests, 3 Playwright E2E, fake evaluation (12 cases), contract check.
- Phase 1 read-only GitHub implementation:
  - resolved modes without new required flags; `PUBLISHING_ENABLED` requires `GITHUB_ENABLED`;
  - `GITHUB_ALLOWED_REPOSITORIES` parsing/enforcement on webhook, sync, review request and discovery;
  - GitHub App installation/repository discovery (`list_installations`,
    `list_installation_repositories`), owner-only `POST /api/v1/github/sync`,
    `GET /api/v1/github/status`, PR list pagination;
  - cross-workspace association protection and idempotent re-sync;
  - UI read-only banner, GitHub App sync action, GitHub diagnostics card and publishing control
    disabled outside `github_publish`;
  - runbook at `docs/engineering-lab/RUNBOOK-github-read-only.md`;
  - Go language detection, Go Semgrep rules and gate partial-coverage behavior when Semgrep is absent.
- Phase 1 regression verification: 130 backend tests passed, 16 frontend tests passed, 3 E2E passed,
  lint/typecheck clean, fake eval invariants passed, demo-review passed, contracts regenerated.

## Concluído (Phase 2)

- Compose hardening/limits/log rotation/healthchecks, optional `logs` profile (Elasticsearch/Kibana/OTel
  log collector) alongside `observability`; `make up-observability`/`up-logs`; all loopback-bound.
- OpenTelemetry trace propagation through API middleware, outbox payloads, job worker, remote scanner
  requests/service and Ollama HTTP calls; trace IDs in redacted JSON logs; graceful provider flush.
- Metrics: queue depth/oldest age, worker outcomes/retries, outbox retries, DB latency by operation,
  LLM calls/latency/timeouts, scanner duration/outcomes, review terminal outcomes, HTTP count/latency.
- Prometheus alert rules, extended Grafana dashboard, OTLP→Jaeger collector config, filelog→Elasticsearch
  log collector config, observability runbook with local SLOs (`docs/engineering-lab/OBSERVABILITY.md`).
- CI extended for migration cycle, observability config validation, Compose validation and API/web/scanner
  image builds.
- Verification: 134 backend tests, 16 frontend tests, fake eval invariants, real local metric samples,
  redacted log sample, 59-span local OTLP trace capture with linked API→worker→review/LLM trace, migration
  cycle and Compose config validation passed.

## Concluído (Phase 3)

- Versioned prompts v1/v2 with SHA-256 hashes, graph version, canary/rollback config; AgentRun DB
  migration adds prompt hash, input/output token estimates, schema failure and validation error counts.
- Graph metrics/traces for tokens, schema failures, validation rejections, timeouts; advisory-only triage
  metadata; Grafana panels 17–18 and Prometheus metrics.
- v2 dataset with 19 cases (Go, pt-BR, sanitized realism, injection/fabricated-evidence/stale-anchor,
  large/degraded context) + preserved v1; evaluation reports per split/locale/failure mode/token/cost.
- Evaluation API/UI supports owner-triggered fake runs, per-case inspection and run comparison.
- Verification: 140+ backend tests, 16 frontend tests, 3 E2E, migration cycle through new head, fake
  v1/v2 prompt runs invariants passed, unavailable Ollama skipped gracefully; Compose rebuild validated
  the eval API/UI path and review provenance fields after fixing container evals-root resolution.

## Concluído (Phase 4)

- `reviewlens.mlops`: deterministic features, versioned dataset (`needs-review-v1`, 19 rows), grouped
  leak-free split, LogisticRegression vs DummyClassifier, local MLflow sqlite tracking and registry.
- Manual promotion/rollback CLI/Make only; candidates registered after invariants; no auto actions.
- Worker advisory inference (stdlib-only) in review coverage with unavailable/disabled fallback;
  Prometheus counters/histogram and Grafana panel 19; no gate impact.
- Explainable mean-shift drift report and documented rollback criteria.
- Verification: dataset digest `6334de1beb9f30c5…`; dummy F1 0.0 vs logistic F1 0.6667 (ROC-AUC
  0.9167) on 7 held-out cases; MLflow run logged locally; promotion/rollback/drift exercised;
  MLOps unit/integration tests passed.

## Concluído (Phase 5)

- New AIOps module: Alertmanager webhook ingestion/dedupe/conflict audit, incident/evidence/hypothesis
  tables and migration `c4e8a1f2b7d9`.
- Bounded read-only telemetry provider with allowlisted Prometheus queries, queue aggregate, optional
  Elasticsearch/Jaeger/PulseAPI adapters and explicit missing markers.
- Deterministic minute-bucket anomaly baseline (advisory), LangGraph diagnostic graph, strict
  hypothesis validation, AI fallback, operator approve/dismiss/audit with no remediation.
- `/incidents` dashboard/API; Alertmanager + Prometheus config; contracts regenerated.
- Replay evaluation: 5 synthetic incidents; baseline/fake AI accuracy 1.0, evidence validity 1.0,
  FP 0; adversarial interpreter rejected 5 times; invariants passed; MTTA/MTTR proxies documented.
- Verification: 156 backend tests, 16 frontend tests, 3 E2E, migration cycle through new head,
  Compose config valid.

## Concluído (Phase 6)

- Installed local tooling (kind 0.33.0, helm 4.3.3, terraform 1.17.3); created local kind cluster
  (v1.37.0) and loaded Phase 6 images.
- Added kustomize manifests under `infra/k8s/base` (workloads, probes, resources, non-root/read-only,
  local demo secrets, network policies, migrate/seed Jobs with wait-for-schema) and Nginx
  reverse proxy on NodePort 18080.
- Full end-to-end review completed through Nginx → API → worker → scanner in Kubernetes; scanner
  egress and API access blocked by NetworkPolicy; rollout v2 + rollback verified by
  `scripts/k8s-rollout-check.sh`.
- Added local-only Terraform study target under `infra/terraform/kind`; `init`/`validate`/`fmt -check`/
  `plan`/`apply` verified (3 local resources, no cloud provider, follow-up plan no diff).
- New Make targets (`k8s-cluster`, `k8s-images`, `k8s-deploy`, `k8s-down`, `tf-validate`) and docs
  `docs/engineering-lab/KUBERNETES.md`.

## Concluído (Phase 7)

- Added `docs/portfolio/` index, reproducible quickstarts, evidence matrix, demo script and
  publication/owner-approval checklist.
- Captured real screenshots from running local kind+Nginx UI (review, evaluations, incidents) and
  retained real Compose observability screenshots.
- Updated plan/status/verification/backlog/README evidence cross-links.
- No external publication, comment, paid service or unapproved action executed.

## O que falta / next concrete actions

- Owner action for live GitHub read-only: register GitHub App (metadata/contents/pull-requests read),
  install on selected GoBench and DocuMind repositories only, provide ignored/mounted secrets and an
  approved HTTPS webhook tunnel, then follow `RUNBOOK-github-read-only.md` and capture two live
  read-only PR review records.
- Live GitHub `COMMENT` publication remains disabled and requires separate explicit owner approval.
- Trigger/verify remote GitHub Actions CI (workflow YAML validated locally; no remote run yet).
- Optional real local Ollama prompt v1-vs-v2 comparison (start Ollama and pull a model).
- Optional live Alertmanager→webhook Compose ingestion and live PulseAPI/Elasticsearch/Jaeger AIOps
  telemetry collection.
- Owner data for production MLOps labels/larger dataset; local dataset remains advisory.
- External portfolio publication after owner review (`docs/portfolio/PUBLICATION.md`).

## Bloqueado / not claimed as done

- Live GitHub App installation/PR review records: no credentials/installation/tunnel authorized yet.
- Docker Compose/observability/log stack: **verified locally** (all services up, real metrics/traces/logs,
  alert fired/recovered, scanner egress denied, screenshots captured). Stack remains running on loopback
  with alternate ports due to local conflicts: Grafana 13001, Prometheus 19090, Jaeger 16687, Kibana
  5601, ReviewLens 3000/8000.
- Remote GitHub Actions execution for new CI steps: workflow validated locally only (no push authorized).
- Real local Ollama v1-vs-v2 model comparison: Ollama server not running (binary present); requires
  owner to start Ollama and pull a model. Fake provider comparison and graceful skip are verified.
- Real per-repository production labels/larger dataset for MLOps quality claims: pending owner data.
- Live Alertmanager→webhook Compose ingestion and live optional PulseAPI/Elasticsearch/Jaeger AIOps
  telemetry: config/adapter tests pass; full Compose rebuild/runtime not re-run after the local
  Docker disk/build incident.
- Phase 7 external publication/PR/portfolio posting: prepared locally; requires explicit owner approval.
- Semgrep binary absent locally (adapter reports unavailable; Go coverage intentionally partial).
- Live publication: intentionally disabled; requires separate Phase 7 owner authorization.

## Decisions

- Existing GitHub client, webhook, snapshots, outbox, review flow and UI were reused for Phase 1; Go
  coverage uses existing Semgrep rules rather than a new binary.
- `GITHUB_ALLOWED_REPOSITORIES` empty preserves legacy tests; runbook recommends an explicit allowlist.
- LLMOps keep v1 default for compatibility, add v2 opt-in/canary; prompt hashes and graph version stored.
- MLOps uses an optional `mlops` extra for scikit-learn/MLflow training; runtime inference is stdlib-only
  and local MLflow uses sqlite with a local JSON registry/manual promotion.
- AIOps is additive; alerts/telemetry are bounded, redacted and untrusted; comparisons/validation are
  deterministic before optional AI interpretation; no remediation.
- Local kind/kustomize + Nginx and a local-only Terraform study target; no cloud/paid infrastructure.
- Historical test count 120 corrected to measured 119 at baseline; current suite is 156 backend tests.

## Known risks / limitations

- Docker Compose/kind stacks use local demo credentials and ephemeral data; never reuse outside local.
- Go symbol extraction still returns empty symbols (Python/JS/TS only); Semgrep availability is required
  for Go gate completeness, so offline Go reviews are inconclusive until Semgrep is installed.
- Real GitHub API behavior beyond mock transport remains unverified until owner setup.
- AIOps/MLOps/LLMOps results are local/synthetic/advisory unless real owner data or live services are
  configured; see the "What remains" section above.
