from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.agents.providers import LLMProvider
from reviewlens.application.orchestrator import process_review_job
from reviewlens.application.services import add_audit
from reviewlens.config import Settings
from reviewlens.domain.enums import JobState, PublicationState, RunStatus
from reviewlens.domain.policies import is_active_run
from reviewlens.errors import (
    ReviewLensError,
    RunCancelled,
    RunSuperseded,
    TerminalError,
    TransientError,
)
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import GitHubClientProtocol
from reviewlens.infrastructure.telemetry import (
    ACTIVE_JOBS,
    JOB_RETRIES,
    LEASE_RECOVERY,
    QUEUE_AGE,
    REVIEW_OUTCOMES,
    WORKER_JOBS,
    trace_context_from_payload,
    traced_span,
)
from reviewlens.jobs.queue import backoff_seconds
from reviewlens.publishing.service import process_publication_job

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, TransientError):
        return True
    return bool(isinstance(exc, ReviewLensError) and exc.retryable)


async def _mark_run_failed(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID | None,
    error_code: str,
    message: str,
) -> None:
    if run_id is None:
        return
    run = await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == run_id,
            models.ReviewRun.workspace_id == workspace_id,
        )
    )
    if run is None or not is_active_run(RunStatus(run.status)):
        return
    run.status = RunStatus.FAILED.value
    run.error_code = error_code[:80]
    run.error_message_safe = message[:500]
    run.gate_state = "inconclusive"
    run.gate_reason = error_code[:120]
    run.completed_at = _now()
    run.lease_expires_at = None
    run.worker_owner = None
    add_audit(
        session,
        workspace_id=workspace_id,
        action="review.failed",
        actor_type="system",
        target_type="review_run",
        target_id=run.id,
        metadata={"error_code": error_code[:80], "reason": message[:200]},
    )
    REVIEW_OUTCOMES.labels("failed").inc()


async def _exec_hard_job(
    session: AsyncSession,
    job: models.Job,
    *,
    settings: Settings,
    worker_id: str,
    github_client: GitHubClientProtocol | None,
    provider: LLMProvider | None,
) -> None:
    if job.kind == "review.requested":
        await process_review_job(
            session,
            settings=settings,
            payload=job.payload,
            worker_id=worker_id,
            github_client=github_client,
            provider=provider,
        )
    elif job.kind == "publication.requested":
        await process_publication_job(
            session,
            settings=settings,
            payload=job.payload,
            worker_id=worker_id,
            github_client=github_client,
        )
    else:
        raise TerminalError("unknown_job_kind")


async def process_next_job(
    session: AsyncSession,
    *,
    settings: Settings,
    worker_id: str,
    queue: str = "review",
    github_client: GitHubClientProtocol | None = None,
    provider: LLMProvider | None = None,
) -> bool:
    now = _now()
    job = await session.scalar(
        select(models.Job)
        .where(
            models.Job.queue == queue,
            (
                ((models.Job.state == JobState.QUEUED.value) & (models.Job.available_at <= now))
                | (
                    (models.Job.state == JobState.RUNNING.value)
                    & (
                        models.Job.lease_expires_at.is_(None)
                        | (models.Job.lease_expires_at < now)
                    )
                )
            ),
        )
        .order_by(models.Job.available_at.asc(), models.Job.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return False

    if job.state == JobState.RUNNING.value:
        LEASE_RECOVERY.labels(queue).inc()
        WORKER_JOBS.labels(queue, "lease_recovered").inc()
        if job.attempts >= job.max_attempts:
            job.state = JobState.FAILED.value
            job.finished_at = now
            job.last_error = "lease_expired_retries_exhausted"
            job.lease_owner = None
            job.lease_expires_at = None
            await _mark_run_failed(
                session,
                workspace_id=job.workspace_id,
                run_id=job.payload.get("run_id") and uuid.UUID(str(job.payload["run_id"])),
                error_code="worker_lease_expired",
                message="Worker lease expired after maximum attempts.",
            )
            await session.commit()
            return True

    queue_age = max(0.0, (now - job.available_at).total_seconds())
    QUEUE_AGE.observe(queue_age)
    job.attempts = (job.attempts or 0) + 1
    job.state = JobState.RUNNING.value
    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)
    job.heartbeat_at = now
    job_id = job.id
    workspace_id = job.workspace_id
    payload = dict(job.payload)
    kind = job.kind
    attempts = job.attempts
    max_attempts = job.max_attempts
    await session.commit()
    ACTIVE_JOBS.inc()

    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(session, job_id, payload, settings, worker_id)
    )
    try:
        parent_context = trace_context_from_payload(payload)
        with traced_span(
            "job.process",
            {"queue": queue, "job_kind": kind, "workspace_id": str(workspace_id)},
            parent_context=parent_context,
        ):
            await _exec_hard_job(
                session,
                job,
                settings=settings,
                worker_id=worker_id,
                github_client=github_client,
                provider=provider,
            )
    except (RunCancelled, RunSuperseded) as exc:
        await session.rollback()
        await _finish_job(
            session,
            job_id,
            workspace_id,
            state=JobState.CANCELLED.value,
            last_error=exc.code,
        )
        WORKER_JOBS.labels(queue, "cancelled").inc()
        return True
    except Exception as exc:
        await session.rollback()
        retryable = _is_retryable(exc)
        code = exc.code if isinstance(exc, ReviewLensError) else type(exc).__name__
        fresh = await session.scalar(select(models.Job).where(models.Job.id == job_id))
        if fresh is None:
            return True
        fresh_attempts = attempts
        if retryable and fresh_attempts < max_attempts:
            fresh.state = JobState.QUEUED.value
            fresh.available_at = _now() + timedelta(seconds=backoff_seconds(fresh_attempts))
            fresh.lease_owner = None
            fresh.lease_expires_at = None
            fresh.last_error = code[:200]
            await session.commit()
            JOB_RETRIES.labels(queue).inc()
            WORKER_JOBS.labels(queue, "retry").inc()
            logger.info(
                "job_retry_scheduled",
                extra={"stage": "worker", "status": "retry", "error_code": code[:80]},
            )
            return True
        fresh.state = JobState.FAILED.value
        fresh.finished_at = _now()
        fresh.lease_owner = None
        fresh.lease_expires_at = None
        fresh.last_error = code[:200]
        if kind == "review.requested" and payload.get("run_id"):
            await _mark_run_failed(
                session,
                workspace_id=workspace_id,
                run_id=uuid.UUID(str(payload["run_id"])),
                error_code=code,
                message=(
                    "Review failed after retries." if retryable else "Review failed with a terminal error."
                ),
            )
        if kind == "publication.requested" and payload.get("publication_id"):
            publication_id = uuid.UUID(str(payload["publication_id"]))
            publication = await session.scalar(
                select(models.ReviewPublication).where(
                    models.ReviewPublication.id == publication_id,
                    models.ReviewPublication.workspace_id == workspace_id,
                )
            )
            if publication is not None and publication.state == PublicationState.PUBLISHING.value:
                publication.state = PublicationState.UNKNOWN.value
                publication.error_code = "worker_error_after_claim"
                publication.error_message_safe = "Worker failed after claiming publication; operator review required."
        await session.commit()
        WORKER_JOBS.labels(queue, "failed").inc()
        logger.warning(
            "job_failed",
            extra={"stage": "worker", "status": "failed", "error_code": code[:80]},
        )
        return True
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass
        ACTIVE_JOBS.dec()

    await session.rollback()
    await _finish_job(
        session,
        job_id,
        workspace_id,
        state=JobState.SUCCEEDED.value,
        last_error=None,
    )
    WORKER_JOBS.labels(queue, "succeeded").inc()
    return True


async def _finish_job(
    session: AsyncSession,
    job_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    state: str,
    last_error: str | None,
) -> None:
    await session.execute(
        update(models.Job)
        .where(models.Job.id == job_id, models.Job.workspace_id == workspace_id)
        .values(
            state=state,
            last_error=last_error,
            finished_at=_now(),
            lease_owner=None,
            lease_expires_at=None,
            updated_at=_now(),
        )
    )
    await session.commit()


async def _heartbeat_loop(
    session: AsyncSession,
    job_id: uuid.UUID,
    payload: dict[str, Any],
    settings: Settings,
    worker_id: str,
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    try:
        engine = session.bind
        if engine is None:
            return
        factory = async_sessionmaker(engine, expire_on_commit=False)
        interval = max(1.0, settings.job_lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                async with factory() as beat:
                    now = _now()
                    lease = now + timedelta(seconds=settings.job_lease_seconds)
                    await beat.execute(
                        update(models.Job)
                        .where(
                            models.Job.id == job_id,
                            models.Job.state == JobState.RUNNING.value,
                            models.Job.lease_owner == worker_id,
                        )
                        .values(heartbeat_at=now, lease_expires_at=lease)
                    )
                    run_id = payload.get("run_id")
                    if run_id:
                        await beat.execute(
                            update(models.ReviewRun)
                            .where(
                                models.ReviewRun.id == uuid.UUID(str(run_id)),
                                models.ReviewRun.worker_owner == worker_id,
                            )
                            .values(heartbeat_at=now, lease_expires_at=lease)
                        )
                    await beat.commit()
            except Exception:
                continue
    except asyncio.CancelledError:
        return
