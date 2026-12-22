# GitHub App integration

## Modes

`DEMO_MODE=true` is offline fixture mode and refuses `GITHUB_ENABLED=true`. With `GITHUB_ENABLED=true`
and `PUBLISHING_ENABLED=false` the platform runs in read-only GitHub mode; `PUBLISHING_ENABLED=true`
requires `GITHUB_ENABLED=true` and enables the human-approved COMMENT path. The resolved mode is exposed
in `/api/v1/me`, `/readyz` and `/api/v1/github/status`.

`GITHUB_ALLOWED_REPOSITORIES` accepts a JSON list or comma-separated `owner/name` values and is enforced
on webhook ingress, repository sync, review requests and App discovery sync.

## Permissions

Minimum read permissions: metadata, contents, pull requests. Add pull requests write only when
publishing is enabled. Checks write only if Check Runs are used. No administration, contents write,
Actions write, organization-wide access or merge permission.

Subscribe to `pull_request` and relevant installation/repository lifecycle events.

## Configuration

```dotenv
GITHUB_ENABLED=true
GITHUB_APP_ID=123456
GITHUB_PRIVATE_KEY_PATH=/run/secrets/github-app.pem   # mounted secret, never baked into an image
GITHUB_WEBHOOK_SECRET=<random>
GITHUB_API_VERSION=2022-11-28
PUBLISHING_ENABLED=true
```

The App JWT (RS256) is used only to mint short-lived installation access tokens, cached in memory with
an expiry skew. Installation tokens are different credentials from the App JWT. Neither is exposed to
the scanner, the model, logs or the client bundle.

## Webhook contract

`POST /webhooks/github`:

1. Enforces `application/json` and the configured body-size limit before parsing.
2. Verifies `X-Hub-Signature-256` over the exact raw bytes with HMAC-SHA256 and constant-time compare.
3. Validates event/schema, verifies installation and repository association, and records
   `X-GitHub-Delivery` plus the payload digest in one transaction. A repeated identical delivery is
   acknowledged without duplicate work; a reused ID with a different digest is rejected and audited.
4. Creates/updates the PR and review run and appends an outbox event in the same transaction, then
   responds `202` quickly. No scan or model call happens in the request handler.
5. Draft PRs are skipped until `ready_for_review`; closed PRs cancel active runs; suspended/deleted
   installations disable repositories and revoke pending publications.

## Fetching

Only exact base/head SHAs are fetched, with bounded pagination, file count, bytes and time. Missing or
truncated patches, binary files, renames and deletions are handled explicitly and partial coverage is
labeled. Fork content is treated as untrusted and only fetched through installation-authorized reads.
No submodules, hooks or repository configuration execution.

## Publishing

Publishing requires a maintainer/owner, a signed expiring preview bound to principal, workspace, run,
head SHA, policy digest and exact selected fingerprints, plus explicit confirmation. The worker
revalidates authorization, installation state, repository/PR state, head SHA and selection, claims the
publication transactionally, then posts a `COMMENT` review with `commit_id` and valid path/line/side
anchors. Findings that cannot be anchored go to the summary. A network timeout after POST is reconciled
by a unique marker; unresolved outcomes are marked `unknown`. No approval, request-changes event or
merge is ever created.

## Discovery and allowlist

`POST /api/v1/github/sync` (workspace owner) discovers App installations and their selected
repositories, associating them only inside the caller's workspace. Associations owned by another
workspace are never reassigned. `POST /api/v1/repositories/{id}/sync?state=open|closed|all` imports or
updates PR metadata using exact base/head SHAs; reviews use the existing review-request flow and remain
read-only while `PUBLISHING_ENABLED=false`. See
`docs/engineering-lab/RUNBOOK-github-read-only.md`.

## Local stub verification

`FakeGitHubClient` exercises signature-adjacent flows, pagination, rate limits, token refresh, stale
heads, valid/invalid anchors, ambiguous timeouts and reconciliation without calling GitHub. See
`docs/verification.md`.
