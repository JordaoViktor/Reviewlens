from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from reviewlens.api.app import create_app
from reviewlens.config import Settings
from reviewlens.domain.enums import Role
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import FakeGitHubClient
from reviewlens.infrastructure.security import create_preview_token
from tests.conftest import login, sign_webhook
from tests.helpers import (
    create_github_repository,
    create_user_with_workspace,
    run_jobs_once,
    session_scope,
)

BASE_CONTENT = "import requests\n\ndef call(url):\n    return requests.get(url, timeout=5)\n"
HEAD_CONTENT = (
    "import requests\n"
    "import subprocess\n"
    "\n"
    "\n"
    "def call(url):\n"
    "    return requests.get(url)\n"
    "\n"
    "\n"
    "def run(cmd):\n"
    "    return subprocess.run(cmd, shell=True)\n"
    "\n"
    "\n"
    "def danger(x):\n"
    "    return eval(x)\n"
)


async def _setup_run(
    settings: Settings,
    *,
    email: str = "gh@example.test",
    head_sha: str = "a" * 40,
    base_content: str = BASE_CONTENT,
    head_content: str = HEAD_CONTENT,
    number: int = 7,
) -> tuple[httpx.AsyncClient, FakeGitHubClient, dict[str, Any], str, str]:
    async with session_scope(settings) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email=email, password="GithubPass!12345"
        )
        installation, repo = await create_github_repository(
            session, workspace_id=workspace.id, owner_id=user.id, slug="octo/demo"
        )
        await session.commit()
        workspace_id = workspace.id
        repo_id = repo.id
        github_installation_id = installation.github_installation_id
    fake = FakeGitHubClient()
    fake.add_pull_request(
        slug="octo/demo",
        number=number,
        base_files={"app.py": base_content},
        head_files={"app.py": head_content},
        head_sha=head_sha,
        base_sha="b" * 40,
        installation_id=github_installation_id,
    )
    app = create_app(settings)
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    client.app = app  # type: ignore[attr-defined]
    payload = {
        "action": "opened",
        "installation": {"id": github_installation_id},
        "repository": {"id": 555, "full_name": "octo/demo"},
        "pull_request": {
            "number": number,
            "title": "Feature PR",
            "user": {"login": "octo-user"},
            "head": {"sha": head_sha, "ref": "feature"},
            "base": {"sha": "b" * 40, "ref": "main"},
            "state": "open",
            "draft": False,
            "merged": False,
        },
    }
    raw = json.dumps(payload).encode()
    response = await client.post(
        "/webhooks/github",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-github-event": "pull_request",
            "x-github-delivery": "delivery-pub-1",
            "x-hub-signature-256": sign_webhook(settings.github_webhook_secret, raw),
        },
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["review_run_id"]
    await run_jobs_once(settings, github_client=fake)
    async with session_scope(settings) as session:
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run is not None
        assert run.status == "completed"
    await login(client, email, "GithubPass!12345")
    return (
        client,
        fake,
        {"workspace_id": workspace_id, "repo_id": repo_id, "run_id": run_id},
        run_id,
        github_installation_id,
    )


async def _preview_and_publish(
    client: httpx.AsyncClient, run_id: str, *, fingerprints: list[str] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = await client.post(
        f"/api/v1/reviews/{run_id}/publication-preview",
        json={"fingerprints": fingerprints},
    )
    assert preview.status_code == 200, preview.text
    publish = await client.post(
        f"/api/v1/reviews/{run_id}/publish",
        json={"preview_token": preview.json()["preview_token"]},
    )
    assert publish.status_code == 202, publish.text
    return preview.json(), publish.json()


@pytest.mark.asyncio
async def test_human_approved_publish_flow_and_anchor_safety(
    github_settings: Settings,
) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        preview, publication = await _preview_and_publish(client, run_id)
        assert preview["destination"] == "octo/demo#7"
        assert preview["demonstration_blocked"] is False
        assert preview["selected_count"] >= 2
        assert preview["inline_count"] >= 1
        assert preview["head_sha"] == "a" * 40
        assert publication["state"] == "pending"
        assert publication["head_sha"] == "a" * 40
        assert len(publication["selected_fingerprints"]) == preview["selected_count"]

        # Idempotent publish returns the same durable publication and does not enqueue twice.
        again = await client.post(
            f"/api/v1/reviews/{run_id}/publish",
            json={"preview_token": preview["preview_token"]},
        )
        assert again.status_code == 202
        assert again.json()["id"] == publication["id"]
        async with session_scope(github_settings) as session:
            pubs = list((await session.execute(select(models.ReviewPublication))).scalars())
            assert len(pubs) == 1
            outbox = list(
                (await session.execute(select(models.OutboxEvent))).scalars()
            )
            assert sum(1 for e in outbox if e.event_type == "publication.requested") == 1

        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        async with session_scope(github_settings) as session:
            pub = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication["id"])
            )
            assert pub.state == "published"
            assert pub.remote_review_id
            assert pub.remote_url
            assert pub.attempts == 1

        assert len(fake.review_requests) == 1
        request = fake.review_requests[0]
        assert request["commit_id"] == "a" * 40
        assert request["slug"] == "octo/demo" and request["number"] == 7
        assert "reviewlens:publication:" in request["body"]
        assert "human-approved" in request["body"].lower()
        assert all(
            c["side"] == "RIGHT" and c["line"] >= 1 and c["path"] == "app.py"
            for c in request["comments"]
        )
        # Only COMMENT reviews are produced; no approval/request-changes/merge.
        serialized = json.dumps(fake.review_requests)
        assert "request_changes" not in serialized
        assert "APPROVE" not in serialized
        assert "event" not in request
        assert len(fake.review_requests) == 1
        # Replay of a completed publication job is a safe no-op.
        from reviewlens.publishing.service import process_publication_job

        async with session_scope(github_settings) as session:
            await process_publication_job(
                session,
                settings=github_settings,
                payload={
                    "publication_id": publication["id"],
                    "workspace_id": str(ctx["workspace_id"]),
                    "run_id": run_id,
                    "queue": "publishing",
                },
                worker_id="replay",
                github_client=fake,
            )
        assert len(fake.review_requests) == 1
        async with session_scope(github_settings) as session:
            audit = await session.scalar(
                select(models.AuditEvent).where(models.AuditEvent.action == "publication.published")
            )
            assert audit is not None
    finally:
        await client.aclose()
        await client.app.state.db.dispose()


@pytest.mark.asyncio
async def test_contextual_findings_go_to_summary_and_inline_limit(
    github_settings: Settings,
) -> None:
    token = "ghp_" + "q" * 36
    base = f'TOKEN = "{token}"\n' + BASE_CONTENT
    head = f'TOKEN = "{token}"\n' + HEAD_CONTENT
    client, fake, ctx, run_id, _ = await _setup_run(
        github_settings, base_content=base, head_content=head
    )
    try:
        findings = (await client.get(f"/api/v1/reviews/{run_id}/findings")).json()["items"]
        contextual = [f for f in findings if f["is_contextual"]]
        anchorable = [f for f in findings if f["anchorable"]]
        assert contextual, "unchanged secret line should be contextual"
        assert all(not f["anchorable"] for f in contextual)
        preview = await client.post(f"/api/v1/reviews/{run_id}/publication-preview", json={})
        assert preview.status_code == 200
        body = preview.json()
        inline_fps = {c["fingerprint"] for c in body["inline_comments"]}
        contextual_fps = {f["fingerprint"] for f in contextual}
        assert not (inline_fps & contextual_fps)
        assert body["summary_count"] >= len(contextual)
        assert "ghp_" not in body["summary_body"]
        assert all("ghp_" not in c["body"] for c in body["inline_comments"])
        assert anchorable

        # Lower inline limit through policy and verify warnings/summary split.
        repo_id = ctx["repo_id"]
        patched = await client.patch(
            f"/api/v1/repositories/{repo_id}/policy", json={"max_inline_comments": 1}
        )
        assert patched.status_code == 200
        # New runs snapshot new policy; existing run keeps old immutable snapshot,
        # so verify policy immutability by starting a fresh review with new head.
        payload = {
            "action": "synchronize",
            "installation": {"id": 1001},
            "repository": {"id": 555, "full_name": "octo/demo"},
            "pull_request": {
                "number": 7,
                "title": "Feature PR",
                "user": {"login": "octo-user"},
                "head": {"sha": "c" * 40, "ref": "feature"},
                "base": {"sha": "b" * 40, "ref": "main"},
                "state": "open",
                "draft": False,
                "merged": False,
            },
        }
        fake.pull_requests[("octo/demo", 7)].head_sha = "c" * 40
        raw = json.dumps(payload).encode()
        response = await client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-pub-limit",
                "x-hub-signature-256": sign_webhook(github_settings.github_webhook_secret, raw),
            },
        )
        assert response.status_code == 202
        second_id = response.json()["review_run_id"]
        await run_jobs_once(github_settings, github_client=fake)
        limited = await client.post(f"/api/v1/reviews/{second_id}/publication-preview", json={})
        assert limited.status_code == 200
        limited_body = limited.json()
        assert limited_body["inline_count"] == 1
        assert limited_body["summary_count"] == limited_body["selected_count"] - 1
        assert "inline_comment_limit_reached" in limited_body["warnings"]
    finally:
        await client.aclose()
        await client.app.state.db.dispose()


@pytest.mark.asyncio
async def test_stale_head_tampered_expired_and_selection_change_rejections(
    github_settings: Settings,
) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        # Tampered preview token
        preview = await client.post(f"/api/v1/reviews/{run_id}/publication-preview", json={})
        token = preview.json()["preview_token"]
        tampered = await client.post(
            f"/api/v1/reviews/{run_id}/publish",
            json={"preview_token": token + "x"},
        )
        assert tampered.status_code == 400
        assert tampered.json()["error"]["code"] == "preview_invalid_or_expired"

        # Expired token bound to same principal/run
        async with session_scope(github_settings) as session:
            run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
            user = await session.scalar(select(models.User))
            expired_token, _ = create_preview_token(
                key=github_settings.preview_signing_key,
                user_id=user.id,
                workspace_id=run.workspace_id,
                run_id=run.id,
                head_sha=run.head_sha,
                policy_digest=run.policy_digest,
                selected_fingerprints=preview.json()["selected_fingerprints"],
                ttl_seconds=-5,
            )
        expired = await client.post(
            f"/api/v1/reviews/{run_id}/publish", json={"preview_token": expired_token}
        )
        assert expired.status_code == 400

        # Selection changed after preview -> requires new preview.
        findings = (await client.get(f"/api/v1/reviews/{run_id}/findings")).json()["items"]
        victim = findings[0]
        dismissed = await client.post(
            f"/api/v1/findings/{victim['id']}/decisions",
            json={"decision": "dismiss", "reason": "changed after preview"},
        )
        assert dismissed.status_code == 200
        changed = await client.post(
            f"/api/v1/reviews/{run_id}/publish", json={"preview_token": token}
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "selection_changed_requires_new_preview"

        # Fresh preview after decision change works, then simulate head movement.
        preview2 = await client.post(f"/api/v1/reviews/{run_id}/publication-preview", json={})
        assert preview2.status_code == 200
        async with session_scope(github_settings) as session:
            pr = await session.scalar(select(models.PullRequest))
            pr.head_sha = "f" * 40
            await session.commit()
        stale = await client.post(
            f"/api/v1/reviews/{run_id}/publish",
            json={"preview_token": preview2.json()["preview_token"]},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "stale_review"
    finally:
        await client.aclose()
        await client.app.state.db.dispose()


@pytest.mark.asyncio
async def test_worker_refuses_stale_head_and_suspended_installation(
    github_settings: Settings,
) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        preview, publication = await _preview_and_publish(client, run_id)
        # Remote head changes between enqueue and execution.
        fake.pull_requests[("octo/demo", 7)].head_sha = "e" * 40
        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        assert fake.review_requests == []
        async with session_scope(github_settings) as session:
            pub = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication["id"])
            )
            assert pub.state == "refused"
            assert pub.error_code == "stale_head"

        # New review at current head, fresh preview, then installation suspended.
        raw_payload = {
            "action": "synchronize",
            "installation": {"id": 1001},
            "repository": {"id": 555, "full_name": "octo/demo"},
            "pull_request": {
                "number": 7,
                "title": "Feature PR",
                "user": {"login": "octo-user"},
                "head": {"sha": "e" * 40, "ref": "feature"},
                "base": {"sha": "b" * 40, "ref": "main"},
                "state": "open",
                "draft": False,
                "merged": False,
            },
        }
        raw = json.dumps(raw_payload).encode()
        response = await client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "delivery-pub-suspend",
                "x-hub-signature-256": sign_webhook(github_settings.github_webhook_secret, raw),
            },
        )
        assert response.status_code == 202
        run2_id = response.json()["review_run_id"]
        await run_jobs_once(github_settings, github_client=fake)
        preview2, publication2 = await _preview_and_publish(client, run2_id)
        fake.installations[1001]["suspended_at"] = datetime.now(UTC).isoformat()
        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        assert fake.review_requests == []
        async with session_scope(github_settings) as session:
            pub2 = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication2["id"])
            )
            assert pub2.state == "refused"
            assert pub2.error_code == "installation_suspended"
    finally:
        await client.aclose()
        await client.app.state.db.dispose()


@pytest.mark.asyncio
async def test_ambiguous_publication_reconciliation_and_failures(
    github_settings: Settings,
) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        # Ambiguous timeout after remote creation -> reconcile by unique marker.
        preview, publication = await _preview_and_publish(client, run_id)
        fake.next_create_error = "timeout_after"
        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        assert len(fake.review_requests) == 1
        async with session_scope(github_settings) as session:
            pub = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication["id"])
            )
            assert pub.state == "published"
            assert pub.remote_review_id
            assert pub.attempts == 1
        assert len(fake.review_requests) == 1  # no blind duplicate POST

        # Ambiguous timeout before creation with no marker -> unknown, no retry.
        preview2, publication2 = await _preview_and_publish(
            client,
            run_id,
            fingerprints=[preview["selected_fingerprints"][-1]],
        )
        fake.next_create_error = "timeout_before"
        reviews_before = len(fake.reviews[("octo/demo", 7)])
        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        async with session_scope(github_settings) as session:
            pub2 = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication2["id"])
            )
            assert pub2.state == "unknown"
            assert pub2.error_code == "ambiguous_outcome"
            audit = await session.scalar(
                select(models.AuditEvent).where(models.AuditEvent.action == "publication.unknown")
            )
            assert audit is not None
        assert len(fake.reviews[("octo/demo", 7)]) == reviews_before

        # Validation error (rejected anchor) -> failed, requires new preview.
        preview3, publication3 = await _preview_and_publish(
            client, run_id, fingerprints=[preview["selected_fingerprints"][0]]
        )
        fake.next_create_error = "validation"
        await run_jobs_once(github_settings, queue="publishing", github_client=fake)
        async with session_scope(github_settings) as session:
            pub3 = await session.scalar(
                select(models.ReviewPublication).where(models.ReviewPublication.id == publication3["id"])
            )
            assert pub3.state == "failed"
            assert pub3.error_code == "anchor_rejected"
            assert "new preview" in (pub3.error_message_safe or "").lower()
    finally:
        await client.aclose()
        await client.app.state.db.dispose()


@pytest.mark.asyncio
async def test_publishing_requires_enabled_and_escapes_untrusted_markdown(
    github_settings: Settings,
) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        # Inject hostile markdown/HTML into a finding before preview.
        async with session_scope(github_settings) as session:
            finding = await session.scalar(
                select(models.Finding).where(models.Finding.anchorable.is_(True)).limit(1)
            )
            finding.title = "<script>alert(1)</script> [evil](http://evil.example)"
            finding.message = "Line with <img src=x onerror=alert(1)> and [link](http://evil.example)"
            finding.evidence = "```\n</code> <script>alert(2)</script>"
            hostile_fp = finding.fingerprint
            await session.commit()
        preview = await client.post(
            f"/api/v1/reviews/{run_id}/publication-preview",
            json={"fingerprints": [hostile_fp]},
        )
        assert preview.status_code == 200
        assert preview.json()["inline_count"] == 1
        bodies = [c["body"] for c in preview.json()["inline_comments"]]
        bodies.append(preview.json()["summary_body"])
        joined = "\n".join(bodies)
        assert "<script>" not in joined
        assert "<img" not in joined
        assert "](http://evil.example)" not in joined
        assert "&lt;script&gt;" in joined
        assert "\\[evil\\]" in joined or "&lt;script&gt;" in joined
        assert "```\n</code>" not in joined
    finally:
        await client.aclose()
        await client.app.state.db.dispose()

    # Publishing disabled configuration blocks the publish route but allows preview.
    disabled = github_settings.model_copy(update={"publishing_enabled": False})
    app2 = create_app(disabled)
    client2 = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2), base_url="http://testserver"
    )
    client2.app = app2  # type: ignore[attr-defined]
    try:
        await login(client2, "gh@example.test", "GithubPass!12345")
        preview_disabled = await client2.post(
            f"/api/v1/reviews/{run_id}/publication-preview", json={}
        )
        assert preview_disabled.status_code == 200
        assert preview_disabled.json()["demonstration_blocked"] is True
        denied = await client2.post(
            f"/api/v1/reviews/{run_id}/publish",
            json={"preview_token": preview_disabled.json()["preview_token"]},
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "publishing_disabled"
        assert fake.review_requests == []
    finally:
        await client2.aclose()
        await app2.state.db.dispose()


@pytest.mark.asyncio
async def test_preview_token_is_bound_to_principal(github_settings: Settings) -> None:
    client, fake, ctx, run_id, _ = await _setup_run(github_settings)
    try:
        preview = await client.post(f"/api/v1/reviews/{run_id}/publication-preview", json={})
        assert preview.status_code == 200
        token = preview.json()["preview_token"]
        async with session_scope(github_settings) as session:
            workspace = await session.scalar(select(models.Workspace))
            await create_user_with_workspace(
                session,
                email="second-maintainer@example.test",
                password="SecondPass!12345",
                role=Role.MAINTAINER,
                existing_workspace=workspace,
            )
            await session.commit()
        await client.post("/api/v1/auth/logout")
        await login(client, "second-maintainer@example.test", "SecondPass!12345")
        wrong_user = await client.post(
            f"/api/v1/reviews/{run_id}/publish", json={"preview_token": token}
        )
        assert wrong_user.status_code == 400
        assert wrong_user.json()["error"]["code"] == "preview_mismatch"
        async with session_scope(github_settings) as session:
            assert list((await session.execute(select(models.ReviewPublication))).scalars()) == []
        # A fresh preview by the new maintainer works.
        preview2 = await client.post(f"/api/v1/reviews/{run_id}/publication-preview", json={})
        assert preview2.status_code == 200
        published = await client.post(
            f"/api/v1/reviews/{run_id}/publish",
            json={"preview_token": preview2.json()["preview_token"]},
        )
        assert published.status_code == 202
    finally:
        await client.aclose()
        await client.app.state.db.dispose()
