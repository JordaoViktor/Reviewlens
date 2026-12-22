from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import add_audit
from reviewlens.infrastructure import models
from reviewlens.review.redaction import redact_text

SEVERITY_MAP = {
    "critical": "critical",
    "fatal": "critical",
    "error": "high",
    "high": "high",
    "warning": "medium",
    "warn": "medium",
    "medium": "medium",
    "info": "low",
    "low": "low",
}
SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_ALERTS = 100
MAX_FIELD = 500


class AlertPayloadError(ValueError):
    pass


@dataclass
class NormalizedAlert:
    fingerprint: str
    alertname: str
    service: str
    severity: str
    status: str
    starts_at: datetime
    ends_at: datetime | None
    labels: dict[str, str]
    annotations: dict[str, str]
    raw_digest: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _clean(value: Any, limit: int = MAX_FIELD) -> str:
    text = str(value if value is not None else "")
    text = _CONTROL.sub("", text)
    return redact_text(text)[:limit]


def _parse_time(value: Any, *, field_name: str, allow_zero: bool = False) -> datetime | None:
    if value is None:
        if allow_zero:
            return None
        raise AlertPayloadError(f"invalid_{field_name}")
    text = str(value).strip()
    if not text:
        if allow_zero:
            return None
        raise AlertPayloadError(f"invalid_{field_name}")
    if allow_zero and text.startswith("0001-01-01"):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AlertPayloadError(f"invalid_{field_name}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _severity(labels: dict[str, str]) -> str:
    raw = labels.get("severity", "").strip().lower()
    return SEVERITY_MAP.get(raw, "medium")


def _service(labels: dict[str, str], annotations: dict[str, str]) -> str:
    for candidate in ("service", "job", "service_name", "application", "app"):
        value = labels.get(candidate)
        if value and value.strip():
            return _clean(value, 120).replace(" ", "_") or "unknown"
    alertname = labels.get("alertname", "")
    if alertname.startswith("ReviewLens"):
        return "reviewlens-api"
    note = annotations.get("service")
    if note:
        return _clean(note, 120) or "unknown"
    return "unknown"


def normalize_alertmanager_payload(payload: Any) -> list[NormalizedAlert]:
    if not isinstance(payload, dict):
        raise AlertPayloadError("payload_must_be_object")
    raw_alerts = payload.get("alerts")
    if not isinstance(raw_alerts, list) or not raw_alerts:
        raise AlertPayloadError("alerts_required")
    if len(raw_alerts) > MAX_ALERTS:
        raise AlertPayloadError("too_many_alerts")
    normalized: list[NormalizedAlert] = []
    seen: set[str] = set()
    for raw in raw_alerts:
        if not isinstance(raw, dict):
            raise AlertPayloadError("alert_must_be_object")
        status = str(raw.get("status", "firing")).strip().lower()
        if status not in {"firing", "resolved"}:
            raise AlertPayloadError("invalid_alert_status")
        labels_raw = raw.get("labels")
        if not isinstance(labels_raw, dict) or not labels_raw:
            raise AlertPayloadError("labels_required")
        labels = {
            _clean(key, 100): _clean(value)
            for key, value in list(labels_raw.items())[:64]
            if str(key).strip()
        }
        alertname = labels.get("alertname", "").strip()
        if not alertname:
            raise AlertPayloadError("alertname_required")
        annotations_raw = raw.get("annotations")
        annotations = (
            {
                _clean(key, 100): _clean(value)
                for key, value in list(annotations_raw.items())[:64]
                if str(key).strip()
            }
            if isinstance(annotations_raw, dict)
            else {}
        )
        starts_at = _parse_time(raw.get("startsAt"), field_name="starts_at")
        assert starts_at is not None
        ends_at = _parse_time(raw.get("endsAt"), field_name="ends_at", allow_zero=True)
        service = _service(labels, annotations)
        fingerprint = _clean(raw.get("fingerprint", ""), 120).strip()
        if not fingerprint:
            basis = json.dumps(
                {"alertname": alertname, "service": service, "labels": labels},
                sort_keys=True,
                separators=(",", ":"),
            )
            fingerprint = hashlib.sha256(basis.encode()).hexdigest()[:32]
        if fingerprint in seen:
            raise AlertPayloadError("duplicate_fingerprint_in_payload")
        seen.add(fingerprint)
        severity = _severity(labels)
        digest = hashlib.sha256(
            json.dumps(
                {
                    "alertname": alertname,
                    "service": service,
                    "severity": severity,
                    "status": status,
                    "starts_at": starts_at.isoformat(),
                    "ends_at": ends_at.isoformat() if ends_at else None,
                    "labels": labels,
                    "annotations": annotations,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        normalized.append(
            NormalizedAlert(
                fingerprint=fingerprint,
                alertname=alertname[:160],
                service=service[:120],
                severity=severity,
                status=status,
                starts_at=starts_at,
                ends_at=ends_at,
                labels=labels,
                annotations=annotations,
                raw_digest=digest,
            )
        )
    return normalized


async def ingest_alertmanager_payload(
    session: AsyncSession,
    *,
    payload: Any,
    workspace_id: uuid.UUID,
    source: str = "prometheus-alertmanager",
) -> dict[str, Any]:
    alerts = normalize_alertmanager_payload(payload)
    now = datetime.now(UTC)
    incident_ids: list[uuid.UUID] = []
    created = 0
    updated = 0
    conflicts = 0
    resolved_incidents = 0

    for alert in alerts:
        dedupe_key = f"{alert.service}:{alert.alertname}"[:200]
        incident_id: uuid.UUID | None = None
        existing_alert = await session.scalar(
            select(models.IncidentAlert).where(
                models.IncidentAlert.workspace_id == workspace_id,
                models.IncidentAlert.source == source,
                models.IncidentAlert.fingerprint == alert.fingerprint,
            )
        )
        if existing_alert is not None:
            incident = await session.scalar(
                select(models.Incident).where(models.Incident.id == existing_alert.incident_id)
            )
            if incident is not None and incident.status == "resolved" and alert.status == "firing":
                incident = None
            if incident is not None:
                incident_id = incident.id
            if existing_alert.raw_digest != alert.raw_digest:
                identity_changed = (
                    existing_alert.alertname != alert.alertname
                    or existing_alert.service != alert.service
                    or existing_alert.status == alert.status
                )
                if identity_changed:
                    existing_alert.conflict_count += 1
                    conflicts += 1
                    add_audit(
                        session,
                        workspace_id=workspace_id,
                        action="aiops.alert_conflict",
                        actor_type="webhook",
                        target_type="incident_alert",
                        target_id=str(existing_alert.id),
                        metadata={
                            "fingerprint_prefix": alert.fingerprint[:12],
                            "previous_status": existing_alert.status,
                            "incoming_status": alert.status,
                            "conflict_count": existing_alert.conflict_count,
                        },
                    )
            existing_alert.alertname = alert.alertname
            existing_alert.service = alert.service
            existing_alert.severity = alert.severity
            existing_alert.status = alert.status
            existing_alert.starts_at = min(existing_alert.starts_at, alert.starts_at)
            existing_alert.ends_at = alert.ends_at if alert.status == "resolved" else None
            existing_alert.labels = alert.labels
            existing_alert.annotations = alert.annotations
            existing_alert.raw_digest = alert.raw_digest
            existing_alert.last_received_at = now
        if incident_id is None:
            incident = await session.scalar(
                select(models.Incident)
                .where(
                    models.Incident.workspace_id == workspace_id,
                    models.Incident.dedupe_key == dedupe_key,
                    models.Incident.status == "open",
                )
                .order_by(models.Incident.created_at.desc())
            )
            if incident is None:
                incident = models.Incident(
                    workspace_id=workspace_id,
                    title=f"{alert.alertname} on {alert.service}"[:240],
                    service=alert.service,
                    severity=alert.severity,
                    status="open" if alert.status == "firing" else "resolved",
                    dedupe_key=dedupe_key,
                    alert_count=0,
                    first_seen_at=alert.starts_at,
                    last_seen_at=now,
                    resolved_at=now if alert.status == "resolved" else None,
                    labels=alert.labels,
                    annotations=alert.annotations,
                )
                session.add(incident)
                await session.flush()
                created += 1
                add_audit(
                    session,
                    workspace_id=workspace_id,
                    action="aiops.incident.created",
                    actor_type="webhook",
                    target_type="incident",
                    target_id=str(incident.id),
                    metadata={"service": alert.service, "severity": alert.severity},
                )
            else:
                updated += 1
            incident_id = incident.id
            if existing_alert is None:
                alert_row = models.IncidentAlert(
                    incident_id=incident.id,
                    workspace_id=workspace_id,
                    source=source,
                    fingerprint=alert.fingerprint,
                    alertname=alert.alertname,
                    service=alert.service,
                    severity=alert.severity,
                    status=alert.status,
                    starts_at=alert.starts_at,
                    ends_at=alert.ends_at if alert.status == "resolved" else None,
                    labels=alert.labels,
                    annotations=alert.annotations,
                    raw_digest=alert.raw_digest,
                    conflict_count=0,
                    first_received_at=now,
                    last_received_at=now,
                )
                session.add(alert_row)
            else:
                existing_alert.incident_id = incident.id
        await session.flush()

        incident = await session.scalar(
            select(models.Incident).where(models.Incident.id == incident_id)
        )
        assert incident is not None
        attached = list(
            (
                await session.execute(
                    select(models.IncidentAlert).where(
                        models.IncidentAlert.incident_id == incident.id
                    )
                )
            ).scalars()
        )
        incident.alert_count = len(attached)
        incident.first_seen_at = min(item.starts_at for item in attached)
        incident.last_seen_at = max(
            incident.last_seen_at, max(item.last_received_at for item in attached)
        )
        incident.severity = max(
            (item.severity for item in attached),
            key=lambda value: SEVERITY_RANK.get(value, 0),
        )
        if any(item.status == "firing" for item in attached):
            incident.status = "open"
            incident.resolved_at = None
        else:
            if incident.status != "resolved":
                resolved_incidents += 1
                add_audit(
                    session,
                    workspace_id=workspace_id,
                    action="aiops.incident.resolved",
                    actor_type="webhook",
                    target_type="incident",
                    target_id=str(incident.id),
                    metadata={"service": incident.service, "alerts": incident.alert_count},
                )
            incident.status = "resolved"
            incident.resolved_at = incident.resolved_at or now
        latest = max(attached, key=lambda item: item.last_received_at)
        incident.labels = latest.labels
        incident.annotations = latest.annotations
        incident.title = f"{latest.alertname} on {latest.service}"[:240]
        incident.service = latest.service
        incident.updated_at = now
        if incident.id not in incident_ids:
            incident_ids.append(incident.id)

    add_audit(
        session,
        workspace_id=workspace_id,
        action="aiops.alerts.ingested",
        actor_type="webhook",
        target_type="workspace",
        target_id=str(workspace_id),
        metadata={
            "alerts": len(alerts),
            "incidents_created": created,
            "incidents_updated": updated,
            "conflicts": conflicts,
            "resolved_incidents": resolved_incidents,
        },
    )
    await session.flush()
    return {
        "status": "ok",
        "alerts_processed": len(alerts),
        "incidents_created": created,
        "incidents_updated": updated,
        "conflicts": conflicts,
        "incident_ids": [str(item) for item in incident_ids],
    }
