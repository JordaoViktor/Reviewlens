from __future__ import annotations

import hmac
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from reviewlens.aiops.alerts import AlertPayloadError, ingest_alertmanager_payload
from reviewlens.aiops.service import (
    analyze_incident,
    decide_hypothesis,
    incident_detail,
    list_incidents,
)
from reviewlens.api.deps import PrincipalDep, ReviewerDep, SessionDep, SettingsDep
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import (
    AIOpsAlertIngestResponse,
    AIOpsAnalyzeRequest,
    AIOpsHypothesisDecisionRequest,
    AIOpsIncidentDetail,
    AIOpsIncidentListResponse,
)
from reviewlens.infrastructure import models

router = APIRouter(prefix="/api/v1/aiops", tags=["aiops"])
webhook_router = APIRouter(tags=["aiops"])


def _verify_aiops_token(request: Request, settings: Any) -> None:
    expected = settings.aiops_webhook_token.strip()
    if not expected:
        if settings.app_env not in {"local", "development", "test"}:
            raise APIError(503, "webhook_not_configured", "AIOPS_WEBHOOK_TOKEN is required.")
        return
    supplied = request.headers.get("x-aiops-token", "").strip()
    authorization = request.headers.get("authorization", "")
    if not supplied and authorization.lower().startswith("bearer "):
        supplied = authorization.split(" ", 1)[1].strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise APIError(401, "unauthorized", "Invalid AIOps webhook token.")


@webhook_router.post("/webhooks/alertmanager", response_model=AIOpsAlertIngestResponse)
async def alertmanager_webhook(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    _verify_aiops_token(request, settings)
    try:
        payload = await request.json()
    except Exception as exc:
        raise APIError(400, "invalid_alert_payload", "Request body must be valid JSON.") from exc
    workspace = await session.scalar(
        select(models.Workspace).where(models.Workspace.slug == settings.aiops_workspace_slug)
    )
    if workspace is None:
        raise APIError(404, "workspace_not_found", "Configured AIOps workspace does not exist.")
    try:
        result = await ingest_alertmanager_payload(
            session, payload=payload, workspace_id=workspace.id
        )
    except AlertPayloadError as exc:
        raise APIError(
            400,
            "invalid_alert_payload",
            "Alertmanager payload failed validation.",
            details={"reason": str(exc)[:80]},
        ) from exc
    await session.commit()
    return result


@router.get("/incidents", response_model=AIOpsIncidentListResponse)
async def get_incidents(
    session: SessionDep,
    principal: PrincipalDep,
    status: str | None = Query(default=None),
    service: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    if status and status not in {"open", "resolved"}:
        raise APIError(400, "validation_error", "status must be open or resolved.")
    items = await list_incidents(
        session,
        workspace_id=principal.workspace_id,
        status=status,
        service=service[:120] if service else None,
        limit=limit,
    )
    return {"items": items}


@router.get("/incidents/{incident_id}", response_model=AIOpsIncidentDetail)
async def get_incident(
    incident_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    return await incident_detail(session, workspace_id=principal.workspace_id, incident_id=incident_id)


@router.post("/incidents/{incident_id}/analyze", response_model=AIOpsIncidentDetail)
async def analyze_incident_route(
    incident_id: uuid.UUID,
    body: AIOpsAnalyzeRequest,
    session: SessionDep,
    principal: ReviewerDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    return await analyze_incident(
        session,
        settings=settings,
        workspace_id=principal.workspace_id,
        incident_id=incident_id,
        window_minutes=body.window_minutes,
        use_ai=body.use_ai,
        actor_id=principal.user_id,
    )


@router.get(
    "/incidents/{incident_id}/hypotheses/{hypothesis_id}/suggestion.md",
    response_class=PlainTextResponse,
)
async def get_hypothesis_suggestion(
    incident_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
) -> PlainTextResponse:
    await incident_detail(session, workspace_id=principal.workspace_id, incident_id=incident_id)
    hypothesis = await session.scalar(
        select(models.IncidentHypothesis).where(
            models.IncidentHypothesis.id == hypothesis_id,
            models.IncidentHypothesis.incident_id == incident_id,
            models.IncidentHypothesis.workspace_id == principal.workspace_id,
        )
    )
    if hypothesis is None or not hypothesis.change_suggestion_markdown:
        raise APIError(404, "not_found", "No low-risk markdown suggestion for this hypothesis.")
    return PlainTextResponse(
        hypothesis.change_suggestion_markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="reviewlens-suggestion-{hypothesis.id}.md"'
        },
    )


@router.post(
    "/incidents/{incident_id}/hypotheses/{hypothesis_id}/decision",
    response_model=AIOpsIncidentDetail,
)
async def decide_hypothesis_route(
    incident_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    body: AIOpsHypothesisDecisionRequest,
    session: SessionDep,
    principal: ReviewerDep,
) -> dict[str, Any]:
    return await decide_hypothesis(
        session,
        workspace_id=principal.workspace_id,
        incident_id=incident_id,
        hypothesis_id=hypothesis_id,
        decision=body.decision,
        reason=body.reason,
        actor_id=principal.user_id,
    )
