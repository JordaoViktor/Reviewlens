from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from reviewlens.api.deps import (
    PrincipalDep,
    PublisherDep,
    ReviewerDep,
    SessionDep,
    SettingsDep,
)
from reviewlens.api.errors import APIError
from reviewlens.api.presenters import publication_out
from reviewlens.api.schemas import (
    PublicationListResponse,
    PublicationOut,
    PublicationPreviewOut,
    PublicationPreviewRequest,
    PublishRequest,
)
from reviewlens.application.services import add_audit
from reviewlens.infrastructure import models
from reviewlens.infrastructure.ratelimit import limiter
from reviewlens.infrastructure.security import (
    create_preview_token,
    derive_idempotency_key,
    verify_preview_token,
)
from reviewlens.infrastructure.telemetry import with_trace_context
from reviewlens.publishing.service import (
    build_publication_payload,
    marker_for,
    publication_idempotency_key,
    selection_digest,
)

router = APIRouter(prefix="/api/v1", tags=["publications"])


async def _owned_run(
    session: SessionDep, principal: PrincipalDep, review_id: uuid.UUID
) -> models.ReviewRun:
    run = await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == review_id,
            models.ReviewRun.workspace_id == principal.workspace_id,
        )
    )
    if run is None:
        raise APIError(404, "not_found", "Review run not found.")
    return run


@router.post("/reviews/{review_id}/publication-preview", response_model=PublicationPreviewOut)
async def publication_preview(
    review_id: uuid.UUID,
    body: PublicationPreviewRequest,
    session: SessionDep,
    principal: ReviewerDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    limiter.check(
        "publication_preview",
        f"{principal.workspace_id}:{principal.user_id}",
        settings.review_rate_limit_per_minute,
        message="Publication preview rate limit exceeded.",
    )
    run = await _owned_run(session, principal, review_id)
    if run.status not in {"completed", "partial"}:
        raise APIError(409, "review_not_ready", "Review run is not complete.")
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == principal.workspace_id,
        )
    )
    repo = await session.scalar(
        select(models.Repository).where(
            models.Repository.id == run.repository_id,
            models.Repository.workspace_id == principal.workspace_id,
        )
    )
    if pr is None or repo is None:
        raise APIError(404, "not_found", "Repository or pull request not found.")
    if pr.head_sha != run.head_sha:
        raise APIError(
            409,
            "stale_review",
            "Pull request head changed after this review; run a fresh review before publishing.",
        )
    try:
        payload = await build_publication_payload(
            session,
            settings=settings,
            run=run,
            selected_fingerprints=body.fingerprints,
            include_summary=body.include_summary,
        )
    except Exception as exc:
        from reviewlens.errors import ValidationError

        if isinstance(exc, ValidationError):
            raise APIError(400, exc.code, str(exc)) from exc
        raise
    token, token_payload = create_preview_token(
        key=settings.preview_signing_key,
        user_id=principal.user_id,
        workspace_id=principal.workspace_id,
        run_id=run.id,
        head_sha=run.head_sha,
        policy_digest=run.policy_digest,
        selected_fingerprints=payload.selected_fingerprints,
        ttl_seconds=settings.preview_ttl_seconds,
    )
    blocked = settings.demo_mode or not settings.publishing_enabled
    return {
        "preview_token": token,
        "expires_at": token_payload["exp"],
        "run_id": run.id,
        "head_sha": run.head_sha,
        "repository_id": repo.id,
        "repository_slug": repo.slug,
        "pull_request_number": pr.number,
        "selected_fingerprints": payload.selected_fingerprints,
        "selected_count": len(payload.selected),
        "inline_comments": payload.inline_comments,
        "inline_count": len(payload.inline_comments),
        "summary_count": len(payload.summary_entries),
        "summary_body": payload.body,
        "destination": f"{repo.slug}#{pr.number}",
        "warnings": payload.warnings,
        "demonstration_blocked": blocked,
    }


@router.post("/reviews/{review_id}/publish", response_model=PublicationOut, status_code=202)
async def publish_review(
    review_id: uuid.UUID,
    body: PublishRequest,
    session: SessionDep,
    principal: PublisherDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    limiter.check(
        "publication_publish",
        f"{principal.workspace_id}:{principal.user_id}",
        settings.publish_rate_limit_per_minute,
        message="Publication rate limit exceeded.",
    )
    run = await _owned_run(session, principal, review_id)
    if settings.demo_mode:
        raise APIError(
            403,
            "demo_publishing_disabled",
            "Publishing is disabled in demo mode; no GitHub requests are made.",
        )
    if not settings.publishing_enabled:
        raise APIError(403, "publishing_disabled", "Publishing is disabled in configuration.")
    payload = verify_preview_token(body.preview_token, settings.preview_signing_key)
    if payload is None:
        raise APIError(400, "preview_invalid_or_expired", "Preview token is invalid or expired.")
    if (
        payload.get("sub") != str(principal.user_id)
        or payload.get("wid") != str(principal.workspace_id)
        or payload.get("run") != str(run.id)
        or payload.get("head") != run.head_sha
        or payload.get("policy") != run.policy_digest
    ):
        raise APIError(400, "preview_mismatch", "Preview token does not match this principal/run/head.")
    fingerprints_raw = payload.get("fps")
    if not isinstance(fingerprints_raw, list) or not all(isinstance(fp, str) for fp in fingerprints_raw):
        raise APIError(400, "preview_invalid_or_expired", "Preview token selection is malformed.")
    fingerprints = sorted(fingerprints_raw)
    expected_digest = selection_digest(
        run_id=run.id,
        head_sha=run.head_sha,
        policy_digest=run.policy_digest,
        fingerprints=fingerprints,
    )
    if expected_digest != payload.get("sel") or len(fingerprints) != payload.get("n"):
        raise APIError(400, "preview_tampered", "Preview token selection digest is invalid.")
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == principal.workspace_id,
        )
    )
    repo = await session.scalar(
        select(models.Repository).where(
            models.Repository.id == run.repository_id,
            models.Repository.workspace_id == principal.workspace_id,
        )
    )
    if pr is None or repo is None:
        raise APIError(404, "not_found", "Repository or pull request not found.")
    if pr.head_sha != run.head_sha:
        raise APIError(409, "stale_review", "Pull request head changed; run a fresh review.")
    if run.status not in {"completed", "partial"}:
        raise APIError(409, "review_not_ready", "Review run is not publishable.")
    if not repo.enabled or repo.source != "github":
        raise APIError(409, "publishing_not_available", "Repository is not an enabled GitHub repository.")
    try:
        rebuilt = await build_publication_payload(
            session,
            settings=settings,
            run=run,
            selected_fingerprints=fingerprints,
            include_summary=True,
        )
    except Exception as exc:
        from reviewlens.errors import ValidationError

        if isinstance(exc, ValidationError):
            raise APIError(
                409,
                "selection_changed_requires_new_preview",
                "Selected findings changed since preview; create a new preview.",
            ) from exc
        raise
    if rebuilt.digest != expected_digest:
        raise APIError(400, "preview_mismatch", "Selection changed since preview.")
    idem_key = publication_idempotency_key(
        run_id=run.id, head_sha=run.head_sha, digest=expected_digest
    )
    existing = await session.scalar(
        select(models.ReviewPublication).where(
            models.ReviewPublication.idempotency_key == idem_key
        )
    )
    if existing is not None:
        if existing.workspace_id != principal.workspace_id:
            raise APIError(409, "conflict", "Publication idempotency conflict.")
        return publication_out(existing)
    marker = marker_for(expected_digest)
    publication = models.ReviewPublication(
        workspace_id=principal.workspace_id,
        run_id=run.id,
        user_id=principal.user_id,
        preview_digest=expected_digest,
        selected_fingerprints=fingerprints,
        head_sha=run.head_sha,
        idempotency_key=idem_key,
        marker=marker,
        state="pending",
    )
    session.add(publication)
    await session.flush()
    session.add(
        models.OutboxEvent(
            workspace_id=principal.workspace_id,
            event_type="publication.requested",
            aggregate_id=publication.id,
            payload=with_trace_context(
                {
                    "publication_id": str(publication.id),
                    "run_id": str(run.id),
                    "workspace_id": str(principal.workspace_id),
                    "queue": "publishing",
                }
            ),
        )
    )
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="publication.requested",
        actor_id=principal.user_id,
        target_type="publication",
        target_id=publication.id,
        metadata={
            "run_id": str(run.id),
            "head_sha": run.head_sha,
            "selected": len(fingerprints),
            "inline": len(rebuilt.inline_comments),
        },
    )
    await session.commit()
    return publication_out(publication)


@router.get("/reviews/{review_id}/publications", response_model=PublicationListResponse)
async def list_publications(
    review_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    rows = list(
        (
            await session.execute(
                select(models.ReviewPublication)
                .where(
                    models.ReviewPublication.run_id == run.id,
                    models.ReviewPublication.workspace_id == principal.workspace_id,
                )
                .order_by(models.ReviewPublication.created_at.desc())
            )
        ).scalars()
    )
    return {"items": [publication_out(p) for p in rows]}


__all__ = ["UTC", "datetime", "derive_idempotency_key"]
