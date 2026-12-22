from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy import select

from reviewlens import __version__
from reviewlens.api.deps import PrincipalDep, SessionDep, SettingsDep
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import (
    AnalyticsOverview,
    EvaluationListResponse,
    HealthResponse,
)
from reviewlens.application.analytics import build_analytics_overview
from reviewlens.infrastructure import models
from reviewlens.infrastructure.telemetry import metrics_payload

router = APIRouter(tags=["operations"])


@router.get("/healthz", response_model=HealthResponse)
async def healthz() -> dict[str, Any]:
    return {"status": "ok", "version": __version__, "dependencies": None}


@router.get("/readyz", response_model=HealthResponse)
async def readyz(session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    from sqlalchemy import text

    database_ok = True
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        database_ok = False
    scanner_availability: dict[str, bool] = {}
    try:
        from reviewlens.scanners.external import (
            BanditAdapter,
            EslintAdapter,
            GitleaksAdapter,
            RuffAdapter,
            SemgrepAdapter,
        )

        adapters: list[Any] = [
            RuffAdapter(),
            BanditAdapter(),
            SemgrepAdapter(),
            EslintAdapter(),
            GitleaksAdapter(),
        ]
        scanner_availability = {a.name: a.is_available() for a in adapters}
    except Exception:
        scanner_availability = {}
    dependencies = {
        "database": "ok" if database_ok else "unavailable",
        "broker_mode": settings.broker_mode,
        "queue_backend": "postgres"
        if settings.broker_mode == "postgres"
        else "celery_redis",
        "scanners": {
            "builtin": {"python_ast": True, "js_basic": True, "secrets_builtin": True},
            "external": scanner_availability,
            "degraded": not all(scanner_availability.values()),
        },
        "llm": {
            "provider": settings.llm_provider,
            "model": settings.ollama_model if settings.llm_provider == "ollama" else "fake-deterministic-v1",
            "degraded": False,
            "note": "LLM health is reported through review coverage and analytics.",
        },
        "github": {
            "mode": settings.github_mode,
            "enabled": settings.github_enabled,
            "publishing_enabled": settings.publishing_enabled,
            "read_only": settings.github_enabled and not settings.publishing_enabled,
            "allowlist_configured": bool(settings.github_allowed_repositories),
            "allowlisted_repositories": sorted(settings.github_allowed_repositories),
        },
    }
    if not database_ok:
        raise APIError(
            503,
            "not_ready",
            "Database is not reachable.",
            details=dependencies,
        )
    return {"status": "ok", "version": __version__, "dependencies": dependencies}


@router.get("/metrics")
async def metrics(request: Request, settings: SettingsDep) -> Response:
    if settings.metrics_token:
        authorization = request.headers.get("authorization", "")
        expected = f"Bearer {settings.metrics_token}"
        if not hmac.compare_digest(authorization, expected):
            raise APIError(401, "unauthorized", "Metrics token required.")
    return Response(metrics_payload(), media_type=CONTENT_TYPE_LATEST)


@router.get("/api/v1/analytics/overview", response_model=AnalyticsOverview)
async def analytics_overview(
    session: SessionDep, settings: SettingsDep, principal: PrincipalDep
) -> dict[str, Any]:
    return await build_analytics_overview(
        session, workspace_id=principal.workspace_id, settings=settings
    )


@router.get("/api/v1/evaluations", response_model=EvaluationListResponse)
async def list_evaluations(
    session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    rows = list(
        (
            await session.execute(
                select(models.EvaluationRun)
                .where(
                    (models.EvaluationRun.workspace_id == principal.workspace_id)
                    | (models.EvaluationRun.workspace_id.is_(None))
                )
                .order_by(models.EvaluationRun.created_at.desc())
                .limit(100)
            )
        ).scalars()
    )
    return {
        "items": [
            {
                "id": row.id,
                "dataset_version": row.dataset_version,
                "fixture_set_digest": row.fixture_set_digest,
                "model_provider": row.model_provider,
                "model_name": row.model_name,
                "config": row.config or {},
                "metrics": row.metrics or {},
                "status": row.status,
                "created_at": row.created_at,
                "synthetic": True,
            }
            for row in rows
        ]
    }
