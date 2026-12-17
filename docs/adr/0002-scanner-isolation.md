# ADR 0002: Scanner isolation boundary

## Status
Accepted.

## Context
Static analyzers are trusted binaries but consume untrusted repository content. The API and AI agents
must not receive a Docker socket or arbitrary command execution.

## Decision
Scanners consume an immutable snapshot. Built-in adapters run in-process; external tools run through a
fixed-argv subprocess boundary with a minimal environment, no shell, bounded output, hard deadlines,
process-group kill, confined scratch directories and path/symlink validation. In Compose, the worker
calls a dedicated scanner service over an internal-only network; the scanner container is unprivileged,
read-only, capability-dropped, `no-new-privileges`, resource-limited and has no host mounts or socket.

## Consequences
- Scanner failures are recorded as `failed`, `timeout`, `unavailable` or `skipped`, never as zero findings.
- Repository-supplied configs cannot change trusted scanning.
- A container is not claimed to be a complete sandbox; per-job disposable sandboxes remain future work.
