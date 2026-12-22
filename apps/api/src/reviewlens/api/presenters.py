from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import policy_digest
from reviewlens.infrastructure import models
from reviewlens.review.gate import normalize_policy


def finding_out(finding: models.Finding) -> dict[str, Any]:
    return {
        "id": finding.id,
        "run_id": finding.run_id,
        "fingerprint": finding.fingerprint,
        "path": finding.path,
        "symbol": finding.symbol,
        "start_line": finding.start_line,
        "end_line": finding.end_line,
        "old_start_line": finding.old_start_line,
        "old_end_line": finding.old_end_line,
        "side": finding.side,
        "category": finding.category,
        "severity": finding.severity,
        "rule_id": finding.rule_id,
        "source": finding.source,
        "sources": list(finding.sources or [finding.source]),
        "confidence": finding.confidence,
        "title": finding.title,
        "message": finding.message,
        "evidence": finding.evidence,
        "evidence_digest": finding.evidence_digest,
        "suggestion": finding.suggestion,
        "provenance": list(finding.provenance or []),
        "status": finding.status,
        "is_contextual": finding.is_contextual,
        "anchorable": finding.anchorable,
        "created_at": finding.created_at,
        "updated_at": finding.updated_at,
    }


def publication_out(publication: models.ReviewPublication) -> dict[str, Any]:
    return {
        "id": publication.id,
        "run_id": publication.run_id,
        "state": publication.state,
        "head_sha": publication.head_sha,
        "selected_fingerprints": list(publication.selected_fingerprints or []),
        "idempotency_key": publication.idempotency_key,
        "preview_digest": publication.preview_digest,
        "marker": publication.marker,
        "remote_review_id": publication.remote_review_id,
        "remote_url": publication.remote_url,
        "error_code": publication.error_code,
        "error_message": publication.error_message_safe,
        "attempts": publication.attempts,
        "created_at": publication.created_at,
        "updated_at": publication.updated_at,
        "published_at": publication.published_at,
    }


async def repository_out(session: AsyncSession, repo: models.Repository) -> dict[str, Any]:
    installation_state = None
    if repo.installation_id is not None:
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.id == repo.installation_id,
                models.Installation.workspace_id == repo.workspace_id,
            )
        )
        installation_state = installation.state if installation else None
    policy = await session.scalar(
        select(models.Policy)
        .where(
            models.Policy.repository_id == repo.id,
            models.Policy.workspace_id == repo.workspace_id,
        )
        .order_by(models.Policy.revision.desc())
        .limit(1)
    )
    last_run = await session.scalar(
        select(models.ReviewRun)
        .where(
            models.ReviewRun.repository_id == repo.id,
            models.ReviewRun.workspace_id == repo.workspace_id,
        )
        .order_by(models.ReviewRun.created_at.desc())
        .limit(1)
    )
    last_review = None
    if last_run is not None:
        last_review = {
            "id": str(last_run.id),
            "status": last_run.status,
            "gate_state": last_run.gate_state,
            "head_sha": last_run.head_sha,
            "created_at": last_run.created_at.isoformat(),
            "completed_at": last_run.completed_at.isoformat() if last_run.completed_at else None,
        }
    return {
        "id": repo.id,
        "slug": repo.slug,
        "name": repo.name,
        "source": repo.source,
        "connection_status": repo.connection_status,
        "language_mix": repo.language_mix or {},
        "enabled": repo.enabled,
        "settings": repo.settings or {},
        "installation_state": installation_state,
        "policy_revision": policy.revision if policy else None,
        "last_review": last_review,
        "last_synced_at": repo.last_synced_at,
    }


async def pull_request_out(session: AsyncSession, pr: models.PullRequest) -> dict[str, Any]:
    latest_run = await session.scalar(
        select(models.ReviewRun)
        .where(
            models.ReviewRun.pull_request_id == pr.id,
            models.ReviewRun.workspace_id == pr.workspace_id,
        )
        .order_by(models.ReviewRun.created_at.desc())
        .limit(1)
    )
    finding_counts: dict[str, int] = {}
    if latest_run is not None:
        findings = list(
            (
                await session.execute(
                    select(models.Finding).where(
                        models.Finding.run_id == latest_run.id,
                        models.Finding.workspace_id == pr.workspace_id,
                    )
                )
            ).scalars()
        )
        for finding in findings:
            if finding.status not in {"dismissed", "false_positive"}:
                finding_counts[finding.severity] = finding_counts.get(finding.severity, 0) + 1
    return {
        "id": pr.id,
        "repository_id": pr.repository_id,
        "number": pr.number,
        "title": pr.title,
        "author": pr.author,
        "branch": pr.branch,
        "base_sha": pr.base_sha,
        "head_sha": pr.head_sha,
        "state": pr.state,
        "is_draft": pr.is_draft,
        "latest_review_id": latest_run.id if latest_run else None,
        "latest_review_status": latest_run.status if latest_run else None,
        "latest_gate_state": latest_run.gate_state if latest_run else None,
        "finding_counts": finding_counts,
        "updated_at": pr.updated_at,
    }


async def review_run_out(session: AsyncSession, run: models.ReviewRun) -> dict[str, Any]:
    pr = await session.scalar(
        select(models.PullRequest).where(models.PullRequest.id == run.pull_request_id)
    )
    repo = await session.scalar(
        select(models.Repository).where(models.Repository.id == run.repository_id)
    )
    scanners = list(
        (
            await session.execute(
                select(models.ScannerRun)
                .where(
                    models.ScannerRun.run_id == run.id,
                    models.ScannerRun.workspace_id == run.workspace_id,
                )
                .order_by(models.ScannerRun.adapter.asc())
            )
        ).scalars()
    )
    agents = list(
        (
            await session.execute(
                select(models.AgentRun)
                .where(
                    models.AgentRun.run_id == run.id,
                    models.AgentRun.workspace_id == run.workspace_id,
                )
                .order_by(models.AgentRun.agent.asc())
            )
        ).scalars()
    )
    previous = list(
        (
            await session.execute(
                select(models.ReviewRun)
                .where(
                    models.ReviewRun.pull_request_id == run.pull_request_id,
                    models.ReviewRun.workspace_id == run.workspace_id,
                    models.ReviewRun.id != run.id,
                )
                .order_by(models.ReviewRun.created_at.desc())
                .limit(20)
            )
        ).scalars()
    )
    stale = False
    if pr is not None:
        stale = pr.head_sha != run.head_sha
        if not stale:
            newer = await session.scalar(
                select(models.ReviewRun.id)
                .where(
                    models.ReviewRun.pull_request_id == run.pull_request_id,
                    models.ReviewRun.workspace_id == run.workspace_id,
                    models.ReviewRun.created_at > run.created_at,
                    models.ReviewRun.status != "superseded",
                )
                .limit(1)
            )
            stale = newer is not None
    return {
        "id": run.id,
        "repository_id": run.repository_id,
        "pull_request_id": run.pull_request_id,
        "head_sha": run.head_sha,
        "base_sha": run.base_sha,
        "status": run.status,
        "attempt": run.attempt,
        "source": run.source,
        "policy_id": run.policy_id,
        "policy_digest": run.policy_digest,
        "analyzer_config_version": run.analyzer_config_version,
        "gate_state": run.gate_state,
        "gate_reason": run.gate_reason,
        "summary": run.summary,
        "progress": run.progress or {},
        "coverage": run.coverage or {},
        "error_code": run.error_code,
        "error_message": run.error_message_safe,
        "stale": stale,
        "is_stale": stale,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "cancelled_at": run.cancelled_at,
        "pull_request": {
            "id": pr.id,
            "number": pr.number,
            "title": pr.title,
            "author": pr.author,
            "branch": pr.branch,
            "head_sha": pr.head_sha,
            "base_sha": pr.base_sha,
            "state": pr.state,
        }
        if pr
        else {
            "id": run.pull_request_id,
            "number": 0,
            "title": "",
            "author": "",
            "branch": "",
            "head_sha": run.head_sha,
            "base_sha": run.base_sha,
            "state": "unknown",
        },
        "repository": {
            "id": repo.id,
            "slug": repo.slug,
            "name": repo.name,
            "source": repo.source,
        }
        if repo
        else {
            "id": run.repository_id,
            "slug": "",
            "name": "",
            "source": run.source,
        },
        "scanners": [
            {
                "id": s.id,
                "adapter": s.adapter,
                "adapter_version": s.adapter_version,
                "status": s.status,
                "elapsed_ms": s.elapsed_ms,
                "error_code": s.error_code,
                "coverage": s.coverage or {},
                "finding_count": s.finding_count,
                "diagnostics": list(s.diagnostics or []),
            }
            for s in scanners
        ],
        "agents": [
            {
                "id": a.id,
                "agent": a.agent,
                "status": a.status,
                "model": a.model,
                "model_digest": a.model_digest,
                "prompt_version": a.prompt_version,
                "prompt_hash": a.prompt_hash,
                "token_estimate": a.token_estimate,
                "input_token_estimate": a.input_token_estimate,
                "output_token_estimate": a.output_token_estimate,
                "schema_failure_count": a.schema_failure_count,
                "validation_error_count": a.validation_error_count,
                "elapsed_ms": a.elapsed_ms,
                "candidate_count": a.candidate_count,
                "error_code": a.error_code,
            }
            for a in agents
        ],
        "previous_runs": [
            {
                "id": r.id,
                "head_sha": r.head_sha,
                "status": r.status,
                "attempt": r.attempt,
                "gate_state": r.gate_state,
                "created_at": r.created_at,
                "completed_at": r.completed_at,
            }
            for r in previous
        ],
    }


def policy_out(policy: models.Policy) -> dict[str, Any]:
    return {
        "repository_id": policy.repository_id,
        "revision": policy.revision,
        "policy": normalize_policy(policy.policy_json or {}),
        "digest": policy_digest(policy.policy_json or {}),
        "created_by": policy.created_by,
        "created_at": policy.created_at,
    }
