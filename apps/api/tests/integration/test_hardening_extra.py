from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from reviewlens.api.app import create_app
from reviewlens.config import Settings
from reviewlens.domain.enums import Role
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.jobs.reconciler import purge_expired
from reviewlens.review.diffgen import generate_unified_diff
from tests.conftest import login, seed_demo, sign_webhook
from tests.helpers import create_user_with_workspace, session_scope


@pytest.mark.asyncio
async def test_review_and_webhook_rate_limits(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    await login(api_client)
    repo_id = seeded["repository_ids"]["acme/payments-api"]
    prs = await api_client.get(f"/api/v1/repositories/{repo_id}/pull-requests")
    pr1 = next(p for p in prs.json()["items"] if p["number"] == 101)
    pr2 = next(p for p in prs.json()["items"] if p["number"] == 102)

    limited_settings = settings.model_copy(
        update={"review_rate_limit_per_minute": 1, "max_active_runs_per_workspace": 50}
    )
    app = create_app(limited_settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login(client)
            first = await client.post(f"/api/v1/pull-requests/{pr1['id']}/reviews", json={})
            assert first.status_code == 202
            second = await client.post(f"/api/v1/pull-requests/{pr2['id']}/reviews", json={})
            assert second.status_code == 429
            assert second.json()["error"]["code"] == "rate_limited"
            assert int(second.headers.get("retry-after", "0")) >= 1
    finally:
        await app.state.db.dispose()

    gh = settings.model_copy(
        update={
            "demo_mode": False,
            "github_enabled": True,
            "github_app_id": "1",
            "github_private_key_path": "/tmp/unused",
            "github_webhook_secret": "webhook-secret-0123456789",
            "publishing_enabled": False,
            "webhook_rate_limit_per_minute": 1,
            "max_active_runs_per_workspace": 50,
        }
    )
    async with session_scope(gh) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email="ratelimit@example.test", password="RatePass!12345"
        )
        from tests.helpers import create_github_repository

        await create_github_repository(session, workspace_id=workspace.id, owner_id=user.id)
        await session.commit()
    app_wh = create_app(gh)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_wh), base_url="http://testserver"
        ) as client:
            payload = {
                "action": "opened",
                "installation": {"id": 1001},
                "repository": {"id": 555, "full_name": "octo/demo"},
                "pull_request": {
                    "number": 1,
                    "title": "Rate test",
                    "user": {"login": "octo"},
                    "head": {"sha": "a" * 40, "ref": "feature"},
                    "base": {"sha": "b" * 40, "ref": "main"},
                    "state": "open",
                    "draft": False,
                    "merged": False,
                },
            }
            raw = __import__("json").dumps(payload).encode()
            headers = {
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "rl-1",
                "x-hub-signature-256": sign_webhook(gh.github_webhook_secret, raw),
            }
            first = await client.post("/webhooks/github", content=raw, headers=headers)
            assert first.status_code == 202
            headers["x-github-delivery"] = "rl-2"
            second = await client.post("/webhooks/github", content=raw, headers=headers)
            assert second.status_code == 429
            assert int(second.headers.get("retry-after", "0")) >= 1
    finally:
        await app_wh.state.db.dispose()


@pytest.mark.asyncio
async def test_workspace_switch_endpoint_changes_tenant_scope(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    async with session_scope(settings) as session:
        demo_user = await session.scalar(select(models.User))
        other_ws = models.Workspace(name="Second Workspace", slug="second-ws")
        session.add(other_ws)
        await session.flush()
        session.add(
            models.Membership(
                workspace_id=other_ws.id, user_id=demo_user.id, role=Role.VIEWER.value
            )
        )
        other_repo = models.Repository(
            workspace_id=other_ws.id,
            slug="second/only",
            name="second/only",
            source="demo",
            connection_status="demo",
            language_mix={},
            enabled=True,
            settings={},
        )
        session.add(other_repo)
        await session.commit()
        other_ws_id = str(other_ws.id)
    await login(api_client)
    me = (await api_client.get("/api/v1/me")).json()
    assert len(me["workspaces"]) == 2
    before = await api_client.get("/api/v1/repositories")
    assert any(r["slug"] == "acme/payments-api" for r in before.json()["items"])
    switched = await api_client.post(
        "/api/v1/auth/session/workspace", json={"workspace_id": other_ws_id}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["active_workspace_id"] == other_ws_id
    active = next(
        w for w in switched.json()["workspaces"] if w["id"] == other_ws_id
    )
    assert active["role"] == "viewer"
    after = await api_client.get("/api/v1/repositories")
    assert [r["slug"] for r in after.json()["items"]] == ["second/only"]
    # Viewer role in the switched workspace cannot mutate.
    denied = await api_client.post(
        "/api/v1/pull-requests/00000000-0000-0000-0000-000000000000/reviews", json={}
    )
    assert denied.status_code == 403
    # Switching to a workspace without membership is rejected.
    foreign = await api_client.post(
        "/api/v1/auth/session/workspace",
        json={"workspace_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert foreign.status_code == 403
    assert seeded["workspace_id"]


@pytest.mark.asyncio
async def test_policy_retention_days_applies_in_purge(settings: Settings) -> None:
    from tests.helpers import create_user_with_workspace

    async with session_scope(settings) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email="retention@example.test", password="RetentionPass!12345"
        )
        repo = models.Repository(
            workspace_id=workspace.id,
            slug="retention/repo",
            name="retention/repo",
            source="demo",
            connection_status="demo",
            language_mix={},
            enabled=True,
            settings={},
        )
        session.add(repo)
        await session.flush()
        pr = models.PullRequest(
            workspace_id=workspace.id,
            repository_id=repo.id,
            number=1,
            title="Retention PR",
            base_sha="a" * 40,
            head_sha="b" * 40,
            state="open",
        )
        session.add(pr)
        await session.flush()
        policy_short = models.ReviewRun(
            workspace_id=workspace.id,
            repository_id=repo.id,
            pull_request_id=pr.id,
            head_sha="b" * 40,
            base_sha="a" * 40,
            policy_snapshot={"retention_days": 2},
            policy_digest="d" * 64,
            analyzer_config_version="1",
            status="completed",
            idempotency_key="retention-short",
            source="fixture",
            input_ref={},
            completed_at=datetime.now(UTC) - timedelta(days=3),
        )
        policy_long = models.ReviewRun(
            workspace_id=workspace.id,
            repository_id=repo.id,
            pull_request_id=pr.id,
            head_sha="b" * 40,
            base_sha="a" * 40,
            policy_snapshot={"retention_days": 60},
            policy_digest="d" * 64,
            analyzer_config_version="1",
            status="completed",
            idempotency_key="retention-long",
            source="fixture",
            input_ref={},
            completed_at=datetime.now(UTC) - timedelta(days=10),
        )
        session.add_all([policy_short, policy_long])
        await session.commit()
        short_id, long_id = policy_short.id, policy_long.id
        store = ArtifactStore(settings)
        store.save(workspace.id, short_id, {"version": 1, "files": {}, "base_files": {}, "diffs": []})
        store.save(workspace.id, long_id, {"version": 1, "files": {}, "base_files": {}, "diffs": []})
    async with session_scope(settings) as session:
        result = await purge_expired(session, settings)
        await session.commit()
        assert result["purged_runs"] == 1
        assert await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == short_id)) is None
        assert await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == long_id)) is not None


@pytest.mark.asyncio
async def test_import_respects_configured_max_diff_bytes(settings: Settings) -> None:
    small = settings.model_copy(update={"max_diff_bytes": 80})
    await seed_demo(small)
    app = create_app(small)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login(client)
            diff = generate_unified_diff({}, {"app.py": "print(1)\n" * 20})
            assert len(diff.encode()) > 80
            response = await client.post(
                "/api/v1/demo/import", json={"title": "Too big", "diff": diff}
            )
            assert response.status_code == 413
            assert response.json()["error"]["code"] == "payload_too_large"
    finally:
        await app.state.db.dispose()


@pytest.mark.asyncio
async def test_github_fetch_enforces_diff_size_limit(github_settings: Settings) -> None:
    from reviewlens.infrastructure.github import FakeGitHubClient, fetch_pr_snapshot

    fake = FakeGitHubClient()
    base = "line\n" * 30
    head = "line\n" * 29 + "changed\n"
    fake.add_pull_request(
        slug="octo/demo", number=1, base_files={"big.py": base}, head_files={"big.py": head}
    )
    small = github_settings.model_copy(update={"max_diff_bytes": 50})
    fetched = await fetch_pr_snapshot(
        fake,
        small,
        installation_id=1001,
        repo_slug="octo/demo",
        number=1,
        base_sha="b" * 40,
        head_sha=fake.pull_requests[("octo/demo", 1)].head_sha,
    )
    assert "diff_size_limit" in fetched.partial_reasons
    assert fetched.diff_text == ""
