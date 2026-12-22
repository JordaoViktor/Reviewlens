from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from reviewlens.application.seed import seed_demo
from reviewlens.config import Settings
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import FakeGitHubClient
from tests.conftest import login, sign_webhook
from tests.helpers import (
    create_github_repository,
    create_user_with_workspace,
    session_scope,
)


@contextlib.asynccontextmanager
async def _client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    from reviewlens.api.app import create_app

    app = create_app(settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client
    finally:
        await app.state.db.dispose()


def _webhook_headers(settings: Settings, raw: bytes, *, delivery: str = "d-1") -> dict[str, str]:
    return {
        "content-type": "application/json",
        "x-github-event": "pull_request",
        "x-github-delivery": delivery,
        "x-hub-signature-256": sign_webhook(settings.github_webhook_secret, raw),
    }


def _pr_payload(*, number: int = 7, head_sha: str = "a" * 40) -> dict[str, Any]:
    return {
        "action": "opened",
        "installation": {"id": 1001},
        "repository": {"id": 555, "full_name": "octo/demo"},
        "pull_request": {
            "number": number,
            "title": "Add feature",
            "user": {"login": "octo-user"},
            "head": {"sha": head_sha, "ref": "feature"},
            "base": {"sha": "b" * 40, "ref": "main"},
            "state": "open",
            "draft": False,
            "merged": False,
        },
    }


@pytest.mark.asyncio
async def test_github_mode_is_exposed_in_me_and_readyz(github_settings: Settings) -> None:
    read_only = github_settings.model_copy(
        update={"publishing_enabled": False, "github_allowed_repositories": ["octo/demo"]}
    )
    async with session_scope(read_only) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email="mode@example.test", password="ModePass!12345"
        )
        await session.commit()
        del user, workspace
    async with _client(read_only) as client:
        await login(client, email="mode@example.test", password="ModePass!12345")
        me = await client.get("/api/v1/me")
        assert me.status_code == 200
        assert me.json()["github_mode"] == "github_read_only"
        assert me.json()["demo_mode"] is False
        ready = await client.get("/readyz")
        assert ready.status_code == 200
        github = ready.json()["dependencies"]["github"]
        assert github["mode"] == "github_read_only"
        assert github["read_only"] is True
        assert github["allowlist_configured"] is True
        assert github["allowlisted_repositories"] == ["octo/demo"]


@pytest.mark.asyncio
async def test_github_sync_discovers_selected_repositories_and_respects_allowlist(
    github_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import reviewlens.api.routes_github as routes_github

    settings = github_settings.model_copy(
        update={
            "publishing_enabled": False,
            "github_allowed_repositories": ["octo/demo"],
        }
    )
    async with session_scope(settings) as session:
        await create_user_with_workspace(
            session, email="sync@example.test", password="SyncPass!12345"
        )
        await session.commit()
    fake = FakeGitHubClient()
    fake.app_installations = [
        {"id": 1001, "account": {"login": "octo"}, "suspended_at": None}
    ]
    fake.installation_repositories[1001] = [
        {"id": 555, "full_name": "octo/demo", "name": "demo"},
        {"id": 556, "full_name": "octo/not-allowed", "name": "not-allowed"},
    ]
    monkeypatch.setattr(routes_github, "load_github_client", lambda settings: fake)

    async with _client(settings) as client:
        await login(client, email="sync@example.test", password="SyncPass!12345")
        response = await client.post("/api/v1/github/sync")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["mode"] == "github_read_only"
        assert payload["installations_seen"] == 1
        assert payload["installations_added"] == 1
        assert payload["repositories_seen"] == 2
        assert payload["repositories_added"] == 1
        assert payload["skipped_not_allowed"] == 1
        assert payload["skipped_cross_workspace"] == 0

        status = await client.get("/api/v1/github/status")
        assert status.status_code == 200
        body = status.json()
        assert body["read_only"] is True
        assert body["repository_count"] == 1
        assert body["installations"][0]["account_login"] == "octo"
        assert body["installations"][0]["repository_count"] == 1

        again = await client.post("/api/v1/github/sync")
        assert again.status_code == 200
        assert again.json()["repositories_added"] == 0
        assert again.json()["repositories_updated"] == 1

    async with session_scope(settings) as session:
        repos = list((await session.execute(select(models.Repository))).scalars())
        assert [repo.slug for repo in repos] == ["octo/demo"]
        assert repos[0].source == "github"
        policy = await session.scalar(
            select(models.Policy).where(models.Policy.repository_id == repos[0].id)
        )
        assert policy is not None


@pytest.mark.asyncio
async def test_github_sync_never_reassigns_cross_workspace_associations(
    github_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import reviewlens.api.routes_github as routes_github

    settings = github_settings.model_copy(
        update={
            "publishing_enabled": False,
            "github_allowed_repositories": ["octo/demo"],
        }
    )
    async with session_scope(settings) as session:
        owner, workspace_a, _ = await create_user_with_workspace(
            session, email="a@example.test", password="APass!12345"
        )
        other_user, workspace_b, _ = await create_user_with_workspace(
            session, email="b@example.test", password="BPass!12345"
        )
        installation_b, _repo_b = await create_github_repository(
            session,
            workspace_id=workspace_b.id,
            owner_id=other_user.id,
            installation_id=1001,
            github_repo_id=555,
            slug="octo/demo",
        )
        await session.commit()
        original_workspace_b = workspace_b.id
        original_installation_state = installation_b.state
        assert workspace_a.id != workspace_b.id
        del owner

    fake = FakeGitHubClient()
    fake.app_installations = [
        {"id": 1001, "account": {"login": "octo"}, "suspended_at": None}
    ]
    fake.installation_repositories[1001] = [
        {"id": 555, "full_name": "octo/demo", "name": "demo"}
    ]
    monkeypatch.setattr(routes_github, "load_github_client", lambda settings: fake)

    async with _client(settings) as client:
        # Login as user A; the installation already belongs to workspace B and must not move.
        await login(client, email="a@example.test", password="APass!12345")
        response = await client.post("/api/v1/github/sync")
        assert response.status_code == 200
        body = response.json()
        assert body["installations_added"] == 0
        assert body["repositories_added"] == 0
        assert body["skipped_cross_workspace"] == 1

    async with session_scope(settings) as session:
        installation = await session.scalar(
            select(models.Installation).where(models.Installation.github_installation_id == 1001)
        )
        assert installation is not None
        assert installation.workspace_id == original_workspace_b
        assert installation.state == original_installation_state


@pytest.mark.asyncio
async def test_webhook_denies_repository_outside_allowlist(
    github_settings: Settings,
) -> None:
    settings = github_settings.model_copy(
        update={
            "publishing_enabled": False,
            "github_allowed_repositories": ["octo/other"],
        }
    )
    async with session_scope(settings) as session:
        await create_user_with_workspace(session, email="hook@example.test", password="HookPass!12345")
        user, workspace, _ = (
            await session.execute(
                select(models.User, models.Workspace, models.Membership)
                .join(models.Membership, models.Membership.user_id == models.User.id)
                .join(models.Workspace, models.Workspace.id == models.Membership.workspace_id)
                .where(models.User.email == "hook@example.test")
            )
        ).one()
        await create_github_repository(
            session, workspace_id=workspace.id, owner_id=user.id, slug="octo/demo"
        )
        await session.commit()

    async with _client(settings) as client:
        raw = json.dumps(_pr_payload()).encode()
        response = await client.post(
            "/webhooks/github", content=raw, headers=_webhook_headers(settings, raw)
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "repository_not_allowed"

    async with session_scope(settings) as session:
        assert await session.scalar(select(models.ReviewRun)) is None
        audit = await session.scalar(
            select(models.AuditEvent).where(models.AuditEvent.action == "webhook.rejected")
        )
        assert audit is not None


@pytest.mark.asyncio
async def test_repository_sync_denies_non_allowlisted_repository(
    github_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import reviewlens.api.routes_repositories as routes_repositories

    settings = github_settings.model_copy(
        update={
            "publishing_enabled": False,
            "github_allowed_repositories": ["octo/other"],
        }
    )
    async with session_scope(settings) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email="sync2@example.test", password="SyncPass2!12345"
        )
        _installation, repo = await create_github_repository(
            session, workspace_id=workspace.id, owner_id=user.id, slug="octo/demo"
        )
        await session.commit()
        repo_id = repo.id

    def fail_client(settings: Settings) -> Any:
        raise AssertionError("GitHub client must not be called for a disallowed repository")

    monkeypatch.setattr(routes_repositories, "load_github_client", fail_client)

    async with _client(settings) as client:
        await login(client, email="sync2@example.test", password="SyncPass2!12345")
        response = await client.post(f"/api/v1/repositories/{repo_id}/sync")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "repository_not_allowed"


@pytest.mark.asyncio
async def test_demo_seed_unchanged_offline(settings: Settings) -> None:
    async with session_scope(settings) as session:
        seeded = await seed_demo(session, settings)
        assert len(seeded["repository_ids"]) == 3
        assert len(seeded["pull_request_ids"]) == 5
