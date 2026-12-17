from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from reviewlens.api.app import create_app
from reviewlens.config import Settings
from tests.conftest import login, seed_demo
from tests.helpers import session_scope


@pytest.mark.asyncio
async def test_security_headers_health_metrics_and_metric_token(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    await login(api_client)
    headers = (await api_client.get("/api/v1/repositories")).headers
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("x-frame-options") == "DENY"
    assert headers.get("referrer-policy") == "no-referrer"
    assert headers.get("x-request-id")
    assert headers.get("cache-control") == "no-store"
    health = await api_client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    ready = await api_client.get("/readyz")
    assert ready.status_code == 200
    deps = ready.json()["dependencies"]
    assert deps["database"] == "ok"
    assert deps["broker_mode"] == "postgres"
    assert "scanners" in deps and "llm" in deps
    metrics = await api_client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert "reviewlens_http_requests_total" in text
    assert "acme/payments-api" not in text  # low-cardinality labels only

    protected_settings = settings.model_copy(update={"metrics_token": "metrics-secret-0123456789"})
    app = create_app(protected_settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            denied = await client.get("/metrics")
            assert denied.status_code == 401
            allowed = await client.get(
                "/metrics", headers={"Authorization": "Bearer metrics-secret-0123456789"}
            )
            assert allowed.status_code == 200
    finally:
        await app.state.db.dispose()


@pytest.mark.asyncio
async def test_json_body_limit_and_structured_validation_errors(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seed = await seed_demo(settings)
    await login(api_client)
    large = await api_client.post(
        "/api/v1/demo/import",
        json={"title": "big", "diff": "x" * (settings.max_json_bytes + 100)},
    )
    assert large.status_code == 413
    body = large.json()
    assert body["error"]["code"] == "payload_too_large"
    assert body["error"]["request_id"]

    invalid = await api_client.post(
        "/api/v1/auth/login", json={"email": "x", "password": "y", "extra": "nope"}
    )
    assert invalid.status_code == 422
    error = invalid.json()["error"]
    assert error["code"] == "validation_error"
    assert error["request_id"]
    assert "fields" in error["details"]
    bad_uuid = await api_client.get("/api/v1/reviews/not-a-uuid")
    assert bad_uuid.status_code == 422
    assert bad_uuid.json()["error"]["code"] == "validation_error"
    missing = await api_client.get("/api/v1/repositories/00000000-0000-0000-0000-000000000000/policy")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert seed["workspace_id"]


@pytest.mark.asyncio
async def test_workspace_active_run_quota(settings: Settings) -> None:
    seeded = await seed_demo(settings)
    quota_settings = settings.model_copy(update={"max_active_runs_per_workspace": 1})
    app = create_app(quota_settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login(client)
            repos = await client.get("/api/v1/repositories")
            repo = next(r for r in repos.json()["items"] if r["slug"] == "acme/payments-api")
            prs = await client.get(f"/api/v1/repositories/{repo['id']}/pull-requests")
            pr1 = next(p for p in prs.json()["items"] if p["number"] == 101)
            pr2 = next(p for p in prs.json()["items"] if p["number"] == 102)
            first = await client.post(f"/api/v1/pull-requests/{pr1['id']}/reviews", json={})
            assert first.status_code == 202
            second = await client.post(f"/api/v1/pull-requests/{pr2['id']}/reviews", json={})
            assert second.status_code == 429
            assert second.json()["error"]["code"] == "workspace_active_run_limit"
            cancel = await client.post(
                f"/api/v1/reviews/{first.json()['review_run_id']}/cancel"
            )
            assert cancel.status_code == 200
            third = await client.post(f"/api/v1/pull-requests/{pr2['id']}/reviews", json={})
            assert third.status_code == 202
    finally:
        await app.state.db.dispose()
    assert seeded["repository_ids"]


@pytest.mark.asyncio
async def test_explicit_review_idempotency_key_deduplicates(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    await login(api_client)
    repo_id = seeded["repository_ids"]["acme/payments-api"]
    prs = await api_client.get(f"/api/v1/repositories/{repo_id}/pull-requests")
    pr = next(p for p in prs.json()["items"] if p["number"] == 101)
    headers = {"Idempotency-Key": "client-key-123456"}
    first = await api_client.post(
        f"/api/v1/pull-requests/{pr['id']}/reviews", json={"force_new": True}, headers=headers
    )
    assert first.status_code == 202
    second = await api_client.post(
        f"/api/v1/pull-requests/{pr['id']}/reviews", json={"force_new": True}, headers=headers
    )
    assert second.status_code == 202
    assert second.json()["review_run_id"] == first.json()["review_run_id"]
    assert second.json()["idempotent"] is True
    bad = await api_client.post(
        f"/api/v1/pull-requests/{pr['id']}/reviews",
        json={},
        headers={"Idempotency-Key": "x" * 200},
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_mcp_check_cli_does_not_echo_token(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["MCP_READ_TOKEN"] = "super-secret-mcp-token-0123456789012345"
    result = subprocess.run(
        [sys.executable, "-m", "reviewlens.mcp.server", "--check"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    assert result.returncode == 0, result.stderr
    assert "super-secret-mcp-token" not in result.stdout
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["token_configured"] is True
    assert set(payload["tools"]) == {
        "list_repositories",
        "get_review_status",
        "list_findings",
        "get_finding",
        "get_review_summary",
        "get_quality_gate",
    }
    env.pop("MCP_READ_TOKEN")
    missing = subprocess.run(
        [sys.executable, "-m", "reviewlens.mcp.server", "--check"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    assert missing.returncode == 1
    assert json.loads(missing.stdout)["ok"] is False


@pytest.mark.asyncio
async def test_auth_token_and_password_not_leaked_in_logs_or_api(
    api_client: httpx.AsyncClient, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    seeded = await seed_demo(settings)
    response = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "demo@reviewlens.local", "password": "DemoTestPass!12345"},
    )
    assert "password_hash" not in response.text
    assert "DemoTestPass!12345" not in response.text
    assert "$argon2id$" not in response.text
    failed = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "demo@reviewlens.local", "password": "wrong-secret-password"},
    )
    assert failed.status_code == 401
    assert "wrong-secret-password" not in failed.text
    assert seeded["workspace_id"]
    # Structured log redaction helper keeps secret values out of log output.
    from reviewlens.infrastructure.logging_conf import redact_log_value

    redacted = redact_log_value(
        'Authorization: Bearer ghp_abcdefghijklmnopqrstuvwxyz0123456789 password="topsecret"'
    )
    assert "ghp_" not in redacted
    assert "topsecret" not in redacted


@pytest.mark.asyncio
async def test_webhook_audit_and_redaction_in_security_logs(
    github_settings: Settings,
) -> None:
    # Dedicated lightweight check that webhook secret never appears in stored delivery metadata.
    from reviewlens.infrastructure import models as m
    from tests.integration.test_webhooks import _post_webhook, _pr_payload, _setup_github_workspace

    await _setup_github_workspace(github_settings)
    app = create_app(github_settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await _post_webhook(client, github_settings, _pr_payload(), delivery="sec-1")
            assert response.status_code == 202
        async with session_scope(github_settings) as session:
            delivery = await session.scalar(select(m.WebhookDelivery))
            serialized = json.dumps(delivery.metadata_json)
            assert github_settings.github_webhook_secret not in serialized
            assert "payload" not in serialized
    finally:
        await app.state.db.dispose()
