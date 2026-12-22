# Implementation Status

Updated 2026-12-22.

## Current phase

- Phase 0: **Complete**.
- Phase 1: **Mock/contract implementation complete; live verification blocked on owner GitHub App setup**.
- Phases 2–7: Not started.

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

## Em andamento / next concrete step

- Owner action required for live Phase 1: register GitHub App (metadata/contents/pull-requests read),
  install on selected GoBench and DocuMind repositories only, provide ignored/mounted secrets and an
  approved HTTPS webhook tunnel, then follow `RUNBOOK-github-read-only.md`.
- After live GitHub read-only review records exist, start Phase 2 (Compose/observability) with Docker
  daemon available; otherwise prepare source/tests only and mark runtime checks blocked.

## Bloqueado (blocked)

- Live GitHub App installation/PR review records: no credentials/installation/tunnel authorized yet.
- Docker Compose and observability runtime: Docker daemon unavailable on this machine.
- Local Ollama run: Ollama server not running (binary present).
- Semgrep binary absent locally (adapter reports unavailable; Go coverage intentionally partial).
- Live publication: intentionally disabled; requires separate Phase 7 owner authorization.

## Decisions

- No new dependency introduced; existing GitHub client, webhook, snapshots, outbox, review flow and UI
  reused. Go coverage added through existing Semgrep rule/config boundary rather than a new binary.
- `GITHUB_ALLOWED_REPOSITORIES` empty preserves legacy tests; runbook recommends explicit allowlist.
- Historical documentation test count (120) corrected to measured 119 at baseline; now 130 with Phase 1.

## Known risks / limitations

- Git working tree contains uncommitted Phase 1 changes; owner should review before committing.
- Go symbol extraction still returns empty symbols (Python/JS/TS only); Semgrep availability is required
  for Go gate completeness, so offline Go reviews are inconclusive until Semgrep is installed.
- Real GitHub API behavior beyond mock transport remains unverified until live setup.
