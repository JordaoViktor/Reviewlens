# Evidence Matrix

All entries are local executions in this repository. Unavailable/skipped checks are recorded as such,
never converted into passes.

| Phase | Requirement | Implementation / artifacts | Verification (real commands/results) | Limitations / status |
|---|---|---|---|---|
| 0 | Audit existing repo, baseline, rollback | `docs/engineering-lab/INVENTORY.md`, `RELEASE-ROLLBACK.md`, `BACKLOG.md` | Fresh isolated DB: migrations, seed, demo-review, 119 baseline tests, 16 frontend, 3 E2E, fake eval, contract check; docs drift (120 vs 119) recorded | Complete |
| 1 | Real GitHub read-only integration | `infrastructure/github.py` discovery/sync, allowlist, webhook/PR sync, UI mode labels, `RUNBOOK-github-read-only.md` | 130 backend tests at phase gate incl. mock discovery/allowlist/cross-workspace/webhook tests; no duplicate runs/writes in tests | Mock/contract complete; live GitHub App/installed review records blocked (owner credentials not provided) |
| 2 | Compose/observability | `compose.yaml` (observability/logs profiles), OTel trace propagation, metrics, Prometheus alerts, Grafana dashboard, redacted JSON logs→ES/Kibana, CI | Docker Compose full stack built/run; all services healthy; real review completed; Prometheus targets up; `ReviewLensApiDown` fired ~105s and recovered ~30s; Jaeger traces linked API→job→review; ES `reviewlens-logs` with trace_id/redaction; scanner egress blocked; 134 backend tests; screenshots `observability-*.png` | Complete locally; remote GitHub Actions execution not triggered |
| 3 | LLMOps | Prompt v1/v2 with hashes, graph version, canary/rollback, AgentRun migration `9b2f4c7e1a10`, token/schema/validation instrumentation, v2 dataset (19 cases), eval API/UI, `LLMOPS.md` | 140 tests at gate; migration cycle; `eval-prompts` invariants; v2 static F1 0.8261, +fake AI F1 0.9412, anchor/evidence 1.0; Compose eval API 201 with 19 stored cases; review provenance fields | Real local Ollama comparison pending server/model; fake provider doesn't read prompts |
| 4 | MLOps | `reviewlens.mlops`: deterministic features, dataset `needs-review-v1`, grouped split, logistic vs dummy, local MLflow sqlite, registry promotion/rollback, stdlib advisory inference in coverage, drift, `MLOPS.md` | Dataset digest `6334de1beb9f30c5…`; dummy F1 0.0 vs logistic F1 0.6667/ROC-AUC 0.9167 on 7 held-out; MLflow run+artifacts; promote/rollback/drift exercised; 148 tests at gate | Complete local pipeline; production labels/larger dataset pending |
| 5 | AIOps | `reviewlens.aiops`: Alertmanager webhook/dedupe/conflict audit, incident/evidence/hypothesis tables migration `c4e8a1f2b7d9`, bounded read-only Prometheus/queue/ES/Jaeger/PulseAPI, anomaly baseline, LangGraph validator, approval/audit, `/incidents`, `AIOPS.md` | 156 backend tests; migration cycle; `make aiops-eval`: 5 replay incidents baseline accuracy 1.0/evidence validity 1.0/FP 0; adversarial 5 rejections; unsupported claims rejected; missing telemetry no hypotheses; approval audit no remediation | Config/tests complete; live Alertmanager→webhook Compose ingestion not re-run after local Docker disk incident |
| 6 | Kubernetes/Nginx/Terraform local | `infra/k8s/base` kustomize (probes, limits, hardening, NetworkPolicies, Nginx, migrate/seed jobs), `infra/terraform/kind`, scripts, `KUBERNETES.md` | kind v1.37.0 cluster; images loaded; all pods Ready; Nginx 18080 routing; full review through Nginx+K8s (completed/gate fail/6 findings/4 agents); scanner egress+api blocked; rollout v2 + rollback verified; Terraform validate/plan/apply 3 resources, follow-up plan no diff | Complete local; no cloud, single-node, emptyDir, demo secrets |
| 7 | Portfolio evidence | `docs/portfolio/*`, screenshots `portfolio-*.png`, `observability-*.png`, demo script, publication checklist | Screenshots captured from running local kind/Nginx UI and Compose observability stack; evidence matrix cross-links actual commands/results/commits | This document; external publication/PR requires owner approval (see `PUBLICATION.md`) |

## Key measured baselines (non-production claims)

- Review demo: deterministic fixture review completed, gate `fail`, 6 findings, 4 AI agents; Ruff/Bandit/
  Gitleaks ran; Semgrep/ESLint locally unavailable and reported as such.
- LLMOps v2 fake provider: static F1 0.8261, +fake AI F1 0.9412, anchor/evidence validity 1.0.
- MLOps tiny curated dataset: logistic F1 0.6667 vs dummy F1 0.0 (ROC-AUC 0.9167); advisory only.
- AIOps replay proxies: baseline accuracy 1.0/evidence 1.0/FP 0; MTTA ~2.6ms proxy,
  MTTR ~696s replay proxy; synthetic fixtures only.
