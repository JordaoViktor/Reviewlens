from __future__ import annotations

import base64
from typing import Any

import httpx
import pytest

from reviewlens.config import Settings
from reviewlens.infrastructure.github import (
    PAT_INSTALLATION_ID,
    GitHubPatClient,
    GitHubPermissionError,
    GitHubUnavailableError,
    fetch_pr_snapshot,
    load_github_client,
)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "demo_mode": False,
        "github_enabled": True,
        "github_auth_mode": "pat",
        "github_pat": "pat-secret-test-token",
        "github_allowed_repositories": ["Octo/Demo"],
        "publishing_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def _handler(request: httpx.Request) -> httpx.Response:
    assert request.headers.get("authorization") == "Bearer pat-secret-test-token"
    assert request.method == "GET"
    path = request.url.path
    if path == "/repos/octo/demo/pulls/7":
        return httpx.Response(
            200,
            json={
                "number": 7,
                "title": "Update dependency",
                "state": "open",
                "draft": False,
                "merged": False,
                "user": {"login": "dependabot[bot]"},
                "head": {"sha": "a" * 40, "ref": "deps/update"},
                "base": {"sha": "b" * 40, "ref": "main"},
            },
        )
    if path == "/repos/octo/demo/pulls/7/files":
        return httpx.Response(
            200,
            json=[
                {
                    "filename": "package.json",
                    "status": "modified",
                    "patch": "@@ -1 +1 @@\n-old\n+new",
                    "sha": "blob-head",
                }
            ],
        )
    if path == "/repos/octo/demo/git/blobs/blob-head":
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(b'{"version":"2"}\n').decode(),
            },
        )
    if path == "/repos/octo/demo/contents/package.json":
        assert request.url.params.get("ref") == "b" * 40
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(b'{"version":"1"}\n').decode(),
            },
        )
    if path == "/repos/octo/demo":
        return httpx.Response(200, json={"id": 555, "full_name": "octo/demo", "name": "demo"})
    if path == "/repos/octo/demo/pulls":
        return httpx.Response(
            200,
            json=[
                {
                    "number": 7,
                    "title": "Update dependency",
                    "state": "open",
                    "draft": False,
                    "merged": False,
                    "user": {"login": "dependabot[bot]"},
                    "head": {"sha": "a" * 40, "ref": "deps/update"},
                    "base": {"sha": "b" * 40, "ref": "main"},
                }
            ],
        )
    return httpx.Response(404, json={"message": "not found"})


@pytest.mark.asyncio
async def test_pat_client_is_read_only_and_fetches_snapshot() -> None:
    settings = _settings()
    client = GitHubPatClient(settings, transport=httpx.MockTransport(_handler))
    with pytest.raises(GitHubPermissionError, match="github_pat_read_only"):
        await client.create_review(
            PAT_INSTALLATION_ID,
            "octo/demo",
            7,
            commit_id="a" * 40,
            body="test",
            comments=[],
        )
    assert await client.list_installations() == [
        {"id": PAT_INSTALLATION_ID, "account": {"login": "pat-readonly"}, "suspended_at": None}
    ]
    repos, truncated = await client.list_installation_repositories(PAT_INSTALLATION_ID)
    assert truncated is False
    assert repos == [{"id": 555, "full_name": "octo/demo", "name": "demo"}]
    pulled = await client.list_pull_requests(PAT_INSTALLATION_ID, "octo/demo", state="open")
    assert [item.number for item in pulled] == [7]

    fetched = await fetch_pr_snapshot(
        client,
        settings,
        installation_id=PAT_INSTALLATION_ID,
        repo_slug="octo/demo",
        number=7,
        base_sha="b" * 40,
        head_sha="a" * 40,
    )
    assert fetched.head_files["package.json"] == b'{"version":"2"}\n'
    assert fetched.base_files["package.json"] == '{"version":"1"}\n'
    assert "diff --git a/package.json b/package.json" in fetched.diff_text
    assert fetched.partial_reasons == []


def test_pat_mode_loader_requires_explicit_token() -> None:
    settings = _settings(github_pat="")
    with pytest.raises(GitHubUnavailableError):
        load_github_client(settings)
    loaded = load_github_client(_settings())
    assert isinstance(loaded, GitHubPatClient)
    # Without an allowlist, PAT discovery does not enumerate repositories.
    restricted = GitHubPatClient(_settings(github_allowed_repositories=[]))
    import asyncio

    repos, _ = asyncio.run(restricted.list_installation_repositories(PAT_INSTALLATION_ID))
    assert repos == []
