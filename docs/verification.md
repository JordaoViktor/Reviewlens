# Verification

Environment used for verification (macOS, Apple Silicon):

- Python 3.12.16 (uv 0.13.16), Node 24.22.2, pnpm 12.29.0
- PostgreSQL 14.22 (Homebrew) running natively
- Playwright Chromium (cached), Gitleaks 8.30.1, Ollama 0.40.22 with `qwen3:4b`
- Docker client 28.3.0 present, but the Docker daemon was not reachable
- Redis not installed; Semgrep not installed

## Commands actually run and results

| Command | Result |
|---|---|
| `uv sync --all-groups` (`apps/api`) | Dependencies resolved and installed |
| `alembic upgrade head` | Initial migration applied; 21 tables created |
| `ruff check src tests` | All checks passed |
| `mypy src` | Success: no issues in 74 source files |
| `pytest -q` | 120 passed |
| `python -m reviewlens.cli seed` | Demo workspace, 3 repositories and 5 fixture PRs created |
| `python -m reviewlens.cli demo-review` | Run `completed`, gate `fail`, 6 merged findings (4 high, 1 medium, 1 low), 4 AI agents completed, merged sources from Python AST/Ruff/Bandit/Gitleaks |
| `python -m reviewlens.evaluation.cli --provider fake --store` | 12 cases; static precision 1.0 / recall 0.7222; static+fake-AI precision 1.0 / recall 1.0; invariants passed; stored an `evaluation_runs` row |
| `python -m reviewlens.evaluation.cli --provider ollama --cases 2` | Real `qwen3:4b`; static and AI precision/recall 1.0, anchor rate 1.0, invariants passed; p50 ≈ 237 s per case |
| `pnpm lint` / `pnpm typecheck` (`apps/web`) | Clean |
| `pnpm test` (`apps/web`) | 16 tests passed |
| `pnpm build` (`apps/web`) | Production build succeeded; 8 routes generated |
| `pnpm e2e` (`apps/web`) | 3 Playwright tests passed (login, full demo review with diff/triage/preview, import/settings/evaluations/mobile, logout redirect) |
| MCP stdio integration test | Real subprocess handshake (`initialize`, `list_tools`, read-only annotations, `call_tool`) over stdio passed |
| Rate limiting tests | Review requests and webhook deliveries return `429` with `Retry-After`; read-only tokens share a read limiter |
| Workspace switcher test | Session workspace switch changes tenant scope and respects the role in the new workspace |
| Retention/diff limit tests | Policy `retention_days` purges eligible runs; import and GitHub fetch enforce `MAX_DIFF_BYTES` |
| `python apps/api/scripts/export_openapi.py` + `openapi-typescript` | `packages/contracts/openapi.json` and `schema.d.ts` generated |

Screenshots in `docs/screenshots/` were captured by the passing Playwright run after real review data
existed.

## Unverified or unavailable in this environment

- **Docker Compose** (`make up`): the daemon was unavailable, so the demo profile, scanner container
  hardening and Grafana provisioning are source-reviewed but not executed here.
- **Celery/Redis broker**: Redis is not installed; the default PostgreSQL broker path is verified.
- **Live GitHub App**: no installation or credentials were available. Webhook signature/idempotency,
  fetch, anchor and publication behavior were verified with `FakeGitHubClient` and a mocked HTTP
  transport. Real GitHub API calls are unverified.
- **Live publishing**: verified only against the fake client. Demo mode refuses publishing by design.
- **Semgrep**: binary not installed; the adapter reports `unavailable` in diagnostics. Ruff, Bandit,
  Gitleaks and ESLint (JavaScript) ran for real.
- **Full local-model evaluation**: the 12-case Ollama run exceeded the 20-minute budget; a bounded
  2-case run verified the real integration.
- **Scanner network egress**: the application-level boundary is tested (minimal environment, fixed
  argv, timeouts, confined scratch). Kernel/network-namespace isolation is only provided by the
  Compose scanner network, which was not executable here.

## Residual unverified items after hardening

- Docker Compose stack, container network isolation and Grafana provisioning (no Docker daemon).
- Celery+Redis transport (Redis unavailable; PostgreSQL broker verified).
- Live GitHub App/publishing (fake client and mocked transport only).
- Semgrep binary (adapter implemented; unavailable locally).
- OpenTelemetry export with a running collector.

## Security checks exercised

- Webhook HMAC over raw bytes, malformed/missing/oversized signatures and bodies, replay with mutated
  payload, unknown installation/repository, disabled repository, draft/closed lifecycle.
- Cross-tenant access by ID for repositories, pull requests, reviews, findings and publications.
- CSRF for cookie-authenticated mutations; read-only API token cannot mutate.
- Path traversal, symlink snapshots, case collisions, hostile repository configs, oversized inputs.
- Secret redaction in findings, evidence, publication comments, prompts and structured logs.
- Prompt injection in repository text does not cause privilege escalation or publishing.
- Publication preview binding to principal/run/head/policy/selection, tampering, expiry, stale head,
  selection change, ambiguous timeout reconciliation and no duplicate publication.
- Scanner subprocess timeout, output truncation, credential-free environment and adapter crash
  isolation.
