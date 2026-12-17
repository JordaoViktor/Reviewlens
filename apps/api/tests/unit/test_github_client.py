from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from reviewlens.config import Settings
from reviewlens.errors import TerminalError, TransientError


def _pr_payload() -> dict[str, Any]:
    return {
        "number": 1,
        "title": "Test PR",
        "user": {"login": "octo"},
        "head": {"sha": "a" * 40, "ref": "feature"},
        "base": {"sha": "b" * 40, "ref": "main"},
        "state": "open",
        "draft": False,
        "merged": False,
    }


from reviewlens.infrastructure.github import (
    FakeGitHubClient,
    GitHubAmbiguousError,
    GitHubAppClient,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubValidationError,
    fetch_pr_snapshot,
)


def _pem(tmp_path: Path) -> tuple[Path, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    path = tmp_path / "app.pem"
    path.write_bytes(pem)
    return path, key.public_key()


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    path, _ = _pem(tmp_path)
    values: dict[str, Any] = {
        "app_env": "test",
        "demo_mode": False,
        "github_enabled": True,
        "github_app_id": "12345",
        "github_private_key_path": str(path),
        "github_webhook_secret": "secret",
        "publishing_enabled": True,
        "database_url": "postgresql+psycopg://localhost:5432/reviewlens_test",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.mark.asyncio
async def test_github_app_jwt_installation_token_cache_and_refresh(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _, public_key = _pem(tmp_path)
    calls: list[tuple[str, str]] = []
    token_responses = [
        {"token": "inst-1", "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        {"token": "inst-2", "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        calls.append((request.method, request.url.path))
        if request.url.path.startswith("/app/installations/") and request.method == "POST":
            token = auth.split(" ", 1)[1]
            claims = jwt.decode(
                token,
                public_key,
                algorithms=["RS256"],
                options={"verify_aud": False},
            )
            assert claims["iss"] == "12345"
            assert claims["exp"] - claims["iat"] <= 600
            assert request.headers.get("x-github-api-version") == "2022-11-28"
            return httpx.Response(200, json=token_responses.pop(0))
        if auth.startswith("Bearer inst-"):
            return httpx.Response(200, json=_pr_payload())
        return httpx.Response(403, json={"message": "unexpected auth"})

    transport = httpx.MockTransport(handler)
    sleep_calls: list[float] = []

    async def sleeper(delay: float) -> None:
        sleep_calls.append(delay)

    client = GitHubAppClient(settings, transport=transport, sleeper=sleeper)
    first = await client.get_pull_request(1001, "octo/demo", 1)
    second = await client.get_pull_request(1001, "octo/demo", 1)
    assert first.number == 1 and second.number == 1
    token_calls = [c for c in calls if c[1].endswith("/access_tokens")]
    assert len(token_calls) == 1  # cached installation token
    assert sleep_calls == []


@pytest.mark.asyncio
async def test_github_token_401_refresh_and_expiry_skew(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    token_counter = {"n": 0}
    api_counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            token_counter["n"] += 1
            expires = datetime.now(UTC) + timedelta(seconds=30)  # inside 60s skew
            return httpx.Response(
                200,
                json={"token": f"inst-{token_counter['n']}", "expires_at": expires.isoformat()},
            )
        api_counter["n"] += 1
        if api_counter["n"] == 1:
            return httpx.Response(401, json={"message": "bad credentials"})
        return httpx.Response(200, json=_pr_payload())

    client = GitHubAppClient(settings, transport=httpx.MockTransport(handler))
    result = await client.get_pull_request(1001, "octo/demo", 1)
    assert result.number == 1
    # 401 triggers forced refresh, and an expiry inside the skew window is not cached.
    await client.get_pull_request(1001, "octo/demo", 1)
    assert token_counter["n"] >= 3
    assert api_counter["n"] >= 3


@pytest.mark.asyncio
async def test_github_rate_limit_retry_after_and_retry_bounds(tmp_path: Path) -> None:
    settings = _settings(tmp_path)

    def token_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                200,
                json={
                    "token": "inst",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        raise AssertionError("unexpected")

    api_calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return token_ok(request)
        api_calls["n"] += 1
        if api_calls["n"] == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "2", "Content-Type": "application/json"},
                json={"message": "rate limited"},
            )
        return httpx.Response(200, json=_pr_payload())

    sleeps: list[float] = []

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)

    client = GitHubAppClient(
        settings, transport=httpx.MockTransport(handler), sleeper=sleeper
    )
    assert (await client.get_pull_request(1001, "octo/demo", 1)).number == 1
    assert sleeps == [2.0]

    # Persistent 500s stop after bounded attempts.
    server_calls = {"n": 0}

    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return token_ok(request)
        server_calls["n"] += 1
        return httpx.Response(500, json={"message": "boom"})

    sleeps.clear()
    client_fail = GitHubAppClient(
        settings, transport=httpx.MockTransport(failing), sleeper=sleeper
    )
    with pytest.raises(TransientError):
        await client_fail.get_pull_request(1001, "octo/demo", 1)
    assert server_calls["n"] == 3
    assert len(sleeps) == 2


@pytest.mark.asyncio
async def test_github_permission_and_not_found_are_terminal(tmp_path: Path) -> None:
    settings = _settings(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                200,
                json={
                    "token": "inst",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        if "forbidden" in str(request.url):
            return httpx.Response(403, json={"message": "Forbidden"})
        return httpx.Response(404, json={"message": "Not Found"})

    client = GitHubAppClient(settings, transport=httpx.MockTransport(handler))
    with pytest.raises(GitHubPermissionError):
        await client.get_pull_request(1001, "octo/forbidden", 1)
    with pytest.raises(GitHubNotFoundError):
        await client.get_pull_request(1001, "octo/missing", 1)


@pytest.mark.asyncio
async def test_github_pagination_files_blob_contents_and_traversal(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_changed_files=150)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                200,
                json={
                    "token": "inst",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        if request.url.path.endswith("/files"):
            page = int(request.url.params.get("page", "1"))
            if page == 1:
                return httpx.Response(
                    200,
                    json=[{"filename": f"f{i}.py"} for i in range(100)],
                )
            return httpx.Response(200, json=[{"filename": "last.py"}])
        if "/git/blobs/" in request.url.path:
            return httpx.Response(
                200,
                json={"encoding": "base64", "content": base64.b64encode(b"print(1)\n").decode()},
            )
        if "/contents/" in request.url.path:
            if "symlink" in str(request.url):
                return httpx.Response(200, json={"type": "symlink", "size": 2})
            if "huge" in str(request.url):
                return httpx.Response(200, json={"type": "file", "size": 10**9})
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "size": 9,
                    "encoding": "base64",
                    "content": base64.b64encode(b"old\n").decode(),
                },
            )
        return httpx.Response(404)

    client = GitHubAppClient(settings, transport=httpx.MockTransport(handler))
    files, truncated = await client.list_pull_request_files(1001, "octo/demo", 7)
    assert len(files) == 101
    assert truncated is False
    assert await client.get_blob(1001, "octo/demo", "abc") == b"print(1)\n"
    assert await client.get_contents_at_ref(1001, "octo/demo", "src/a.py", "ref") == b"old\n"
    assert await client.get_contents_at_ref(1001, "octo/demo", "symlink", "ref") is None
    assert await client.get_contents_at_ref(1001, "octo/demo", "huge", "ref") is None
    assert await client.get_contents_at_ref(1001, "octo/demo", "../evil.py", "ref") is None


@pytest.mark.asyncio
async def test_github_create_review_contract_validation_and_ambiguity(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    captured: list[dict[str, Any]] = []
    mode = {"value": "ok"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                200,
                json={
                    "token": "inst",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                },
            )
        if request.method == "POST" and request.url.path.endswith("/reviews"):
            captured.append(json.loads(request.content))
            if mode["value"] == "422":
                return httpx.Response(422, json={"message": "invalid line"})
            if mode["value"] == "timeout":
                raise httpx.ReadTimeout("timed out", request=request)
            return httpx.Response(
                201, json={"id": 42, "html_url": "https://github.example/r/42", "state": "COMMENTED"}
            )
        return httpx.Response(404)

    client = GitHubAppClient(settings, transport=httpx.MockTransport(handler))
    result = await client.create_review(
        1001,
        "octo/demo",
        7,
        commit_id="a" * 40,
        body="body <!-- marker -->",
        comments=[{"path": "a.py", "line": 2, "side": "RIGHT", "body": "comment"}],
    )
    assert result["id"] == 42
    body = captured[0]
    assert body["commit_id"] == "a" * 40
    assert body["event"] == "COMMENT"
    assert body["comments"][0] == {"path": "a.py", "line": 2, "side": "RIGHT", "body": "comment"}
    assert "approve" not in json.dumps(body).lower()

    mode["value"] = "422"
    with pytest.raises(GitHubValidationError):
        await client.create_review(1001, "octo/demo", 7, commit_id="a" * 40, body="b", comments=[])
    mode["value"] = "timeout"
    before = len(captured)
    with pytest.raises(GitHubAmbiguousError):
        await client.create_review(1001, "octo/demo", 7, commit_id="a" * 40, body="b", comments=[])
    assert len(captured) == before + 1  # POST is never retried after a timeout


@pytest.mark.asyncio
async def test_fetch_pr_snapshot_bounds_and_path_validation(
    settings: Settings,
) -> None:
    fake = FakeGitHubClient(max_changed_files=10)
    fake.add_pull_request(
        slug="octo/demo",
        number=1,
        base_files={"app.py": "x = 1\n"},
        head_files={"app.py": "x = 2\n"},
        head_sha="a" * 40,
        installation_id=1001,
    )
    # Inject an unsafe path and a patchless entry.
    fake.files[("octo/demo", 1)].append(
        {"filename": "../evil.py", "status": "added", "patch": "@@ -0,0 +1 @@\n+x\n"}
    )
    fake.files[("octo/demo", 1)].append(
        {"filename": "nopatch.py", "status": "modified", "sha": "missing"}
    )
    fetched = await fetch_pr_snapshot(
        fake,
        settings,
        installation_id=1001,
        repo_slug="octo/demo",
        number=1,
        base_sha="b" * 40,
        head_sha="a" * 40,
    )
    assert "app.py" in fetched.head_files
    assert "app.py" in fetched.base_files
    assert "evil.py" not in fetched.head_files
    assert "invalid_path_skipped" in fetched.partial_reasons
    assert "missing_patch" in fetched.partial_reasons
    with pytest.raises(TerminalError):
        await fetch_pr_snapshot(
            fake,
            settings,
            installation_id=1001,
            repo_slug="octo/demo",
            number=1,
            base_sha="b" * 40,
            head_sha="f" * 40,
        )


@pytest.mark.asyncio
async def test_fake_github_ambiguous_and_error_modes() -> None:
    fake = FakeGitHubClient()
    fake.add_pull_request(
        slug="octo/demo", number=1, base_files={}, head_files={"a.py": "x=1\n"}
    )
    fake.next_create_error = "validation"
    with pytest.raises(GitHubValidationError):
        await fake.create_review(1001, "octo/demo", 1, commit_id="a", body="b", comments=[])
    fake.next_create_error = "permission"
    with pytest.raises(GitHubPermissionError):
        await fake.create_review(1001, "octo/demo", 1, commit_id="a", body="b", comments=[])
    fake.ambiguous_on_create = True
    with pytest.raises(GitHubAmbiguousError):
        await fake.create_review(1001, "octo/demo", 1, commit_id="a", body="marker", comments=[])
    reviews = await fake.list_reviews(1001, "octo/demo", 1)
    assert reviews and reviews[-1]["body"] == "marker"
