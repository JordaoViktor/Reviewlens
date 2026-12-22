from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from reviewlens import __version__
from reviewlens.api.errors import install_exception_handlers
from reviewlens.api.middleware import (
    BodyLimitMiddleware,
    CsrfMiddleware,
    RequestContextMiddleware,
)
from reviewlens.api.routes_aiops import router as aiops_router
from reviewlens.api.routes_aiops import webhook_router as aiops_webhook_router
from reviewlens.api.routes_auth import router as auth_router
from reviewlens.api.routes_evaluations import router as evaluations_router
from reviewlens.api.routes_github import router as github_router
from reviewlens.api.routes_misc import router as misc_router
from reviewlens.api.routes_publications import router as publications_router
from reviewlens.api.routes_repositories import router as repositories_router
from reviewlens.api.routes_reviews import router as reviews_router
from reviewlens.api.routes_webhooks import router as webhooks_router
from reviewlens.config import Settings, get_settings
from reviewlens.infrastructure.db import Database, get_db, set_db
from reviewlens.infrastructure.logging_conf import configure_logging
from reviewlens.infrastructure.telemetry import (
    ObservabilityMiddleware,
    setup_telemetry,
    shutdown_telemetry,
)
from reviewlens.jobs.runner_loop import dispatcher_loop, worker_loop

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or get_settings()
    if active_settings.app_env != "test":
        configure_logging(active_settings.log_level, file_path=active_settings.log_file_path)
    setup_telemetry(active_settings)
    existing = get_db() if False else None
    del existing
    database = Database(active_settings)
    set_db(database)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> Any:
        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[Any]] = []
        if active_settings.embedded_worker:
            tasks.append(
                asyncio.create_task(dispatcher_loop(active_settings, stop_event=stop_event))
            )
            tasks.append(
                asyncio.create_task(
                    worker_loop(active_settings, queue="review", stop_event=stop_event)
                )
            )
            tasks.append(
                asyncio.create_task(
                    worker_loop(active_settings, queue="publishing", stop_event=stop_event)
                )
            )
            app.state.embedded_tasks = tasks
            logger.info("embedded_worker_started", extra={"stage": "startup", "status": "ok"})
        try:
            yield
        finally:
            if tasks:
                stop_event.set()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            await database.dispose()
            shutdown_telemetry()

    app = FastAPI(
        title="ReviewLens API",
        version=__version__,
        description="Local-first, evidence-grounded AI code review platform.",
        docs_url="/docs",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.db = database
    install_exception_handlers(app)

    app.add_middleware(ObservabilityMiddleware)
    app.add_middleware(BodyLimitMiddleware, settings=active_settings)
    app.add_middleware(CsrfMiddleware, settings=active_settings)
    app.add_middleware(RequestContextMiddleware, settings=active_settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-CSRF-Token",
            "Idempotency-Key",
            "X-Request-ID",
            "Authorization",
        ],
        expose_headers=["X-Request-ID"],
    )

    app.include_router(aiops_router)
    app.include_router(aiops_webhook_router)
    app.include_router(auth_router)
    app.include_router(evaluations_router)
    app.include_router(github_router)
    app.include_router(repositories_router)
    app.include_router(reviews_router)
    app.include_router(publications_router)
    app.include_router(misc_router)
    app.include_router(webhooks_router)
    return app


app = create_app()
