# Security policy

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Send a private report to the repository
owner with:

- affected version/commit,
- reproduction steps or a minimal proof of concept,
- impact assessment,
- whether untrusted repository content, a webhook, the scanner, the model or publishing is involved.

Please allow reasonable time for triage and a fix before public disclosure. Do not test against systems
you do not own or have explicit permission to test.

## Scope

In scope: authentication/session handling, tenant isolation, webhook verification, CSRF/CORS,
path/symlink/archive handling, scanner sandbox boundary, secret redaction, prompt-injection defenses,
publication authorization and idempotency, and dependency/container configuration.

Out of scope: vulnerabilities in third-party tools or model weights (report upstream), and claims that
ReviewLens proves the absence of vulnerabilities.

## Handling secrets

Never commit live secrets. Use mounted secrets or a secret manager, rotate `APP_SESSION_SECRET`,
`PREVIEW_SIGNING_KEY`, `GITHUB_WEBHOOK_SECRET`, GitHub App private keys and API tokens, and report any
accidental exposure immediately. `.env`, model artifacts, scanner scratch, database dumps, private keys
and `demo-credentials.txt` are gitignored.
