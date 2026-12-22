from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from reviewlens.api.deps import (
    PolicyOwnerDep,
    PrincipalDep,
    SessionDep,
    SettingsDep,
)
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import GitHubStatusResponse, GitHubSyncResponse
from reviewlens.application.seed import default_repository_settings
from reviewlens.application.services import add_audit, ensure_default_policy
from reviewlens.errors import ReviewLensError
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import (
    GitHubClientProtocol,
    github_repo_allowed,
    load_github_client,
)

router = APIRouter(prefix="/api/v1/github", tags=["github"])

MAX_DISCOVERED_REPOSITORIES = 100


def _installation_login(payload: dict[str, Any]) -> str:
    account = payload.get("account")
    if isinstance(account, dict):
        login = account.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()[:160]
    login_value = payload.get("account_login")
    if isinstance(login_value, str) and login_value.strip():
        return login_value.strip()[:160]
    return ""


def _repository_full_name(payload: dict[str, Any]) -> str:
    full_name = payload.get("full_name")
    if isinstance(full_name, str) and full_name.strip():
        return full_name.strip()[:200]
    name = payload.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()[:200]
    return ""


def _load_client(settings: Any) -> GitHubClientProtocol:
    if not settings.github_enabled:
        raise APIError(409, "github_disabled", "GitHub integration is disabled.")
    try:
        return load_github_client(settings)
    except ReviewLensError as exc:
        raise APIError(
            503,
            "github_unavailable",
            "GitHub App credentials are not configured or unavailable.",
            details={"reason": exc.code},
        ) from exc


@router.get("/status", response_model=GitHubStatusResponse)
async def github_status(
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    installations = list(
        (
            await session.execute(
                select(models.Installation)
                .where(models.Installation.workspace_id == principal.workspace_id)
                .order_by(models.Installation.created_at.asc())
            )
        ).scalars()
    )
    repository_count = int(
        await session.scalar(
            select(func.count(models.Repository.id)).where(
                models.Repository.workspace_id == principal.workspace_id,
                models.Repository.source == "github",
            )
        )
        or 0
    )
    installation_items: list[dict[str, Any]] = []
    for installation in installations:
        count = int(
            await session.scalar(
                select(func.count(models.Repository.id)).where(
                    models.Repository.workspace_id == principal.workspace_id,
                    models.Repository.installation_id == installation.id,
                )
            )
            or 0
        )
        installation_items.append(
            {
                "github_installation_id": installation.github_installation_id,
                "account_login": installation.account_login,
                "state": installation.state,
                "repository_count": count,
            }
        )
    return {
        "mode": settings.github_mode,
        "github_enabled": settings.github_enabled,
        "publishing_enabled": settings.publishing_enabled,
        "read_only": settings.github_enabled and not settings.publishing_enabled,
        "allowlist_configured": bool(settings.github_allowed_repositories),
        "allowed_repositories": sorted(settings.github_allowed_repositories),
        "repository_count": repository_count,
        "installations": installation_items,
    }


@router.post("/sync", response_model=GitHubSyncResponse)
async def sync_github_app(
    session: SessionDep,
    principal: PolicyOwnerDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    client = _load_client(settings)
    try:
        installations = await client.list_installations()
    except ReviewLensError as exc:
        raise APIError(
            503,
            "github_sync_failed",
            "GitHub installation discovery failed.",
            details={"reason": exc.code},
        ) from exc

    installations_seen = 0
    installations_added = 0
    installations_updated = 0
    repositories_seen = 0
    repositories_added = 0
    repositories_updated = 0
    skipped_not_allowed = 0
    skipped_cross_workspace = 0
    diagnostics: list[str] = []

    for item in installations[:50]:
        try:
            github_installation_id = int(item.get("id", 0))
        except (TypeError, ValueError):
            continue
        if github_installation_id <= 0:
            continue
        installations_seen += 1
        suspended = bool(item.get("suspended_at"))
        state = "suspended" if suspended else "verified"
        account_login = _installation_login(item)

        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.github_installation_id == github_installation_id
            )
        )
        if installation is not None and installation.workspace_id != principal.workspace_id:
            skipped_cross_workspace += 1
            diagnostics.append("installation_owned_by_other_workspace")
            continue
        if installation is None:
            installation = models.Installation(
                workspace_id=principal.workspace_id,
                github_installation_id=github_installation_id,
                account_login=account_login,
                state=state,
                verified_at=datetime.now(UTC) if state == "verified" else None,
            )
            session.add(installation)
            await session.flush()
            installations_added += 1
        else:
            if account_login and installation.account_login != account_login:
                installation.account_login = account_login
            if installation.state != state:
                installation.state = state
                installation.verified_at = datetime.now(UTC) if state == "verified" else None
            installations_updated += 1

        try:
            raw_repositories, truncated = await client.list_installation_repositories(
                github_installation_id
            )
        except ReviewLensError as exc:
            diagnostics.append("installation_repositories_unavailable")
            diagnostics.append(str(exc.code)[:80])
            await session.rollback()
            raise APIError(
                503,
                "github_sync_failed",
                "GitHub installation repository discovery failed.",
                details={"reason": exc.code},
            ) from exc
        if truncated:
            diagnostics.append("repository_list_truncated")

        for repo_payload in raw_repositories[:MAX_DISCOVERED_REPOSITORIES]:
            try:
                github_repository_id = int(repo_payload.get("id", 0))
            except (TypeError, ValueError):
                continue
            if github_repository_id <= 0:
                continue
            slug = _repository_full_name(repo_payload)
            if not slug or "/" not in slug:
                diagnostics.append("repository_name_invalid")
                continue
            repositories_seen += 1
            if not github_repo_allowed(settings, slug):
                skipped_not_allowed += 1
                continue

            existing_by_id = await session.scalar(
                select(models.Repository).where(
                    models.Repository.github_repository_id == github_repository_id
                )
            )
            if existing_by_id is not None and existing_by_id.workspace_id != principal.workspace_id:
                skipped_cross_workspace += 1
                diagnostics.append("repository_owned_by_other_workspace")
                continue
            repository = existing_by_id
            if repository is None:
                slug_owner = await session.scalar(
                    select(models.Repository).where(
                        models.Repository.workspace_id == principal.workspace_id,
                        models.Repository.slug == slug,
                    )
                )
                if slug_owner is not None:
                    if slug_owner.github_repository_id not in {None, github_repository_id}:
                        skipped_cross_workspace += 1
                        diagnostics.append("repository_slug_conflict")
                        continue
                    repository = slug_owner
            if repository is None:
                repository = models.Repository(
                    workspace_id=principal.workspace_id,
                    installation_id=installation.id,
                    github_repository_id=github_repository_id,
                    slug=slug,
                    name=slug,
                    source="github",
                    connection_status="connected",
                    language_mix={},
                    enabled=True,
                    settings=default_repository_settings(),
                )
                session.add(repository)
                await session.flush()
                await ensure_default_policy(
                    session,
                    workspace_id=principal.workspace_id,
                    repository_id=repository.id,
                    user_id=principal.user_id,
                )
                repositories_added += 1
            else:
                name_value = str(repo_payload.get("name") or slug)[:200]
                if repository.slug != slug:
                    slug_owner = await session.scalar(
                        select(models.Repository).where(
                            models.Repository.workspace_id == principal.workspace_id,
                            models.Repository.slug == slug,
                            models.Repository.id != repository.id,
                        )
                    )
                    if slug_owner is None:
                        repository.slug = slug
                repository.name = name_value
                repository.installation_id = installation.id
                repository.github_repository_id = github_repository_id
                repository.connection_status = "connected"
                repositories_updated += 1
        await session.flush()

    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="github.sync",
        actor_id=principal.user_id,
        target_type="workspace",
        target_id=principal.workspace_id,
        metadata={
            "mode": settings.github_mode,
            "installations_seen": installations_seen,
            "installations_added": installations_added,
            "installations_updated": installations_updated,
            "repositories_seen": repositories_seen,
            "repositories_added": repositories_added,
            "repositories_updated": repositories_updated,
            "skipped_not_allowed": skipped_not_allowed,
            "skipped_cross_workspace": skipped_cross_workspace,
        },
    )
    await session.commit()
    return {
        "mode": settings.github_mode,
        "installations_seen": installations_seen,
        "installations_added": installations_added,
        "installations_updated": installations_updated,
        "repositories_seen": repositories_seen,
        "repositories_added": repositories_added,
        "repositories_updated": repositories_updated,
        "skipped_not_allowed": skipped_not_allowed,
        "skipped_cross_workspace": skipped_cross_workspace,
        "diagnostics": sorted(set(diagnostics))[:10],
    }
