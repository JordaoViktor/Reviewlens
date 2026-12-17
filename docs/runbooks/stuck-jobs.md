# Runbook: stuck or expired jobs

## Symptoms

- A review stays in `queued`, `fetching`, `scanning`, `ai_review` or `validating` past the run deadline.
- `reviewlens_active_jobs` stays high; `reviewlens_lease_recoveries_total` increases.

## Diagnosis

```sql
SELECT id, queue, kind, state, attempts, max_attempts, available_at, lease_owner, lease_expires_at, last_error
FROM jobs ORDER BY updated_at DESC LIMIT 20;

SELECT id, status, worker_owner, lease_expires_at, heartbeat_at, error_code, created_at, started_at
FROM review_runs WHERE status IN ('queued','fetching','scanning','ai_review','validating')
ORDER BY created_at DESC LIMIT 20;
```

## Recovery

```bash
make reconcile
```

The reconciler requeues expired leases under the attempt limit, fails exhausted jobs, marks orphaned
stuck runs as `failed` with `error_code=stuck_run`, and records audit events. Then restart or scale
workers if a process died:

```bash
make worker
```

Do not manually delete jobs unless the run is already terminal; use the dashboard to request a new run
instead. `error_code=worker_lease_expired` means the run exceeded its bounded attempts and should be
re-run after checking scanner/model availability.
