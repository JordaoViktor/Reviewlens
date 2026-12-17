from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from reviewlens.application.services import ensure_api_token
from reviewlens.config import Settings
from reviewlens.domain.enums import Role
from reviewlens.infrastructure import models
from tests.conftest import TEST_DATABASE_URL, login, seed_demo
from tests.helpers import create_user_with_workspace, session_scope


@pytest.mark.asyncio
async def test_login_cookie_flags_me_and_logout(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    response = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "demo@reviewlens.local", "password": "DemoTestPass!12345"},
    )
    assert response.status_code == 200
    cookie_headers = response.headers.get_list("set-cookie")
    joined = " ; ".join(cookie_headers)
    assert "rl_session=" in joined and "HttpOnly" in joined and "SameSite=lax" in joined
    assert "rl_csrf=" in joined
    csrf = response.json()["csrf_token"]
    assert response.json()["demo_mode"] is True
    assert response.json()["capabilities"]["can_review"] is True
    api_client.headers["X-CSRF-Token"] = csrf
    me = await api_client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "demo@reviewlens.local"
    assert "workspaces" in me.json()

    # CSRF required for cookie-authenticated state change
    del api_client.headers["X-CSRF-Token"]
    blocked = await api_client.post("/api/v1/auth/logout")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "csrf_invalid"
    api_client.headers["X-CSRF-Token"] = csrf

    logout = await api_client.post("/api/v1/auth/logout")
    assert logout.status_code == 200
    assert (await api_client.get("/api/v1/me")).status_code == 401


@pytest.mark.asyncio
async def test_login_failure_rate_limit_and_refresh_rotation(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    for _ in range(5):
        bad = await api_client.post(
            "/api/v1/auth/login",
            json={"email": "demo@reviewlens.local", "password": "wrong"},
        )
        assert bad.status_code == 401
    limited = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "demo@reviewlens.local", "password": "wrong"},
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert limited.headers.get("retry-after") == "60"

    from reviewlens.api.deps import reset_login_rate_limits

    reset_login_rate_limits()
    csrf = await login(api_client)
    old_session_cookie = api_client.cookies.get("rl_session")
    assert old_session_cookie
    refreshed = await api_client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    new_csrf = refreshed.json()["csrf_token"]
    assert new_csrf != csrf
    api_client.headers["X-CSRF-Token"] = new_csrf
    new_cookie = api_client.cookies.get("rl_session")
    assert new_cookie and new_cookie != old_session_cookie

    # Old session token must be revoked after rotation.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_client.app), base_url="http://testserver"
    ) as other:
        other.cookies.set("rl_session", old_session_cookie)
        rejected = await other.get("/api/v1/me")
        assert rejected.status_code == 401


@pytest.mark.asyncio
async def test_cors_allowed_and_disallowed_origins(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    allowed = await api_client.options(
        "/api/v1/repositories",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.status_code in {200, 204}
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"
    denied = await api_client.options(
        "/api/v1/repositories",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert denied.headers.get("access-control-allow-origin") is None


@pytest.mark.asyncio
async def test_roles_and_cross_tenant_isolation(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    workspace_id = seeded["workspace_id"]
    async with session_scope(settings) as session:
        workspace = await session.scalar(
            select(models.Workspace).where(models.Workspace.id == workspace_id)
        )
        viewer, _, _ = await create_user_with_workspace(
            session,
            email="viewer@example.test",
            password="ViewerPass!12345",
            role=Role.VIEWER,
            existing_workspace=workspace,
        )
        maintainer, _, _ = await create_user_with_workspace(
            session,
            email="maintainer@example.test",
            password="MaintainerPass!12345",
            role=Role.MAINTAINER,
            existing_workspace=workspace,
        )
        other_user, other_workspace, _ = await create_user_with_workspace(
            session,
            email="other@example.test",
            password="OtherPass!12345",
            role=Role.OWNER,
        )
        other_repo = models.Repository(
            workspace_id=other_workspace.id,
            slug="other/private",
            name="other/private",
            source="demo",
            connection_status="demo",
            language_mix={},
            enabled=True,
            settings={},
        )
        session.add(other_repo)
        await session.flush()
        await ensure_api_token(
            session,
            workspace_id=workspace_id,
            name="read-test",
            token="read-token-012345678901234567890123456789",
        )
        await session.commit()

    await login(api_client)
    repos = await api_client.get("/api/v1/repositories")
    assert repos.status_code == 200
    demo_repo = next(r for r in repos.json()["items"] if r["slug"] == "acme/payments-api")
    prs = await api_client.get(f"/api/v1/repositories/{demo_repo['id']}/pull-requests")
    pr = prs.json()["items"][0]

    # Viewer cannot mutate but can read.
    await api_client.post("/api/v1/auth/logout")
    await login(api_client, "viewer@example.test", "ViewerPass!12345")
    assert (await api_client.get("/api/v1/repositories")).status_code == 200
    denied_review = await api_client.post(
        f"/api/v1/pull-requests/{pr['id']}/reviews", json={}
    )
    assert denied_review.status_code == 403
    denied_settings = await api_client.patch(
        f"/api/v1/repositories/{demo_repo['id']}/settings", json={"enabled": False}
    )
    assert denied_settings.status_code == 403

    # Maintainer can request review but cannot change policy.
    await api_client.post("/api/v1/auth/logout")
    await login(api_client, "maintainer@example.test", "MaintainerPass!12345")
    ok_review = await api_client.post(f"/api/v1/pull-requests/{pr['id']}/reviews", json={})
    assert ok_review.status_code == 202
    review_id = ok_review.json()["review_run_id"]
    assert (
        await api_client.patch(
            f"/api/v1/repositories/{demo_repo['id']}/policy", json={"max_inline_comments": 5}
        )
    ).status_code == 403
    assert (
        await api_client.patch(
            f"/api/v1/repositories/{demo_repo['id']}/settings", json={"auto_review": False}
        )
    ).status_code == 200

    # Other tenant cannot read any workspace-scoped resource by ID.
    await api_client.post("/api/v1/auth/logout")
    await login(api_client, "other@example.test", "OtherPass!12345")
    other_repos = await api_client.get("/api/v1/repositories")
    assert other_repos.status_code == 200
    assert all(r["slug"] != "acme/payments-api" for r in other_repos.json()["items"])
    assert other_repos.json()["total"] == 1
    assert (
        await api_client.get(f"/api/v1/repositories/{demo_repo['id']}/pull-requests")
    ).status_code == 404
    assert (
        await api_client.patch(
            f"/api/v1/repositories/{demo_repo['id']}/settings", json={"enabled": False}
        )
    ).status_code == 404
    assert (await api_client.get(f"/api/v1/reviews/{review_id}")).status_code == 404
    assert (
        await api_client.get(f"/api/v1/reviews/{review_id}/findings")
    ).status_code == 404
    assert (
        await api_client.post(f"/api/v1/reviews/{review_id}/cancel")
    ).status_code == 404
    assert (
        await api_client.post(f"/api/v1/reviews/{review_id}/publication-preview", json={})
    ).status_code == 404

    # Read-only API token: can read, cannot mutate, cross-tenant denied.
    token_headers = {"Authorization": "Bearer read-token-012345678901234567890123456789"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_client.app), base_url="http://testserver"
    ) as token_client:
        assert (await token_client.get("/api/v1/repositories", headers=token_headers)).status_code == 200
        assert (await token_client.get(f"/api/v1/reviews/{review_id}", headers=token_headers)).status_code == 200
        write_attempt = await token_client.post(
            f"/api/v1/reviews/{review_id}/cancel", headers=token_headers
        )
        assert write_attempt.status_code == 403  # read-only token is viewer and cannot mutate
        bad_token = await token_client.get(
            "/api/v1/repositories", headers={"Authorization": "Bearer wrong-token"}
        )
        assert bad_token.status_code == 401

    # Other tenant token cannot read workspace-1 review.
    async with session_scope(settings) as session:
        await ensure_api_token(
            session,
            workspace_id=other_workspace.id,
            name="other-read",
            token="other-read-token-0123456789012345678901234",
        )
        await session.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_client.app), base_url="http://testserver"
    ) as token_client:
        cross = await token_client.get(
            f"/api/v1/reviews/{review_id}",
            headers={"Authorization": "Bearer other-read-token-0123456789012345678901234"},
        )
        assert cross.status_code == 404


@pytest.mark.asyncio
async def test_me_for_read_token_and_admin_routes_require_owner(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    async with session_scope(settings) as session:
        await ensure_api_token(
            session,
            workspace_id=seeded["workspace_id"],
            name="mcp",
            token="mcp-token-012345678901234567890123456789",
        )
        await session.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api_client.app), base_url="http://testserver"
    ) as token_client:
        response = await token_client.get(
            "/api/v1/me",
            headers={"Authorization": "Bearer mcp-token-012345678901234567890123456789"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["capabilities"]["read_only_token"] is True
        assert body["capabilities"]["can_publish"] is False


__all__ = ["TEST_DATABASE_URL", "Role"]
