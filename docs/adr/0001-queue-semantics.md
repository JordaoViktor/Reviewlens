# ADR 0001: Durable queue and transactional outbox

## Status
Accepted.

## Context
Database writes and broker enqueues can fail independently. Losing an event means a review never runs;
duplicating one must not create duplicate runs or publications.

## Decision
Use a transactional outbox: the run and its outbox event commit atomically. A dispatcher claims outbox
rows with `FOR UPDATE SKIP LOCKED` and hands identifiers-only messages to a durable queue. The default
local queue is a PostgreSQL `jobs` table (leases, heartbeats, bounded attempts, backoff). Celery+Redis
is an optional transport with the same task contract.

## Consequences
- No split-brain between database and broker.
- Duplicate messages are safe: jobs deduplicate by message ID and runs transition with compare-and-set.
- A reconciler is required for expired leases and stuck runs; it is implemented and tested.
