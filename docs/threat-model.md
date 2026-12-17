# Threat model

## Assets

Review authorization data, GitHub installation tokens and webhook secrets, session credentials,
workspace data, review findings and evidence, publication previews, and the integrity of the quality
gate and publication record.

## Trust boundaries and adversaries

| Boundary | Adversary capability | Mitigation |
|---|---|---|
| Untrusted PR content | Crafted diffs, paths, comments, configs, prompt injection | Strict path validation, symlink/traversal rejection, trusted scanner config, content treated as data, output schema validation |
| Webhook ingress | Forged/replayed/oversized deliveries | Raw-body HMAC-SHA256 with constant-time compare, delivery ID + digest idempotency, body limit, schema validation, association checks |
| Browser session | CSRF, XSS, clickjacking | SameSite HttpOnly cookies, CSRF header for cookie mutations, strict CSP-style headers, no HTML injection (React escaping), read-only rendering |
| Read-only API token / MCP | Token theft or misuse | Hashed tokens, read-only scope, server-side authorization, bounded pagination, no token in outputs or logs |
| Worker/broker | Duplicate or out-of-order messages | Identifiers-only payloads, job leases, CAS transitions, idempotency keys, head revalidation, reconciliation |
| Model provider | Fabricated locations, prompt injection | Evidence and line validation against the snapshot, rule-id namespacing, candidate caps, no tools/network, prompt injection tests |
| Publication path | Wrong commit, duplicate comments, stale head | Signed expiring preview bound to principal/head/policy/selection, revalidation at execution, unique marker reconciliation, COMMENT-only |

## Key abuse cases and tests

- Cross-tenant access by ID → 404 (`test_auth_tenant.py`).
- Replayed delivery with mutated body → 409 and audit (`test_webhooks.py`).
- Path traversal, symlinks, hostile repo configs → rejected or ignored (`test_evidence.py`,
  `test_scanners.py`).
- Prompt injection embedded in reviewed code → treated as data, invalid candidates rejected
  (`test_agents.py`, `test_mcp.py`).
- Secret leakage in evidence, logs, prompts, comments → redacted (`test_scanners.py`,
  `test_publishing.py`, `test_security.py`).
- Ambiguous GitHub POST outcome → reconcile or `unknown`, never blind duplicate (`test_publishing.py`).
- Scanner subprocess timeout, output flood, credential inheritance → bounded/killed/clean environment
  (`test_scanners.py`).

## Residual risks

- A container-based scanner is not a complete sandbox; host kernel and runtime vulnerabilities remain.
- The local model is not a calibrated security authority; findings may be wrong in either direction.
- ReviewLens cannot prove the absence of vulnerabilities.
- Live GitHub API behavior can change; the pinned REST API version and official docs must be rechecked
  before production enablement.
