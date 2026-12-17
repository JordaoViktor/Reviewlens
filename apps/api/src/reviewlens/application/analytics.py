from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.config import Settings
from reviewlens.infrastructure import models


async def build_analytics_overview(
    session: AsyncSession, *, workspace_id: Any, settings: Settings
) -> dict[str, Any]:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    runs = list(
        (
            await session.execute(
                select(models.ReviewRun)
                .where(models.ReviewRun.workspace_id == workspace_id)
                .order_by(models.ReviewRun.created_at.desc())
                .limit(500)
            )
        ).scalars()
    )
    total_runs = await session.scalar(
        select(func.count(models.ReviewRun.id)).where(
            models.ReviewRun.workspace_id == workspace_id
        )
    )
    repo_count = await session.scalar(
        select(func.count(models.Repository.id)).where(
            models.Repository.workspace_id == workspace_id
        )
    )
    pr_count = await session.scalar(
        select(func.count(models.PullRequest.id)).where(
            models.PullRequest.workspace_id == workspace_id
        )
    )
    active_statuses = ["queued", "fetching", "scanning", "ai_review", "validating"]
    active_runs = await session.scalar(
        select(func.count(models.ReviewRun.id)).where(
            models.ReviewRun.workspace_id == workspace_id,
            models.ReviewRun.status.in_(active_statuses),
        )
    )
    publication_counts: dict[str, int] = {}
    pub_rows = await session.execute(
        select(models.ReviewPublication.state, func.count(models.ReviewPublication.id))
        .where(models.ReviewPublication.workspace_id == workspace_id)
        .group_by(models.ReviewPublication.state)
    )
    for state, count in pub_rows.all():
        publication_counts[str(state)] = int(count)

    finding_rows = await session.execute(
        select(models.Finding.severity, func.count(models.Finding.id))
        .where(
            models.Finding.workspace_id == workspace_id,
            models.Finding.status.notin_(["dismissed", "false_positive"]),
        )
        .group_by(models.Finding.severity)
    )
    findings_by_severity = {str(sev): int(count) for sev, count in finding_rows.all()}
    open_findings = sum(findings_by_severity.values())

    gate_rows = await session.execute(
        select(models.ReviewRun.gate_state, func.count(models.ReviewRun.id))
        .where(
            models.ReviewRun.workspace_id == workspace_id,
            models.ReviewRun.gate_state.is_not(None),
        )
        .group_by(models.ReviewRun.gate_state)
    )
    gate_states = {str(state): int(count) for state, count in gate_rows.all()}

    durations: list[float] = []
    for run in runs:
        if run.started_at and run.completed_at:
            durations.append(max(0.0, (run.completed_at - run.started_at).total_seconds() * 1000))
    durations.sort()

    def percentile(values: list[float], pct: float) -> float | None:
        if not values:
            return None
        if len(values) == 1:
            return round(values[0], 2)
        index = (len(values) - 1) * pct
        lower = int(index)
        upper = min(lower + 1, len(values) - 1)
        fraction = index - lower
        return round(values[lower] * (1 - fraction) + values[upper] * fraction, 2)

    duration_ms: dict[str, float | int | None] = {
        "count": len(durations),
        "avg": round(sum(durations) / len(durations), 2) if durations else None,
        "p50": percentile(durations, 0.5),
        "p95": percentile(durations, 0.95),
        "max": round(durations[-1], 2) if durations else None,
    }

    scanner_recent = list(
        (
            await session.execute(
                select(models.ScannerRun)
                .where(models.ScannerRun.workspace_id == workspace_id)
                .order_by(models.ScannerRun.created_at.desc())
                .limit(400)
            )
        ).scalars()
    )
    latest_scanners: dict[str, models.ScannerRun] = {}
    for scanner in scanner_recent:
        latest_scanners.setdefault(scanner.adapter, scanner)
    scanner_availability = [
        {
            "adapter": s.adapter,
            "status": s.status,
            "adapter_version": s.adapter_version,
            "last_run_at": s.created_at.isoformat(),
            "finding_count": s.finding_count,
            "error_code": s.error_code,
        }
        for s in sorted(latest_scanners.values(), key=lambda x: x.adapter)
    ]

    latest_agents = list(
        (
            await session.execute(
                select(models.AgentRun)
                .where(models.AgentRun.workspace_id == workspace_id)
                .order_by(models.AgentRun.created_at.desc())
                .limit(8)
            )
        ).scalars()
    )
    ai_status: dict[str, Any] = {
        "configured_provider": settings.llm_provider,
        "configured_model": settings.ollama_model if settings.llm_provider == "ollama" else "fake-deterministic-v1",
        "latest_agent_runs": [
            {
                "agent": a.agent,
                "status": a.status,
                "model": a.model,
                "error_code": a.error_code,
                "created_at": a.created_at.isoformat(),
            }
            for a in latest_agents
        ],
        "status": "not_run",
    }
    if latest_agents:
        if any(a.status == "completed" for a in latest_agents):
            ai_status["status"] = "available"
        elif all(a.status in {"skipped"} for a in latest_agents):
            ai_status["status"] = "disabled_or_skipped"
        else:
            ai_status["status"] = "degraded"

    failed_runs = sum(1 for run in runs if run.status == "failed")
    partial_runs = sum(1 for run in runs if run.status == "partial")
    completed_runs = sum(1 for run in runs if run.status == "completed")
    covered_files = sum(
        int((run.coverage or {}).get("files_changed_scannable", 0) or 0) for run in runs
    )
    changed_files = sum(int((run.coverage or {}).get("files_changed", 0) or 0) for run in runs)
    rejected = sum(int((run.coverage or {}).get("rejected_candidates", 0) or 0) for run in runs)
    excluded = sum(int((run.coverage or {}).get("files_excluded", 0) or 0) for run in runs)
    failure_codes: dict[str, int] = {}
    for run in runs:
        if run.status == "failed" and run.error_code:
            failure_codes[run.error_code] = failure_codes.get(run.error_code, 0) + 1

    recent_runs = runs[:8]
    recent_ids = [r.id for r in recent_runs]
    finding_counts_by_run: dict[Any, int] = {}
    if recent_ids:
        rows = await session.execute(
            select(models.Finding.run_id, func.count(models.Finding.id))
            .where(models.Finding.run_id.in_(recent_ids))
            .group_by(models.Finding.run_id)
        )
        finding_counts_by_run = {run_id: int(count) for run_id, count in rows.all()}
    repo_map: dict[Any, models.Repository] = {}
    pr_map: dict[Any, models.PullRequest] = {}
    if recent_runs:
        repo_ids = {r.repository_id for r in recent_runs}
        pr_ids = {r.pull_request_id for r in recent_runs}
        for repo_row in (
            await session.execute(
                select(models.Repository).where(
                    models.Repository.id.in_(repo_ids),
                    models.Repository.workspace_id == workspace_id,
                )
            )
        ).scalars():
            repo_map[repo_row.id] = repo_row
        for pr_row in (
            await session.execute(
                select(models.PullRequest).where(
                    models.PullRequest.id.in_(pr_ids),
                    models.PullRequest.workspace_id == workspace_id,
                )
            )
        ).scalars():
            pr_map[pr_row.id] = pr_row
    recent_reviews = [
        {
            "id": str(run.id),
            "repository_id": str(run.repository_id),
            "repository_slug": repo_map[run.repository_id].slug if run.repository_id in repo_map else "",
            "pull_request_id": str(run.pull_request_id),
            "pull_request_number": pr_map[run.pull_request_id].number
            if run.pull_request_id in pr_map
            else 0,
            "pull_request_title": pr_map[run.pull_request_id].title
            if run.pull_request_id in pr_map
            else "",
            "head_sha": run.head_sha,
            "status": run.status,
            "attempt": run.attempt,
            "gate_state": run.gate_state,
            "findings": finding_counts_by_run.get(run.id, 0),
            "created_at": run.created_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        }
        for run in recent_runs
    ]

    return {
        "generated_at": now,
        "demo_mode": settings.demo_mode,
        "totals": {
            "reviews": int(total_runs or 0),
            "active_reviews": int(active_runs or 0),
            "completed_reviews": completed_runs,
            "partial_reviews": partial_runs,
            "failed_reviews": failed_runs,
            "repositories": int(repo_count or 0),
            "pull_requests": int(pr_count or 0),
            "open_findings": open_findings,
            "publications": sum(publication_counts.values()),
            "published_publications": publication_counts.get("published", 0),
        },
        "findings_by_severity": findings_by_severity,
        "gate_states": gate_states,
        "review_duration_ms": duration_ms,
        "scanner_availability": scanner_availability,
        "llm_availability": ai_status,
        "coverage": {
            "files_changed_total": changed_files,
            "files_scanned_total": covered_files,
            "excluded_files_total": excluded,
            "rejected_candidates_total": rejected,
            "completed_runs_in_window": completed_runs,
            "partial_runs_in_window": partial_runs,
            "failure_breakdown": failure_codes,
        },
        "recent_reviews": recent_reviews,
    }
