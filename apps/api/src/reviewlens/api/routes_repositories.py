from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select, update

from reviewlens.api.deps import (
    PolicyOwnerDep,
    PrincipalDep,
    ReviewerDep,
    SessionDep,
    SettingsDep,
)
from reviewlens.api.errors import APIError
from reviewlens.api.presenters import pull_request_out, repository_out
from reviewlens.api.schemas import (
    DemoImportRequest,
    DemoImportResponse,
    PolicyOut,
    PolicyPatch,
    PullRequestListResponse,
    RepositoryListResponse,
    RepositoryOut,
    RepositorySettingsPatch,
    SyncResponse,
)
from reviewlens.application.seed import default_repository_settings
from reviewlens.application.services import (
    add_audit,
    create_review_run,
    ensure_default_policy,
    get_latest_policy,
    policy_digest,
    update_policy,
)
from reviewlens.demo_data import fixture_by_number, fixture_for_repository, list_fixtures
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.infrastructure.github import github_repo_allowed, load_github_client
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.gate import normalize_policy
from reviewlens.review.snapshot import (
    SnapshotSecurityError,
    build_snapshot,
    is_excluded_path,
)

router = APIRouter(prefix="/api/v1", tags=["repositories"])


async def _owned_repo(
    session: SessionDep, principal: PrincipalDep, repository_id: uuid.UUID
) -> models.Repository:
    repo = await session.scalar(
        select(models.Repository).where(
            models.Repository.id == repository_id,
            models.Repository.workspace_id == principal.workspace_id,
        )
    )
    if repo is None:
        raise APIError(404, "not_found", "Repository not found.")
    return repo


async def _refuse_pending_publications(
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
            error_message_safe="Publishing was revoked by repository administrative action.",
            updated_at=datetime.now(UTC),
        )
    )


@router.get("/repositories", response_model=RepositoryListResponse)
async def list_repositories(
    session: SessionDep,
    principal: PrincipalDep,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
    sort: str = Query(default="name"),
    order: str = Query(default="asc"),
) -> dict[str, Any]:
    sort_columns = {
        "name": models.Repository.name,
        "slug": models.Repository.slug,
        "updated_at": models.Repository.updated_at,
        "created_at": models.Repository.created_at,
    }
    if sort not in sort_columns or order not in {"asc", "desc"}:
        raise APIError(400, "validation_error", "Unsupported sort or order.")
    column: Any = sort_columns[sort]
    column = column.desc() if order == "desc" else column.asc()
    base_query = select(models.Repository).where(
        models.Repository.workspace_id == principal.workspace_id
    )
    total = await session.scalar(
        select(func.count(models.Repository.id)).where(
            models.Repository.workspace_id == principal.workspace_id
        )
    )
    repos = list(
        (
            await session.execute(
                base_query.order_by(column, models.Repository.id.asc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        ).scalars()
    )
    items = [await repository_out(session, repo) for repo in repos]
    total_int = int(total or 0)
    return {
        "items": items,
        "total": total_int,
        "page": page,
        "limit": limit,
        "has_next": page * limit < total_int,
    }


@router.patch("/repositories/{repository_id}/settings", response_model=RepositoryOut)
async def patch_repository_settings(
    repository_id: uuid.UUID,
    body: RepositorySettingsPatch,
    session: SessionDep,
    principal: ReviewerDep,
) -> dict[str, Any]:
    repo = await _owned_repo(session, principal, repository_id)
    changed: list[str] = []
    if body.enabled is not None:
        repo.enabled = body.enabled
        changed.append("enabled")
        if not body.enabled:
            await _refuse_pending_publications(
                session,
                workspace_id=principal.workspace_id,
                repo_id=repo.id,
                reason="repository_disabled",
            )
    settings = dict(repo.settings or {})
    for field in ("auto_review", "notify_on_complete", "publish_enabled"):
        value = getattr(body, field)
        if value is not None:
            settings[field] = value
            changed.append(field)
    repo.settings = settings
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="repository.settings_updated",
        actor_id=principal.user_id,
        target_type="repository",
        target_id=repo.id,
        metadata={"changed": changed},
    )
    await session.commit()
    return await repository_out(session, repo)


@router.post("/repositories/{repository_id}/disconnect", response_model=RepositoryOut)
async def disconnect_repository(
    repository_id: uuid.UUID,
    session: SessionDep,
    principal: PolicyOwnerDep,
) -> dict[str, Any]:
    repo = await _owned_repo(session, principal, repository_id)
    repo.enabled = False
    repo.connection_status = "disconnected"
    if repo.installation_id is not None:
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.id == repo.installation_id,
                models.Installation.workspace_id == principal.workspace_id,
            )
        )
        if installation is not None:
            installation.state = "disconnected"
    await _refuse_pending_publications(
        session,
        workspace_id=principal.workspace_id,
        repo_id=repo.id,
        reason="repository_disconnected",
    )
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="repository.disconnected",
        actor_id=principal.user_id,
        target_type="repository",
        target_id=repo.id,
    )
    await session.commit()
    return await repository_out(session, repo)


@router.get("/repositories/{repository_id}/pull-requests", response_model=PullRequestListResponse)
async def list_pull_requests(
    repository_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=25, ge=1, le=100),
    state: str | None = Query(default=None),
    sort: str = Query(default="updated_at"),
    order: str = Query(default="desc"),
) -> dict[str, Any]:
    repo = await _owned_repo(session, principal, repository_id)
    sort_columns = {
        "number": models.PullRequest.number,
        "updated_at": models.PullRequest.updated_at,
        "created_at": models.PullRequest.created_at,
    }
    if sort not in sort_columns or order not in {"asc", "desc"}:
        raise APIError(400, "validation_error", "Unsupported sort or order.")
    column: Any = sort_columns[sort]
    column = column.desc() if order == "desc" else column.asc()
    conditions = [
        models.PullRequest.workspace_id == principal.workspace_id,
        models.PullRequest.repository_id == repo.id,
    ]
    if state:
        if state not in {"open", "closed", "all"}:
            raise APIError(400, "validation_error", "Invalid state filter.")
        if state != "all":
            conditions.append(models.PullRequest.state == state)
    total = await session.scalar(
        select(func.count(models.PullRequest.id)).where(*conditions)
    )
    prs = list(
        (
            await session.execute(
                select(models.PullRequest)
                .where(*conditions)
                .order_by(column, models.PullRequest.id.asc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        ).scalars()
    )
    items = [await pull_request_out(session, pr) for pr in prs]
    total_int = int(total or 0)
    return {
        "items": items,
        "total": total_int,
        "page": page,
        "limit": limit,
        "has_next": page * limit < total_int,
    }


@router.post("/repositories/{repository_id}/sync", response_model=SyncResponse)
async def sync_repository(
    repository_id: uuid.UUID,
    session: SessionDep,
    principal: ReviewerDep,
    settings: SettingsDep,
    state: str = Query(default="open"),
) -> dict[str, Any]:
    if state not in {"open", "closed", "all"}:
        raise APIError(400, "validation_error", "Invalid pull request state filter.")
    repo = await _owned_repo(session, principal, repository_id)
    repo.last_synced_at = datetime.now(UTC)
    seen = 0
    updated = 0
    skipped = 0
    if repo.source == "demo":
        fixtures = fixture_for_repository(repo.slug)
        for fixture in fixtures:
            seen += 1
            pr = await session.scalar(
                select(models.PullRequest).where(
                    models.PullRequest.repository_id == repo.id,
                    models.PullRequest.number == fixture.pr_number,
                )
            )
            if pr is None:
                session.add(
                    models.PullRequest(
                        workspace_id=principal.workspace_id,
                        repository_id=repo.id,
                        number=fixture.pr_number,
                        title=fixture.title,
                        author=fixture.author,
                        branch=fixture.branch,
                        base_sha=fixture.base_sha(),
                        head_sha=fixture.head_sha(),
                        state="open",
                    )
                )
                updated += 1
            else:
                skipped += 1
        message = "Demo repository metadata synchronized locally."
    elif repo.source == "github":
        if not settings.github_enabled:
            raise APIError(409, "github_disabled", "GitHub integration is disabled.")
        if not github_repo_allowed(settings, repo.slug):
            raise APIError(
                403,
                "repository_not_allowed",
                "Repository is not in the configured GitHub allowlist.",
            )
        if repo.installation_id is None:
            raise APIError(409, "installation_missing", "Repository has no installation.")
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.id == repo.installation_id,
                models.Installation.workspace_id == principal.workspace_id,
            )
        )
        if installation is None or installation.state != "verified":
            raise APIError(409, "installation_not_verified", "Installation is not verified.")
        client = load_github_client(settings)
        pulls = await client.list_pull_requests(
            installation.github_installation_id, repo.slug, state=state
        )
        for pull in pulls[:100]:
            seen += 1
            pr = await session.scalar(
                select(models.PullRequest).where(
                    models.PullRequest.repository_id == repo.id,
                    models.PullRequest.number == pull.number,
                )
            )
            if pr is None:
                session.add(
                    models.PullRequest(
                        workspace_id=principal.workspace_id,
                        repository_id=repo.id,
                        number=pull.number,
                        title=pull.title,
                        author=pull.author,
                        branch=pull.branch,
                        base_sha=pull.base_sha,
                        head_sha=pull.head_sha,
                        state=pull.state,
                        is_draft=pull.is_draft,
                    )
                )
                updated += 1
            else:
                pr.title = pull.title
                pr.author = pull.author
                pr.branch = pull.branch
                pr.base_sha = pull.base_sha
                pr.head_sha = pull.head_sha
                pr.state = pull.state
                pr.is_draft = pull.is_draft
                updated += 1
        message = "GitHub metadata synchronized."
    else:
        raise APIError(409, "unsupported_source", "Unsupported repository source.")
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="repository.synced",
        actor_id=principal.user_id,
        target_type="repository",
        target_id=repo.id,
        metadata={"seen": seen, "updated": updated, "skipped": skipped},
    )
    await session.commit()
    return {
        "repository_id": repo.id,
        "pull_requests_seen": seen,
        "updated": updated,
        "skipped": skipped,
        "message": message,
    }


@router.post("/demo/import", response_model=DemoImportResponse, status_code=202)
async def demo_import(
    body: DemoImportRequest,
    session: SessionDep,
    principal: ReviewerDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    if not settings.demo_mode:
        raise APIError(403, "demo_disabled", "Demo import is disabled outside demo mode.")
    if len(body.diff.encode("utf-8")) > settings.max_diff_bytes:
        raise APIError(
            413,
            "payload_too_large",
            "Unified diff exceeds the configured MAX_DIFF_BYTES limit.",
            details={"max_diff_bytes": settings.max_diff_bytes},
        )
    base_map: dict[str, str] = {}
    head_map: dict[str, str] = {}
    for target, entries in ((base_map, body.base_files), (head_map, body.head_files)):
        for entry in entries:
            if entry.path in target:
                raise APIError(400, "validation_error", "Duplicate file path in fixture input.")
            target[entry.path] = entry.content
    try:
        parsed = parse_unified_diff(body.diff)
    except Exception as exc:
        raise APIError(400, "invalid_diff", "Unified diff could not be parsed.") from exc
    if not parsed.files:
        raise APIError(400, "invalid_diff", "Unified diff contains no file changes.")

    repo: models.Repository | None = None
    if body.repository_id is not None:
        repo = await _owned_repo(session, principal, body.repository_id)
        if repo.source == "github":
            raise APIError(403, "demo_import_forbidden", "Demo import only targets local demo repositories.")
    else:
        repo = await session.scalar(
            select(models.Repository).where(
                models.Repository.workspace_id == principal.workspace_id,
                models.Repository.slug == "demo/imports",
            )
        )
        if repo is None:
            repo = models.Repository(
                workspace_id=principal.workspace_id,
                slug="demo/imports",
                name="demo/imports",
                source="demo",
                connection_status="demo",
                language_mix={},
                enabled=True,
                settings=default_repository_settings(),
            )
            session.add(repo)
            await session.flush()
    policy_row = await ensure_default_policy(
        session,
        workspace_id=principal.workspace_id,
        repository_id=repo.id,
        user_id=principal.user_id,
    )
    policy_payload = normalize_policy(dict(policy_row.policy_json))
    raw_exclusions = policy_payload.get("excluded_paths", [])
    exclusions = (
        [str(pattern) for pattern in raw_exclusions] if isinstance(raw_exclusions, list) else []
    )
    try:
        snapshot = build_snapshot(
            head_map,
            base_map,
            policy_exclusions=exclusions,
            max_files=settings.max_changed_files,
            max_snapshot_bytes=settings.max_snapshot_bytes,
            max_file_bytes=settings.max_file_bytes,
        )
    except SnapshotSecurityError as exc:
        raise APIError(400, "invalid_fixture_path", f"Invalid fixture file: {exc}") from exc
    warnings: list[str] = []
    missing_context = []
    for diff in parsed.files:
        if diff.status in {"deleted", "binary"}:
            continue
        path = diff.new_path or diff.old_path
        if path and path not in snapshot.files:
            if is_excluded_path(path, policy_exclusions=exclusions):
                continue
            missing_context.append(path)
    if missing_context:
        snapshot.partial = True
        snapshot.partial_reasons = sorted(
            {*snapshot.partial_reasons, "missing_head_context"}
        )[:10]
        warnings.append(
            "Head file contents were not provided for all changed files; evidence validation and "
            "scanner context are limited (reduced-context import), and the quality gate is inconclusive."
        )
    if snapshot.skipped:
        warnings.append(f"{len(snapshot.skipped)} file(s) were skipped by policy/binary/limit rules.")
    if snapshot.partial:
        warnings.append("Snapshot coverage is partial: " + ", ".join(snapshot.partial_reasons))

    diff_digest = hashlib.sha256(body.diff.encode("utf-8")).hexdigest()
    files_digest = hashlib.sha256(
        "\n".join(f"{k}:{hashlib.sha256(v.encode()).hexdigest()}" for k, v in sorted(head_map.items())).encode()
    ).hexdigest()
    base_digest = hashlib.sha256(
        "\n".join(f"{k}:{hashlib.sha256(v.encode()).hexdigest()}" for k, v in sorted(base_map.items())).encode()
    ).hexdigest()
    head_sha = hashlib.sha256(f"{diff_digest}:{files_digest}".encode()).hexdigest()[:40]
    base_sha = base_digest[:40] if base_map else "0" * 40
    pr_number = body.number
    if pr_number is None:
        max_number = await session.scalar(
            select(func.max(models.PullRequest.number)).where(
                models.PullRequest.repository_id == repo.id
            )
        )
        pr_number = int(max_number or 0) + 1
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.repository_id == repo.id,
            models.PullRequest.number == pr_number,
        )
    )
    if pr is None:
        pr = models.PullRequest(
            workspace_id=principal.workspace_id,
            repository_id=repo.id,
            number=pr_number,
            title=body.title,
            author=body.author,
            branch=body.branch,
            base_sha=base_sha,
            head_sha=head_sha,
            state="open",
        )
        session.add(pr)
        await session.flush()
    else:
        pr.title = body.title
        pr.author = body.author
        pr.branch = body.branch
        pr.base_sha = base_sha
        pr.head_sha = head_sha
        pr.state = "open"

    run, created = await create_review_run(
        session,
        workspace_id=principal.workspace_id,
        repository=repo,
        pull_request=pr,
        source="import",
        input_ref={"kind": "import", "source": "demo_import", "changed_files": len(parsed.files)},
        actor_id=principal.user_id,
        idempotency_key=None,
        force_new=False,
        max_active_runs_per_workspace=settings.max_active_runs_per_workspace,
    )
    store = ArtifactStore(settings)
    if created or not store.exists(run.workspace_id, run.id):
        artifact = snapshot.to_artifact(parsed.files, parsed.diagnostics)
        store.save(run.workspace_id, run.id, artifact)
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="demo.imported",
        actor_id=principal.user_id,
        target_type="review_run",
        target_id=run.id,
        metadata={
            "repository_id": str(repo.id),
            "pull_request_id": str(pr.id),
            "changed_files": len(parsed.files),
            "partial": snapshot.partial,
        },
    )
    await session.commit()
    return {
        "repository_id": repo.id,
        "pull_request_id": pr.id,
        "review_run_id": run.id,
        "head_sha": head_sha,
        "changed_files": len(parsed.files),
        "warnings": warnings,
    }


@router.get("/repositories/{repository_id}/policy", response_model=PolicyOut)
async def get_repository_policy(
    repository_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    repo = await _owned_repo(session, principal, repository_id)
    policy = await get_latest_policy(session, principal.workspace_id, repo.id)
    if policy is None:
        policy = await ensure_default_policy(
            session,
            workspace_id=principal.workspace_id,
            repository_id=repo.id,
            user_id=None,
        )
        await session.commit()
    return {
        "repository_id": repo.id,
        "revision": policy.revision,
        "policy": normalize_policy(policy.policy_json),
        "digest": policy_digest(policy.policy_json),
        "created_by": policy.created_by,
        "created_at": policy.created_at,
    }


@router.patch("/repositories/{repository_id}/policy", response_model=PolicyOut)
async def patch_repository_policy(
    repository_id: uuid.UUID,
    body: PolicyPatch,
    session: SessionDep,
    principal: PolicyOwnerDep,
) -> dict[str, Any]:
    repo = await _owned_repo(session, principal, repository_id)
    patch = body.model_dump(exclude_none=True)
    if "custom_rules" in patch:
        patch["custom_rules"] = [
            {
                "id": rule["id"],
                "pattern": rule["pattern"],
                "message": rule["message"],
                "title": rule.get("title", "Custom policy rule"),
                "suggestion": rule.get("suggestion", ""),
                "languages": rule.get("languages", ["python"]),
                "category": rule.get("category", "quality"),
                "severity": rule.get("severity", "medium"),
            }
            for rule in patch["custom_rules"]
        ]
    policy = await update_policy(
        session,
        workspace_id=principal.workspace_id,
        repository_id=repo.id,
        patch=patch,
        user_id=principal.user_id,
    )
    await session.commit()
    return {
        "repository_id": repo.id,
        "revision": policy.revision,
        "policy": normalize_policy(policy.policy_json),
        "digest": policy_digest(policy.policy_json),
        "created_by": policy.created_by,
        "created_at": policy.created_at,
    }


__all__ = ["fixture_by_number", "list_fixtures"]
