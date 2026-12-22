# ReviewLens AI Engineering Lab — Portfolio Index

ReviewLens is a local-first AI code-review platform extended incrementally into an AI engineering lab:
review workflow, real-read-only integration path, observability, LLMOps, MLOps, AIOps and local
Kubernetes/Nginx/Terraform delivery. Everything documented here was run locally without cloud
provisioning, paid model APIs or fabricated evidence. Unverified items are explicitly marked.

## Start here

| Document | Purpose |
|---|---|
| `QUICKSTARTS.md` | Reproducible offline demo, MLOps/LLMOps/AIOps commands, Kubernetes/Terraform quickstarts |
| `EVIDENCE-MATRIX.md` | Phase-by-phase requirements → implementation → commands → measured evidence → limitations |
| `DEMO-SCRIPT.md` | 10–15 minute steering/demo walkthrough using the running local stack |
| `PUBLICATION.md` | Owner-review checklist and draft PR/portfolio text; no external publication without approval |
| `docs/engineering-lab/PLAN.md` | Phase map and design decisions |
| `docs/engineering-lab/STATUS.md` | Current phase status and blockers |
| `docs/engineering-lab/VERIFICATION.md` | Exact executed commands and results |
| `docs/architecture.md`, `docs/threat-model.md` | Architecture and security boundaries |

## Real screenshots captured from running local environments

- `docs/screenshots/portfolio-review.png` — review detail/findings/agents through Nginx on local kind.
- `docs/screenshots/portfolio-evaluations.png` — LLMOps evaluation run/comparison/case provenance.
- `docs/screenshots/portfolio-incidents.png` — AIOps incident detail with evidence missing markers,
  limitations and operator approval state.
- `docs/screenshots/observability-grafana.png`, `observability-prometheus-targets.png`,
  `observability-prometheus-alerts.png`, `observability-jaeger.png`, `observability-kibana.png` —
  Compose observability/logs stack from Phase 2 validation.

## Honest limitations

- Synthetic datasets and deterministic fake providers are the CI baseline; real Ollama model
  comparison requires starting Ollama/pulling a model and was not claimed as run.
- Live GitHub App/PR review and publishing remain blocked until owner credentials/installation and
  explicit publication approval; read-only integration is verified with mock transport/tests.
- AIOps live Alertmanager→webhook Compose ingestion was not re-run after the local Docker disk/build
  incident; webhook/domain behavior is verified by ASGI integration tests and replay evaluation.
- Local kind/Terraform are single-node study targets with ephemeral data and demo credentials only.
- ReviewLens does not prove absence of vulnerabilities, auto-merge or auto-remediate.
