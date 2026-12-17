# Runbook: PostgreSQL backup and restore

## Backup

```bash
pg_dump --format=custom --no-owner --file=reviewlens-$(date +%F).dump "$DATABASE_URL"
```

Store backups encrypted and access-controlled. They contain review metadata, audit events and
redacted evidence, but not raw repository snapshots (those are ephemeral artifacts).

## Restore

```bash
createdb reviewlens_restore
pg_restore --no-owner --dbname=reviewlens_restore reviewlens-YYYY-MM-DD.dump
```

Then point `DATABASE_URL` at the restored database and run:

```bash
cd apps/api && .venv/bin/alembic upgrade head
```

Verify `/readyz`, then start dispatcher and workers. Ephemeral artifacts are not restored; re-run
reviews from fixtures/GitHub as needed. Redis is not a source of truth (the default queue is
PostgreSQL); if Celery+Redis is enabled, its state is disposable.

## Cleanup

Expired artifacts and sessions are purged by `make reconcile`. Confirm the target database before
deleting volumes; `make clean-demo` requires explicit confirmation and must never run against real data.
