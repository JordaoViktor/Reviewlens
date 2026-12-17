from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import add_audit
from reviewlens.config import Settings
from reviewlens.domain.enums import JobState, RunStatus
from reviewlens.domain.policies import is_active_run
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.infrastructure.telemetry import ARTIFACT_FILES, LEASE_RECOVERY, PURGE_RUNS

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


async def reconcile_once(
    session: AsyncSession,
    settings: Settings,
    *,
    purge_older_than_days: int | None = None,
) -> dict[str, int]:
    now = _now()
    summary = {
        "requeued_jobs": 0,
        "failed_jobs": 0,
        "stuck_runs": 0,
        "pending_outbox": 0,
        "purged_runs": 0,
        "purged_artifacts": 0,
    }
    # 1. Expired job leases.
    expired_jobs = list(
        (
            await session.execute(
                select(models.Job)
                .where(
                    models.Job.state == JobState.RUNNING.value,
                    models.Job.lease_expires_at.is_not(None),
                    models.Job.lease_expires_at < now,
                )
                .limit(50)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for job in expired_jobs:
        LEASE_RECOVERY.labels(job.queue).inc()
        if job.attempts < job.max_attempts:
            job.state = JobState.QUEUED.value
            job.available_at = now
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error = "lease_expired_requeued"
            summary["requeued_jobs"] += 1
        else:
            job.state = JobState.FAILED.value
            job.finished_at = now
            job.lease_owner = None
            job.lease_expires_at = None
            job.last_error = "lease_expired_retries_exhausted"
            summary["failed_jobs"] += 1
            if job.kind == "review.requested" and job.payload.get("run_id"):
                run = await session.scalar(
                    select(models.ReviewRun).where(
                        models.ReviewRun.id == uuid.UUID(str(job.payload["run_id"])),
                        models.ReviewRun.workspace_id == job.workspace_id,
                    )
                )
                if run is not None and is_active_run(RunStatus(run.status)):
                    run.status = RunStatus.FAILED.value
                    run.error_code = "worker_lease_expired"
                    run.error_message_safe = "Worker lease expired after maximum attempts."
                    run.gate_state = "inconclusive"
                    run.gate_reason = "worker_lease_expired"
                    run.completed_at = now
    # 2. Stuck runs without active jobs.
    active_jobs = list(
        (
            await session.execute(
                select(models.Job).where(
                    models.Job.state.in_([JobState.QUEUED.value, JobState.RUNNING.value])
                )
            )
        ).scalars()
    )
    run_ids_with_jobs = {
        str(job.payload.get("run_id")) for job in active_jobs if job.payload.get("run_id")
    }
    active_runs = list(
        (
            await session.execute(
                select(models.ReviewRun).where(
                    models.ReviewRun.status.in_(
                        [s.value for s in RunStatus if is_active_run(s)]
                    ),
                    models.ReviewRun.lease_expires_at.is_not(None),
                    models.ReviewRun.lease_expires_at < now,
                )
            )
        ).scalars()
    )
    for run in active_runs:
        if str(run.id) in run_ids_with_jobs:
            continue
        run.status = RunStatus.FAILED.value
        run.error_code = "stuck_run"
        run.error_message_safe = "Review run lease expired with no active job."
        run.gate_state = "inconclusive"
        run.gate_reason = "stuck_run"
        run.completed_at = now
        run.lease_expires_at = None
        run.worker_owner = None
        summary["stuck_runs"] += 1
        add_audit(
            session,
            workspace_id=run.workspace_id,
            action="review.stuck_recovered",
            actor_type="system",
            target_type="review_run",
            target_id=run.id,
        )
    summary["pending_outbox"] = len(
        list(
            (
                await session.execute(
                    select(models.OutboxEvent.id).where(
                        models.OutboxEvent.dispatched_at.is_(None)
                    )
                )
            ).scalars()
        )
    )

    # 3. Retention purge.
    purge = await purge_expired(
        session,
        settings,
        older_than_days=purge_older_than_days,
    )
    summary["purged_runs"] = purge["purged_runs"]
    summary["purged_artifacts"] = purge["purged_artifacts"]
    await session.commit()
    return summary


async def purge_expired(
    session: AsyncSession,
    settings: Settings,
    *,
    older_than_days: int | None = None,
) -> dict[str, int]:
    now = _now()
    artifacts = ArtifactStore(settings)
    candidates = list(
        (
            await session.execute(
                select(models.ReviewRun)
                .where(
                    models.ReviewRun.completed_at.is_not(None),
                    models.ReviewRun.completed_at < now - timedelta(days=1),
                )
                .order_by(models.ReviewRun.completed_at.asc())
                .limit(500)
            )
        ).scalars()
    )
    purged_artifacts = 0
    run_ids: list[uuid.UUID] = []
    for run in candidates:
        policy = run.policy_snapshot if isinstance(run.policy_snapshot, dict) else {}
        policy_days = policy.get("retention_days")
        if older_than_days is not None:
            days = older_than_days
        elif isinstance(policy_days, int) and 1 <= policy_days <= 3650:
            days = policy_days
        else:
            days = settings.review_retention_days
        if run.completed_at is None or run.completed_at >= now - timedelta(days=max(0, days)):
            continue
        if artifacts.delete(run.workspace_id, run.id):
            purged_artifacts += 1
        run_ids.append(run.id)
    if run_ids:
        await session.execute(delete(models.ReviewRun).where(models.ReviewRun.id.in_(run_ids)))
    # Remove expired sessions and old delivery metadata using the global retention floor.
    floor_days = older_than_days if older_than_days is not None else settings.review_retention_days
    cutoff = now - timedelta(days=max(0, floor_days))
    await session.execute(delete(models.Session).where(models.Session.expires_at < cutoff))
    await session.execute(
        delete(models.WebhookDelivery).where(models.WebhookDelivery.created_at < cutoff)
    )
    purged_runs = len(run_ids)
    if purged_runs or purged_artifacts:
        PURGE_RUNS.labels("ok").inc()
    ARTIFACT_FILES.set(artifacts.count())
    return {"purged_runs": purged_runs, "purged_artifacts": purged_artifacts}
