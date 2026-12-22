# ReviewLens AI Engineering Lab — Implementation Plan

Adapted from the owner-provided implementation plan (baseline inspected 2026-12-22). This repository
already contains a complete local-first review platform; the lab work extends it incrementally without
replacing existing components or creating competing services.

## Ground rules

- Work phase by phase with small changes, tests for failure paths and documentation.
- Keep the offline demo working without GitHub credentials, paid APIs, cloud infrastructure or internet
  access after dependencies are installed. Real GitHub integration and local model use remain opt-in.
- Never commit secrets, raw private code or customer data. Repository content, scanner output and model
  output are untrusted data.
- The deterministic gate is authoritative. AI and ML outputs are advisory unless explicitly opted in.
- No cloud provisioning, public exposure, publishing, pushes or changes to other repositories without
  explicit owner authorization.
- Record actual commands and outcomes; never convert skipped/unavailable checks into passes.

## Phase map

| Phase | Scope | Acceptance gate | Current status |
|---|---|---|---|
| 0 | Audit, baseline verification, inventory, rollback checklist | Evidence-backed inventory and baseline; no unacknowledged failures | Completed (see `VERIFICATION.md`) |
| 1 | Real GitHub read-only integration | Two real read-only PR reviews with anchors, no duplicate runs/writes, offline demo regression | Mock/contract work complete; live verification blocked on owner GitHub App setup |
| 2 | DevOps and observability | Real Compose run, metrics/traces/logs, alert, CI | Not started |
| 3 | LLMOps | Versioned prompts/models, local traces, reproducible evaluations | Code/config/tests complete; local Ollama real-model comparison pending server/model; fake provider validated |
| 4 | MLOps | End-to-end dataset/train/eval/track/advisory inference/monitor/rollback | Code/tests/local MLflow complete; advisory inference verified; production labels pending |
| 5 | AIOps | Three controlled local incidents with evidence-based diagnoses | Code/tests/replay evaluation complete; live Alertmanager ingestion pending runtime rerun |
| 6 | Kubernetes/Nginx/Terraform | Local cluster rollout/rollback, Terraform validate without cloud spend | Complete locally (kind + kustomize + Nginx + Terraform study; no cloud) |
| 7 | Portfolio evidence | Reproducible quickstarts, screenshots, evidence matrix | Ready locally; external publication awaits explicit owner approval |

## Phase 1 design decisions (recorded before implementation)

- **Modes reuse existing configuration.** `DEMO_MODE=true` remains the offline fixture mode and rejects
  `GITHUB_ENABLED=true`. When `GITHUB_ENABLED=true` and `PUBLISHING_ENABLED=false`, the platform runs in
  read-only GitHub mode (`GITHUB_READ_ONLY`). `PUBLISHING_ENABLED=true` requires `GITHUB_ENABLED=true`
  and is reported separately. No new mode flag is required; the resolved mode is exposed in `/me` and
  `/readyz` for UI and diagnostics.
- **Repository allowlist is explicit and optional.** `GITHUB_ALLOWED_REPOSITORIES` (JSON list or
  comma-separated string of `owner/name`) restricts webhook ingestion, installation sync and
  repository metadata sync. Empty means "all repositories associated with a verified installation" to
  preserve existing local contract tests; the runbook recommends setting the allowlist explicitly.
- **Installation/repository discovery is an explicit owner action.** `POST /api/v1/github/sync` asks the
  GitHub App API for installations and their selected repositories, then associates new
  installations/repositories only inside the authenticated workspace. Existing associations owned by a
  different workspace are never reassigned. Webhooks still reject unknown associations.
- **Existing PR import stays read-only.** Sync imports/updates PR metadata with exact base/head SHAs.
  Starting a review uses the existing `POST /api/v1/pull-requests/{id}/reviews` flow, which routes
  `source="github"` through the immutable snapshot fetcher. No publication is offered in read-only mode.
- **Provenance is visible.** Review responses already carry `source` and `together with request-level
  explainability`; UI labels demo/fixture/import/GitHub origins and read-only mode explicitly.
- **Live verification is blocked without owner credentials.** Mock transport tests cover pagination,
  renames, missing patches, token refresh, rate limits, HMAC/replay, stale heads and cross-workspace
  isolation. The owner must register and install the GitHub App before live records can be claimed.

## Deviations / notes

- Historical `docs/verification.md` reported 120 backend tests; the fresh baseline collects and passes
  **119** tests. Counts are recorded as measured, not copied.
- Docker Compose, live GitHub, live publishing, Redis/Celery transport, Semgrep and OTel collector remain
  unverified locally (Docker daemon unavailable; no live GitHub installation; Ollama server not running
  at baseline). See `VERIFICATION.md`.
