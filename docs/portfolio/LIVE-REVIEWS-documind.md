# Live read-only review — JordaoViktor/documind-ai open PRs #1–#15

Date: 2026-12-22. Reviewer account/token: owner `JordaoViktor` via explicit **read-only PAT mode**
(`GITHUB_AUTH_MODE=pat`, `GITHUB_PAT` from ignored environment, `PUBLISHING_ENABLED=false`).
No GitHub comments, reviews, approvals or writes were created; `GitHubPatClient.create_review`
is hard-rejected in code. This validates read-only PR ingestion/review via PAT fallback; the
GitHub App live installation path remains pending owner App credentials.

Stack: disposable local DB `reviewlens_pat_live`, ReviewLens API with embedded worker, deterministic
fake LLM provider, external scanners as available locally. All 15 open PRs were imported with
`POST /api/v1/repositories/{id}/sync?state=open` and reviewed through the real review pipeline.

## Results

| PR | Title | State | Gate | Findings | Run ID |
|---|---|---|---|---|---|
| #1 | build(deps): bump python from 3.12.16-slim-bookworm to 3.15.3-slim-bookworm in /apps/api | completed | pass | ai.testing.missing-test-change (low, apps/api/Dockerfile) | `49408676-532a-4729-9aba-44ee3efd7ca0` |
| #2 | build(deps): bump node from 24.22.0-alpine to 26.14.0-alpine in /apps/web | completed | pass | ai.testing.missing-test-change (low, apps/web/Dockerfile) | `1ae0aefc-9a81-46ee-8c79-f272413e17f0` |
| #3 | build(deps): bump actions/checkout from 4 to 7 | completed | pass | ai.testing.missing-test-change (low, .github/workflows/ci.yml) | `5663dbaa-880f-436a-b8e3-38a79f456fc1` |
| #4 | build(deps): bump supabase/setup-cli from 1 to 3 | completed | pass | ai.testing.missing-test-change (low, .github/workflows/ci.yml) | `697a3db3-c516-4c8f-8e90-899af040ade7` |
| #5 | build(deps): bump astral-sh/setup-uv from 5 to 7 | completed | pass | ai.testing.missing-test-change (low, .github/workflows/ci.yml) | `5b64aa9d-6350-4a81-abe8-340013a77f8d` |
| #6 | build(deps): bump actions/setup-node from 4 to 7 | completed | pass | ai.testing.missing-test-change (low, .github/workflows/ci.yml) | `d39736e2-3a30-4f0c-bb47-0c7c267c1b00` |
| #7 | build(deps): bump pnpm/action-setup from 4 to 6 | completed | pass | ai.testing.missing-test-change (low, .github/workflows/ci.yml) | `6da3cf22-825d-49f2-a553-0f74a870a1fd` |
| #8 | build(deps): bump pypdf from 6.21.4 to 7.3.1 in /apps/api | completed | pass | ai.testing.missing-test-change (low, apps/api/pyproject.toml) | `6b4bc544-351c-4257-a6f8-717d35bdd0f9` |
| #9 | build(deps-dev): bump mypy from 1.20.2 to 2.4.1 in /apps/api | completed | pass | ai.testing.missing-test-change (low, apps/api/pyproject.toml) | `c5d61ea4-9c62-4611-85c5-2b6ae9fcb7e8` |
| #10 | build(deps): bump redis from 6.4.0 to 8.2.0 in /apps/api | completed | pass | ai.testing.missing-test-change (low, apps/api/pyproject.toml) | `4247f07f-61da-47d6-82aa-8162e63aba11` |
| #11 | build(deps): bump sentence-transformers from 5.7.0 to 6.3.0 in /apps/api | completed | pass | ai.testing.missing-test-change (low, apps/api/pyproject.toml) | `8c52b30c-8d51-429d-a172-b656db712eec` |
| #12 | build(deps-dev): bump typescript from 5.9.3 to 7.0.2 in /apps/web | completed | pass | ai.testing.missing-test-change (low, apps/web/package.json) | `059aad55-5e0f-49f8-9d82-fed1c2f283b8` |
| #13 | build(deps-dev): bump @types/react from 19.2.7 to 19.3.3 in /apps/web | completed | pass | ai.testing.missing-test-change (low, apps/web/package.json) | `4a1620bd-8681-4f84-bf9a-4b38d5ed0e27` |
| #14 | build(deps-dev): bump @types/react-dom from 19.2.3 to 19.3.0 in /apps/web | completed | pass | ai.testing.missing-test-change (low, apps/web/package.json) | `a45f26f9-b962-4f9d-ade2-9712b0841243` |
| #15 | build(deps-dev): bump @types/node from 24.10.1 to 26.6.12 in /apps/web | completed | pass | ai.testing.missing-test-change (low, apps/web/package.json) | `331e34d2-c980-4ff2-b023-538e76173d61` |

## Findings and coverage summary

- All 15 reviews completed; all deterministic gates: **pass**; each PR had 1 low-severity advisory
  finding: `ai.testing.missing-test-change` (testing agent heuristic; explicitly labeled heuristic,
  not measured coverage) on the dependency/CI file touched.
- `secrets_builtin` and `gitleaks` completed on all reviews; `bandit`, `ruff`, `python_ast`,
  `js_basic` skipped for these non-code/config-only diffs; `eslint` and `semgrep` unavailable locally
  and recorded as such (no false pass).
- All 4 AI agents (`security`, `performance`, `quality`, `testing`) completed on every PR with
  provenance; no AI findings were accepted/published automatically.
- No secret findings were produced; evidence remained redacted/bounded.

## Limitations

- These are Dependabot dependency/CI bump PRs (no application code changes), so scanner coverage is
  naturally limited; this validates the live read-only provider path, not review quality on code PRs.
- PAT auth is explicitly read-only and not a replacement for the least-privilege GitHub App path.
- Local Semgrep/ESLint binaries unavailable; scanner statuses report `unavailable`.
