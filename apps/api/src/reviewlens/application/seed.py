from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import ensure_api_token, ensure_default_policy
from reviewlens.config import Settings
from reviewlens.demo_data import FIXTURES, DemoFixture, list_fixtures
from reviewlens.domain.enums import Role
from reviewlens.domain.policies import can_view
from reviewlens.infrastructure import models
from reviewlens.infrastructure.security import (
    generate_token,
    hash_password,
    verify_password,
)
from reviewlens.review.diffparse import detect_language


def default_repository_settings() -> dict[str, Any]:
    return {
        "auto_review": True,
        "notify_on_complete": False,
        "publish_enabled": False,
    }


def language_mix_for_fixture(fixture: DemoFixture) -> dict[str, int]:
    mix: dict[str, int] = {}
    for path in fixture.head_files:
        language = detect_language(path)
        mix[language] = mix.get(language, 0) + 1
    return mix


async def seed_demo(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    email = settings.demo_admin_email.strip().lower()
    credentials_path = Path("demo-credentials.txt")
    generated_password: str | None = None
    user = await session.scalar(select(models.User).where(models.User.email == email))
    if user is None:
        generated_password = settings.demo_admin_password or generate_token(18)
        user = models.User(
            email=email,
            display_name="Demo Owner",
            password_hash=hash_password(generated_password),
            status="active",
        )
        session.add(user)
        await session.flush()
        try:
            fd = os.open(credentials_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"email={email}\npassword={generated_password}\n")
        except OSError:
            pass
    elif settings.demo_admin_password:
        if not verify_password(user.password_hash, settings.demo_admin_password):
            user.password_hash = hash_password(settings.demo_admin_password)
        generated_password = None
    else:
        # Read back local credentials file if present so operators can re-discover the demo password.
        try:
            if credentials_path.exists():
                lines = dict(
                    line.split("=", 1) for line in credentials_path.read_text().splitlines() if "=" in line
                )
                if lines.get("email") == email:
                    generated_password = lines.get("password")
        except OSError:
            generated_password = None

    workspace = await session.scalar(
        select(models.Workspace).where(models.Workspace.slug == "demo")
    )
    if workspace is None:
        workspace = models.Workspace(name=settings.demo_workspace_name, slug="demo")
        session.add(workspace)
        await session.flush()
    membership = await session.scalar(
        select(models.Membership).where(
            models.Membership.workspace_id == workspace.id,
            models.Membership.user_id == user.id,
        )
    )
    if membership is None:
        session.add(
            models.Membership(
                workspace_id=workspace.id, user_id=user.id, role=Role.OWNER.value
            )
        )
        await session.flush()

    repositories: dict[str, models.Repository] = {}
    pull_requests: dict[str, models.PullRequest] = {}
    for fixture in list_fixtures():
        repo = await session.scalar(
            select(models.Repository).where(
                models.Repository.workspace_id == workspace.id,
                models.Repository.slug == fixture.repository_slug,
            )
        )
        if repo is None:
            repo = models.Repository(
                workspace_id=workspace.id,
                slug=fixture.repository_slug,
                name=fixture.repository_name,
                source="demo",
                connection_status="demo",
                language_mix=language_mix_for_fixture(fixture),
                enabled=True,
                settings=default_repository_settings(),
            )
            session.add(repo)
            await session.flush()
        else:
            repo.language_mix = language_mix_for_fixture(fixture)
            repo.name = fixture.repository_name
            repo.source = "demo"
            repo.connection_status = "demo"
            if not repo.settings:
                repo.settings = default_repository_settings()
        repositories[fixture.repository_slug] = repo
        await ensure_default_policy(
            session,
            workspace_id=workspace.id,
            repository_id=repo.id,
            user_id=user.id,
        )
        pr = await session.scalar(
            select(models.PullRequest).where(
                models.PullRequest.repository_id == repo.id,
                models.PullRequest.number == fixture.pr_number,
            )
        )
        if pr is None:
            pr = models.PullRequest(
                workspace_id=workspace.id,
                repository_id=repo.id,
                number=fixture.pr_number,
                title=fixture.title,
                author=fixture.author,
                branch=fixture.branch,
                base_sha=fixture.base_sha(),
                head_sha=fixture.head_sha(),
                state="open",
                is_draft=False,
            )
            session.add(pr)
            await session.flush()
        else:
            pr.title = fixture.title
            pr.author = fixture.author
            pr.branch = fixture.branch
            pr.base_sha = fixture.base_sha()
            pr.head_sha = fixture.head_sha()
            pr.state = "open"
        pull_requests[fixture.fixture_id] = pr

    if settings.mcp_read_token:
        await ensure_api_token(
            session,
            workspace_id=workspace.id,
            name="mcp-read",
            token=settings.mcp_read_token,
            scope="read",
        )
    await session.commit()
    return {
        "workspace_id": workspace.id,
        "user_id": user.id,
        "email": email,
        "generated_password": generated_password,
        "password": settings.demo_admin_password or generated_password,
        "credentials_path": str(credentials_path),
        "repository_ids": {slug: str(repo.id) for slug, repo in repositories.items()},
        "pull_request_ids": {fid: str(pr.id) for fid, pr in pull_requests.items()},
    }


__all__ = ["FIXTURES", "can_view", "default_repository_settings", "language_mix_for_fixture", "seed_demo"]
