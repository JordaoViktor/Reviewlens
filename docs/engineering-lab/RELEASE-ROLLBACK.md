# Release and Rollback Checklist

## Pre-change

- [ ] `git status --short` reviewed; unrelated local edits preserved.
- [ ] `.env` and secret files are ignored and not staged.
- [ ] Baseline tests run on an isolated database (`reviewlens_baseline_test` or `reviewlens_test`).
- [ ] Migration head and schema confirmed (`alembic current`, `\dt`).

## Release / local run

- [ ] `make lint typecheck`
- [ ] Backend unit/integration/security tests; frontend lint/typecheck/unit/E2E.
- [ ] `make eval-fake` invariants pass.
- [ ] `make check-contracts` clean.
- [ ] `make migrate`, `make seed` (demo only) and `make demo-review` pass.
- [ ] Optional external tools (Docker, Semgrep, Redis, Ollama, OTLP) checked and any unavailability
      recorded rather than hidden.

## Rollback

1. Stop API/worker/web processes (`make down` for Compose; Ctrl-C for native sessions).
2. Restore the prior application revision (`git checkout <previous-tag-or-commit>` in a controlled
   deployment; never discard uncommitted owner work).
3. Database rollback:
   - If a migration was applied, run `alembic downgrade <previous_revision>` only when its downgrade is
     reviewed and data loss is understood.
   - Otherwise restore from a pre-change backup (`docs/runbooks/restore.md`).
4. Redis/Celery: queues are disposable transport; PostgreSQL is the durable source of truth.
5. Ephemeral artifacts (`ARTIFACT_DIR`) are not backed up; re-run reviews from fixtures or GitHub.
6. Verify `GET /readyz`, run `make demo-review` (demo) or request a fresh review (GitHub read-only), and
   confirm no duplicate publication states are left `pending`/`publishing`.

## Data-safety notes

- Never reset `reviewlens` or the owner's configured database for testing.
- Demo mode is rejected outside local/development/test.
- Publication states `unknown` require operator reconciliation (`docs/runbooks/publish-unknown.md`).
