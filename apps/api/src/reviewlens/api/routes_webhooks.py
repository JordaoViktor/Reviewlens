from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from reviewlens.api.deps import SessionDep, SettingsDep
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import WebhookResponse
from reviewlens.application.services import add_audit, create_review_run
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import github_repo_allowed
from reviewlens.infrastructure.ratelimit import limiter
from reviewlens.infrastructure.telemetry import WEBHOOK_EVENTS

logger = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"])

_SUPPORTED_EVENTS = {"pull_request", "installation", "repository", "ping"}
_PR_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review", "closed"}
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _safe_event_label(event: str) -> str:
    return event if event in _SUPPORTED_EVENTS else "other"


def _parse_sha(value: Any) -> str | None:
    if not isinstance(value, str) or not _SHA_RE.match(value):
        return None
    return value


async def _refuse_repo_publications(
    session: SessionDep, *, workspace_id: uuid.UUID, repo_id: uuid.UUID, reason: str
) -> None:
    run_ids = select(models.ReviewRun.id).where(
        models.ReviewRun.repository_id == repo_id,
        models.ReviewRun.workspace_id == workspace_id,
    )
    await session.execute(
        update(models.ReviewPublication)
        .where(
            models.ReviewPublication.workspace_id == workspace_id,
            models.ReviewPublication.run_id.in_(run_ids),
            models.ReviewPublication.state.in_(["pending", "publishing"]),
        )
        .values(
            state="refused",
            error_code=reason,
            error_message_safe="Publishing was revoked by a GitHub lifecycle event.",
            updated_at=datetime.now(UTC),
        )
    )


@router.post("/webhooks/github", response_model=WebhookResponse)
async def github_webhook(
    request: Request, response: Response, session: SessionDep, settings: SettingsDep
) -> Any:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise APIError(415, "unsupported_media_type", "Webhook content type must be application/json.")
    event = request.headers.get("x-github-event", "")
    delivery_id = request.headers.get("x-github-delivery", "")
    signature_header = request.headers.get("x-hub-signature-256", "")
    label = _safe_event_label(event)
    if not settings.github_enabled or not settings.github_webhook_secret:
        WEBHOOK_EVENTS.labels(label, "not_configured").inc()
        raise APIError(503, "webhook_not_configured", "GitHub webhook ingress is not configured.")
    client_host = request.client.host if request.client else "unknown"
    limiter.check(
        "webhook",
        client_host,
        settings.webhook_rate_limit_per_minute,
        message="Webhook rate limit exceeded.",
    )
    if not signature_header.startswith("sha256="):
        WEBHOOK_EVENTS.labels(label, "signature_invalid").inc()
        add_audit(
            session,
            workspace_id=None,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "signature_missing_or_malformed"},
        )
        await session.commit()
        raise APIError(401, "invalid_signature", "Missing or malformed webhook signature.")
    signature_hex = signature_header[len("sha256=") :]
    raw = await request.body()
    if len(raw) > settings.max_webhook_bytes:
        raise APIError(413, "payload_too_large", "Webhook body exceeds limit.")
    expected = hmac.new(
        settings.github_webhook_secret.encode("utf-8"), raw, hashlib.sha256
    ).hexdigest()
    try:
        valid = len(signature_hex) == 64 and hmac.compare_digest(
            bytes.fromhex(signature_hex), bytes.fromhex(expected)
        )
    except ValueError:
        valid = False
    if not valid:
        WEBHOOK_EVENTS.labels(label, "signature_invalid").inc()
        add_audit(
            session,
            workspace_id=None,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "signature_invalid"},
        )
        await session.commit()
        raise APIError(401, "invalid_signature", "Webhook signature verification failed.")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        WEBHOOK_EVENTS.labels(label, "invalid_json").inc()
        raise APIError(400, "invalid_json", "Webhook body is not valid JSON.") from None
    if not isinstance(payload, dict):
        raise APIError(400, "invalid_json", "Webhook body must be a JSON object.")
    if not event or len(event) > 80 or not delivery_id or len(delivery_id) > 128:
        raise APIError(400, "webhook_schema_invalid", "Missing required webhook headers.")
    body_digest = hashlib.sha256(raw).hexdigest()
    existing = await session.scalar(
        select(models.WebhookDelivery).where(models.WebhookDelivery.delivery_id == delivery_id)
    )
    if existing is not None:
        if existing.body_digest == body_digest:
            WEBHOOK_EVENTS.labels(label, "duplicate").inc()
            run_id = existing.metadata_json.get("review_run_id")
            return {
                "status": "duplicate",
                "detail": "Delivery already processed.",
                "review_run_id": run_id,
            }
        WEBHOOK_EVENTS.labels(label, "delivery_conflict").inc()
        add_audit(
            session,
            workspace_id=None,
            action="webhook.delivery_conflict",
            actor_type="webhook",
            metadata={"delivery_id": delivery_id},
        )
        await session.commit()
        raise APIError(409, "delivery_conflict", "Delivery ID reused with a different payload.")

    delivery = models.WebhookDelivery(
        delivery_id=delivery_id,
        event=event,
        action=str(payload.get("action", ""))[:80],
        body_digest=body_digest,
        state="processing",
        metadata_json={},
    )
    session.add(delivery)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(
            select(models.WebhookDelivery).where(models.WebhookDelivery.delivery_id == delivery_id)
        )
        if existing is not None and existing.body_digest == body_digest:
            WEBHOOK_EVENTS.labels(label, "duplicate").inc()
            return {
                "status": "duplicate",
                "detail": "Delivery already processed.",
                "review_run_id": existing.metadata_json.get("review_run_id"),
            }
        raise APIError(409, "delivery_conflict", "Delivery ID reused with a different payload.") from None

    action = str(payload.get("action", ""))

    async def finish(
        state: str, detail: str, status_code: int, metadata: dict[str, Any] | None = None
    ) -> Any:
        delivery.state = state
        delivery.metadata_json = metadata or {}
        delivery.action = action[:80]
        await session.commit()
        return (
            {"status": state, "detail": detail},
            status_code,
        )

    if event == "ping":
        WEBHOOK_EVENTS.labels(label, "processed").inc()
        body, code = await finish("processed", "pong", 200)
        return body

    if event not in _SUPPORTED_EVENTS:
        WEBHOOK_EVENTS.labels(label, "ignored").inc()
        body, _code = await finish("ignored", "unsupported event", 200, {"reason": "unsupported_event"})
        return body

    if event == "installation":
        inst_data = payload.get("installation")
        if not isinstance(inst_data, dict) or not isinstance(inst_data.get("id"), int):
            raise APIError(400, "webhook_schema_invalid", "Missing installation id.")
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.github_installation_id == inst_data["id"]
            )
        )
        if installation is None:
            WEBHOOK_EVENTS.labels(label, "ignored").inc()
            body, _code = await finish(
                "ignored", "unknown installation", 200, {"reason": "installation_not_associated"}
            )
            return body
        if action in {"deleted", "suspend"}:
            installation.state = "deleted" if action == "deleted" else "suspended"
            repos = list(
                (
                    await session.execute(
                        select(models.Repository).where(
                            models.Repository.installation_id == installation.id,
                            models.Repository.workspace_id == installation.workspace_id,
                        )
                    )
                ).scalars()
            )
            for repo in repos:
                repo.enabled = False
                repo.connection_status = installation.state
                await _refuse_repo_publications(
                    session,
                    workspace_id=installation.workspace_id,
                    repo_id=repo.id,
                    reason="installation_unavailable",
                )
            add_audit(
                session,
                workspace_id=installation.workspace_id,
                action=f"installation.{action}",
                actor_type="webhook",
                target_type="installation",
                target_id=installation.id,
                metadata={"repositories_disabled": len(repos)},
            )
        elif action == "unsuspend":
            installation.state = "verified"
            add_audit(
                session,
                workspace_id=installation.workspace_id,
                action="installation.unsuspend",
                actor_type="webhook",
                target_type="installation",
                target_id=installation.id,
            )
        else:
            add_audit(
                session,
                workspace_id=installation.workspace_id,
                action="installation.event",
                actor_type="webhook",
                target_type="installation",
                target_id=installation.id,
                metadata={"action": action[:40]},
            )
        WEBHOOK_EVENTS.labels(label, "processed").inc()
        body, _code = await finish("processed", "installation event handled", 200)
        return body

    if event == "repository":
        inst_data = payload.get("installation") or {}
        repo_data = payload.get("repository") or {}
        if (
            not isinstance(inst_data, dict)
            or not isinstance(inst_data.get("id"), int)
            or not isinstance(repo_data, dict)
            or not isinstance(repo_data.get("id"), int)
        ):
            raise APIError(400, "webhook_schema_invalid", "Missing repository/installation identifiers.")
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.github_installation_id == inst_data["id"]
            )
        )
        repo_event: models.Repository | None = None
        if installation is not None:
            repo_event = await session.scalar(
                select(models.Repository).where(
                    models.Repository.installation_id == installation.id,
                    models.Repository.github_repository_id == repo_data["id"],
                )
            )
        if installation is None or repo_event is None:
            WEBHOOK_EVENTS.labels(label, "ignored").inc()
            body, _code = await finish("ignored", "unknown repository", 200, {"reason": "repository_not_associated"})
            return body
        if action in {"deleted", "transferred"}:
            repo_event.enabled = False
            repo_event.connection_status = "disconnected"
            await _refuse_repo_publications(
                session,
                workspace_id=installation.workspace_id,
                repo_id=repo_event.id,
                reason="repository_unavailable",
            )
        elif action == "renamed":
            full_name = str(repo_data.get("full_name", ""))
            if full_name and len(full_name) <= 200 and "/" in full_name:
                repo_event.slug = full_name
                repo_event.name = full_name
        add_audit(
            session,
            workspace_id=installation.workspace_id,
            action="repository.event",
            actor_type="webhook",
            target_type="repository",
            target_id=repo_event.id,
            metadata={"action": action[:40]},
        )
        WEBHOOK_EVENTS.labels(label, "processed").inc()
        body, _code = await finish("processed", "repository event handled", 200)
        return body

    # pull_request event
    inst_data = payload.get("installation")
    repo_data = payload.get("repository")
    pr_data = payload.get("pull_request")
    if (
        not isinstance(inst_data, dict)
        or not isinstance(inst_data.get("id"), int)
        or not isinstance(repo_data, dict)
        or not isinstance(repo_data.get("id"), int)
        or not isinstance(pr_data, dict)
        or not isinstance(pr_data.get("number"), int)
    ):
        delivery.state = "rejected"
        delivery.metadata_json = {"reason": "schema_invalid"}
        await session.commit()
        raise APIError(400, "webhook_schema_invalid", "Pull request payload is malformed.")
    head = pr_data.get("head")
    base = pr_data.get("base")
    head_sha = _parse_sha(head.get("sha") if isinstance(head, dict) else None)
    base_sha = _parse_sha(base.get("sha") if isinstance(base, dict) else None)
    title = str(pr_data.get("title", ""))[:300]
    raw_user = pr_data.get("user")
    user: dict[str, Any] = raw_user if isinstance(raw_user, dict) else {}
    author = str(user.get("login", ""))[:120]
    branch = str((head.get("ref") if isinstance(head, dict) else "") or "")[:200]
    state = str(pr_data.get("state", "open")).lower()
    is_draft = bool(pr_data.get("draft", False))
    merged = bool(pr_data.get("merged", False))
    if head_sha is None or base_sha is None or not title or state not in {"open", "closed"}:
        delivery.state = "rejected"
        delivery.metadata_json = {"reason": "schema_invalid"}
        await session.commit()
        raise APIError(400, "webhook_schema_invalid", "Pull request fields are malformed.")
    installation = await session.scalar(
        select(models.Installation).where(
            models.Installation.github_installation_id == inst_data["id"]
        )
    )
    if installation is None:
        delivery.state = "rejected"
        delivery.metadata_json = {"reason": "installation_not_found"}
        add_audit(
            session,
            workspace_id=None,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "installation_not_found"},
        )
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "rejected").inc()
        raise APIError(403, "installation_not_found", "Installation is not associated with a workspace.")
    repo_pr = await session.scalar(
        select(models.Repository).where(
            models.Repository.installation_id == installation.id,
            models.Repository.github_repository_id == repo_data["id"],
            models.Repository.workspace_id == installation.workspace_id,
        )
    )
    if repo_pr is None:
        delivery.state = "rejected"
        delivery.metadata_json = {
            "reason": "repository_not_found",
            "workspace_id": str(installation.workspace_id),
        }
        add_audit(
            session,
            workspace_id=installation.workspace_id,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "repository_not_found"},
        )
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "rejected").inc()
        raise APIError(403, "repository_not_found", "Repository is not associated with the installation.")
    base_metadata = {
        "workspace_id": str(installation.workspace_id),
        "repository_id": str(repo_pr.id),
        "action": action[:40],
    }
    if event == "pull_request" and not github_repo_allowed(settings, repo_pr.slug):
        delivery.state = "rejected"
        delivery.metadata_json = {**base_metadata, "reason": "repository_not_allowed"}
        add_audit(
            session,
            workspace_id=installation.workspace_id,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "repository_not_allowed"},
        )
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "rejected").inc()
        raise APIError(403, "repository_not_allowed", "Repository is not in the configured allowlist.")
    if installation.state != "verified":
        delivery.state = "rejected"
        delivery.metadata_json = {**base_metadata, "reason": "installation_not_verified"}
        add_audit(
            session,
            workspace_id=installation.workspace_id,
            action="webhook.rejected",
            actor_type="webhook",
            metadata={"reason": "installation_not_verified"},
        )
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "rejected").inc()
        raise APIError(403, "installation_not_verified", "Installation is not verified.")
    if action not in _PR_ACTIONS:
        WEBHOOK_EVENTS.labels(label, "ignored").inc()
        delivery.state = "ignored"
        delivery.metadata_json = {**base_metadata, "reason": "unsupported_action"}
        await session.commit()
        return {"status": "ignored", "detail": "Unsupported pull_request action."}
    if not repo_pr.enabled:
        WEBHOOK_EVENTS.labels(label, "ignored").inc()
        delivery.state = "ignored"
        delivery.metadata_json = {**base_metadata, "reason": "repository_disabled"}
        await session.commit()
        return {"status": "ignored", "detail": "Repository ingestion is disabled."}

    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.repository_id == repo_pr.id,
            models.PullRequest.number == pr_data["number"],
        )
    )
    if pr is None:
        pr = models.PullRequest(
            workspace_id=installation.workspace_id,
            repository_id=repo_pr.id,
            number=pr_data["number"],
            title=title,
            author=author,
            branch=branch,
            base_sha=base_sha,
            head_sha=head_sha,
            state="closed" if action == "closed" or state == "closed" or merged else "open",
            is_draft=is_draft,
        )
        session.add(pr)
        await session.flush()
    else:
        pr.title = title
        pr.author = author
        pr.branch = branch
        pr.base_sha = base_sha
        pr.head_sha = head_sha
        pr.state = "closed" if action == "closed" or state == "closed" or merged else "open"
        pr.is_draft = False if action == "ready_for_review" else is_draft

    if is_draft and action != "ready_for_review":
        pr.state = "open"
        pr.is_draft = True
        delivery.state = "skipped_draft"
        delivery.metadata_json = {
            **base_metadata,
            "pull_request_id": str(pr.id),
            "reason": "draft_pr",
        }
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "skipped_draft").inc()
        return {"status": "skipped", "detail": "Draft pull request skipped until ready for review."}

    if action == "closed" or state == "closed" or merged:
        active = list(
            (
                await session.execute(
                    select(models.ReviewRun).where(
                        models.ReviewRun.pull_request_id == pr.id,
                        models.ReviewRun.workspace_id == installation.workspace_id,
                        models.ReviewRun.status.in_(
                            ["queued", "fetching", "scanning", "ai_review", "validating"]
                        ),
                    )
                )
            ).scalars()
        )
        now = datetime.now(UTC)
        for run in active:
            run.status = "cancelled"
            run.cancelled_at = now
            run.completed_at = now
            run.gate_state = "inconclusive"
            run.gate_reason = "pr_closed"
            run.progress = {"stage": "cancelled"}
        await _refuse_repo_publications(
            session,
            workspace_id=installation.workspace_id,
            repo_id=repo_pr.id,
            reason="pull_request_closed",
        )
        add_audit(
            session,
            workspace_id=installation.workspace_id,
            action="pull_request.closed",
            actor_type="webhook",
            target_type="pull_request",
            target_id=pr.id,
            metadata={"cancelled_runs": len(active)},
        )
        delivery.state = "processed"
        delivery.metadata_json = {
            **base_metadata,
            "pull_request_id": str(pr.id),
            "reason": "pr_closed",
        }
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "processed").inc()
        return {"status": "processed", "detail": "Pull request closed; active reviews cancelled."}

    if not bool((repo_pr.settings or {}).get("auto_review", True)):
        delivery.state = "skipped_disabled"
        delivery.metadata_json = {
            **base_metadata,
            "pull_request_id": str(pr.id),
            "reason": "auto_review_disabled",
        }
        await session.commit()
        WEBHOOK_EVENTS.labels(label, "skipped_disabled").inc()
        return {"status": "skipped", "detail": "Automatic review is disabled for this repository."}

    run, created = await create_review_run(
        session,
        workspace_id=installation.workspace_id,
        repository=repo_pr,
        pull_request=pr,
        source="github",
        input_ref={
            "kind": "github",
            "repository_id": str(repo_pr.id),
            "pull_request_number": pr.number,
        },
        actor_id=None,
        idempotency_key=None,
        force_new=False,
        max_active_runs_per_workspace=settings.max_active_runs_per_workspace,
    )
    delivery.state = "processed" if created else "duplicate_noop"
    delivery.metadata_json = {
        **base_metadata,
        "pull_request_id": str(pr.id),
        "review_run_id": str(run.id),
        "head_sha": head_sha,
        "idempotent": not created,
    }
    add_audit(
        session,
        workspace_id=installation.workspace_id,
        action="webhook.pull_request",
        actor_type="webhook",
        target_type="review_run",
        target_id=run.id,
        metadata={
            "action": action[:40],
            "pull_request_id": str(pr.id),
            "head_sha": head_sha,
            "created": created,
        },
    )
    await session.commit()
    WEBHOOK_EVENTS.labels(label, "processed" if created else "duplicate_noop").inc()
    if created:
        response.status_code = 202
        return {
            "status": "accepted",
            "detail": "Review enqueued.",
            "review_run_id": run.id,
        }
    return {
        "status": "duplicate_noop",
        "detail": "An equivalent review run already exists for this head.",
        "review_run_id": run.id,
    }
