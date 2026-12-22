# ReviewLens

Local-first, evidence-grounded code review platform. ReviewLens combines deterministic static
analysis with optional local LLM agents, validates every finding against the exact reviewed
snapshot, produces a durable review dashboard, and publishes GitHub feedback only after an explicit
human-approved preview.

Python 3.12 · FastAPI · PostgreSQL · durable outbox/jobs · Tree-sitter · Semgrep/Bandit/Ruff/ESLint/Gitleaks ·
LangGraph + Ollama · read-only MCP · Next.js · Playwright.

## Status

Local-first AI engineering lab: all seven implementation phases (baseline audit, GitHub read-only
integration, observability, LLMOps, MLOps, AIOps, and local Kubernetes/Nginx/Terraform) are
implemented and verified locally without cloud provisioning, paid model APIs or published secrets.

- **Tests/verification snapshot:** 156 backend tests, 16 frontend tests, 3 Playwright E2E, migration
  upgrade/downgrade cycles, LLMOps/AIOps evaluation invariants, Compose observability runtime, and a
  local kind + Nginx rollout/rollback run. See `docs/engineering-lab/VERIFICATION.md`.
- **Demo safety:** the offline demo requires no GitHub credentials and no paid inference API; demo
  mode never calls GitHub and never publishes.
- **GitHub live status:** read-only GitHub App code is implemented and covered with mock-transport
  tests (discovery, allowlist, webhooks, pagination, stale heads, rate limits). On 2026-12-22 the owner
  authorized a read-only PAT run for `JordaoViktor/documind-ai` PRs #1–#15: all 15 synced and reviewed
  (`completed`, gate pass, one low heuristic each, no writes/comments); see
  `docs/portfolio/LIVE-REVIEWS-documind.md`. The GitHub App live installation path and live publishing
  remain pending owner credentials/approval.

![Workspace overview](docs/screenshots/overview.png)

Real local screenshots: `docs/screenshots/portfolio-review.png`,
`portfolio-evaluations.png`, `portfolio-incidents.png`, and `observability-*.png`.

## What remains (explicitly pending, not claimed as done)

| Item | Blocker / next owner action |
|---|---|
| Live GitHub App installation + two read-only PR review records | Register/install App on selected repos, provide ignored/mounted secrets and HTTPS webhook tunnel (`docs/engineering-lab/RUNBOOK-github-read-only.md`). A separate owner-authorized PAT read-only run reviewed documind-ai #1–#15 (`docs/portfolio/LIVE-REVIEWS-documind.md`) |
| Live GitHub `COMMENT` publication | Separate explicit owner authorization; publishing remains disabled by default |
| Remote GitHub Actions execution of the extended CI | Workflow YAML validated locally; no remote CI run triggered |
| Real local Ollama v1-vs-v2 model comparison | Start local Ollama and pull a model; unavailable Ollama is handled as skipped, fake provider is the deterministic CI path |
| Live Alertmanager→webhook Compose ingestion + live optional PulseAPI/Elasticsearch/Jaeger AIOps telemetry | Config/adapters and ASGI webhook tests pass; full live collection was not rerun after a local Docker disk/build incident |
| Production MLOps labels/larger dataset | Owner/real repository data needed; current 19-case curated dataset is advisory-only |
| Semgrep/ESLint local binaries | Not installed in the verification environment; adapters report `unavailable` rather than false passes |
| External portfolio publication | Owner review/approval required; `docs/portfolio/PUBLICATION.md` |

## What it does

- Ingests a fixture PR, an imported bounded unified diff, or a verified GitHub App `pull_request` webhook.
- Fetches an immutable snapshot at the exact base/head SHAs and parses the unified diff with strict
  path validation and line mapping.
- Runs deterministic scanners in an isolated, network-restricted subprocess/service boundary:
  Tree-sitter symbol context plus Python AST rules, JavaScript/TypeScript rules, built-in secret
  detection, Ruff, Bandit, Semgrep (when installed), ESLint and Gitleaks.
- Optionally enriches findings with a LangGraph pipeline (security, performance, quality, testing
  agents) backed by a deterministic fake provider or a pinned local Ollama model. Every AI candidate
  is schema-validated, evidence-checked, redacted and bounded; AI never publishes and never blocks a
  merge by default.
- Persists runs, scanner diagnostics, agent provenance, findings and decisions with tenant isolation
  and an append-only audit trail.
- Computes a deterministic quality gate: `pass`, `fail` or `inconclusive` (never a silent pass on
  incomplete coverage).
- Renders a Next.js dashboard with a read-only Monaco diff, accessible unified hunks, finding filters,
  reviewer decisions and an expiring publication preview.
- Publishes only an explicitly approved `COMMENT` review to GitHub, bound to the reviewed head SHA,
  with idempotency keys, anchor validation and ambiguous-outcome reconciliation.
- Exposes read-only MCP tools (`list_repositories`, `get_review_status`, `list_findings`,
  `get_finding`, `get_review_summary`, `get_quality_gate`) over stdio with a narrowly scoped token,
  verified with a real stdio handshake test.
- Supports multi-workspace membership with an explicit session workspace switcher and in-process
  rate limiting for login, webhooks, review/preview, publishing and read-only tokens.

## Architecture

```mermaid
flowchart TD
  GH[GitHub App webhook] --> API[FastAPI ingress and REST API]
  UI[Next.js dashboard] --> API
  API --> DB[(PostgreSQL)]
  DB --> OUT[Outbox dispatcher]
  OUT --> Q[(Durable queue: Postgres jobs / Celery+Redis)]
  Q --> W[Worker: review orchestration]
  W --> F[Authorized snapshot fetcher]
  F --> P[Diff parser and Tree-sitter]
  P --> S[Isolated scanner service]
  P --> A[LangGraph optional agents]
  A --> L[Local Ollama or fake provider]
  S --> V[Validation and aggregation]
  A --> V
  V --> DB
  DB --> G[Deterministic gate evaluator]
  G --> DB
  API --> PUB[Human-approved publishing worker]
  PUB --> GH2[GitHub COMMENT review]
  MCP[Read-only MCP server] --> API
  API --> O[Prometheus / OpenTelemetry]
  W --> O
  API --> EVAL[LLMOps evaluations + MLOps advisory registry]
  W --> ML[Advisory MLOps inference]
  API --> AIOPS[AIOps incidents + bounded telemetry]
  AIOPS --> O
```

The analysis worker has no GitHub write credential. Broker messages carry identifiers only, never
repository content or tokens. See `docs/architecture.md` for details and ADRs.

## Quickstart (no paid services)

Prerequisites: Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24, [pnpm](https://pnpm.io/),
PostgreSQL 14+ running locally, and `psql`.

```bash
make bootstrap
createdb reviewlens
make migrate
make seed                 # prints the local demo password and writes demo-credentials.txt
make demo-review          # runs a fixture review end-to-end and verifies real findings
```

Then start the API and dashboard in separate terminals (native local mode with an embedded worker):

```bash
cd apps/api
DATABASE_URL=postgresql+psycopg://localhost:5432/reviewlens EMBEDDED_WORKER=true \
  .venv/bin/uvicorn reviewlens.api.app:app --host 127.0.0.1 --port 8000

cd apps/web
pnpm install
API_INTERNAL_URL=http://127.0.0.1:8000 pnpm dev
```

Open http://127.0.0.1:3000 and sign in with the credentials from `demo-credentials.txt`. The demo
banner confirms that no GitHub requests are made and publishing is disabled.

Alternatively, `make up` starts the Docker Compose demo profile (API, web, dispatcher, worker,
restricted scanner, PostgreSQL, Redis). `make up-observability` adds Prometheus/Grafana/OTel/Jaeger
and Alertmanager; `make up-logs` adds the Elasticsearch/Kibana log profile. The Compose stack was
built and validated locally with real metrics/traces/redacted logs, a triggered/recovered alert and
scanner egress isolation (`docs/engineering-lab/OBSERVABILITY.md`).

## Optional GitHub App

1. Register a GitHub App with metadata read, contents read and pull requests read (add pull requests
   write only if you will publish; checks write only for Check Runs).
2. Set `GITHUB_ENABLED=true`, `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY_PATH` (mounted secret),
   `GITHUB_WEBHOOK_SECRET`, and keep `PUBLISHING_ENABLED=false` for read-only operation. Optionally set
   `GITHUB_ALLOWED_REPOSITORIES` (JSON list or comma-separated `owner/name`) to restrict ingestion.
3. Point the webhook at an HTTPS tunnel to `POST /webhooks/github`. The handler verifies the exact raw
   body with HMAC-SHA256, rejects replay/conflicting deliveries, records a payload digest and enqueues
   work in the same transaction.
4. As workspace owner, call `POST /api/v1/github/sync` (or use **Sync GitHub App** in the dashboard) to
   discover the selected installation repositories, then sync repository PR metadata with
   `POST /api/v1/repositories/{id}/sync?state=all`. See
   `docs/engineering-lab/RUNBOOK-github-read-only.md`.
5. For explicit owner-authorized local read-only validation, `GITHUB_AUTH_MODE=pat` with an ignored
   `GITHUB_PAT` and `GITHUB_ALLOWED_REPOSITORIES` uses the GET-only PAT fallback (`create_review` is
   rejected). This is not a least-privilege substitute for the GitHub App and never publishes.

The private key is never needed by the scanner and is never sent to the model. See
`docs/github-app.md`.

## LLMOps: prompts and evaluations

Prompt bundles are versioned (`v1` legacy, `v2` hardened multilingual/evidence prompt) with deterministic
SHA-256 hashes and a pinned graph version. Set `LLM_PROMPT_VERSION=v2` to use v2, or use
`LLM_PROMPT_CANARY_VERSION=v2` with `LLM_PROMPT_CANARY_PERCENT=10` for deterministic canary routing;
setting the percentage to 0 or clearing the canary is an immediate rollback. Review diagnostics record
prompt version/hash, input/output token estimates, schema failures and validation errors; AI suggestions
remain advisory only and never replace human triage. Owners can run the synthetic suite from the
Evaluations UI/API, inspect per-case outputs and compare runs; see `docs/engineering-lab/LLMOPS.md`.

## Advisory MLOps (local only)

`needs_extra_review` is an advisory pre-review hint trained from deterministic features (diff size,
languages, tests/config, static finding counts, scanner coverage). Install the optional local extra and
run the pipeline: `uv sync --all-groups --extra mlops`, then `make ml-dataset`, `make ml-train`,
`make ml-status`, `make ml-promote ML_MODEL_VERSION=...`, `make ml-rollback`, `make ml-drift`. Training
exports a local MLflow run and a local registry; promotion/rollback are explicit and the model never
affects the deterministic gate or human triage. Compose ships without a model (advisory status
`unavailable` until you mount a promoted model). See `docs/engineering-lab/MLOPS.md`.

## Local AIOps (advisory incident copilot)

Alertmanager webhook ingestion is exposed at `POST /webhooks/alertmanager` (optional
`AIOPS_WEBHOOK_TOKEN`), with incident dedupe, bounded read-only telemetry (Prometheus/queue, optional
Elasticsearch/Jaeger/PulseAPI), deterministic anomaly baseline and an evidence-validated diagnostic
graph. Operators approve/dismiss hypotheses in `/incidents`; no remediation is executed automatically
and missing telemetry is shown as missing. For low-risk hypotheses (`data_missing`, `latency`), ReviewLens
generates a downloadable Markdown change proposal (`proposed_not_applied`) — it is human-reviewed and
never auto-applied, edited or executed; medium/high-risk hypotheses get no suggestion. Run
`make aiops-eval` for the synthetic replay evaluation. See `docs/engineering-lab/AIOPS.md`.

## Local Kubernetes, Nginx and Terraform study

`make k8s-cluster k8s-images k8s-deploy` creates a local kind cluster, loads images and applies
kustomize manifests (API/web/worker/dispatcher/scanner/Postgres/Redis + Nginx NodePort 18080 with
NetworkPolicies and probes). `bash scripts/k8s-rollout-check.sh` verifies rollout and rollback; `make
k8s-down` deletes the local cluster. `make tf-validate` runs the local-only Terraform study target
(`infra/terraform/kind`, kubernetes provider against kind; no cloud/paid resources). See
`docs/engineering-lab/KUBERNETES.md`.

## Portfolio, demo and screenshots

- `docs/portfolio/README.md` — index, quickstarts, demo script and publication checklist.
- `docs/portfolio/EVIDENCE-MATRIX.md` — phase-by-phase requirement → implementation → real command →
  measured evidence → limitations.
- `docs/portfolio/DEMO-SCRIPT.md` — 10–15 minute local walkthrough.
- `docs/engineering-lab/` — detailed runbooks for each phase (`LLMOPS.md`, `MLOPS.md`, `AIOPS.md`,
  `OBSERVABILITY.md`, `KUBERNETES.md`, `VERIFICATION.md`, `STATUS.md`, `BACKLOG.md`).

## Optional local Ollama

```bash
ollama pull qwen3:4b
make eval-local                 # bounded local evaluation (slow with CPU/Metal; use --cases for a subset)
```

`make eval-local` reports the real model name/digest and falls back to a clearly labeled skipped AI
comparison when the model is unavailable. A full 12-case run with `qwen3:4b` exceeded 20 minutes in
the verification environment; `--cases 2` completed with `precision=1.0 recall=1.0` and
`invariants.passed=true` (see `docs/evaluation.md`).

## MCP usage

```bash
# create a read-only token for the demo workspace
cd apps/api && .venv/bin/python -m reviewlens.cli create-read-token --name mcp-read

export REVIEWLENS_API_URL=http://127.0.0.1:8000
export MCP_READ_TOKEN=<printed token>
.venv/bin/python -m reviewlens.mcp.server            # stdio transport; stdout is protocol only
```

Sample Claude Code / Cursor configuration (verify current client syntax before use):

```json
{
  "mcpServers": {
    "reviewlens": {
      "command": "/absolute/path/to/apps/api/.venv/bin/python",
      "args": ["-m", "reviewlens.mcp.server"],
      "env": {
        "REVIEWLENS_API_URL": "http://127.0.0.1:8000",
        "MCP_READ_TOKEN": "<your read-only token>"
      }
    }
  }
}
```

## Tests, evaluations and delivery checks

```bash
make lint typecheck      # Ruff + ESLint, mypy strict + tsc strict
make test-unit           # domain, diff, evidence, gate, scanners, agents, GitHub client, MCP client
make test-integration    # PostgreSQL, jobs/outbox, webhooks, publishing, evaluation, migrations
make test-security       # auth, tenancy, CSRF, webhook, sandbox, redaction, prompt injection
make test-e2e            # Playwright demo flows (builds the web app first)
make eval-fake           # deterministic v1 static vs static+fake-AI comparison
make eval-v2             # deterministic v2 suite (Go/pt-BR/traps, prompt v2)
make eval-prompts        # compare prompt v1 vs v2 with fake provider
make eval-local          # optional local Ollama comparison (skips if unavailable)
make aiops-eval          # AIOps replay fixtures: baseline vs fake/adversarial AI
make ml-dataset ml-train ml-status ml-drift ml-rollback   # local advisory MLOps (requires mlops extra)
make k8s-cluster k8s-images k8s-deploy                    # local kind + Kustomize + Nginx
bash scripts/k8s-rollout-check.sh                         # rollout + rollback validation
make tf-validate                                          # local-only Terraform study target
```

Measured results are recorded in `docs/engineering-lab/VERIFICATION.md` and `docs/evaluation.md`.
No coverage, CI or security badge is claimed without evidence.

## Security model

- Reviewed repository content is untrusted data. ReviewLens never executes repository code, never
  runs PR tests or installs PR dependencies, and never clones with submodules or hooks.
- Scanner subprocesses receive a minimal environment with no application secrets, fixed argv, no
  shell, bounded output, hard deadlines, scratch-directory confinement and path/symlink validation.
- Secrets are redacted before persistence, display and model prompts. Evidence digests are computed on
  redacted evidence.
- GitHub publishing is `COMMENT` only, requires a signed expiring preview bound to the exact head SHA
  and selected fingerprints, is revalidated at execution, and is idempotent. Ambiguous network outcomes
  are reconciled by a unique marker; unresolved outcomes are marked `unknown` for operator review.
- Tenant reads and writes are scoped by the authenticated principal's workspace; cross-tenant access
  by ID returns 404. Cookie authentication is protected by CSRF; API tokens are read-only.
- Demo mode is disabled outside local/development environments and never publishes.

See `docs/threat-model.md` and `SECURITY.md`.

## Known limitations

- Docker Compose/observability and local kind/Nginx/Terraform were validated locally (see
  `docs/engineering-lab/OBSERVABILITY.md` and `KUBERNETES.md`); the Celery/Redis broker path, live
  GitHub App calls, live GitHub publishing and remote GitHub Actions execution remain unverified.
- Real local Ollama prompt-v1-vs-v2 comparison requires starting Ollama and pulling a model; the fake
  provider is the deterministic CI path, and unavailable Ollama is reported as skipped rather than fail.
- AIOps live Alertmanager→webhook Compose ingestion and live optional PulseAPI/Elasticsearch/Jaeger
  telemetry were not rerun after a local Docker disk/build incident; webhook behavior and evaluation
  use real ASGI tests and synthetic replay fixtures.
- MLOps numbers come from a small 19-case curated dataset with a proxy label; the model is advisory
  only and promotion/rollback are manual.
- Semgrep was not installed locally; its adapter is implemented and reported as `unavailable` in
  diagnostics instead of reporting zero findings.
- ESLint handles JavaScript; TypeScript files are covered by the built-in `js_basic` rules and are
  recorded as not configured for ESLint.
- The AI evaluation with a real local model is slow; the fake provider is the deterministic CI path.
- Test-gap and performance AI findings are heuristics, not measured coverage or benchmarks.
- ReviewLens does not prove the absence of vulnerabilities, does not replace human review, does not
  auto-approve/merge and never auto-remediates incidents.

## Portfolio and evidence

See `docs/portfolio/README.md` for the phase index, reproducible quickstarts, evidence matrix, demo
script and owner publication checklist. Screenshots under `docs/screenshots/` were captured from
running local environments (Compose observability stack and local kind+Nginx UI).

## License

MIT for original project code. Third-party tools, rules and model weights retain their own licenses;
see `THIRD_PARTY_NOTICES.md`.
