from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from celery import Celery
from sqlalchemy import update

from reviewlens.application.orchestrator import process_review_job
from reviewlens.config import get_settings
from reviewlens.errors import ReviewLensError
from reviewlens.infrastructure import models
from reviewlens.infrastructure.db import Database
from reviewlens.infrastructure.github import load_github_client
from reviewlens.publishing.service import process_publication_job

logger = logging.getLogger(__name__)


def make_celery(broker_url: str) -> Celery:
    app = Celery("reviewlens", broker=broker_url, backend=None)
    app.conf.update(
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_reject_on_worker_lost=True,
        broker_connection_retry_on_startup=True,
        task_default_queue="review",
        task_serializer="json",
        accept_content=["json"],
    )
    return app


celery_app = make_celery(get_settings().redis_url)


def send_task(kind: str, payload: dict[str, Any], *, queue: str) -> None:
    mapping = {
        "review.requested": "reviewlens.run_review",
        "publication.requested": "reviewlens.run_publication",
    }
    task_name = mapping.get(kind)
    if task_name is None:
        raise ValueError(f"unsupported outbox event kind: {kind}")
    celery_app.send_task(task_name, args=[payload], queue=queue)


async def _clear_run_lease(settings: Any, payload: dict[str, Any]) -> None:
    run_id = payload.get("run_id")
    workspace_id = payload.get("workspace_id")
    if not run_id or not workspace_id:
        return
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            await session.execute(
                update(models.ReviewRun)
                .where(
                    models.ReviewRun.id == uuid.UUID(str(run_id)),
                    models.ReviewRun.workspace_id == uuid.UUID(str(workspace_id)),
                    models.ReviewRun.status.in_(["queued", "fetching", "scanning", "ai_review", "validating"]),
                )
                .values(worker_owner=None, lease_expires_at=None)
            )
            await session.commit()
    finally:
        await db.dispose()


async def _run_review_async(payload: dict[str, Any]) -> None:
    settings = get_settings()
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            await process_review_job(
                session,
                settings=settings,
                payload=payload,
                worker_id=f"celery-{uuid.uuid4().hex[:8]}",
                github_client=load_github_client(settings) if settings.github_enabled else None,
            )
    except ReviewLensError:
        await _clear_run_lease(settings, payload)
        raise
    finally:
        await db.dispose()


async def _run_publication_async(payload: dict[str, Any]) -> None:
    settings = get_settings()
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            await process_publication_job(
                session,
                settings=settings,
                payload=payload,
                worker_id=f"celery-pub-{uuid.uuid4().hex[:8]}",
                github_client=load_github_client(settings) if settings.github_enabled else None,
            )
    finally:
        await db.dispose()


@celery_app.task(  # type: ignore[untyped-decorator]
    name="reviewlens.run_review",
    bind=True,
    max_retries=3,
    acks_late=True,
)
def run_review_task(self: Any, payload: dict[str, Any]) -> str:
    try:
        asyncio.run(_run_review_async(payload))
        return "ok"
    except ReviewLensError as exc:
        if not exc.retryable:
            raise
        raise self.retry(exc=exc, countdown=min(30, 2 * (self.request.retries + 1))) from exc


@celery_app.task(  # type: ignore[untyped-decorator]
    name="reviewlens.run_publication",
    bind=True,
    max_retries=3,
    acks_late=True,
)
def run_publication_task(self: Any, payload: dict[str, Any]) -> str:
    try:
        asyncio.run(_run_publication_async(payload))
        return "ok"
    except ReviewLensError as exc:
        if not exc.retryable:
            raise
        raise self.retry(exc=exc, countdown=min(30, 2 * (self.request.retries + 1))) from exc
