# Architecture

ReviewLens is a modular monolith API plus separate worker processes that share domain contracts and a
PostgreSQL database. The analysis path is independent of the publishing path.

## Components

| Component | Responsibility |
|---|---|
| API (`apps/api/src/reviewlens/api`) | Auth, tenancy, REST, webhook ingress, signed previews, metrics |
| Domain (`domain/`) | Enums, state transitions, role policy, immutable value rules |
| Application (`application/`) | Use cases: run creation, gate evaluation, seed, analytics, orchestration |
| Review pipeline (`review/`) | Unified diff parsing, snapshots, evidence validation, redaction, fingerprints, Tree-sitter symbols, gate |
| Scanners (`scanners/`) | Adapters, trusted configs, isolated subprocess runner, optional HTTP scanner service |
| Jobs (`jobs/`) | Transactional outbox, durable queue, leases, retries, reconciliation, purge |
| Publishing (`publishing/`) | Preview building, anchor validation, idempotent COMMENT publication, reconciliation |
| Agents (`agents/`) | LangGraph pipeline, fake and Ollama providers, candidate validation |
| MCP (`mcp/`) | Read-only stdio tools calling the API with a scoped token |
| Web (`apps/web`) | Next.js dashboard and review UI |

## Persistence

UUID primary keys, UTC timestamps, foreign keys and unique constraints (not pre-checks) prevent
duplicate effects. Tenant-owned tables carry `workspace_id`; every query scopes by the authenticated
workspace. Policy snapshots are immutable per run. Raw repository source is not stored in the database:
bounded snapshots live in ephemeral, permission-restricted local artifacts and are purged by retention.

Key tables: `users`, `workspaces`, `memberships`, `sessions`, `api_tokens`, `installations`,
`repositories`, `pull_requests`, `webhook_deliveries`, `policies`, `review_runs`, `outbox_events`,
`jobs`, `scanner_runs`, `agent_runs`, `findings`, `finding_actions`, `review_publications`,
`audit_events`, `evaluation_runs`.

## Async reliability

1. A request transaction creates/updates the PR and review run and appends an outbox event.
2. The dispatcher claims outbox rows with `FOR UPDATE SKIP LOCKED` and hands them to the durable queue
   (Postgres `jobs` by default, Celery+Redis optional). Broker messages carry identifiers only.
3. Workers claim jobs with a lease, heartbeat while running, and use compare-and-set run transitions.
   Duplicate deliveries do not create extra runs or publications.
4. Transient errors retry with bounded exponential backoff and jitter; terminal errors stop. The
   reconciler requeues expired leases, fails exhausted jobs, marks orphaned stuck runs and purges
   expired artifacts and sessions.

Run states: `queued → fetching → scanning → ai_review → validating → completed | partial | failed |
cancelled | superseded`. A new head supersedes active runs; completed historical runs stay accessible.

## Scanner isolation

Scanners consume an immutable snapshot. Built-in adapters run in-process; external tools run through a
fixed-argv subprocess boundary with a minimal environment, bounded output, process-group kill on
timeout and a confined scratch directory. In Compose the worker calls the dedicated scanner service
over an internal-only network; the scanner container runs unprivileged with a read-only root
filesystem, dropped capabilities, `no-new-privileges`, PID/memory/CPU limits and no host mounts or
Docker socket. A container is not claimed to be a complete sandbox; stronger per-job isolation is
future work.

## Trust boundaries

- Repository text, scanner text and model output are data, never instructions.
- The model has no tools, shell, filesystem write, network, GitHub credentials or MCP write access.
- The orchestrator, not the model, performs every state transition and publication.
- AI-only findings do not block gates unless an owner explicitly enables human-confirmed AI blocking.

See `docs/adr/` for the decisions behind queue semantics, scanner isolation, model trust, GitHub
authorization and gate strategy.
