from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from reviewlens.config import Settings
from reviewlens.infrastructure.github import GitHubAppClient, github_repo_allowed


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    path = tmp_path / "app.pem"
    path.write_bytes(pem)
    values: dict[str, Any] = {
        "app_env": "test",
        "demo_mode": False,
        "github_enabled": True,
        "github_app_id": "12345",
        "github_private_key_path": str(path),
        "github_webhook_secret": "secret",
        "publishing_enabled": False,
        "database_url": "postgresql+psycopg://localhost:5432/reviewlens_test",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.mark.asyncio
async def test_github_installation_and_repository_discovery(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                200,
                json={
                    "token": "inst-token",
                    "expires_at": "2099-01-01T00:00:00Z",
                },
            )
        if request.url.path == "/app/installations":
            return httpx.Response(
                200,
                json=[{"id": 1001, "account": {"login": "octo"}, "suspended_at": None}],
            )
        if request.url.path == "/installation/repositories":
            return httpx.Response(
                200,
                json={
                    "total_count": 2,
                    "repositories": [
                        {"id": 555, "full_name": "octo/demo", "name": "demo"},
                        {"id": 556, "full_name": "octo/other", "name": "other"},
                    ],
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    client = GitHubAppClient(settings, transport=httpx.MockTransport(handler))
    installations = await client.list_installations()
    assert installations == [{"id": 1001, "account": {"login": "octo"}, "suspended_at": None}]
    repositories, truncated = await client.list_installation_repositories(1001)
    assert truncated is False
    assert [repo["full_name"] for repo in repositories] == ["octo/demo", "octo/other"]
    assert "/app/installations" in calls
    assert "/installation/repositories" in calls


def test_repository_allowlist_helper(tmp_path: Path) -> None:
    open_settings = _settings(tmp_path)
    assert github_repo_allowed(open_settings, "octo/demo") is True
    restricted = _settings(tmp_path, github_allowed_repositories=["Octo/Demo"])
    assert github_repo_allowed(restricted, "octo/demo") is True
    assert github_repo_allowed(restricted, "octo/other") is False
