from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import case, func, select, update

from reviewlens.api.deps import (
    PrincipalDep,
    ReviewerDep,
    SessionDep,
    SettingsDep,
)
from reviewlens.api.errors import APIError
from reviewlens.api.presenters import finding_out, review_run_out
from reviewlens.api.schemas import (
    CancelResponse,
    DecisionResponse,
    FindingDecisionRequest,
    FindingListResponse,
    FindingOut,
    ReviewFileDetailResponse,
    ReviewFilesResponse,
    ReviewRequestCreate,
    ReviewRequestResponse,
    ReviewRunOut,
)
from reviewlens.application.services import (
    add_audit,
    apply_finding_decision,
    create_review_run,
)
from reviewlens.demo_data import fixture_by_number
from reviewlens.domain.enums import ACTIVE_RUN_STATUSES, FindingDecision, RunStatus
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.infrastructure.db import affected_rows
from reviewlens.infrastructure.github import github_repo_allowed
from reviewlens.infrastructure.ratelimit import limiter
from reviewlens.review.snapshot import Snapshot

router = APIRouter(prefix="/api/v1", tags=["reviews"])

_SEVERITY_CASE = case(
    (models.Finding.severity == "critical", 5),
    (models.Finding.severity == "high", 4),
    (models.Finding.severity == "medium", 3),
    (models.Finding.severity == "low", 2),
    else_=1,
)
_ALLOWED_SEVERITIES = {"critical", "high", "medium", "low", "info"}
_ALLOWED_CATEGORIES = {"security", "reliability", "performance", "quality", "testing", "secrets", "style"}
_ALLOWED_STATUSES = {"draft", "accepted", "dismissed", "false_positive"}
_ALLOWED_CONFIDENCE = {"high", "medium", "low"}


async def _owned_run(
    session: SessionDep, principal: PrincipalDep, run_id: uuid.UUID
) -> models.ReviewRun:
    run = await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == run_id,
            models.ReviewRun.workspace_id == principal.workspace_id,
        )
    )
    if run is None:
        raise APIError(404, "not_found", "Review run not found.")
    return run


@router.post(
    "/pull-requests/{pull_request_id}/reviews",
    response_model=ReviewRequestResponse,
    status_code=202,
)
async def request_review(
    pull_request_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    principal: ReviewerDep,
    settings: SettingsDep,
    body: ReviewRequestCreate | None = None,
) -> dict[str, Any]:
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == pull_request_id,
            models.PullRequest.workspace_id == principal.workspace_id,
        )
    )
    if pr is None:
        raise APIError(404, "not_found", "Pull request not found.")
    if pr.state != "open":
        raise APIError(409, "pull_request_closed", "Cannot review a closed pull request.")
    repo = await session.scalar(
        select(models.Repository).where(
            models.Repository.id == pr.repository_id,
            models.Repository.workspace_id == principal.workspace_id,
        )
    )
    if repo is None:
        raise APIError(404, "not_found", "Repository not found.")
    if not repo.enabled:
        raise APIError(409, "repository_disabled", "Repository is disabled for ingestion.")
    limiter.check(
        "review_request",
        f"{principal.workspace_id}:{principal.user_id}",
        settings.review_rate_limit_per_minute,
        message="Review request rate limit exceeded.",
    )
    force_new = bool(body.force_new) if body is not None else False
    idempotency_header = request.headers.get("idempotency-key")
    if idempotency_header is not None and (
        not idempotency_header.strip() or len(idempotency_header) > 128
    ):
        raise APIError(400, "validation_error", "Invalid Idempotency-Key header.")
    previous_import_run: models.ReviewRun | None = None
    if repo.source == "demo":
        fixture = fixture_by_number(repo.slug, pr.number)
        if fixture is not None:
            source = "fixture"
            input_ref: dict[str, Any] = {"fixture_id": fixture.fixture_id}
        else:
            source = "import"
            input_ref = {"kind": "import", "source": "manual_review"}
            previous_import_run = await session.scalar(
                select(models.ReviewRun)
                .where(
                    models.ReviewRun.pull_request_id == pr.id,
                    models.ReviewRun.workspace_id == principal.workspace_id,
                    models.ReviewRun.source == "import",
                )
                .order_by(models.ReviewRun.created_at.desc())
                .limit(1)
            )
            if previous_import_run is None or not ArtifactStore(settings).exists(
                principal.workspace_id, previous_import_run.id
            ):
                raise APIError(
                    409,
                    "source_unavailable",
                    "No stored import artifact exists for this pull request; import the diff again.",
                )
    elif repo.source == "github":
        if not settings.github_enabled:
            raise APIError(409, "github_disabled", "GitHub integration is disabled.")
        if not github_repo_allowed(settings, repo.slug):
            raise APIError(
                403,
                "repository_not_allowed",
                "Repository is not in the configured GitHub allowlist.",
            )
        source = "github"
        input_ref = {
            "kind": "github",
            "repository_id": str(repo.id),
            "pull_request_number": pr.number,
        }
    else:
        raise APIError(409, "unsupported_source", "Unsupported repository source.")
    run, created = await create_review_run(
        session,
        workspace_id=principal.workspace_id,
        repository=repo,
        pull_request=pr,
        source=source,
        input_ref=input_ref,
        actor_id=principal.user_id,
        idempotency_key=idempotency_header,
        force_new=force_new,
        max_active_runs_per_workspace=settings.max_active_runs_per_workspace,
    )
    if source == "import" and previous_import_run is not None and created:
        store = ArtifactStore(settings)
        artifact = store.load(principal.workspace_id, previous_import_run.id)
        if artifact is None:
            raise APIError(409, "source_unavailable", "Stored import artifact is unavailable.")
        store.save(principal.workspace_id, run.id, artifact)
    await session.commit()
    return {
        "review_run_id": run.id,
        "status": run.status,
        "idempotent": not created,
        "head_sha": run.head_sha,
    }


@router.get("/reviews/{review_id}", response_model=ReviewRunOut)
async def get_review(
    review_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    return await review_run_out(session, run)


@router.get("/reviews/{review_id}/files", response_model=ReviewFilesResponse)
async def get_review_files(
    review_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    artifact = ArtifactStore(settings).load(run.workspace_id, run.id)
    if artifact is None:
        return {"items": [], "total": 0, "page": page, "limit": limit, "has_next": False}
    snapshot, diffs, _ = Snapshot.from_artifact(artifact)
    total = len(diffs)
    start = (page - 1) * limit
    items = []
    for diff in diffs[start : start + limit]:
        metadata = diff.to_metadata()
        metadata["excluded"] = False
        items.append(metadata)
    return {
        "items": items,
        "total": total,
        "page": page,
        "limit": limit,
        "has_next": page * limit < total,
    }


@router.get("/reviews/{review_id}/files/{file_id}", response_model=ReviewFileDetailResponse)
async def get_review_file_detail(
    review_id: uuid.UUID,
    file_id: str,
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    artifact = ArtifactStore(settings).load(run.workspace_id, run.id)
    if artifact is None:
        raise APIError(404, "not_found", "Review artifact is not available yet.")
    snapshot, diffs, _ = Snapshot.from_artifact(artifact)
    diff = next((d for d in diffs if d.file_id == file_id), None)
    if diff is None:
        raise APIError(404, "not_found", "File not found in review.")
    detail = diff.to_detail()
    max_chars = 400_000
    new_content = snapshot.files.get(diff.new_path) if diff.new_path else None
    old_content = snapshot.base_files.get(diff.old_path) if diff.old_path else None
    truncated = False
    if new_content is not None and len(new_content) > max_chars:
        new_content = new_content[:max_chars]
        truncated = True
    if old_content is not None and len(old_content) > max_chars:
        old_content = old_content[:max_chars]
        truncated = True
    return {
        "file_id": diff.file_id,
        "path": diff.path,
        "old_path": diff.old_path,
        "new_path": diff.new_path,
        "status": diff.status,
        "language": diff.language,
        "is_binary": diff.is_binary,
        "is_truncated": diff.is_truncated,
        "additions": diff.additions,
        "deletions": diff.deletions,
        "hunks": detail["hunk_details"],
        "new_content": new_content,
        "old_content": old_content,
        "content_truncated": truncated,
    }


@router.get("/reviews/{review_id}/findings", response_model=FindingListResponse)
async def list_findings(
    review_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    severity: str | None = Query(default=None),
    category: str | None = Query(default=None),
    source: str | None = Query(default=None),
    confidence: str | None = Query(default=None),
    status: str | None = Query(default=None),
    path: str | None = Query(default=None),
    sort: str = Query(default="severity"),
    order: str = Query(default="asc"),
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    conditions = [
        models.Finding.run_id == run.id,
        models.Finding.workspace_id == principal.workspace_id,
    ]
    if severity:
        if severity not in _ALLOWED_SEVERITIES:
            raise APIError(400, "validation_error", "Invalid severity filter.")
        conditions.append(models.Finding.severity == severity)
    if category:
        if category not in _ALLOWED_CATEGORIES:
            raise APIError(400, "validation_error", "Invalid category filter.")
        conditions.append(models.Finding.category == category)
    if confidence:
        if confidence not in _ALLOWED_CONFIDENCE:
            raise APIError(400, "validation_error", "Invalid confidence filter.")
        conditions.append(models.Finding.confidence == confidence)
    if status:
        if status not in _ALLOWED_STATUSES:
            raise APIError(400, "validation_error", "Invalid status filter.")
        conditions.append(models.Finding.status == status)
    if source:
        if len(source) > 60:
            raise APIError(400, "validation_error", "Invalid source filter.")
        conditions.append(models.Finding.source == source)
    if path:
        if len(path) > 500:
            raise APIError(400, "validation_error", "Invalid path filter.")
        conditions.append(models.Finding.path == path)
    sort_columns: dict[str, Any] = {
        "severity": _SEVERITY_CASE,
        "path": models.Finding.path,
        "start_line": models.Finding.start_line,
        "created_at": models.Finding.created_at,
        "status": models.Finding.status,
        "rule_id": models.Finding.rule_id,
    }
    if sort not in sort_columns or order not in {"asc", "desc"}:
        raise APIError(400, "validation_error", "Unsupported sort or order.")
    sort_col = sort_columns[sort]
    sort_col = sort_col.desc() if order == "desc" else sort_col.asc()
    total = await session.scalar(select(func.count(models.Finding.id)).where(*conditions))
    rows = list(
        (
            await session.execute(
                select(models.Finding)
                .where(*conditions)
                .order_by(sort_col, models.Finding.id.asc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        ).scalars()
    )
    all_findings = list(
        (
            await session.execute(
                select(models.Finding).where(
                    models.Finding.run_id == run.id,
                    models.Finding.workspace_id == principal.workspace_id,
                )
            )
        ).scalars()
    )
    summary: dict[str, int] = {}
    for finding in all_findings:
        summary[finding.severity] = summary.get(finding.severity, 0) + 1
        summary[f"status:{finding.status}"] = summary.get(f"status:{finding.status}", 0) + 1
    total_int = int(total or 0)
    return {
        "items": [finding_out(f) for f in rows],
        "total": total_int,
        "page": page,
        "limit": limit,
        "has_next": page * limit < total_int,
        "summary": summary,
    }


@router.get("/findings/{finding_id}", response_model=FindingOut)
async def get_finding(
    finding_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    finding = await session.scalar(
        select(models.Finding).where(
            models.Finding.id == finding_id,
            models.Finding.workspace_id == principal.workspace_id,
        )
    )
    if finding is None:
        raise APIError(404, "not_found", "Finding not found.")
    return finding_out(finding)


@router.post("/findings/{finding_id}/decisions", response_model=DecisionResponse)
async def decide_finding(
    finding_id: uuid.UUID,
    body: FindingDecisionRequest,
    session: SessionDep,
    principal: ReviewerDep,
) -> dict[str, Any]:
    finding = await session.scalar(
        select(models.Finding).where(
            models.Finding.id == finding_id,
            models.Finding.workspace_id == principal.workspace_id,
        )
    )
    if finding is None:
        raise APIError(404, "not_found", "Finding not found.")
    decision = FindingDecision(body.decision)
    finding, _action = await apply_finding_decision(
        session,
        workspace_id=principal.workspace_id,
        finding=finding,
        user_id=principal.user_id,
        decision=decision,
        reason=body.reason.strip(),
    )
    run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == finding.run_id))
    await session.commit()
    return {
        "finding_id": finding.id,
        "status": finding.status,
        "run_gate_state": run.gate_state if run else None,
        "run_gate_reason": run.gate_reason if run else None,
    }


@router.post("/reviews/{review_id}/cancel", response_model=CancelResponse)
async def cancel_review(
    review_id: uuid.UUID,
    session: SessionDep,
    principal: ReviewerDep,
) -> dict[str, Any]:
    run = await _owned_run(session, principal, review_id)
    if run.status == RunStatus.CANCELLED.value:
        return {"review_run_id": run.id, "status": run.status}
    if run.status not in {s.value for s in ACTIVE_RUN_STATUSES}:
        raise APIError(409, "invalid_state", "Review run is not active.")
    result = await session.execute(
        update(models.ReviewRun)
        .where(
            models.ReviewRun.id == run.id,
            models.ReviewRun.workspace_id == principal.workspace_id,
            models.ReviewRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES]),
        )
        .values(
            status=RunStatus.CANCELLED.value,
            cancelled_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            gate_state="inconclusive",
            gate_reason="run_cancelled",
            progress={"stage": "cancelled"},
            lease_expires_at=None,
            worker_owner=None,
        )
    )
    if affected_rows(result) != 1:
        await session.rollback()
        fresh = await _owned_run(session, principal, review_id)
        if fresh.status == RunStatus.CANCELLED.value:
            return {"review_run_id": fresh.id, "status": fresh.status}
        raise APIError(409, "invalid_state", "Review run changed state before cancellation.")
    await session.execute(
        update(models.ReviewPublication)
        .where(
            models.ReviewPublication.run_id == run.id,
            models.ReviewPublication.workspace_id == principal.workspace_id,
            models.ReviewPublication.state.in_(["pending", "publishing"]),
        )
        .values(
            state="refused",
            error_code="run_cancelled",
            error_message_safe="Review run was cancelled; create a new preview after a new review.",
            updated_at=datetime.now(UTC),
        )
    )
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="review.cancelled",
        actor_id=principal.user_id,
        target_type="review_run",
        target_id=run.id,
    )
    await session.commit()
    return {"review_run_id": run.id, "status": RunStatus.CANCELLED.value}
