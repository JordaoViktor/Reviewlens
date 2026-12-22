from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.aiops.graph import run_aiops_analysis
from reviewlens.aiops.telemetry import LocalTelemetryProvider, TelemetryWindowError, validate_window
from reviewlens.api.errors import APIError
from reviewlens.application.services import add_audit
from reviewlens.config import Settings
from reviewlens.infrastructure import models


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


async def get_incident_or_404(
    session: AsyncSession, *, workspace_id: uuid.UUID, incident_id: uuid.UUID
) -> models.Incident:
    incident = await session.scalar(
        select(models.Incident).where(
            models.Incident.id == incident_id,
            models.Incident.workspace_id == workspace_id,
        )
    )
    if incident is None:
        raise APIError(404, "not_found", "Incident not found.")
    return incident


async def analyze_incident(
    session: AsyncSession,
    *,
    settings: Settings,
    workspace_id: uuid.UUID,
    incident_id: uuid.UUID,
    window_minutes: int = 30,
    use_ai: bool = True,
    actor_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    incident = await get_incident_or_404(
        session, workspace_id=workspace_id, incident_id=incident_id
    )
    max_window = settings.aiops_window_max_minutes
    if window_minutes < 1 or window_minutes > max_window:
        raise APIError(
            400,
            "validation_error",
            f"window_minutes must be between 1 and {max_window}.",
        )
    until = datetime.now(UTC)
    since = until - timedelta(minutes=window_minutes)
    try:
        since, until = validate_window(since, until, max_minutes=max_window)
    except TelemetryWindowError as exc:
        raise APIError(400, "validation_error", str(exc)) from exc
    provider = LocalTelemetryProvider(settings, session)
    result = await run_aiops_analysis(
        settings=settings,
        incident={
            "id": str(incident.id),
            "service": incident.service,
            "severity": incident.severity,
            "title": incident.title,
            "labels": incident.labels,
        },
        since=since,
        until=until,
        provider=provider,
        ai_requested=use_ai,
    )

    for item in result.get("evidence", []):
        evidence_key = str(item.get("evidence_id"))[:80]
        existing = await session.scalar(
            select(models.IncidentEvidence).where(
                models.IncidentEvidence.incident_id == incident.id,
                models.IncidentEvidence.evidence_key == evidence_key,
            )
        )
        values = {
            "kind": str(item.get("kind", "other"))[:30],
            "source": str(item.get("source", "unknown"))[:80],
            "query": str(item.get("query", ""))[:2000],
            "status": str(item.get("status", "missing"))[:20],
            "missing_reason": str(item.get("missing_reason", ""))[:120],
            "observed_start": _parse_dt(item.get("window_start")),
            "observed_end": _parse_dt(item.get("window_end")),
            "payload": item.get("payload", {}) if isinstance(item.get("payload"), dict) else {},
            "digest": str(item.get("digest", ""))[:64],
        }
        if existing is None:
            session.add(
                models.IncidentEvidence(
                    incident_id=incident.id,
                    workspace_id=workspace_id,
                    evidence_key=evidence_key,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(existing, key, value)

    await session.execute(
        delete(models.IncidentHypothesis).where(
            models.IncidentHypothesis.incident_id == incident.id,
            models.IncidentHypothesis.workspace_id == workspace_id,
            models.IncidentHypothesis.status == "proposed",
        )
    )
    for hypothesis in result.get("hypotheses", []):
        session.add(
            models.IncidentHypothesis(
                incident_id=incident.id,
                workspace_id=workspace_id,
                title=str(hypothesis.get("title", ""))[:240],
                summary=str(hypothesis.get("summary", ""))[:4000],
                service=str(hypothesis.get("service", incident.service))[:120],
                category=str(hypothesis.get("category", "other"))[:60],
                confidence=str(hypothesis.get("confidence", "medium"))[:20],
                evidence_ids=list(hypothesis.get("evidence_ids", []))[:10],
                generator=str(hypothesis.get("generator", "deterministic_baseline"))[:80],
                model=str(hypothesis.get("model", ""))[:120],
                prompt_version=str(hypothesis.get("prompt_version", ""))[:60],
                status="proposed",
                risk_level=str(hypothesis.get("risk_level", "unknown"))[:20],
                change_suggestion_markdown=str(hypothesis.get("change_suggestion_markdown", ""))[:20000],
                suggestion_status=str(hypothesis.get("suggestion_status", "not_generated"))[:30],
                validation_status="valid",
                validation_errors=[],
                decision_reason="",
                window_start=_parse_dt(hypothesis.get("window_start")),
                window_end=_parse_dt(hypothesis.get("window_end")),
            )
        )
    analysis_meta = {
        "last_analyzed_at": datetime.now(UTC).isoformat(),
        "window_start": result["window_start"],
        "window_end": result["window_end"],
        "ai_status": result["ai_status"],
        "ai_reason": result["ai_reason"],
        "telemetry_status": result["telemetry_status"],
        "provider": result["provider"],
        "anomalies_count": len(result.get("anomalies", [])),
        "hypotheses_count": len(result.get("hypotheses", [])),
        "rejected_count": int(result.get("rejected_count", 0) or 0),
        "validation_errors": list(result.get("validation_errors", []))[:20],
        "limitations": list(result.get("limitations", []))[:10],
        "elapsed_ms": int(result.get("elapsed_ms", 0) or 0),
    }
    incident.analysis_meta = analysis_meta
    incident.updated_at = datetime.now(UTC)
    add_audit(
        session,
        workspace_id=workspace_id,
        action="aiops.incident.analyzed",
        actor_id=actor_id,
        target_type="incident",
        target_id=str(incident.id),
        metadata={
            "window_start": analysis_meta["window_start"],
            "window_end": analysis_meta["window_end"],
            "ai_status": analysis_meta["ai_status"],
            "telemetry_status": analysis_meta["telemetry_status"],
            "anomalies": analysis_meta["anomalies_count"],
            "hypotheses": analysis_meta["hypotheses_count"],
            "rejected": analysis_meta["rejected_count"],
        },
    )
    await session.commit()
    return await incident_detail(session, workspace_id=workspace_id, incident_id=incident_id)


async def decide_hypothesis(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    incident_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    decision: str,
    reason: str,
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    await get_incident_or_404(session, workspace_id=workspace_id, incident_id=incident_id)
    hypothesis = await session.scalar(
        select(models.IncidentHypothesis).where(
            models.IncidentHypothesis.id == hypothesis_id,
            models.IncidentHypothesis.incident_id == incident_id,
            models.IncidentHypothesis.workspace_id == workspace_id,
        )
    )
    if hypothesis is None:
        raise APIError(404, "not_found", "Hypothesis not found.")
    if decision not in {"approve", "dismiss"}:
        raise APIError(400, "validation_error", "Invalid decision.")
    if decision == "dismiss" and len(reason.strip()) < 3:
        raise APIError(400, "validation_error", "A reason is required to dismiss a hypothesis.")
    if hypothesis.status in {"approved", "dismissed"}:
        raise APIError(409, "already_decided", "Hypothesis already decided.")
    hypothesis.status = "approved" if decision == "approve" else "dismissed"
    hypothesis.decided_by = actor_id
    hypothesis.decided_at = datetime.now(UTC)
    hypothesis.decision_reason = reason.strip()[:500]
    add_audit(
        session,
        workspace_id=workspace_id,
        action="aiops.hypothesis.approved" if decision == "approve" else "aiops.hypothesis.dismissed",
        actor_id=actor_id,
        target_type="incident_hypothesis",
        target_id=str(hypothesis.id),
        metadata={
            "incident_id": str(incident_id),
            "category": hypothesis.category,
            "generator": hypothesis.generator,
            "evidence_count": len(hypothesis.evidence_ids or []),
            "reason": reason.strip()[:200],
            "remediation_executed": False,
        },
    )
    await session.commit()
    return await incident_detail(session, workspace_id=workspace_id, incident_id=incident_id)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


async def list_incidents(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    status: str | None = None,
    service: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    query = select(models.Incident).where(models.Incident.workspace_id == workspace_id)
    if status:
        query = query.where(models.Incident.status == status)
    if service:
        query = query.where(models.Incident.service == service)
    rows = list(
        (
            await session.execute(
                query.order_by(models.Incident.last_seen_at.desc()).limit(max(1, min(limit, 100)))
            )
        ).scalars()
    )
    return [
        {
            "id": row.id,
            "title": row.title,
            "service": row.service,
            "severity": row.severity,
            "status": row.status,
            "dedupe_key": row.dedupe_key,
            "alert_count": row.alert_count,
            "first_seen_at": row.first_seen_at,
            "last_seen_at": row.last_seen_at,
            "resolved_at": row.resolved_at,
            "analysis_meta": row.analysis_meta or {},
            "created_at": row.created_at,
        }
        for row in rows
    ]


async def incident_detail(
    session: AsyncSession, *, workspace_id: uuid.UUID, incident_id: uuid.UUID
) -> dict[str, Any]:
    incident = await get_incident_or_404(
        session, workspace_id=workspace_id, incident_id=incident_id
    )
    alerts = list(
        (
            await session.execute(
                select(models.IncidentAlert)
                .where(models.IncidentAlert.incident_id == incident.id)
                .order_by(models.IncidentAlert.last_received_at.desc())
            )
        ).scalars()
    )
    evidence = list(
        (
            await session.execute(
                select(models.IncidentEvidence)
                .where(models.IncidentEvidence.incident_id == incident.id)
                .order_by(models.IncidentEvidence.kind.asc(), models.IncidentEvidence.evidence_key.asc())
            )
        ).scalars()
    )
    hypotheses = list(
        (
            await session.execute(
                select(models.IncidentHypothesis)
                .where(models.IncidentHypothesis.incident_id == incident.id)
                .order_by(models.IncidentHypothesis.created_at.desc())
            )
        ).scalars()
    )
    statuses = {item.status for item in hypotheses}
    if "approved" in statuses:
        approval_state = "approved"
    elif hypotheses and statuses <= {"dismissed"}:
        approval_state = "dismissed"
    elif hypotheses:
        approval_state = "pending_operator_review"
    else:
        approval_state = "not_analyzed"
    return {
        "id": incident.id,
        "title": incident.title,
        "service": incident.service,
        "severity": incident.severity,
        "status": incident.status,
        "dedupe_key": incident.dedupe_key,
        "alert_count": incident.alert_count,
        "first_seen_at": incident.first_seen_at,
        "last_seen_at": incident.last_seen_at,
        "resolved_at": incident.resolved_at,
        "labels": incident.labels or {},
        "annotations": incident.annotations or {},
        "analysis_meta": incident.analysis_meta or {},
        "approval_state": approval_state,
        "alerts": [
            {
                "id": item.id,
                "source": item.source,
                "fingerprint": item.fingerprint,
                "alertname": item.alertname,
                "service": item.service,
                "severity": item.severity,
                "status": item.status,
                "starts_at": item.starts_at,
                "ends_at": item.ends_at,
                "labels": item.labels or {},
                "annotations": item.annotations or {},
                "raw_digest": item.raw_digest,
                "conflict_count": item.conflict_count,
                "first_received_at": item.first_received_at,
                "last_received_at": item.last_received_at,
            }
            for item in alerts
        ],
        "evidence": [
            {
                "evidence_id": item.evidence_key,
                "kind": item.kind,
                "source": item.source,
                "query": item.query,
                "status": item.status,
                "missing_reason": item.missing_reason,
                "window_start": _iso(item.observed_start),
                "window_end": _iso(item.observed_end),
                "payload": item.payload or {},
                "digest": item.digest,
                "created_at": item.created_at,
            }
            for item in evidence
        ],
        "hypotheses": [
            {
                "id": item.id,
                "title": item.title,
                "summary": item.summary,
                "service": item.service,
                "category": item.category,
                "confidence": item.confidence,
                "evidence_ids": item.evidence_ids or [],
                "generator": item.generator,
                "model": item.model,
                "prompt_version": item.prompt_version,
                "status": item.status,
                "risk_level": item.risk_level,
                "change_suggestion_markdown": item.change_suggestion_markdown,
                "has_suggestion": bool(item.change_suggestion_markdown),
                "suggestion_status": item.suggestion_status,
                "validation_status": item.validation_status,
                "validation_errors": item.validation_errors or [],
                "decided_by": item.decided_by,
                "decided_at": item.decided_at,
                "decision_reason": item.decision_reason,
                "window_start": _iso(item.window_start),
                "window_end": _iso(item.window_end),
                "created_at": item.created_at,
            }
            for item in hypotheses
        ],
        "limitations": list((incident.analysis_meta or {}).get("limitations", [])),
        "ai_status": (incident.analysis_meta or {}).get("ai_status", "not_run"),
        "ai_reason": (incident.analysis_meta or {}).get("ai_reason", ""),
        "telemetry_status": (incident.analysis_meta or {}).get("telemetry_status", "not_collected"),
        "approval_required": True,
        "auto_remediation": False,
    }
