# Demo Script (10–15 minutes, local only)

Prerequisites: local kind cluster running (`make k8s-cluster k8s-images k8s-deploy`) or native/Compose
demo; demo account `demo@reviewlens.local` with seeded password (local demo only).

1. **Open ReviewLens via Nginx** at `http://127.0.0.1:18080` (or `http://127.0.0.1:3000` native).
   Point out demo-mode banner: no GitHub calls, publishing disabled; synthetic fixtures only.
2. **Review flow** (`portfolio-review.png`): open the fixture PR for `acme/payments-api`; show
   findings anchored to exact lines/evidence, redacted secrets, 4 AI agent rows with prompt
   version/hash and input/output token estimates; show deterministic gate (`fail`) independent of AI;
   preview publication requires human confirmation and remains disabled in demo.
3. **LLMOps evaluations** (`portfolio-evaluations.png`): show dataset v1/v2, prompt v1/v2 provenance
   hash, per-split/per-locale metrics, failure modes, token/cost=0 local basis, case outputs, and
   comparison against previous run. Mention fake provider is deterministic; real Ollama comparison is
   optional and skipped cleanly when unavailable.
4. **Advisory MLOps** (CLI): `make ml-status` / `make ml-train` / `make ml-drift`; show local MLflow
   sqlite run, registry candidate not auto-promoted, explicit promote/rollback, and worker
   `coverage.ml_advisory` advisory hint that never changes the gate.
5. **AIOps incidents** (`portfolio-incidents.png`): show Alertmanager-ingested incident, dedupe and
   conflict audit, missing-telemetry markers (never invented), evidence-linked hypotheses, operator
   approve/dismiss with audit and `auto_remediation=false`. Mention replay evaluation metrics and that
   anomalies never become incidents.
6. **Observability** (`observability-*.png`): Prometheus targets/alerts (including fired/recovered
   `ReviewLensApiDown`), Grafana panels, Jaeger linked traces, Kibana logs with redacted JSON/trace_id.
7. **Delivery** (terminal): `kubectl -n reviewlens get pods`; show NetworkPolicies + scanner isolation
   (`kubectl exec ... curl` blocked); `bash scripts/k8s-rollout-check.sh` for rollout/rollback;
   `terraform -chdir=infra/terraform/kind output`.
8. **Security boundaries and limitations**: no cloud/paid resources, no auto-merge/remediation, no
   claim of real GitHub live results or production quality; list pending owner approvals (live GitHub,
   publication) and docs links.

Talking points: deterministic checks own decisions; AI/ML outputs are advisory and provenance-tracked;
missing telemetry/model/scanner availability is explicit; small synthetic datasets are not production
quality claims.
