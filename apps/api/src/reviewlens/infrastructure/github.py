from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import httpx
import jwt

from reviewlens.config import Settings
from reviewlens.errors import ReviewLensError, TerminalError, TransientError
from reviewlens.review.diffgen import generate_unified_diff
from reviewlens.review.diffparse import PathSecurityError, normalize_repo_path
from reviewlens.review.redaction import redact_text

logger = logging.getLogger(__name__)


class GitHubError(ReviewLensError):
    code = "github_error"


class GitHubNotFoundError(GitHubError):
    code = "github_not_found"


class GitHubPermissionError(GitHubError):
    code = "github_permission_denied"


class GitHubValidationError(GitHubError):
    code = "github_validation_failed"


class GitHubAmbiguousError(GitHubError):
    code = "github_ambiguous_outcome"


class GitHubUnavailableError(GitHubError):
    code = "github_unavailable"


@dataclass
class PullRequestData:
    number: int
    title: str
    author: str
    branch: str
    base_sha: str
    head_sha: str
    state: str = "open"
    is_draft: bool = False
    merged: bool = False
    repository_slug: str = ""
    installation_id: int = 0


@dataclass
class GitHubFetchResult:
    head_files: dict[str, str | bytes] = field(default_factory=dict)
    base_files: dict[str, str] = field(default_factory=dict)
    diff_text: str = ""
    diagnostics: list[str] = field(default_factory=list)
    partial_reasons: list[str] = field(default_factory=list)


class GitHubClientProtocol(Protocol):
    async def get_pull_request(
        self, installation_id: int, repo_slug: str, number: int
    ) -> PullRequestData: ...

    async def list_pull_request_files(
        self, installation_id: int, repo_slug: str, number: int
    ) -> tuple[list[dict[str, Any]], bool]: ...

    async def get_blob(self, installation_id: int, repo_slug: str, sha: str) -> bytes: ...

    async def get_contents_at_ref(
        self, installation_id: int, repo_slug: str, path: str, ref: str
    ) -> bytes | None: ...

    async def create_review(
        self,
        installation_id: int,
        repo_slug: str,
        number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
    ) -> dict[str, Any]: ...

    async def list_reviews(
        self, installation_id: int, repo_slug: str, number: int, page: int = 1
    ) -> list[dict[str, Any]]: ...

    async def list_pull_requests(
        self, installation_id: int, repo_slug: str, *, state: str = "open"
    ) -> list[PullRequestData]: ...

    async def get_installation(self, installation_id: int) -> dict[str, Any]: ...

    async def list_installations(self) -> list[dict[str, Any]]: ...

    async def list_installation_repositories(
        self, installation_id: int
    ) -> tuple[list[dict[str, Any]], bool]: ...


class GitHubAppClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        sleeper: Any | None = None,
        random_source: random.Random | None = None,
    ) -> None:
        self.settings = settings
        self.base_url = (base_url or settings.github_api_base_url).rstrip("/")
        self._transport = transport
        self._sleeper = sleeper or asyncio.sleep
        self._random = random_source or random.Random()
        self._token_cache: dict[int, tuple[str, datetime]] = {}
        self._token_lock = asyncio.Lock()
        self._jwt_cache: tuple[str, datetime] | None = None

    def _app_jwt(self) -> str:
        now = datetime.now(UTC)
        if self._jwt_cache is not None:
            token, expires = self._jwt_cache
            if expires - timedelta(seconds=60) > now:
                return token
        if not self.settings.github_app_id or not self.settings.github_private_key_path:
            raise GitHubUnavailableError("GitHub App credentials are not configured")
        try:
            key = Path(self.settings.github_private_key_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise GitHubUnavailableError("GitHub App private key unavailable") from exc
        payload = {
            "iat": int(now.timestamp()) - 60,
            "exp": int(now.timestamp()) + 540,
            "iss": str(self.settings.github_app_id),
        }
        encoded = jwt.encode(payload, key, algorithm="RS256")
        self._jwt_cache = (encoded, now + timedelta(minutes=9))
        return encoded

    async def _installation_token(self, installation_id: int, *, force_refresh: bool = False) -> str:
        async with self._token_lock:
            now = datetime.now(UTC)
            cached = self._token_cache.get(installation_id)
            if cached is not None and not force_refresh:
                token, expires = cached
                if expires - timedelta(seconds=60) > now:
                    return token
            app_jwt = self._app_jwt()
            headers = self._headers(app_jwt)
            async with self._client() as client:
                response = await client.post(
                    f"/app/installations/{installation_id}/access_tokens",
                    headers=headers,
                )
            if response.status_code in {401, 403, 404}:
                raise GitHubPermissionError("installation token request rejected")
            if response.status_code >= 500 or response.status_code == 429:
                raise TransientError("github_installation_token_unavailable")
            if response.status_code not in {200, 201}:
                raise GitHubError(f"installation token failed: {response.status_code}")
            data = response.json()
            token = str(data.get("token", ""))
            expires_raw = str(data.get("expires_at", ""))
            if not token:
                raise GitHubError("installation token missing")
            try:
                expires = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
            except ValueError:
                expires = now + timedelta(minutes=50)
            self._token_cache[installation_id] = (token, expires)
            return token

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(20.0, connect=10.0),
            transport=self._transport,
            follow_redirects=False,
        )

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": self.settings.github_api_version,
            "User-Agent": "ReviewLens/0.1",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        installation_id: int | None = None,
        app_auth: bool = False,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_retry: bool = True,
        ambiguous_on_timeout: bool = False,
        max_attempts: int = 3,
    ) -> httpx.Response:
        attempts = max_attempts if allow_retry else 1
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            token = self._app_jwt() if app_auth else await self._installation_token(installation_id or 0)
            try:
                async with self._client() as client:
                    response = await client.request(
                        method,
                        path,
                        headers=self._headers(token),
                        params=params,
                        json=json_body,
                    )
            except httpx.TimeoutException as exc:
                if ambiguous_on_timeout:
                    raise GitHubAmbiguousError("github_request_timeout_ambiguous") from exc
                last_error = TransientError("github_timeout")
                if attempt >= attempts:
                    break
                await self._sleep_backoff(attempt, None)
                continue
            except httpx.HTTPError as exc:
                if ambiguous_on_timeout and method != "GET":
                    raise GitHubAmbiguousError("github_transport_ambiguous") from exc
                last_error = TransientError("github_transport_error")
                if attempt >= attempts:
                    break
                await self._sleep_backoff(attempt, None)
                continue

            if response.status_code == 401 and not app_auth and attempt < attempts:
                await self._installation_token(installation_id or 0, force_refresh=True)
                continue
            if response.status_code in {403, 404}:
                if self._is_rate_limited(response):
                    if attempt >= attempts:
                        raise GitHubUnavailableError("github_rate_limited")
                    await self._sleep_backoff(attempt, self._retry_after(response))
                    continue
                if response.status_code == 403:
                    raise GitHubPermissionError("github_permission_denied")
                raise GitHubNotFoundError("github_not_found")
            if response.status_code == 429:
                if attempt >= attempts:
                    raise GitHubUnavailableError("github_rate_limited")
                await self._sleep_backoff(attempt, self._retry_after(response))
                continue
            if response.status_code >= 500:
                if ambiguous_on_timeout and method != "GET":
                    raise GitHubAmbiguousError("github_server_ambiguous")
                last_error = TransientError("github_server_error")
                if attempt >= attempts:
                    break
                await self._sleep_backoff(attempt, self._retry_after(response))
                continue
            return response
        if isinstance(last_error, ReviewLensError):
            raise last_error
        raise TransientError("github_request_failed")

    def _is_rate_limited(self, response: httpx.Response) -> bool:
        if response.headers.get("x-ratelimit-remaining") == "0":
            return True
        if "retry-after" in response.headers:
            return True
        body = response.text.lower()
        return "secondary rate limit" in body or "rate limit" in body

    def _retry_after(self, response: httpx.Response) -> float | None:
        value = response.headers.get("retry-after")
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                return 1.0
        reset = response.headers.get("x-ratelimit-reset")
        if reset:
            try:
                return max(0.0, float(reset) - time.time())
            except ValueError:
                return None
        return None

    async def _sleep_backoff(self, attempt: int, retry_after: float | None) -> None:
        if retry_after is not None:
            delay = min(retry_after, 30.0)
        else:
            delay = min(30.0, 0.5 * (2 ** (attempt - 1)))
            delay += self._random.uniform(0, min(1.0, delay * 0.25))
        await self._sleeper(delay)

    async def get_pull_request(
        self, installation_id: int, repo_slug: str, number: int
    ) -> PullRequestData:
        response = await self._request(
            "GET", f"/repos/{repo_slug}/pulls/{number}", installation_id=installation_id
        )
        if response.status_code == 404:
            raise GitHubNotFoundError("pull_request_not_found")
        if response.status_code != 200:
            raise GitHubError(f"get_pull_request failed: {response.status_code}")
        data = response.json()
        user = data.get("user") or {}
        head = data.get("head") or {}
        base = data.get("base") or {}
        return PullRequestData(
            number=int(data.get("number", number)),
            title=str(data.get("title", ""))[:300],
            author=str(user.get("login", ""))[:120],
            branch=str(head.get("ref", ""))[:200],
            base_sha=str(base.get("sha", "")),
            head_sha=str(head.get("sha", "")),
            state=str(data.get("state", "open")).lower(),
            is_draft=bool(data.get("draft", False)),
            merged=bool(data.get("merged", False)),
            repository_slug=repo_slug,
            installation_id=installation_id,
        )

    async def list_pull_request_files(
        self, installation_id: int, repo_slug: str, number: int
    ) -> tuple[list[dict[str, Any]], bool]:
        max_files = self.settings.max_changed_files
        files: list[dict[str, Any]] = []
        truncated = False
        per_page = min(100, max(1, max_files))
        page = 1
        while page <= 10:
            response = await self._request(
                "GET",
                f"/repos/{repo_slug}/pulls/{number}/files",
                installation_id=installation_id,
                params={"per_page": per_page, "page": page},
            )
            if response.status_code != 200:
                raise GitHubError(f"list_files failed: {response.status_code}")
            batch = response.json()
            if not isinstance(batch, list):
                raise GitHubError("malformed file list")
            files.extend(item for item in batch if isinstance(item, dict))
            if len(batch) < per_page:
                break
            if len(files) >= max_files:
                truncated = True
                break
            page += 1
        if len(files) > max_files:
            files = files[:max_files]
            truncated = True
        return files, truncated

    async def get_blob(self, installation_id: int, repo_slug: str, sha: str) -> bytes:
        response = await self._request(
            "GET", f"/repos/{repo_slug}/git/blobs/{sha}", installation_id=installation_id
        )
        if response.status_code != 200:
            raise GitHubNotFoundError("blob_not_found")
        data = response.json()
        if data.get("encoding") != "base64":
            raise GitHubError("unsupported blob encoding")
        try:
            return base64.b64decode(data.get("content", ""), validate=False)
        except (ValueError, TypeError) as exc:
            raise GitHubError("malformed blob") from exc

    async def get_contents_at_ref(
        self, installation_id: int, repo_slug: str, path: str, ref: str
    ) -> bytes | None:
        try:
            safe_path = normalize_repo_path(path)
        except PathSecurityError:
            return None
        encoded = quote(safe_path, safe="/")
        response = await self._request(
            "GET",
            f"/repos/{repo_slug}/contents/{encoded}",
            installation_id=installation_id,
            params={"ref": ref},
        )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            return None
        data = response.json()
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        size = int(data.get("size", 0) or 0)
        if size > self.settings.max_file_bytes:
            return None
        if data.get("encoding") != "base64":
            return None
        try:
            return base64.b64decode(data.get("content", ""), validate=False)
        except (ValueError, TypeError):
            return None

    async def create_review(
        self,
        installation_id: int,
        repo_slug: str,
        number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "body": body,
            "event": "COMMENT",
        }
        if comments:
            payload["comments"] = comments
        response = await self._request(
            "POST",
            f"/repos/{repo_slug}/pulls/{number}/reviews",
            installation_id=installation_id,
            json_body=payload,
            allow_retry=False,
            ambiguous_on_timeout=True,
        )
        if response.status_code in {200, 201}:
            data = response.json()
            return {
                "id": data.get("id"),
                "html_url": data.get("html_url", ""),
                "state": data.get("state", "COMMENTED"),
            }
        if response.status_code == 422:
            raise GitHubValidationError("github_rejected_review")
        if response.status_code in {401, 403}:
            raise GitHubPermissionError("github_publish_forbidden")
        if response.status_code == 404:
            raise GitHubNotFoundError("github_review_not_found")
        raise GitHubError(f"create_review failed: {response.status_code}")

    async def list_reviews(
        self, installation_id: int, repo_slug: str, number: int, page: int = 1
    ) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            f"/repos/{repo_slug}/pulls/{number}/reviews",
            installation_id=installation_id,
            params={"per_page": 100, "page": page},
        )
        if response.status_code != 200:
            raise GitHubError(f"list_reviews failed: {response.status_code}")
        data = response.json()
        return data if isinstance(data, list) else []

    async def list_pull_requests(
        self, installation_id: int, repo_slug: str, *, state: str = "open"
    ) -> list[PullRequestData]:
        results: list[PullRequestData] = []
        seen: set[int] = set()
        per_page = 100
        for page in range(1, 11):
            response = await self._request(
                "GET",
                f"/repos/{repo_slug}/pulls",
                installation_id=installation_id,
                params={"state": state, "per_page": per_page, "page": page},
            )
            if response.status_code != 200:
                raise GitHubError(f"list_pulls failed: {response.status_code}")
            data = response.json()
            if not isinstance(data, list):
                break
            for item in data:
                if not isinstance(item, dict):
                    continue
                number = int(item.get("number", 0))
                if number in seen:
                    continue
                seen.add(number)
                user = item.get("user") or {}
                head = item.get("head") or {}
                base = item.get("base") or {}
                results.append(
                    PullRequestData(
                        number=number,
                        title=str(item.get("title", ""))[:300],
                        author=str(user.get("login", ""))[:120],
                        branch=str(head.get("ref", ""))[:200],
                        base_sha=str(base.get("sha", "")),
                        head_sha=str(head.get("sha", "")),
                        state=str(item.get("state", "open")).lower(),
                        is_draft=bool(item.get("draft", False)),
                        merged=bool(item.get("merged", False)),
                        repository_slug=repo_slug,
                        installation_id=installation_id,
                    )
                )
            if len(data) < per_page:
                break
        return results

    async def get_installation(self, installation_id: int) -> dict[str, Any]:
        response = await self._request(
            "GET", f"/app/installations/{installation_id}", app_auth=True
        )
        if response.status_code != 200:
            raise GitHubPermissionError("installation_unavailable")
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def list_installations(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen: set[int] = set()
        for page in range(1, 6):
            response = await self._request(
                "GET",
                "/app/installations",
                app_auth=True,
                params={"per_page": 100, "page": page},
            )
            if response.status_code != 200:
                raise GitHubPermissionError("installations_unavailable")
            data = response.json()
            if not isinstance(data, list):
                break
            for item in data:
                if not isinstance(item, dict):
                    continue
                try:
                    installation_id = int(item.get("id", 0))
                except (TypeError, ValueError):
                    continue
                if installation_id <= 0 or installation_id in seen:
                    continue
                seen.add(installation_id)
                results.append(item)
            if len(data) < 100:
                break
        return results

    async def list_installation_repositories(
        self, installation_id: int
    ) -> tuple[list[dict[str, Any]], bool]:
        repositories: list[dict[str, Any]] = []
        seen: set[int] = set()
        truncated = False
        for page in range(1, 11):
            response = await self._request(
                "GET",
                "/installation/repositories",
                installation_id=installation_id,
                params={"per_page": 100, "page": page},
            )
            if response.status_code != 200:
                raise GitHubError(f"list_installation_repositories failed: {response.status_code}")
            data = response.json()
            if not isinstance(data, dict):
                raise GitHubError("malformed installation repository list")
            batch = data.get("repositories")
            if not isinstance(batch, list):
                batch = []
            for item in batch:
                if not isinstance(item, dict):
                    continue
                try:
                    repository_id = int(item.get("id", 0))
                except (TypeError, ValueError):
                    continue
                if repository_id <= 0 or repository_id in seen:
                    continue
                seen.add(repository_id)
                repositories.append(item)
            total_count = int(data.get("total_count", len(repositories)) or 0)
            if len(batch) < 100:
                if total_count > len(repositories):
                    truncated = True
                break
            if page == 10:
                truncated = True
        return repositories, truncated


def _file_entry(
    path: str,
    *,
    status: str,
    base_content: str | None,
    head_content: str | None,
    previous_path: str | None = None,
) -> dict[str, Any]:
    old_path = previous_path or path
    if base_content is not None and head_content is not None:
        diff = generate_unified_diff({old_path: base_content}, {path: head_content})
        lines = diff.splitlines()
        start = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
        patch = "\n".join(lines[start:])
    else:
        patch = ""
    return {
        "filename": path,
        "previous_filename": previous_path,
        "status": status,
        "patch": patch,
        "additions": 0,
        "deletions": 0,
        "changes": 0,
    }


PAT_INSTALLATION_ID = 999000001


class GitHubPatClient:
    """Explicitly read-only GitHub REST client backed by a personal access token.

    Never implements write operations; create_review is rejected. Intended for local read-only
    validation of selected repositories only (GITHUB_ALLOWED_REPOSITORIES).
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
    ) -> None:
        if not settings.github_pat:
            raise GitHubUnavailableError("GitHub PAT is not configured")
        self.settings = settings
        self.base_url = (base_url or settings.github_api_base_url).rstrip("/")
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.github_pat}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": self.settings.github_api_version,
        }

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> httpx.Response:
        async with httpx.AsyncClient(timeout=30.0, transport=self._transport) as client:
            response = await client.get(
                f"{self.base_url}{path}", headers=self._headers(), params=params
            )
        if response.status_code == 404:
            raise GitHubNotFoundError("github_not_found")
        if response.status_code in {401, 403}:
            raise GitHubPermissionError("github_pat_permission_denied")
        if response.status_code == 429:
            raise TransientError("github_rate_limited")
        if response.status_code >= 500:
            raise TransientError("github_unavailable")
        if response.status_code != 200:
            raise GitHubError(f"github_pat_error:{response.status_code}")
        return response

    async def get_pull_request(
        self, installation_id: int, repo_slug: str, number: int
    ) -> PullRequestData:
        del installation_id
        response = await self._get(f"/repos/{repo_slug}/pulls/{number}")
        data = response.json()
        if not isinstance(data, dict):
            raise GitHubError("invalid_pull_request_response")
        user = data.get("user") or {}
        head = data.get("head") or {}
        base = data.get("base") or {}
        return PullRequestData(
            number=int(data.get("number", number)),
            title=str(data.get("title", ""))[:300],
            author=str(user.get("login", ""))[:120],
            branch=str(head.get("ref", ""))[:200],
            base_sha=str(base.get("sha", "")),
            head_sha=str(head.get("sha", "")),
            state=str(data.get("state", "open")).lower(),
            is_draft=bool(data.get("draft", False)),
            merged=bool(data.get("merged", False)),
            repository_slug=repo_slug,
            installation_id=PAT_INSTALLATION_ID,
        )

    async def list_pull_request_files(
        self, installation_id: int, repo_slug: str, number: int
    ) -> tuple[list[dict[str, Any]], bool]:
        del installation_id
        files: list[dict[str, Any]] = []
        truncated = False
        for page in range(1, 11):
            response = await self._get(
                f"/repos/{repo_slug}/pulls/{number}/files",
                params={"per_page": 100, "page": page},
            )
            batch = response.json()
            if not isinstance(batch, list):
                raise GitHubError("invalid_pull_files_response")
            for item in batch:
                if isinstance(item, dict):
                    files.append(item)
            if len(batch) < 100:
                break
            if page == 10:
                truncated = True
        return files, truncated

    async def get_blob(self, installation_id: int, repo_slug: str, sha: str) -> bytes:
        del installation_id
        response = await self._get(f"/repos/{repo_slug}/git/blobs/{sha}")
        data = response.json()
        if not isinstance(data, dict):
            raise GitHubError("invalid_blob_response")
        if data.get("encoding") == "base64":
            try:
                return base64.b64decode(str(data.get("content", "")))
            except Exception as exc:
                raise GitHubError("invalid_blob_encoding") from exc
        raise GitHubError("unsupported_blob_encoding")

    async def get_contents_at_ref(
        self, installation_id: int, repo_slug: str, path: str, ref: str
    ) -> bytes | None:
        del installation_id
        encoded = quote(path, safe="/")
        try:
            response = await self._get(
                f"/repos/{repo_slug}/contents/{encoded}", params={"ref": ref}
            )
        except GitHubNotFoundError:
            return None
        data = response.json()
        if isinstance(data, list) or not isinstance(data, dict):
            return None
        if data.get("encoding") != "base64":
            return None
        try:
            return base64.b64decode(str(data.get("content", "")))
        except Exception:
            return None

    async def create_review(
        self,
        installation_id: int,
        repo_slug: str,
        number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        del installation_id, repo_slug, number, commit_id, body, comments
        raise GitHubPermissionError("github_pat_read_only")

    async def list_reviews(
        self, installation_id: int, repo_slug: str, number: int, page: int = 1
    ) -> list[dict[str, Any]]:
        del installation_id
        response = await self._get(
            f"/repos/{repo_slug}/pulls/{number}/reviews",
            params={"per_page": 100, "page": page},
        )
        data = response.json()
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    async def list_pull_requests(
        self, installation_id: int, repo_slug: str, *, state: str = "open"
    ) -> list[PullRequestData]:
        del installation_id
        results: list[PullRequestData] = []
        seen: set[int] = set()
        for page in range(1, 11):
            response = await self._get(
                f"/repos/{repo_slug}/pulls",
                params={"state": state, "per_page": 100, "page": page},
            )
            batch = response.json()
            if not isinstance(batch, list):
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                number = int(item.get("number", 0))
                if number in seen:
                    continue
                seen.add(number)
                user = item.get("user") or {}
                head = item.get("head") or {}
                base = item.get("base") or {}
                results.append(
                    PullRequestData(
                        number=number,
                        title=str(item.get("title", ""))[:300],
                        author=str(user.get("login", ""))[:120],
                        branch=str(head.get("ref", ""))[:200],
                        base_sha=str(base.get("sha", "")),
                        head_sha=str(head.get("sha", "")),
                        state=str(item.get("state", "open")).lower(),
                        is_draft=bool(item.get("draft", False)),
                        merged=bool(item.get("merged", False)),
                        repository_slug=repo_slug,
                        installation_id=PAT_INSTALLATION_ID,
                    )
                )
            if len(batch) < 100:
                break
        return results

    async def get_installation(self, installation_id: int) -> dict[str, Any]:
        return {"id": installation_id, "account": {"login": "pat-readonly"}, "suspended_at": None}

    async def list_installations(self) -> list[dict[str, Any]]:
        return [
            {
                "id": PAT_INSTALLATION_ID,
                "account": {"login": "pat-readonly"},
                "suspended_at": None,
            }
        ]

    async def list_installation_repositories(
        self, installation_id: int
    ) -> tuple[list[dict[str, Any]], bool]:
        del installation_id
        allowlist = sorted(self.settings.github_allowed_repositories)
        if not allowlist:
            return [], False
        repositories: list[dict[str, Any]] = []
        for slug in allowlist[:100]:
            try:
                response = await self._get(f"/repos/{slug}")
            except GitHubError:
                continue
            item = response.json()
            if isinstance(item, dict) and item.get("id"):
                repositories.append(
                    {
                        "id": int(item["id"]),
                        "full_name": str(item.get("full_name", slug)),
                        "name": str(item.get("name", slug.split("/")[-1])),
                    }
                )
        return repositories, False


class FakeGitHubClient:
    """In-memory GitHub stub for tests and fake publishing flows."""

    def __init__(self, *, max_changed_files: int = 100, max_file_bytes: int = 1024 * 1024) -> None:
        self.pull_requests: dict[tuple[str, int], PullRequestData] = {}
        self.files: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.blobs: dict[str, bytes] = {}
        self.reviews: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.review_requests: list[dict[str, Any]] = []
        self.max_changed_files = max_changed_files
        self.max_file_bytes = max_file_bytes
        self.ambiguous_on_create = False
        self.next_create_error: str | None = None
        self.installation_valid = True
        self.installations: dict[int, dict[str, Any]] = {}
        self.app_installations: list[dict[str, Any]] = []
        self.installation_repositories: dict[int, list[dict[str, Any]]] = {}
        self.installation_repositories_truncated = False
        self.get_pr_calls = 0

    def add_pull_request(
        self,
        *,
        slug: str,
        number: int,
        base_files: dict[str, str],
        head_files: dict[str, str],
        title: str = "Fixture PR",
        author: str = "fixture-author",
        branch: str = "feature/fixture",
        base_sha: str = "0" * 40,
        head_sha: str | None = None,
        installation_id: int = 1001,
        state: str = "open",
        is_draft: bool = False,
        renames: dict[str, str] | None = None,
    ) -> PullRequestData:
        head_sha = head_sha or hashlib.sha256(
            "\n".join(f"{k}:{v}" for k, v in sorted(head_files.items())).encode()
        ).hexdigest()[:40]
        pr = PullRequestData(
            number=number,
            title=title,
            author=author,
            branch=branch,
            base_sha=base_sha,
            head_sha=head_sha,
            state=state,
            is_draft=is_draft,
            repository_slug=slug,
            installation_id=installation_id,
        )
        self.pull_requests[(slug, number)] = pr
        entries: list[dict[str, Any]] = []
        rename_map = renames or {}
        for path in sorted(set(base_files) | set(head_files) | set(rename_map)):
            new_path = rename_map.get(path, path)
            base_content = base_files.get(path)
            head_content = head_files.get(new_path)
            if path in rename_map:
                status = "renamed"
                previous = path
            elif base_content is None:
                status = "added"
                previous = None
            elif head_content is None:
                status = "removed"
                previous = None
            else:
                status = "modified"
                previous = None
            entry = _file_entry(
                new_path,
                status=status,
                base_content=base_content,
                head_content=head_content,
                previous_path=previous,
            )
            for content in (head_content,):
                if content is not None:
                    data = content.encode("utf-8")
                    sha = hashlib.sha1(data).hexdigest()
                    self.blobs[sha] = data
                    entry["sha"] = sha
            if base_content is not None:
                data = base_content.encode("utf-8")
                sha = hashlib.sha1(data).hexdigest()
                self.blobs[sha] = data
            entries.append(entry)
        self.files[(slug, number)] = entries
        self.reviews.setdefault((slug, number), [])
        self.installations.setdefault(installation_id, {"id": installation_id, "suspended_at": None})
        return pr

    async def get_pull_request(
        self, installation_id: int, repo_slug: str, number: int
    ) -> PullRequestData:
        self.get_pr_calls += 1
        pr = self.pull_requests.get((repo_slug, number))
        if pr is None:
            raise GitHubNotFoundError("pull_request_not_found")
        return pr

    async def list_pull_request_files(
        self, installation_id: int, repo_slug: str, number: int
    ) -> tuple[list[dict[str, Any]], bool]:
        entries = list(self.files.get((repo_slug, number), []))
        if len(entries) > self.max_changed_files:
            return entries[: self.max_changed_files], True
        return entries, False

    async def get_blob(self, installation_id: int, repo_slug: str, sha: str) -> bytes:
        if sha not in self.blobs:
            raise GitHubNotFoundError("blob_not_found")
        return self.blobs[sha]

    async def get_contents_at_ref(
        self, installation_id: int, repo_slug: str, path: str, ref: str
    ) -> bytes | None:
        del installation_id, repo_slug, ref
        for entries in self.files.values():
            for entry in entries:
                if entry["filename"] == path and entry.get("sha") in self.blobs:
                    return self.blobs[entry["sha"]]
        return None

    async def create_review(
        self,
        installation_id: int,
        repo_slug: str,
        number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self.review_requests.append(
            {
                "installation_id": installation_id,
                "slug": repo_slug,
                "number": number,
                "commit_id": commit_id,
                "body": body,
                "comments": comments,
            }
        )
        if self.next_create_error == "timeout_before":
            self.next_create_error = None
            raise GitHubAmbiguousError("timeout_before_create")
        if self.next_create_error == "validation":
            self.next_create_error = None
            raise GitHubValidationError("github_rejected_review")
        if self.next_create_error == "permission":
            self.next_create_error = None
            raise GitHubPermissionError("github_publish_forbidden")
        review_index = len(self.reviews.get((repo_slug, number), []))
        review = {
            "id": 9000 + review_index,
            "html_url": (
                f"https://github.example/{repo_slug}/pull/{number}"
                f"#pullrequestreview-{review_index}"
            ),
            "state": "COMMENTED",
            "commit_id": commit_id,
            "body": body,
            "comments": comments,
        }
        self.reviews.setdefault((repo_slug, number), []).append(review)
        if self.ambiguous_on_create or self.next_create_error == "timeout_after":
            self.next_create_error = None
            raise GitHubAmbiguousError("timeout_after_create")
        return {"id": review["id"], "html_url": review["html_url"], "state": review["state"]}

    async def list_reviews(
        self, installation_id: int, repo_slug: str, number: int, page: int = 1
    ) -> list[dict[str, Any]]:
        del installation_id, page
        return list(self.reviews.get((repo_slug, number), []))

    async def list_pull_requests(
        self, installation_id: int, repo_slug: str, *, state: str = "open"
    ) -> list[PullRequestData]:
        del installation_id
        return [
            pr
            for (slug, _number), pr in self.pull_requests.items()
            if slug == repo_slug and (state == "all" or pr.state == state)
        ]

    async def get_installation(self, installation_id: int) -> dict[str, Any]:
        if not self.installation_valid:
            raise GitHubPermissionError("installation_unavailable")
        return self.installations.get(
            installation_id, {"id": installation_id, "suspended_at": None}
        )

    async def list_installations(self) -> list[dict[str, Any]]:
        if not self.installation_valid:
            raise GitHubPermissionError("installations_unavailable")
        if self.app_installations:
            return list(self.app_installations)
        return [
            {"id": installation_id, **self.installations.get(installation_id, {})}
            for installation_id in sorted(self.installations)
        ]

    async def list_installation_repositories(
        self, installation_id: int
    ) -> tuple[list[dict[str, Any]], bool]:
        if not self.installation_valid:
            raise GitHubPermissionError("installation_unavailable")
        return list(self.installation_repositories.get(installation_id, [])), self.installation_repositories_truncated


async def fetch_pr_snapshot(
    client: GitHubClientProtocol,
    settings: Settings,
    *,
    installation_id: int,
    repo_slug: str,
    number: int,
    base_sha: str,
    head_sha: str,
) -> GitHubFetchResult:
    result = GitHubFetchResult()
    pr = await client.get_pull_request(installation_id, repo_slug, number)
    if pr.head_sha != head_sha:
        raise TerminalError("pr_head_changed")
    if pr.merged or pr.state == "closed":
        result.partial_reasons.append("pr_closed")
    files, truncated = await client.list_pull_request_files(installation_id, repo_slug, number)
    if truncated:
        result.partial_reasons.append("file_count_limit")
        result.diagnostics.append("github_file_list_truncated")
    diff_sections: list[str] = []
    total_diff_bytes = 0
    total_bytes = 0
    base_fetches = 0
    seen_lower: dict[str, str] = {}
    for item in files:
        raw_path = str(item.get("filename", ""))
        try:
            path = normalize_repo_path(raw_path)
        except PathSecurityError:
            result.partial_reasons.append("invalid_path_skipped")
            result.diagnostics.append("invalid_path_skipped")
            continue
        previous_raw = item.get("previous_filename")
        previous: str | None = None
        if previous_raw:
            try:
                previous = normalize_repo_path(str(previous_raw))
            except PathSecurityError:
                result.partial_reasons.append("invalid_path_skipped")
                continue
        lowered = path.lower()
        if lowered in seen_lower and seen_lower[lowered] != path:
            result.partial_reasons.append("case_collision")
            continue
        seen_lower[lowered] = path
        status = str(item.get("status", "modified"))
        patch = item.get("patch")
        if not patch and status != "removed":
            result.partial_reasons.append("missing_patch")
        old_path = previous or path
        header = [f"diff --git a/{old_path} b/{path}"]
        if status == "added":
            header.append("new file mode 100644")
            header.extend(["--- /dev/null", f"+++ b/{path}"])
        elif status == "removed":
            header.append("deleted file mode 100644")
            header.extend([f"--- a/{old_path}", "+++ /dev/null"])
        elif status == "renamed":
            header.extend([f"rename from {old_path}", f"rename to {path}"])
            header.extend([f"--- a/{old_path}", f"+++ b/{path}"])
        else:
            header.extend([f"--- a/{old_path}", f"+++ b/{path}"])
        section = ""
        if patch:
            section = "\n".join(header) + "\n" + str(patch)
        elif status == "removed":
            section = "\n".join(header)
        if section:
            section_bytes = len(section.encode("utf-8"))
            if total_diff_bytes + section_bytes > settings.max_diff_bytes:
                result.partial_reasons.append("diff_size_limit")
                result.diagnostics.append("github_diff_size_limit")
                break
            total_diff_bytes += section_bytes
            diff_sections.append(section)
        # Fetch head content for text files within bounds.
        if status != "removed":
            blob_sha = item.get("sha")
            if blob_sha:
                try:
                    data = await client.get_blob(installation_id, repo_slug, str(blob_sha))
                except GitHubNotFoundError:
                    result.partial_reasons.append("blob_missing")
                    continue
                if len(data) > settings.max_file_bytes:
                    result.partial_reasons.append("file_size_limit")
                    continue
                total_bytes += len(data)
                if total_bytes > settings.max_snapshot_bytes or len(result.head_files) >= settings.max_changed_files:
                    result.partial_reasons.append("snapshot_size_limit")
                    break
                result.head_files[path] = data
            else:
                result.partial_reasons.append("blob_missing")
        # Fetch bounded base content for modified/renamed files for side-by-side view.
        if status in {"modified", "renamed"} and base_fetches < 30:
            base_fetches += 1
            try:
                base_data = await client.get_contents_at_ref(
                    installation_id, repo_slug, old_path, base_sha
                )
            except GitHubError:
                base_data = None
            if base_data is not None and len(base_data) <= settings.max_file_bytes:
                try:
                    result.base_files[old_path] = base_data.decode("utf-8")
                except UnicodeDecodeError:
                    pass
    result.diff_text = "\n".join(diff_sections) + ("\n" if diff_sections else "")
    result.partial_reasons = sorted(set(result.partial_reasons))[:10]
    logger.info(
        "github_snapshot_fetched",
        extra={
            "stage": "fetch",
            "status": "partial" if result.partial_reasons else "completed",
        },
    )
    return result


def github_repo_allowed(settings: Settings, slug: str) -> bool:
    allowlist = settings.github_allowlist
    if not allowlist:
        return True
    return slug.strip().lower() in allowlist


def load_github_client(settings: Settings) -> GitHubClientProtocol:
    if not settings.github_enabled:
        raise GitHubUnavailableError("GitHub integration is disabled")
    if settings.github_auth_mode == "pat":
        return GitHubPatClient(settings)
    return GitHubAppClient(settings)


def sanitize_error_message(text: str) -> str:
    return redact_text(text)[:500]


__all__ = [
    "FakeGitHubClient",
    "GitHubAmbiguousError",
    "GitHubAppClient",
    "GitHubFetchResult",
    "GitHubNotFoundError",
    "GitHubPatClient",
    "GitHubPermissionError",
    "GitHubUnavailableError",
    "GitHubValidationError",
    "PullRequestData",
    "fetch_pr_snapshot",
    "load_github_client",
]
