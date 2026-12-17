from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import select

from reviewlens.config import Settings
from reviewlens.infrastructure import models
from tests.conftest import login, seed_demo
from tests.helpers import run_jobs_once, session_scope


async def _review_payments_bad(
    api_client: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, Any], dict[str, Any]]:
    seeded = await seed_demo(settings)
    await login(api_client)
    repos = await api_client.get("/api/v1/repositories")
    demo_repo = next(r for r in repos.json()["items"] if r["slug"] == "acme/payments-api")
    prs = await api_client.get(f"/api/v1/repositories/{demo_repo['id']}/pull-requests")
    pr = next(p for p in prs.json()["items"] if p["number"] == 101)
    response = await api_client.post(f"/api/v1/pull-requests/{pr['id']}/reviews", json={})
    assert response.status_code == 202, response.text
    run_id = response.json()["review_run_id"]
    result = await run_jobs_once(settings)
    assert result["processed"] >= 1
    detail = await api_client.get(f"/api/v1/reviews/{run_id}")
    assert detail.status_code == 200, detail.text
    return detail.json(), seeded


@pytest.mark.asyncio
async def test_demo_review_end_to_end_files_findings_and_gate(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    review, seeded = await _review_payments_bad(api_client, settings)
    assert review["status"] == "completed"
    assert review["gate_state"] == "fail"
    assert review["gate_reason"] == "blocking_findings"
    assert review["stale"] is False
    assert review["scanners"]
    scanner_statuses = {s["adapter"]: s["status"] for s in review["scanners"]}
    assert scanner_statuses["python_ast"] == "completed"
    assert scanner_statuses["secrets_builtin"] == "completed"
    assert scanner_statuses["js_basic"] == "skipped"
    assert {a["agent"] for a in review["agents"]} == {
        "security",
        "performance",
        "quality",
        "testing",
    }
    assert all(a["model"] for a in review["agents"])

    run_id = review["id"]
    findings_response = await api_client.get(f"/api/v1/reviews/{run_id}/findings")
    assert findings_response.status_code == 200
    findings = findings_response.json()["items"]
    assert findings_response.json()["total"] == len(findings) >= 5
    rules = {f["rule_id"] for f in findings}
    assert "python.http-missing-timeout" in rules
    assert "python.dangerous-eval" in rules or "python.subprocess-shell" in rules
    assert "secrets.hardcoded_secret_assignment" in rules or "python.hardcoded-secret" in rules
    hardcoded = next(f for f in findings if f["category"] == "secrets")
    assert "demo-not-a-real-secret-123" not in hardcoded["evidence"]
    assert "[REDACTED]" in hardcoded["evidence"]
    timeout_finding = next(f for f in findings if f["rule_id"] == "python.http-missing-timeout")
    assert "python_ast" in timeout_finding["sources"]
    assert timeout_finding["anchorable"] is True
    assert timeout_finding["is_contextual"] is False
    assert timeout_finding["evidence_digest"]

    filtered = await api_client.get(
        f"/api/v1/reviews/{run_id}/findings",
        params={"severity": "high", "sort": "severity", "order": "desc", "limit": 100},
    )
    assert filtered.status_code == 200
    assert all(f["severity"] == "high" for f in filtered.json()["items"])
    assert filtered.json()["items"][0]["severity"] == "high"
    bad_filter = await api_client.get(
        f"/api/v1/reviews/{run_id}/findings", params={"severity": "urgent"}
    )
    assert bad_filter.status_code == 400

    files = await api_client.get(f"/api/v1/reviews/{run_id}/files")
    assert files.status_code == 200
    assert files.json()["total"] == 1
    file_id = files.json()["items"][0]["file_id"]
    detail = await api_client.get(f"/api/v1/reviews/{run_id}/files/{file_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["path"] == "app/payments.py"
    assert body["new_content"] and "def fetch_user" in body["new_content"]
    assert body["old_content"]
    assert body["hunks"]
    assert any(line["kind"] == "add" for line in body["hunks"][0]["lines"])

    missing_file = await api_client.get(f"/api/v1/reviews/{run_id}/files/doesnotexist")
    assert missing_file.status_code == 404

    # Direct finding endpoint (used by MCP)
    single = await api_client.get(f"/api/v1/findings/{findings[0]['id']}")
    assert single.status_code == 200
    assert single.json()["fingerprint"] == findings[0]["fingerprint"]

    # Publication preview works in demo but flags demonstration blocking.
    preview = await api_client.post(
        f"/api/v1/reviews/{run_id}/publication-preview", json={}
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["selected_count"] == len(findings)
    assert preview_body["inline_count"] >= 1
    assert preview_body["demonstration_blocked"] is True
    assert preview_body["preview_token"]
    assert preview_body["head_sha"] == review["head_sha"]
    assert "reviewlens:publication:" in preview_body["summary_body"]

    # Demo mode must refuse actual publishing.
    denied_publish = await api_client.post(
        f"/api/v1/reviews/{run_id}/publish",
        json={"preview_token": preview_body["preview_token"]},
    )
    assert denied_publish.status_code == 403
    assert denied_publish.json()["error"]["code"] == "demo_publishing_disabled"


@pytest.mark.asyncio
async def test_duplicate_review_request_and_finding_decisions_update_gate(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    review, _ = await _review_payments_bad(api_client, settings)
    run_id = review["id"]
    pr_id = review["pull_request_id"]
    second = await api_client.post(f"/api/v1/pull-requests/{pr_id}/reviews", json={})
    assert second.status_code == 202
    assert second.json()["review_run_id"] == run_id
    assert second.json()["idempotent"] is True

    findings = (await api_client.get(f"/api/v1/reviews/{run_id}/findings")).json()["items"]
    assert findings
    # Dismiss without reason is rejected.
    no_reason = await api_client.post(
        f"/api/v1/findings/{findings[0]['id']}/decisions", json={"decision": "dismiss"}
    )
    assert no_reason.status_code == 422
    # Accept a finding; it remains blocking.
    accepted = await api_client.post(
        f"/api/v1/findings/{findings[0]['id']}/decisions",
        json={"decision": "accept", "reason": "confirmed"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["run_gate_state"] == "fail"
    # Dismiss every non-dismissed finding; gate should become pass.
    latest_state = "fail"
    current = (await api_client.get(f"/api/v1/reviews/{run_id}/findings")).json()["items"]
    for finding in current:
        if finding["status"] in {"dismissed", "false_positive"}:
            continue
        decision = "false_positive" if finding["rule_id"].startswith("ai.") else "dismiss"
        response = await api_client.post(
            f"/api/v1/findings/{finding['id']}/decisions",
            json={"decision": decision, "reason": "test triage reasoning"},
        )
        assert response.status_code == 200
        latest_state = response.json()["run_gate_state"]
    assert latest_state == "pass"
    detail = await api_client.get(f"/api/v1/reviews/{run_id}")
    assert detail.json()["gate_state"] == "pass"

    # Audit rows exist for decisions.
    async with session_scope(settings) as session:
        actions = list((await session.execute(select(models.FindingAction))).scalars())
        assert len(actions) == len(current) + 1
        assert all(a.reason for a in actions)


@pytest.mark.asyncio
async def test_cancel_rerun_supersede_and_analytics(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    await login(api_client)
    repos = await api_client.get("/api/v1/repositories")
    repo = next(r for r in repos.json()["items"] if r["slug"] == "acme/payments-api")
    prs = await api_client.get(f"/api/v1/repositories/{repo['id']}/pull-requests")
    pr_bad = next(p for p in prs.json()["items"] if p["number"] == 101)

    # Cancellation before execution.
    created = await api_client.post(f"/api/v1/pull-requests/{pr_bad['id']}/reviews", json={})
    run_id = created.json()["review_run_id"]
    cancelled = await api_client.post(f"/api/v1/reviews/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    await run_jobs_once(settings)
    detail = (await api_client.get(f"/api/v1/reviews/{run_id}")).json()
    assert detail["status"] == "cancelled"
    assert detail["gate_state"] == "inconclusive"
    assert detail["gate_reason"] == "run_cancelled"

    # Force a new run (attempt 2) and complete it.
    rerun = await api_client.post(
        f"/api/v1/pull-requests/{pr_bad['id']}/reviews", json={"force_new": True}
    )
    assert rerun.status_code == 202
    new_id = rerun.json()["review_run_id"]
    assert new_id != run_id
    await run_jobs_once(settings)
    new_detail = (await api_client.get(f"/api/v1/reviews/{new_id}")).json()
    assert new_detail["status"] == "completed"
    assert new_detail["attempt"] == 2
    assert any(p["id"] == run_id for p in new_detail["previous_runs"])
    # Historical cancelled run remains accessible.
    assert (await api_client.get(f"/api/v1/reviews/{run_id}")).status_code == 200
    # Cancelling a completed run is rejected.
    assert (await api_client.post(f"/api/v1/reviews/{new_id}/cancel")).status_code == 409

    # Supersede: enqueue run for safe PR then change head before execution.
    pr_safe = next(p for p in prs.json()["items"] if p["number"] == 102)
    first = await api_client.post(f"/api/v1/pull-requests/{pr_safe['id']}/reviews", json={})
    first_id = first.json()["review_run_id"]
    async with session_scope(settings) as session:
        pr_row = await session.scalar(
            select(models.PullRequest).where(models.PullRequest.id == pr_safe["id"])
        )
        pr_row.head_sha = "f" * 40
        pr_row.base_sha = "e" * 40
        await session.commit()
    second = await api_client.post(f"/api/v1/pull-requests/{pr_safe['id']}/reviews", json={})
    second_id = second.json()["review_run_id"]
    assert second_id != first_id
    first_detail = (await api_client.get(f"/api/v1/reviews/{first_id}")).json()
    assert first_detail["status"] == "superseded"
    assert first_detail["gate_state"] == "inconclusive"
    await run_jobs_once(settings)
    second_detail = (await api_client.get(f"/api/v1/reviews/{second_id}")).json()
    assert second_detail["status"] == "completed"
    assert second_detail["gate_state"] == "pass"

    analytics = await api_client.get("/api/v1/analytics/overview")
    assert analytics.status_code == 200
    body = analytics.json()
    assert body["demo_mode"] is True
    assert body["totals"]["reviews"] >= 4
    assert body["totals"]["failed_reviews"] == 0
    assert body["findings_by_severity"].get("high", 0) >= 1
    assert body["gate_states"].get("fail", 0) >= 1
    assert body["gate_states"].get("pass", 0) >= 1
    assert body["review_duration_ms"]["count"] >= 1
    assert body["scanner_availability"]
    assert body["llm_availability"]["configured_provider"] == "fake"
    assert body["coverage"]["files_changed_total"] >= 1
    assert body["recent_reviews"]

    evaluations = await api_client.get("/api/v1/evaluations")
    assert evaluations.status_code == 200


@pytest.mark.asyncio
async def test_policy_get_patch_validation_and_audit(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    seeded = await seed_demo(settings)
    await login(api_client)
    repo_id = seeded["repository_ids"]["acme/payments-api"]
    policy = await api_client.get(f"/api/v1/repositories/{repo_id}/policy")
    assert policy.status_code == 200
    assert policy.json()["revision"] == 1
    assert "blocking_severities" in policy.json()["policy"]

    patched = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={
            "max_inline_comments": 5,
            "excluded_paths": ["docs/*"],
            "severity_overrides": {"python.weak-hash": "high"},
            "blocking_severities": ["critical", "high"],
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["revision"] == 2
    assert patched.json()["policy"]["max_inline_comments"] == 5
    assert patched.json()["policy"]["severity_overrides"] == {"python.weak-hash": "high"}
    assert patched.json()["digest"] != policy.json()["digest"]

    bad = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={"custom_rules": [{"id": "X!", "pattern": "eval(...)", "message": "bad"}]},
    )
    assert bad.status_code == 422
    bad_adhoc = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={"required_scanners_by_language": {"python": ["nonexistent"]}},
    )
    assert bad_adhoc.status_code == 422
    bad_path = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={"excluded_paths": ["../etc/*"]},
    )
    assert bad_path.status_code == 422
    unknown_field = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={"unexpected": True},
    )
    assert unknown_field.status_code == 422

    custom = await api_client.patch(
        f"/api/v1/repositories/{repo_id}/policy",
        json={
            "custom_rules": [
                {
                    "id": "no-print",
                    "pattern": "print(...)",
                    "message": "Avoid print in production",
                    "title": "Print statement",
                    "category": "quality",
                    "severity": "low",
                    "languages": ["python"],
                }
            ]
        },
    )
    assert custom.status_code == 200
    assert custom.json()["policy"]["custom_rules"][0]["id"] == "no-print"
    async with session_scope(settings) as session:
        audits = list(
            (
                await session.execute(
                    select(models.AuditEvent).where(
                        models.AuditEvent.action == "policy.updated"
                    )
                )
            ).scalars()
        )
        assert len(audits) == 2


@pytest.mark.asyncio
async def test_demo_import_full_and_reduced_context_and_security(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    await login(api_client)
    from reviewlens.review.diffgen import generate_unified_diff

    content = "import requests\n\ndef call(url):\n    return requests.get(url)\n"
    diff = generate_unified_diff({}, {"app/imported.py": content})
    response = await api_client.post(
        "/api/v1/demo/import",
        json={
            "title": "Imported PR",
            "diff": diff,
            "head_files": [{"path": "app/imported.py", "content": content}],
        },
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["review_run_id"]
    assert response.json()["warnings"] == []
    await run_jobs_once(settings)
    detail = (await api_client.get(f"/api/v1/reviews/{run_id}")).json()
    assert detail["status"] == "completed"
    findings = (await api_client.get(f"/api/v1/reviews/{run_id}/findings")).json()["items"]
    assert any(f["rule_id"] == "python.http-missing-timeout" for f in findings)

    # Reduced context import (diff only) must be partial/inconclusive.
    reduced = await api_client.post(
        "/api/v1/demo/import",
        json={"title": "Diff only", "diff": diff, "number": 50},
    )
    assert reduced.status_code == 202
    assert reduced.json()["warnings"]
    reduced_id = reduced.json()["review_run_id"]
    await run_jobs_once(settings)
    reduced_detail = (await api_client.get(f"/api/v1/reviews/{reduced_id}")).json()
    assert reduced_detail["status"] == "partial"
    assert reduced_detail["gate_state"] == "inconclusive"
    assert reduced_detail["coverage"]["partial"] is True

    # Invalid diff and traversal path rejected.
    bad_diff = await api_client.post(
        "/api/v1/demo/import", json={"title": "bad", "diff": "not a diff"}
    )
    assert bad_diff.status_code == 400
    traversal = await api_client.post(
        "/api/v1/demo/import",
        json={
            "title": "bad",
            "diff": diff,
            "head_files": [{"path": "../escape.py", "content": content}],
        },
    )
    assert traversal.status_code == 400

    # Requests review on imported PR reuses stored artifact for force rerun.
    pr_id = response.json()["pull_request_id"]
    rerun = await api_client.post(
        f"/api/v1/pull-requests/{pr_id}/reviews", json={"force_new": True}
    )
    assert rerun.status_code == 202
    assert rerun.json()["review_run_id"] != run_id


@pytest.mark.asyncio
async def test_demo_import_disabled_in_real_mode(settings: Settings) -> None:
    from reviewlens.api.app import create_app

    real_settings = settings.model_copy(update={"demo_mode": False})
    app = create_app(real_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Unauthenticated request still gets 401 before demo check; create user instead.
        from tests.helpers import create_user_with_workspace

        async with session_scope(real_settings) as session:
            await create_user_with_workspace(
                session,
                email="real@example.test",
                password="RealPass!12345",
                role=__import__("reviewlens.domain.enums", fromlist=["Role"]).Role.OWNER,
            )
            await session.commit()
        await login(client, "real@example.test", "RealPass!12345")
        denied = await client.post(
            "/api/v1/demo/import", json={"title": "x", "diff": "diff --git a/a b/a\n"}
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "demo_disabled"
    await app.state.db.dispose()
