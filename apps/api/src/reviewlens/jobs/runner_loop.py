from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Any

from reviewlens.config import Settings
from reviewlens.infrastructure.db import Database
from reviewlens.infrastructure.telemetry import start_worker_metrics, traced_span
from reviewlens.jobs.queue import dispatch_outbox_batch, update_queue_metrics
from reviewlens.jobs.reconciler import reconcile_once
from reviewlens.jobs.worker import process_next_job

logger = logging.getLogger(__name__)


def make_worker_id(prefix: str = "worker") -> str:
    return f"{prefix}-{socket.gethostname()}-{os.getpid()}-{id(asyncio)}"


async def drain_queue(
    settings: Settings,
    *,
    queue: str = "review",
    worker_id: str | None = None,
    max_jobs: int = 100,
    github_client: Any = None,
    provider: Any = None,
) -> int:
    db = Database(settings)
    owner = worker_id or make_worker_id(queue)
    processed = 0
    try:
        while processed < max_jobs:
            async with db.session_factory() as session:
                try:
                    await update_queue_metrics(session)
                except Exception:
                    pass
                did = await process_next_job(
                    session,
                    settings=settings,
                    worker_id=owner,
                    queue=queue,
                    github_client=github_client,
                    provider=provider,
                )
            if not did:
                break
            processed += 1
        return processed
    finally:
        await db.dispose()


async def dispatch_pending(settings: Settings, *, batch_size: int = 20) -> int:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            count = await dispatch_outbox_batch(session, settings, batch_size=batch_size)
            await session.commit()
            return count
    finally:
        await db.dispose()


async def worker_loop(
    settings: Settings,
    *,
    queue: str,
    stop_event: asyncio.Event | None = None,
    poll_interval: float = 0.5,
) -> None:
    db = Database(settings)
    owner = make_worker_id(queue)
    stop = stop_event or asyncio.Event()
    try:
        while not stop.is_set():
            async with db.session_factory() as session:
                try:
                    await update_queue_metrics(session)
                except Exception:
                    pass
                did = await process_next_job(
                    session,
                    settings=settings,
                    worker_id=owner,
                    queue=queue,
                )
            if not did:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_interval)
                except TimeoutError:
                    pass
    finally:
        await db.dispose()


async def dispatcher_loop(
    settings: Settings,
    *,
    stop_event: asyncio.Event | None = None,
    poll_interval: float = 0.3,
    reconcile_interval: float = 30.0,
) -> None:
    db = Database(settings)
    stop = stop_event or asyncio.Event()
    last_reconcile = 0.0
    try:
        while not stop.is_set():
            loop_started = asyncio.get_running_loop().time()
            async with db.session_factory() as session:
                with traced_span("outbox.dispatch"):
                    count = await dispatch_outbox_batch(session, settings)
                try:
                    await update_queue_metrics(session)
                except Exception:
                    pass
                await session.commit()
                if loop_started - last_reconcile >= reconcile_interval:
                    last_reconcile = loop_started
                    try:
                        await reconcile_once(session, settings)
                    except Exception as exc:
                        logger.warning(
                            "reconcile_failed",
                            extra={"stage": "reconcile", "status": "failed", "error_code": type(exc).__name__},
                        )
            if count == 0:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_interval)
                except TimeoutError:
                    pass
    finally:
        await db.dispose()


async def worker_main(settings: Settings, *, queue: str = "all", once: bool = False) -> int:
    if not once:
        start_worker_metrics(settings.worker_metrics_port)
    if once:
        processed = 0
        if queue in {"review", "all"}:
            processed += await drain_queue(settings, queue="review", max_jobs=1)
        if queue in {"publishing", "all"}:
            processed += await drain_queue(settings, queue="publishing", max_jobs=1)
        return processed
    tasks = []
    if queue in {"review", "all"}:
        tasks.append(asyncio.create_task(worker_loop(settings, queue="review")))
    if queue in {"publishing", "all"}:
        tasks.append(asyncio.create_task(worker_loop(settings, queue="publishing")))
    if queue == "dispatcher":
        tasks = [asyncio.create_task(dispatcher_loop(settings))]
    if not tasks:
        raise SystemExit(f"unknown queue: {queue}")
    await asyncio.gather(*tasks)
    return 0
