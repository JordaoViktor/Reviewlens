from __future__ import annotations

import logging
import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.config import Settings
from reviewlens.domain.enums import JobState
from reviewlens.infrastructure import models
from reviewlens.infrastructure.telemetry import (
    OUTBOX_LAG,
    OUTBOX_RETRIES,
    QUEUE_DEPTH,
    QUEUE_OLDEST_AGE,
    with_trace_context,
)

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def backoff_seconds(attempt: int, *, jitter: float | None = None) -> float:
    base = min(300.0, 0.5 * (2 ** max(0, attempt - 1)))
    jitter_value: float = (
        float(random.uniform(0, min(1.0, base * 0.25))) if jitter is None else jitter
    )
    return float(base + jitter_value)


def queue_for_event(event: models.OutboxEvent) -> str:
    queue = event.payload.get("queue")
    if isinstance(queue, str) and queue in {"review", "publishing"}:
        return queue
    return "publishing" if event.event_type == "publication.requested" else "review"


async def enqueue_event(session: AsyncSession, settings: Settings, event: models.OutboxEvent) -> bool:
    """Hand an outbox event to the durable queue (Postgres broker or Celery)."""
    queue = queue_for_event(event)
    message_id = f"outbox:{event.id}"
    existing = await session.scalar(
        select(models.Job.id).where(models.Job.message_id == message_id)
    )
    if existing is not None:
        event.dispatched_at = _now()
        event.attempts = (event.attempts or 0) + 1
        return True

    if settings.broker_mode == "celery":
        from reviewlens.jobs.celery_app import send_task

        send_task(event.event_type, event.payload, queue=queue)
        event.dispatched_at = _now()
        event.attempts = (event.attempts or 0) + 1
        lag = max(0.0, (_now() - event.created_at).total_seconds())
        OUTBOX_LAG.observe(lag)
        return True

    job_payload = dict(event.payload)
    if not job_payload.get("traceparent"):
        job_payload = with_trace_context(job_payload)
    session.add(
        models.Job(
            workspace_id=event.workspace_id,
            queue=queue,
            kind=event.event_type,
            message_id=message_id,
            payload=job_payload,
            state=JobState.QUEUED.value,
            attempts=0,
            max_attempts=settings.job_max_attempts,
            available_at=_now(),
        )
    )
    event.dispatched_at = _now()
    event.attempts = (event.attempts or 0) + 1
    lag = max(0.0, (_now() - event.created_at).total_seconds())
    OUTBOX_LAG.observe(lag)
    return True


async def dispatch_outbox_batch(
    session: AsyncSession, settings: Settings, *, batch_size: int = 20
) -> int:
    now = _now()
    events = list(
        (
            await session.execute(
                select(models.OutboxEvent)
                .where(
                    models.OutboxEvent.dispatched_at.is_(None),
                    models.OutboxEvent.next_attempt_at <= now,
                )
                .order_by(models.OutboxEvent.created_at.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    dispatched = 0
    for event in events:
        try:
            await enqueue_event(session, settings, event)
            dispatched += 1
        except Exception as exc:
            event.attempts = (event.attempts or 0) + 1
            event.last_error = type(exc).__name__[:200]
            if event.attempts >= settings.outbox_max_attempts:
                event.next_attempt_at = now + timedelta(days=3650)
                event.last_error = "max_attempts_exceeded"
            else:
                event.next_attempt_at = now + timedelta(seconds=backoff_seconds(event.attempts))
            OUTBOX_RETRIES.labels("retry" if event.attempts < settings.outbox_max_attempts else "exhausted").inc()
            logger.warning(
                "outbox_dispatch_failed",
                extra={
                    "stage": "outbox",
                    "status": "retry",
                    "error_code": type(exc).__name__,
                },
            )
    return dispatched


async def update_queue_metrics(session: AsyncSession) -> None:
    """Publish bounded queue depth/oldest-age gauges for worker and dispatcher loops."""
    now = _now()
    rows = (
        await session.execute(
            select(
                models.Job.queue,
                func.count(models.Job.id),
                func.min(models.Job.available_at),
            )
            .where(models.Job.state == JobState.QUEUED.value)
            .group_by(models.Job.queue)
        )
    ).all()
    seen: set[str] = set()
    for queue, count, oldest in rows:
        queue_name = str(queue)[:30]
        seen.add(queue_name)
        QUEUE_DEPTH.labels(queue_name).set(int(count or 0))
        age = 0.0
        if oldest is not None:
            age = max(0.0, (now - oldest).total_seconds())
        QUEUE_OLDEST_AGE.labels(queue_name).set(age)
    for queue_name in ("review", "publishing"):
        if queue_name not in seen:
            QUEUE_DEPTH.labels(queue_name).set(0)
            QUEUE_OLDEST_AGE.labels(queue_name).set(0)


__all__ = [
    "backoff_seconds",
    "dispatch_outbox_batch",
    "enqueue_event",
    "queue_for_event",
    "update_queue_metrics",
]


__all__ = [
    "backoff_seconds",
    "dispatch_outbox_batch",
    "enqueue_event",
    "queue_for_event",
]
