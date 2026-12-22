# Reproducible Quickstarts

## 1. Offline review demo (no credentials, no paid services)

```bash
make bootstrap
createdb reviewlens
make migrate
make seed                 # prints demo password and writes demo-credentials.txt
make demo-review          # deterministic fixture review end-to-end
```

Then start API + embedded worker and web (separate terminals):

```bash
cd apps/api
DATABASE_URL=postgresql+psycopg://localhost:5432/reviewlens EMBEDDED_WORKER=true \
  .venv/bin/uvicorn reviewlens.api.app:app --host 127.0.0.1 --port 8000
```

```bash
cd apps/web && API_INTERNAL_URL=http://127.0.0.1:8000 pnpm dev
```

Open http://127.0.0.1:3000 and sign in with the seeded demo account. Demo mode uses synthetic
fixtures only and never calls GitHub or publishes.

## 2. Docker Compose demo + observability/logs profiles

```bash
make up                    # demo profile only (loopback-bound)
make up-observability      # + Prometheus, Grafana, OTel, Jaeger, Alertmanager
make up-logs               # + Elasticsearch/Kibana/OTel log collector
```

Ports default to loopback `127.0.0.1`: API 8000, web 3000, Prometheus 9090, Grafana 3001, Jaeger
16686, Kibana 5601, Alertmanager 9093. Override host ports with `*_PORT` env vars when another local
stack uses them. Local demo passwords come from the ignored `.env` (bootstrapped from `.env.example`).

## 3. LLMOps evaluation and prompt comparison

```bash
make eval-fake       # v1 regression suite
make eval-v2         # v2 suite (Go, pt-BR, traps), prompt v2, stored
make eval-prompts    # fake provider v2 with prompt v1 then v2
make eval-local      # optional Ollama comparison; graceful skip when unavailable
```

Owners can also trigger fake-provider runs in `/evaluations` or `POST /api/v1/evaluations/run` and
inspect per-case outputs. Prompt bundles: `LLM_PROMPT_VERSION=v1|v2`; canary:
`LLM_PROMPT_CANARY_VERSION` + `LLM_PROMPT_CANARY_PERCENT` (rollback: percent 0 / clear canary).
See `docs/engineering-lab/LLMOPS.md`.

## 4. Advisory MLOps (MLflow local + rollback/drift)

```bash
uv sync --all-groups --extra mlops   # local scikit-learn/MLflow extra
make ml-dataset                      # versioned deterministic features
make ml-train                        # logistic baseline vs dummy; local MLflow sqlite run
make ml-status
make ml-promote ML_MODEL_VERSION=<version-from-train-output>
make ml-drift
make ml-rollback
```

Model is advisory only and never changes the deterministic gate; missing model yields
`ml_advisory.status=unavailable`. See `docs/engineering-lab/MLOPS.md`.

## 5. Local AIOps incident analysis

```bash
make aiops-eval       # replay fixtures: baseline vs fake AI vs unsupported adversarial AI
```

With the stack running:
- Alertmanager webhook: `POST /webhooks/alertmanager` (compose Alertmanager profile configured).
- Dashboard: `/incidents` (or API `/api/v1/aiops/incidents`); analyze bounded window and approve/dismiss
  hypotheses. No remediation executes. See `docs/engineering-lab/AIOPS.md`.

## 6. Local Kubernetes + Nginx + Terraform (no cloud)

```bash
make k8s-cluster
make k8s-images
make k8s-deploy
bash scripts/k8s-rollout-check.sh
curl -I http://127.0.0.1:18080/healthz
make tf-validate
make k8s-down            # remove local kind cluster when finished
```

Terraform is a local-only study target (`infra/terraform/kind`): namespace, ConfigMap and quota in the
kind context; no cloud provider or paid infrastructure. See
`docs/engineering-lab/KUBERNETES.md`.

## 7. Regression suite

```bash
make lint typecheck
make test-all            # requires PostgreSQL test database; see Makefile
make test-e2e
make eval-fake
make aiops-eval
```
