# ADR 0004: GitHub authorization and human-approved publishing

## Status
Accepted.

## Context
Publishing must never be automatic, must target the exact reviewed commit, and must not duplicate
comments on retries.

## Decision
Use a GitHub App with least-privilege permissions and expiring installation tokens. Publishing requires
a maintainer/owner and a signed, expiring preview bound to principal, workspace, run, head SHA, policy
digest and exact selected fingerprints. The worker revalidates everything at execution, claims the
publication transactionally with a unique idempotency key derived from run/head/selection, posts a
`COMMENT` review with `commit_id` and valid anchors only, and reconciles ambiguous outcomes by a unique
marker. Unknown outcomes require operator review. No approval, request-changes or merge is ever issued.

## Consequences
- Stale heads and selection changes require a new preview.
- Non-anchorable findings go to a labeled summary instead of invented anchors.
- Real GitHub integration is opt-in and unverified without credentials; the stub verifies the contract.
