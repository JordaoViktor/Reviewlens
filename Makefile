SHELL := /bin/bash
.DEFAULT_GOAL := help

API_DIR := apps/api
WEB_DIR := apps/web
SCANNER_DIR := apps/scanner
VENV := .venv/bin
COMPOSE := docker compose
E2E_API_PORT ?= 8010

.PHONY: help bootstrap up up-observability up-logs down clean-demo migrate seed demo-review worker dispatcher reconcile \
	lint typecheck test test-unit test-integration test-security test-all test-e2e eval-fake eval-v2 eval-prompts eval-local eval-report ml-dataset ml-train ml-status ml-promote ml-rollback ml-drift aiops-eval k8s-cluster k8s-images k8s-deploy k8s-down tf-validate mcp \
	contracts check-contracts logs psql fmt

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-20s %s\n", $$1, $$2}'

bootstrap: ## Check local tooling and prepare .env
	@command -v uv >/dev/null || (echo "uv is required: https://docs.astral.sh/uv/" && exit 1)
	@command -v pnpm >/dev/null || (echo "pnpm is required" && exit 1)
	@command -v node >/dev/null || (echo "node is required" && exit 1)
	@command -v psql >/dev/null || (echo "psql/PostgreSQL client is required for local native mode" && exit 1)
	@if [ ! -f .env ]; then cp .env.example .env && echo "Created .env from .env.example (review placeholders before real use)."; else echo ".env already exists."; fi
	@echo "Tool versions:"; uv --version; node --version; pnpm --version
	@echo "Next: make up (Docker demo) or native local mode: createdb reviewlens && make migrate && make seed"

up: ## Start demo infrastructure with Docker Compose
	$(COMPOSE) --profile demo up -d --build
	@echo "API http://127.0.0.1:8000 - Web http://127.0.0.1:3000"

up-observability: ## Start demo plus Prometheus/Grafana/OTel profile
	OTEL_EXPORTER_OTLP_ENDPOINT=$${OTEL_EXPORTER_OTLP_ENDPOINT:-http://otel-collector:4318} $(COMPOSE) --profile demo --profile observability up -d --build

up-logs: ## Start demo plus Prometheus/Grafana/Jaeger and Elasticsearch/Kibana log profile
	OTEL_EXPORTER_OTLP_ENDPOINT=$${OTEL_EXPORTER_OTLP_ENDPOINT:-http://otel-collector:4318} $(COMPOSE) --profile demo --profile observability --profile logs up -d --build

down: ## Stop containers (preserves the PostgreSQL volume)
	$(COMPOSE) down

clean-demo: ## Stop containers and delete demo volumes (requires confirmation)
	@read -p "This deletes the demo database volume. Type 'yes' to continue: " confirm; \
	if [ "$$confirm" = "yes" ]; then $(COMPOSE) down -v; else echo "Aborted."; fi

migrate: ## Apply Alembic migrations to DATABASE_URL
	cd $(API_DIR) && $(VENV)/alembic upgrade head

seed: ## Seed the demo workspace, account and fixture PRs
	cd $(API_DIR) && $(VENV)/python -m reviewlens.cli seed

demo-review: ## Run and verify a fixture review end-to-end
	cd $(API_DIR) && $(VENV)/python -m reviewlens.cli demo-review

worker: ## Run the durable queue worker (review + publishing)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.cli worker --queue all

dispatcher: ## Run the transactional outbox dispatcher
	cd $(API_DIR) && $(VENV)/python -m reviewlens.cli worker --queue dispatcher

reconcile: ## Recover expired leases/stuck runs and purge expired artifacts
	cd $(API_DIR) && $(VENV)/python -m reviewlens.cli reconcile

lint: ## Ruff (backend) and ESLint (frontend)
	cd $(API_DIR) && $(VENV)/ruff check src tests
	cd $(WEB_DIR) && pnpm lint

fmt: ## Auto-fix lint where safe
	cd $(API_DIR) && $(VENV)/ruff check src tests --fix

typecheck: ## mypy strict (backend) and tsc strict (frontend)
	cd $(API_DIR) && $(VENV)/mypy src
	cd $(WEB_DIR) && pnpm typecheck

test: test-unit ## Alias for unit tests

test-unit: ## Backend unit tests
	cd $(API_DIR) && $(VENV)/pytest tests/unit -q

test-integration: ## PostgreSQL/scanner integration tests
	cd $(API_DIR) && $(VENV)/pytest tests/integration -q

test-security: ## Auth, sandbox, webhook, injection and redaction regression tests
	cd $(API_DIR) && $(VENV)/pytest tests/security -q

test-all: ## Full backend test suite
	cd $(API_DIR) && $(VENV)/pytest -q

test-e2e: ## Build the web app and run Playwright browser scenarios
	cd $(WEB_DIR) && API_INTERNAL_URL=http://127.0.0.1:$(E2E_API_PORT) pnpm build
	cd $(WEB_DIR) && E2E_API_PORT=$(E2E_API_PORT) pnpm e2e

eval-fake: ## Deterministic regression evaluation (static vs static+fake AI)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.evaluation.cli --provider fake --store

eval-v2: ## Deterministic v2 evaluation (Go/pt-BR/traps, prompt v2)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.evaluation.cli --provider fake --dataset v2 --prompt-version v2 --store

eval-prompts: ## Compare prompt v1 vs v2 on the v2 synthetic suite (fake provider)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.evaluation.cli --provider fake --dataset v2 --prompt-version v1 --no-store
	cd $(API_DIR) && $(VENV)/python -m reviewlens.evaluation.cli --provider fake --dataset v2 --prompt-version v2 --no-store

eval-local: ## Optional local Ollama evaluation (skips AI comparison if unavailable)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.evaluation.cli --provider ollama --store

eval-report: ## Print the latest evaluation report summary
	$(API_DIR)/$(VENV)/python evals/runner/report.py

ml-dataset: ## Build the versioned deterministic MLOps feature dataset (requires mlops extra)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli dataset --dataset v2 --output ../../mlops/datasets/needs-review-v1.json

ml-train: ## Train advisory logistic baseline vs dummy with local MLflow tracking
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli train --dataset ../../mlops/datasets/needs-review-v1.json --seed 42

ml-status: ## Show local model registry state
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli status

ml-promote: ## Manually promote a registered model (ML_MODEL_VERSION=...)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli promote --model-version "$${ML_MODEL_VERSION:?set ML_MODEL_VERSION}"

ml-rollback: ## Manually rollback to the previous promoted model
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli rollback

ml-drift: ## Explainable mean-shift drift report vs the active model
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mlops.cli drift --dataset ../../mlops/datasets/needs-review-v1.json

aiops-eval: ## Evaluate AIOps replay incidents (deterministic baseline vs fake/adversarial AI)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.aiops.cli evaluate --dataset ../../evals/aiops/incidents-v1.json

k8s-cluster: ## Create the local kind cluster (no cloud)
	kind create cluster --config infra/k8s/kind-config.yaml --wait 120s

k8s-images: ## Build and load Phase 6 images into the local kind cluster
	docker build -f apps/api/Dockerfile -t reviewlens-api:phase6 .
	docker tag reviewlens-api:phase6 reviewlens-dispatcher:phase6
	docker tag reviewlens-api:phase6 reviewlens-worker:phase6
	docker build -f apps/web/Dockerfile -t reviewlens-web:phase6 .
	docker build -f apps/scanner/Dockerfile -t reviewlens-scanner:phase6 .
	kind load docker-image reviewlens-api:phase6 reviewlens-dispatcher:phase6 reviewlens-worker:phase6 reviewlens-web:phase6 reviewlens-scanner:phase6 --name reviewlens

k8s-deploy: ## Apply local Kubernetes manifests via kustomize
	@if kubectl get namespace reviewlens >/dev/null 2>&1; then 		kubectl -n reviewlens delete job reviewlens-migrate reviewlens-seed --ignore-not-found; 	fi
	kubectl apply -k infra/k8s/base
	kubectl -n reviewlens wait --for=condition=complete job/reviewlens-migrate --timeout=180s
	kubectl -n reviewlens wait --for=condition=complete job/reviewlens-seed --timeout=180s
	kubectl -n reviewlens rollout status deployment/api deployment/dispatcher deployment/worker deployment/web deployment/scanner deployment/nginx --timeout=180s

k8s-down: ## Delete the local kind cluster
	kind delete cluster --name reviewlens

tf-validate: ## Terraform fmt/validate/plan for the local kind study target (no cloud)
	terraform -chdir=infra/terraform/kind init -backend=false
	terraform -chdir=infra/terraform/kind fmt -check -diff
	terraform -chdir=infra/terraform/kind validate
	terraform -chdir=infra/terraform/kind plan -input=false -lock=false

mcp: ## Run the read-only MCP stdio server (requires MCP_READ_TOKEN)
	cd $(API_DIR) && $(VENV)/python -m reviewlens.mcp.server

contracts: ## Regenerate OpenAPI and TypeScript contract artifacts
	$(API_DIR)/$(VENV)/python apps/api/scripts/export_openapi.py
	cd $(WEB_DIR) && pnpm exec openapi-typescript ../../packages/contracts/openapi.json -o ../../packages/contracts/schema.d.ts

check-contracts: ## Fail if committed contracts drift from the API
	$(API_DIR)/$(VENV)/python apps/api/scripts/export_openapi.py
	cd $(WEB_DIR) && pnpm exec openapi-typescript ../../packages/contracts/openapi.json -o ../../packages/contracts/schema.d.ts
	git diff --exit-code -- packages/contracts || (echo "OpenAPI/TS contracts are stale; run 'make contracts'." && exit 1)

logs: ## Follow Compose logs
	$(COMPOSE) logs -f --tail=100

psql: ## Open psql against the local native database
	psql "$${DATABASE_URL:-postgresql://localhost:5432/reviewlens}"
