from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from reviewlens.api.app import create_app
from reviewlens.config import Settings
from reviewlens.infrastructure import models
from reviewlens.infrastructure.github import FakeGitHubClient
from tests.conftest import login, sign_webhook
from tests.helpers import create_github_repository, create_user_with_workspace, run_jobs_once, session_scope


def _client(settings: Settings) -> httpx.AsyncClient:
    app = create_app(settings)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver", app=app)  # type: ignore[call-arg]


async def _setup_github_workspace(settings: Settings) -> dict[str, Any]:
    async with session_scope(settings) as session:
        user, workspace, _ = await create_user_with_workspace(
            session, email="gh@example.test", password="GithubPass!12345"
        )
        installation, repo = await create_github_repository(
            session, workspace_id=workspace.id, owner_id=user.id
        )
        await session.commit()
        return {
            "user_id": user.id,
            "workspace_id": workspace.id,
            "installation_id": installation.id,
            "github_installation_id": installation.github_installation_id,
            "repo_id": repo.id,
            "github_repo_id": repo.github_repository_id,
            "slug": repo.slug,
        }


def _pr_payload(
    *,
    action: str = "opened",
    number: int = 7,
    head_sha: str = "a" * 40,
    base_sha: str = "b" * 40,
    draft: bool = False,
    state: str = "open",
    installation_id: int = 1001,
    repo_id: int = 555,
    title: str = "Add feature",
) -> dict[str, Any]:
    return {
        "action": action,
        "installation": {"id": installation_id},
        "repository": {"id": repo_id, "full_name": "octo/demo"},
        "pull_request": {
            "number": number,
            "title": title,
            "user": {"login": "octo-user"},
            "head": {"sha": head_sha, "ref": "feature"},
            "base": {"sha": base_sha, "ref": "main"},
            "state": state,
            "draft": draft,
            "merged": False,
        },
    }


async def _post_webhook(
    client: httpx.AsyncClient,
    settings: Settings,
    payload: dict[str, Any],
    *,
    event: str = "pull_request",
    delivery: str = "delivery-1",
    signature: str | None = None,
    content_type: str = "application/json",
) -> httpx.Response:
    raw = json.dumps(payload).encode()
    headers = {
        "content-type": content_type,
        "x-github-event": event,
        "x-github-delivery": delivery,
        "x-hub-signature-256": signature
        if signature is not None
        else sign_webhook(settings.github_webhook_secret, raw),
    }
    return await client.post("/webhooks/github", content=raw, headers=headers)


@pytest.mark.asyncio
async def test_webhook_signature_validation_and_body_limits(github_settings: Settings) -> None:
    await _setup_github_workspace(github_settings)
    app = create_app(github_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        payload = _pr_payload()
        bad_sig = await _post_webhook(client, github_settings, payload, signature="sha256=" + "0" * 64)
        assert bad_sig.status_code == 401
        assert bad_sig.json()["error"]["code"] == "invalid_signature"
        malformed = await _post_webhook(client, github_settings, payload, signature="not-a-signature")
        assert malformed.status_code == 401
        missing_sig = await client.post(
            "/webhooks/github",
            content=b"{}",
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "d",
            },
        )
        assert missing_sig.status_code == 401
        wrong_ct = await _post_webhook(
            client, github_settings, payload, content_type="text/plain"
        )
        assert wrong_ct.status_code == 415
        bad_json = await client.post(
            "/webhooks/github",
            content=b"{not-json",
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "badjson",
                "x-hub-signature-256": sign_webhook(
                    github_settings.github_webhook_secret, b"{not-json"
                ),
            },
        )
        assert bad_json.status_code == 400
        assert bad_json.json()["error"]["code"] == "invalid_json"
    await app.state.db.dispose()

    small_settings = github_settings.model_copy(update={"max_webhook_bytes": 100})
    app2 = create_app(small_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2), base_url="http://testserver"
    ) as client2:
        raw = json.dumps(_pr_payload(title="x" * 500)).encode()
        too_big = await client2.post(
            "/webhooks/github",
            content=raw,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-github-delivery": "big",
                "x-hub-signature-256": sign_webhook(
                    small_settings.github_webhook_secret, raw
                ),
            },
        )
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "payload_too_large"
    await app2.state.db.dispose()


@pytest.mark.asyncio
async def test_webhook_requires_github_configuration(settings: Settings) -> None:
    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post(
            "/webhooks/github",
            content=b"{}",
            headers={
                "content-type": "application/json",
                "x-github-event": "ping",
                "x-github-delivery": "d",
                "x-hub-signature-256": "sha256=" + "0" * 64,
            },
        )
        assert response.status_code == 503
    await app.state.db.dispose()


@pytest.mark.asyncio
async def test_webhook_pr_ingress_idempotency_and_delivery_conflict(
    github_settings: Settings,
) -> None:
    setup = await _setup_github_workspace(github_settings)
    app = create_app(github_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        payload = _pr_payload()
        first = await _post_webhook(client, github_settings, payload, delivery="delivery-1")
        assert first.status_code == 202, first.text
        run_id = first.json()["review_run_id"]
        assert first.json()["status"] == "accepted"

        async with session_scope(github_settings) as session:
            delivery = await session.scalar(select(models.WebhookDelivery))
            assert delivery.state == "processed"
            assert delivery.delivery_id == "delivery-1"
            assert delivery.metadata_json["review_run_id"] == run_id
            assert "body" not in delivery.metadata_json
            run = await session.scalar(select(models.ReviewRun))
            assert run.status == "queued"
            assert run.source == "github"
            assert run.head_sha == "a" * 40
            assert run.pull_request_id is not None
            outbox = list((await session.execute(select(models.OutboxEvent))).scalars())
            assert len(outbox) == 1
            assert "token" not in json.dumps(outbox[0].payload).lower()
            pr = await session.scalar(select(models.PullRequest))
            assert pr.number == 7 and pr.state == "open"

        duplicate = await _post_webhook(client, github_settings, payload, delivery="delivery-1")
        assert duplicate.status_code == 200
        assert duplicate.json()["status"] == "duplicate"
        assert duplicate.json()["review_run_id"] == run_id

        # Same logical event with a new delivery ID -> idempotent run, no duplicate job.
        new_delivery = await _post_webhook(client, github_settings, payload, delivery="delivery-2")
        assert new_delivery.status_code == 200
        assert new_delivery.json()["status"] == "duplicate_noop"
        assert new_delivery.json()["review_run_id"] == run_id
        async with session_scope(github_settings) as session:
            assert len(list((await session.execute(select(models.ReviewRun))).scalars())) == 1
            assert len(list((await session.execute(select(models.OutboxEvent))).scalars())) == 1
            assert len(list((await session.execute(select(models.WebhookDelivery))).scalars())) == 2

        # Reusing delivery-1 with a mutated body must be rejected and audited.
        mutated = await _post_webhook(
            client,
            github_settings,
            _pr_payload(title="Tampered title"),
            delivery="delivery-1",
        )
        assert mutated.status_code == 409
        assert mutated.json()["error"]["code"] == "delivery_conflict"
        async with session_scope(github_settings) as session:
            audit = await session.scalar(
                select(models.AuditEvent).where(
                    models.AuditEvent.action == "webhook.delivery_conflict"
                )
            )
            assert audit is not None
            assert len(list((await session.execute(select(models.WebhookDelivery))).scalars())) == 2
    await app.state.db.dispose()
    assert setup["repo_id"]


@pytest.mark.asyncio
async def test_webhook_installation_repo_association_and_lifecycle(
    github_settings: Settings,
) -> None:
    setup = await _setup_github_workspace(github_settings)
    app = create_app(github_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        unknown_inst = await _post_webhook(
            client,
            github_settings,
            _pr_payload(installation_id=9999),
            delivery="d-unknown-inst",
        )
        assert unknown_inst.status_code == 403
        assert unknown_inst.json()["error"]["code"] == "installation_not_found"

        unknown_repo = await _post_webhook(
            client,
            github_settings,
            _pr_payload(repo_id=999),
            delivery="d-unknown-repo",
        )
        assert unknown_repo.status_code == 403
        assert unknown_repo.json()["error"]["code"] == "repository_not_found"

        # Disabled repository ingests nothing.
        async with session_scope(github_settings) as session:
            repo = await session.scalar(select(models.Repository))
            repo.enabled = False
            await session.commit()
        disabled = await _post_webhook(client, github_settings, _pr_payload(), delivery="d-disabled")
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "ignored"
        async with session_scope(github_settings) as session:
            assert await session.scalar(select(models.ReviewRun)) is None
            repo = await session.scalar(select(models.Repository))
            repo.enabled = True
            await session.commit()

        # Draft PR skipped until ready_for_review.
        draft = await _post_webhook(
            client, github_settings, _pr_payload(draft=True), delivery="d-draft"
        )
        assert draft.status_code == 200
        assert draft.json()["status"] == "skipped"
        async with session_scope(github_settings) as session:
            assert await session.scalar(select(models.ReviewRun)) is None
            pr = await session.scalar(select(models.PullRequest))
            assert pr.is_draft is True
        ready = await _post_webhook(
            client,
            github_settings,
            _pr_payload(action="ready_for_review", draft=False),
            delivery="d-ready",
        )
        assert ready.status_code == 202
        assert ready.json()["status"] == "accepted"

        # Synchronize with new head supersedes old active run.
        first_run_id = ready.json()["review_run_id"]
        sync = await _post_webhook(
            client,
            github_settings,
            _pr_payload(action="synchronize", head_sha="c" * 40),
            delivery="d-sync",
        )
        assert sync.status_code == 202
        second_run_id = sync.json()["review_run_id"]
        assert second_run_id != first_run_id
        async with session_scope(github_settings) as session:
            old = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == first_run_id))
            assert old.status == "superseded"

        # Closed PR cancels active runs.
        closed = await _post_webhook(
            client,
            github_settings,
            _pr_payload(action="closed", state="closed", head_sha="c" * 40),
            delivery="d-closed",
        )
        assert closed.status_code == 200
        async with session_scope(github_settings) as session:
            run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == second_run_id))
            assert run.status == "cancelled"
            assert run.gate_reason == "pr_closed"

        # Unsupported action/event and ping are safely acknowledged.
        edited = await _post_webhook(
            client,
            github_settings,
            _pr_payload(action="edited"),
            event="pull_request",
            delivery="d-edited",
        )
        assert edited.status_code == 200 and edited.json()["status"] == "ignored"
        other = await _post_webhook(
            client, github_settings, {"zen": "hi"}, event="issues", delivery="d-issues"
        )
        assert other.status_code == 200 and other.json()["status"] == "ignored"
        ping = await _post_webhook(client, github_settings, {"zen": "hi"}, event="ping", delivery="d-ping")
        assert ping.status_code == 200 and ping.json()["status"] == "processed"

        # Schema validation rejects malformed PR fields.
        bad = _pr_payload()
        bad["pull_request"]["head"]["sha"] = "not-a-sha"
        malformed = await _post_webhook(
            client, github_settings, bad, delivery="d-schema"
        )
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == "webhook_schema_invalid"

        # Installation suspension disables repos and revokes pending publications.
        async with session_scope(github_settings) as session:
            run = models.ReviewRun(
                workspace_id=setup["workspace_id"],
                repository_id=setup["repo_id"],
                pull_request_id=1,
                head_sha="c" * 40,
                base_sha="b" * 40,
                policy_snapshot={},
                policy_digest="d" * 64,
                analyzer_config_version="1",
                status="completed",
                idempotency_key="susp-key",
                source="github",
                input_ref={},
            )
            # A real pull request is required by the FK; fetch the existing one.
            pr = await session.scalar(select(models.PullRequest))
            run.pull_request_id = pr.id
            session.add(run)
            await session.flush()
            session.add(
                models.ReviewPublication(
                    workspace_id=setup["workspace_id"],
                    run_id=run.id,
                    preview_digest="p" * 64,
                    selected_fingerprints=[],
                    head_sha="c" * 40,
                    idempotency_key="pub-susp",
                    marker="marker",
                    state="pending",
                )
            )
            await session.commit()
        suspend = await _post_webhook(
            client,
            github_settings,
            {
                "action": "suspend",
                "installation": {"id": setup["github_installation_id"]},
            },
            event="installation",
            delivery="d-suspend",
        )
        assert suspend.status_code == 200
        async with session_scope(github_settings) as session:
            installation = await session.scalar(select(models.Installation))
            assert installation.state == "suspended"
            repo = await session.scalar(select(models.Repository))
            assert repo.enabled is False
            publication = await session.scalar(select(models.ReviewPublication))
            assert publication.state == "refused"
            assert publication.error_code == "installation_unavailable"

        unsuspend = await _post_webhook(
            client,
            github_settings,
            {
                "action": "unsuspend",
                "installation": {"id": setup["github_installation_id"]},
            },
            event="installation",
            delivery="d-unsuspend",
        )
        assert unsuspend.status_code == 200
        async with session_scope(github_settings) as session:
            installation = await session.scalar(select(models.Installation))
            assert installation.state == "verified"

        # Repository lifecycle events.
        async with session_scope(github_settings) as session:
            repo = await session.scalar(select(models.Repository))
            repo.enabled = True
            await session.commit()
        renamed = await _post_webhook(
            client,
            github_settings,
            {
                "action": "renamed",
                "installation": {"id": setup["github_installation_id"]},
                "repository": {"id": setup["github_repo_id"], "full_name": "octo/renamed"},
            },
            event="repository",
            delivery="d-renamed",
        )
        assert renamed.status_code == 200
        async with session_scope(github_settings) as session:
            repo = await session.scalar(select(models.Repository))
            assert repo.slug == "octo/renamed"
        deleted = await _post_webhook(
            client,
            github_settings,
            {
                "action": "deleted",
                "installation": {"id": setup["github_installation_id"]},
                "repository": {"id": setup["github_repo_id"]},
            },
            event="repository",
            delivery="d-repo-deleted",
        )
        assert deleted.status_code == 200
        async with session_scope(github_settings) as session:
            repo = await session.scalar(select(models.Repository))
            assert repo.enabled is False
            assert repo.connection_status == "disconnected"
    await app.state.db.dispose()


@pytest.mark.asyncio
async def test_github_fetch_worker_and_out_of_order_head(
    github_settings: Settings,
) -> None:
    setup = await _setup_github_workspace(github_settings)
    head_sha = "a" * 40
    fake = FakeGitHubClient()
    base_content = "import requests\n\ndef call(url):\n    return requests.get(url, timeout=5)\n"
    head_content = (
        "import requests\n\ndef call(url):\n    return requests.get(url)\n\n\n"
        "def run(x):\n    return eval(x)\n"
    )
    fake.add_pull_request(
        slug=setup["slug"],
        number=7,
        base_files={"app.py": base_content},
        head_files={"app.py": head_content},
        head_sha=head_sha,
        base_sha="b" * 40,
        installation_id=setup["github_installation_id"],
    )
    app = create_app(github_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        created = await _post_webhook(
            client, github_settings, _pr_payload(head_sha=head_sha), delivery="d-fetch"
        )
        assert created.status_code == 202
        run_id = created.json()["review_run_id"]
    await app.state.db.dispose()
    result = await run_jobs_once(github_settings, github_client=fake)
    assert result["processed"] >= 1
    async with session_scope(github_settings) as session:
        run = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run_id))
        assert run.status == "completed"
        assert run.gate_state == "fail"
        findings = list(
            (await session.execute(select(models.Finding).where(models.Finding.run_id == run_id))).scalars()
        )
        assert any(f.rule_id == "python.http-missing-timeout" for f in findings)
        assert any(f.rule_id == "python.dangerous-eval" for f in findings)
        assert fake.get_pr_calls >= 1

    # Out-of-order: remote PR head changed before worker processes the run.
    async with session_scope(github_settings) as session:
        repo = await session.scalar(select(models.Repository))
        repo.enabled = True
        await session.commit()
    fake2 = FakeGitHubClient()
    fake2.add_pull_request(
        slug=setup["slug"],
        number=7,
        base_files={"app.py": base_content},
        head_files={"app.py": head_content},
        head_sha="d" * 40,
        base_sha="b" * 40,
        installation_id=setup["github_installation_id"],
    )
    app2 = create_app(github_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2), base_url="http://testserver"
    ) as client:
        sync = await _post_webhook(
            client,
            github_settings,
            _pr_payload(action="synchronize", head_sha="c" * 40),
            delivery="d-ooo",
        )
        assert sync.status_code == 202
        run2_id = sync.json()["review_run_id"]
    await app2.state.db.dispose()
    await run_jobs_once(github_settings, github_client=fake2)
    async with session_scope(github_settings) as session:
        run2 = await session.scalar(select(models.ReviewRun).where(models.ReviewRun.id == run2_id))
        assert run2.status == "superseded"
        assert run2.gate_reason == "run_superseded"
        findings = list(
            (await session.execute(select(models.Finding).where(models.Finding.run_id == run2_id))).scalars()
        )
        assert findings == []


@pytest.mark.asyncio
async def test_sync_route_demo_and_github(github_settings: Settings) -> None:
    setup = await _setup_github_workspace(github_settings)
    fake = FakeGitHubClient()
    fake.add_pull_request(
        slug=setup["slug"],
        number=8,
        base_files={},
        head_files={"x.py": "x = 1\n"},
        head_sha="9" * 40,
    )
    import reviewlens.api.routes_repositories as rr

    original = rr.load_github_client
    rr.load_github_client = lambda settings: fake  # type: ignore[assignment]
    app = create_app(github_settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            await login(client, "gh@example.test", "GithubPass!12345")
            sync = await client.post(f"/api/v1/repositories/{setup['repo_id']}/sync")
            assert sync.status_code == 200, sync.text
            assert sync.json()["updated"] == 1
            prs = await client.get(f"/api/v1/repositories/{setup['repo_id']}/pull-requests")
            assert prs.json()["total"] == 1
            assert prs.json()["items"][0]["number"] == 8
    finally:
        rr.load_github_client = original  # type: ignore[assignment]
        await app.state.db.dispose()


__all__ = ["UTC", "datetime"]
