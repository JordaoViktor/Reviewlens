# Runbook: GitHub read-only integration

## Modes

| Mode | Configuration | Behavior |
|---|---|---|
| `demo` | `DEMO_MODE=true`, `GITHUB_ENABLED=false` | Offline fixtures only; no GitHub calls; publishing refused |
| `github_read_only` | `DEMO_MODE=false`, `GITHUB_ENABLED=true`, `PUBLISHING_ENABLED=false` | Real read-only installation fetches snapshots; publishing refused |
| `github_publish` | `DEMO_MODE=false`, `GITHUB_ENABLED=true`, `PUBLISHING_ENABLED=true` | Enables the existing human-approved COMMENT path |

`PUBLISHING_ENABLED=true` without `GITHUB_ENABLED=true` is rejected at startup. `DEMO_MODE=true` with
`GITHUB_ENABLED=true` is also rejected. The resolved mode appears in `GET /api/v1/me` (`github_mode`),
`GET /readyz` (`dependencies.github`) and `GET /api/v1/github/status`.

## Owner setup (not automated here)

1. Register a GitHub App owned by the selected account. Grant only:
   - Repository permissions: **Metadata: read**, **Contents: read**, **Pull requests: read**.
   - Do not grant contents write, administration, Actions write, organization-wide access or merge.
   - Subscribe to `pull_request`, `installation` and `repository` events.
2. Install the App on **selected repositories only** (initial targets: GoBench and DocuMind). Do not
   select all repositories.
3. Store the App private key outside the repository in an ignored path or mounted secret. Never paste
   it into chat, issues, logs, images or source.
4. Set local ignored environment (`.env` or process environment):

```dotenv
APP_ENV=local
DEMO_MODE=false
GITHUB_ENABLED=true
GITHUB_APP_ID=<app-id>
GITHUB_PRIVATE_KEY_PATH=/absolute/secret/path/app.pem
GITHUB_WEBHOOK_SECRET=<random-high-entropy>
GITHUB_API_VERSION=2022-11-28
GITHUB_ALLOWED_REPOSITORIES=JordaoViktor/Gobench,JordaoViktor/docuMind-ai
PUBLISHING_ENABLED=false
```

> Paths/slugs are case-insensitive for the allowlist; verify the exact repository names before use.
5. For webhook delivery, expose only `POST /webhooks/github` via an owner-approved HTTPS tunnel or
   reverse proxy. Do not expose API docs, metrics, databases, Grafana, Jaeger or MLflow publicly.
6. Start the API/worker (native or Compose). Verify:
   - `GET /readyz` reports `github.mode=github_read_only` and `github.read_only=true`.
   - `GET /api/v1/github/status` lists no secrets and shows the allowlist.
7. As workspace owner, call `POST /api/v1/github/sync` (or use **Sync GitHub App** in the dashboard).
   This discovers installations visible to the App and selected repositories, associates them only
   inside the caller's workspace, and creates default policies. Installations/repositories already
   associated with another workspace are skipped (`skipped_cross_workspace`).
8. Call `POST /api/v1/repositories/{repository_id}/sync?state=all` (or **Sync** on the repository) to
   import existing PR metadata with exact base/head SHAs. Existing closed/merged PRs are imported as
   metadata; review starts require an open PR via the existing review request flow.
9. Start a review from the PR page or `POST /api/v1/pull-requests/{pull_request_id}/reviews`. The worker
   fetches exact base/head snapshots and validates every finding anchor against the reviewed SHA.
   Review responses expose `source=github` and immutable SHAs.

## Read-only PAT fallback (owner-authorized local validation only)

For an explicit read-only test with an owner personal access token, without a GitHub App:

```dotenv
GITHUB_ENABLED=true
GITHUB_AUTH_MODE=pat
GITHUB_PAT=<owner PAT from ignored env; never commit>
GITHUB_ALLOWED_REPOSITORIES=JordaoViktor/documind-ai
PUBLISHING_ENABLED=false
```

- `GitHubPatClient` is REST GET-only; `create_review` raises `github_pat_read_only`. It discovers only
  allowlisted repositories (an empty allowlist returns no repositories) and supports the same sync /
  PR metadata / snapshot fetch flow. It is not a replacement for a least-privilege GitHub App and
  should be used only for explicit local read-only validation with an owner token.
- Live result 2026-12-22: all 15 open PRs in `JordaoViktor/documind-ai` were synced and reviewed
  read-only (15 completed, gates pass, one low-severity heuristic `ai.testing.missing-test-change` each,
  no comments/writes). See `docs/portfolio/LIVE-REVIEWS-documind.md`.

## Allowlist behavior

- `GITHUB_ALLOWED_REPOSITORIES` accepts a JSON array or comma/semicolon-separated `owner/name` values.
- When set, webhook ingress, repository metadata sync, review requests and discovery sync all reject or
  skip repositories outside the list (`repository_not_allowed` or `skipped_not_allowed`).
- Empty keeps legacy association behavior (all repositories selected in the installation). For shared and
  production-like local environments, set the explicit list.

## Failure modes and diagnostics

| Symptom | Check | Action |
|---|---|---|
| `github_unavailable` | App ID/private key path missing or unreadable | Mount the secret file; never log its content |
| `github_sync_failed` | Installation/repository API error or rate limit | Check `diagnostics`, retry later; errors are bounded and sanitized |
| `repository_not_allowed` | Slugs outside `GITHUB_ALLOWED_REPOSITORIES` | Fix allowlist or installation selection |
| `installation_not_verified` | Install suspended/deleted | Reinstall/unsuspend; webhook disables repos |
| `pr_head_changed` / run `superseded` | Head moved after enqueue | Request a new review; historical run stays accessible |
| `github_rate_limited` | 429/secondary limit | Client retries with bounded backoff/`Retry-After` |
| Duplicate webhook delivery | `webhook_deliveries` + audit | Identical delivery acknowledged; conflicting digest returns 409 |
| Stale/invalid token | Client refreshes once on 401 with expiry skew | Check App clock/credentials if persistent |

## Live acceptance checklist (blocked until owner provides credentials)

- [ ] GitHub App installed on selected repositories only with metadata/contents/pull-requests read.
- [ ] `GET /readyz` and `/api/v1/github/status` confirm `github_read_only`.
- [ ] `POST /api/v1/github/sync` associates GoBench and DocuMind only.
- [ ] One real PR review record in each repository with evidence anchors tied to exact SHAs.
- [ ] No outbound write/publication calls or duplicate review runs.
- [ ] Offline `make demo-review` still passes after switching back to demo mode.

Never post a comment while validating this runbook. Publication is Phase 7 and requires separate owner
authorization.
