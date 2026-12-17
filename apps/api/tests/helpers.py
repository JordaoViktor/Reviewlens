from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import ensure_default_policy
from reviewlens.config import Settings
from reviewlens.domain.enums import Role
from reviewlens.infrastructure import models
from reviewlens.infrastructure.db import Database
from reviewlens.infrastructure.security import hash_password


@contextlib.asynccontextmanager
async def session_scope(settings: Settings) -> AsyncIterator[AsyncSession]:
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            yield session
    finally:
        await db.dispose()


async def create_user_with_workspace(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    role: Role = Role.OWNER,
    workspace_name: str | None = None,
    existing_workspace: models.Workspace | None = None,
) -> tuple[models.User, models.Workspace, models.Membership]:
    user = models.User(
        email=email.lower(),
        display_name=email.split("@")[0],
        password_hash=hash_password(password),
        status="active",
    )
    session.add(user)
    await session.flush()
    workspace = existing_workspace
    if workspace is None:
        slug = email.split("@")[0].lower().replace("_", "-")[:60] + "-ws"
        existing_slug = await session.scalar(
            select(models.Workspace).where(models.Workspace.slug == slug)
        )
        if existing_slug is not None:
            slug = f"{slug}-{user.id.hex[:6]}"
        workspace = models.Workspace(name=workspace_name or f"{email} workspace", slug=slug)
        session.add(workspace)
        await session.flush()
    membership = models.Membership(workspace_id=workspace.id, user_id=user.id, role=role.value)
    session.add(membership)
    await session.flush()
    return user, workspace, membership


async def create_github_repository(
    session: AsyncSession,
    *,
    workspace_id: Any,
    owner_id: Any | None = None,
    installation_id: int = 1001,
    github_repo_id: int = 555,
    slug: str = "octo/demo",
    enabled: bool = True,
) -> tuple[models.Installation, models.Repository]:
    installation = models.Installation(
        workspace_id=workspace_id,
        github_installation_id=installation_id,
        account_login="octo",
        state="verified",
        verified_at=models.utcnow(),
    )
    session.add(installation)
    await session.flush()
    repo = models.Repository(
        workspace_id=workspace_id,
        installation_id=installation.id,
        github_repository_id=github_repo_id,
        slug=slug,
        name=slug,
        source="github",
        connection_status="connected",
        language_mix={"python": 1},
        enabled=enabled,
        settings={"auto_review": True, "notify_on_complete": False, "publish_enabled": True},
    )
    session.add(repo)
    await session.flush()
    await ensure_default_policy(
        session, workspace_id=workspace_id, repository_id=repo.id, user_id=owner_id
    )
    await session.flush()
    return installation, repo


async def run_jobs_once(
    settings: Settings,
    *,
    queue: str = "review",
    max_jobs: int = 20,
    github_client: Any = None,
    provider: Any = None,
) -> dict[str, int]:
    from reviewlens.jobs.queue import dispatch_outbox_batch
    from reviewlens.jobs.worker import process_next_job

    db = Database(settings)
    dispatched = 0
    processed = 0
    try:
        async with db.session_factory() as session:
            for _ in range(10):
                count = await dispatch_outbox_batch(session, settings)
                await session.commit()
                dispatched += count
                if count == 0:
                    break
        while processed < max_jobs:
            async with db.session_factory() as session:
                did = await process_next_job(
                    session,
                    settings=settings,
                    worker_id="test-worker",
                    queue=queue,
                    github_client=github_client,
                    provider=provider,
                )
            if not did:
                break
            processed += 1
        return {"dispatched": dispatched, "processed": processed}
    finally:
        await db.dispose()
