from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.agents.graph import AIReviewResult, run_ai_review
from reviewlens.agents.providers import LLMProvider
from reviewlens.application.services import (
    ANALYZER_CONFIG_VERSION,
    add_audit,
    delete_run_outputs,
)
from reviewlens.config import Settings
from reviewlens.demo_data import get_fixture
from reviewlens.domain.enums import RunStatus
from reviewlens.domain.policies import is_active_run
from reviewlens.errors import (
    ReviewLensError,
    RunCancelled,
    RunSuperseded,
    TerminalError,
)
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.infrastructure.db import affected_rows
from reviewlens.infrastructure.github import (
    GitHubClientProtocol,
    fetch_pr_snapshot,
    load_github_client,
)
from reviewlens.infrastructure.telemetry import (
    FINDINGS_CREATED,
    GATE_OUTCOMES,
    ML_ADVISORY_PREDICTIONS,
    ML_ADVISORY_SCORE,
    REVIEW_OUTCOMES,
    SCANNER_DURATION,
    SCANNER_RUNS,
    STAGE_DURATION,
    traced_span,
)
from reviewlens.review.diffparse import DiffParseError, parse_unified_diff
from reviewlens.review.evidence import ValidatedFinding, merge_findings
from reviewlens.review.gate import evaluate_gate
from reviewlens.review.snapshot import (
    Snapshot,
    SnapshotSecurityError,
    build_snapshot,
)
from reviewlens.scanners.remote import run_scanners_remote
from reviewlens.scanners.runner import ScannerOrchestrationResult, run_scanners

logger = logging.getLogger(__name__)


async def _load_run(
    session: AsyncSession, workspace_id: uuid.UUID, run_id: uuid.UUID
) -> models.ReviewRun | None:
    return await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == run_id,
            models.ReviewRun.workspace_id == workspace_id,
        )
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _lease_until(settings: Settings) -> datetime:
    return _now() + timedelta(seconds=max(30, settings.job_lease_seconds * 2))


async def _ensure_active(
    session: AsyncSession, run: models.ReviewRun, settings: Settings, started: datetime
) -> None:
    fresh = await session.scalar(
        select(models.ReviewRun.status).where(
            models.ReviewRun.id == run.id,
            models.ReviewRun.workspace_id == run.workspace_id,
        )
    )
    if fresh == RunStatus.CANCELLED.value:
        raise RunCancelled("run cancelled")
    if fresh == RunStatus.SUPERSEDED.value:
        raise RunSuperseded("run superseded")
    if (_now() - started).total_seconds() > settings.run_deadline_seconds:
        raise TerminalError("run_deadline_exceeded", details={"code": "run_deadline_exceeded"})
    pr_head = await session.scalar(
        select(models.PullRequest.head_sha).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == run.workspace_id,
        )
    )
    if pr_head is not None and pr_head != run.head_sha:
        await _mark_superseded(session, run)
        raise RunSuperseded("new head superseded run")


async def _mark_superseded(session: AsyncSession, run: models.ReviewRun) -> None:
    result = await session.execute(
        update(models.ReviewRun)
        .where(
            models.ReviewRun.id == run.id,
            models.ReviewRun.workspace_id == run.workspace_id,
            models.ReviewRun.status.in_(
                [s.value for s in RunStatus if is_active_run(s)]
            ),
        )
        .values(
            status=RunStatus.SUPERSEDED.value,
            completed_at=_now(),
            gate_state="inconclusive",
            gate_reason="run_superseded",
            lease_expires_at=None,
            worker_owner=None,
        )
    )
    if affected_rows(result):
        add_audit(
            session,
            workspace_id=run.workspace_id,
            action="review.superseded",
            actor_type="system",
            target_type="review_run",
            target_id=run.id,
            metadata={"reason": "head_changed"},
        )
    await session.commit()


async def _cas_transition(
    session: AsyncSession,
    run: models.ReviewRun,
    *,
    from_statuses: set[str],
    to_status: str,
    extra_values: dict[str, Any] | None = None,
) -> None:
    values: dict[str, Any] = {
        "status": to_status,
        "worker_owner": run.worker_owner,
        "heartbeat_at": _now(),
        **(extra_values or {}),
    }
    result = await session.execute(
        update(models.ReviewRun)
        .where(
            models.ReviewRun.id == run.id,
            models.ReviewRun.workspace_id == run.workspace_id,
            models.ReviewRun.status.in_(sorted(from_statuses)),
        )
        .values(**values)
    )
    if affected_rows(result) != 1:
        await session.rollback()
        fresh = await session.scalar(
            select(models.ReviewRun.status).where(
                models.ReviewRun.id == run.id,
                models.ReviewRun.workspace_id == run.workspace_id,
            )
        )
        if fresh == RunStatus.CANCELLED.value:
            raise RunCancelled("run cancelled")
        if fresh == RunStatus.SUPERSEDED.value:
            raise RunSuperseded("run superseded")
        raise TerminalError("run_status_conflict")
    for key, value in values.items():
        setattr(run, key, value)
    await session.commit()


async def _prepare_artifacts(
    session: AsyncSession,
    run: models.ReviewRun,
    settings: Settings,
    *,
    artifacts: ArtifactStore,
    github_client: GitHubClientProtocol | None,
) -> tuple[Snapshot, list[Any], list[str]]:
    policy = run.policy_snapshot or {}
    exclusions = [str(p) for p in policy.get("excluded_paths", [])]
    if run.source == "fixture":
        fixture_id = str(run.input_ref.get("fixture_id", ""))
        fixture = get_fixture(fixture_id)
        head_files: dict[str, str | bytes] = dict(fixture.head_files)
        base_files: dict[str, str | bytes] = dict(fixture.base_files)
        symlinks = set(fixture.symlink_paths)
        try:
            snapshot = build_snapshot(
                head_files,
                base_files,
                symlink_paths=symlinks,
                policy_exclusions=exclusions,
                max_files=settings.max_changed_files,
                max_snapshot_bytes=settings.max_snapshot_bytes,
                max_file_bytes=settings.max_file_bytes,
            )
            parsed = parse_unified_diff(fixture.diff())
        except SnapshotSecurityError as exc:
            raise TerminalError("snapshot_security_error", details={"reason": str(exc)}) from exc
        except (DiffParseError, ValueError) as exc:
            raise TerminalError("diff_parse_error") from exc
        diffs = parsed.files
        diagnostics = parsed.diagnostics
    elif run.source == "import":
        artifact = artifacts.load(run.workspace_id, run.id)
        if artifact is None:
            raise TerminalError("artifact_missing")
        try:
            snapshot, diffs, diagnostics = Snapshot.from_artifact(artifact)
        except Exception as exc:
            raise TerminalError("artifact_malformed") from exc
    elif run.source == "github":
        repository = await session.scalar(
            select(models.Repository).where(
                models.Repository.id == run.repository_id,
                models.Repository.workspace_id == run.workspace_id,
            )
        )
        if repository is None or repository.installation_id is None:
            raise TerminalError("repository_installation_missing")
        installation = await session.scalar(
            select(models.Installation).where(
                models.Installation.id == repository.installation_id,
                models.Installation.workspace_id == run.workspace_id,
            )
        )
        if installation is None or installation.state != "verified":
            raise TerminalError("installation_not_verified")
        pull_request = await session.scalar(
            select(models.PullRequest).where(models.PullRequest.id == run.pull_request_id)
        )
        if pull_request is None:
            raise TerminalError("pull_request_missing")
        client = github_client or load_github_client(settings)
        try:
            fetched = await fetch_pr_snapshot(
                client,
                settings,
                installation_id=installation.github_installation_id,
                repo_slug=repository.slug,
                number=pull_request.number,
                base_sha=run.base_sha,
                head_sha=run.head_sha,
            )
        except TerminalError as exc:
            if exc.code == "pr_head_changed":
                await _mark_superseded(session, run)
                raise RunSuperseded("remote pull request head changed") from exc
            raise
        except ReviewLensError as exc:
            if exc.retryable:
                raise
            raise TerminalError(exc.code) from exc
        try:
            snapshot = build_snapshot(
                fetched.head_files,
                fetched.base_files,
                policy_exclusions=exclusions,
                max_files=settings.max_changed_files,
                max_snapshot_bytes=settings.max_snapshot_bytes,
                max_file_bytes=settings.max_file_bytes,
            )
            parsed = parse_unified_diff(fetched.diff_text)
        except SnapshotSecurityError as exc:
            raise TerminalError("snapshot_security_error") from exc
        except (DiffParseError, ValueError) as exc:
            raise TerminalError("diff_parse_error") from exc
        diffs = parsed.files
        diagnostics = [*fetched.diagnostics, *parsed.diagnostics]
        if fetched.partial_reasons:
            snapshot.partial = True
            snapshot.partial_reasons = sorted(
                {*snapshot.partial_reasons, *fetched.partial_reasons}
            )[:10]
    else:
        raise TerminalError("unsupported_run_source")

    artifact = snapshot.to_artifact(diffs, diagnostics)
    artifacts.save(run.workspace_id, run.id, artifact)
    return snapshot, diffs, diagnostics


def _compose_summary(
    findings: list[ValidatedFinding], gate_state: str, ai_summary: str
) -> str:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    inline = sum(1 for f in findings if f.anchorable and not f.is_contextual)
    count_text = ", ".join(
        f"{severity}: {counts.get(severity, 0)}"
        for severity in ("critical", "high", "medium", "low", "info")
    )
    base = (
        f"{len(findings)} finding(s) ({count_text}); {inline} inline-ready. Gate: {gate_state}."
    )
    if ai_summary:
        base = f"{base} {ai_summary}"
    return base[:1200]


async def process_review_job(
    session: AsyncSession,
    *,
    settings: Settings,
    payload: dict[str, Any],
    worker_id: str,
    github_client: GitHubClientProtocol | None = None,
    provider: LLMProvider | None = None,
) -> None:
    run_id = uuid.UUID(str(payload["run_id"]))
    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    started_at = _now()
    run = await _load_run(session, workspace_id, run_id)
    if run is None:
        raise TerminalError("run_not_found")
    if not is_active_run(RunStatus(run.status)):
        # Duplicate delivery for a terminal run is a safe no-op.
        return

    # Verify current head before doing work; out-of-order events are superseded.
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == workspace_id,
        )
    )
    if pr is None:
        raise TerminalError("pull_request_missing")
    if pr.head_sha != run.head_sha or pr.state == "closed":
        await _mark_superseded(session, run)
        raise RunSuperseded("pull request head changed or closed")

    # Reset for idempotent retry (crash recovery may re-run from the start).
    await delete_run_outputs(session, run.id)
    now = _now()
    result = await session.execute(
        update(models.ReviewRun)
        .where(
            models.ReviewRun.id == run.id,
            models.ReviewRun.workspace_id == workspace_id,
            models.ReviewRun.status.in_(
                [
                    RunStatus.QUEUED.value,
                    RunStatus.FETCHING.value,
                    RunStatus.SCANNING.value,
                    RunStatus.AI_REVIEW.value,
                    RunStatus.VALIDATING.value,
                ]
            ),
            or_(
                models.ReviewRun.worker_owner == worker_id,
                models.ReviewRun.worker_owner.is_(None),
                models.ReviewRun.lease_expires_at.is_(None),
                models.ReviewRun.lease_expires_at < now,
            ),
        )
        .values(
            status=RunStatus.FETCHING.value,
            started_at=run.started_at or now,
            worker_owner=worker_id,
            lease_expires_at=_lease_until(settings),
            heartbeat_at=now,
            progress={"stage": "fetching"},
            error_code=None,
            error_message_safe=None,
            completed_at=None,
            cancelled_at=None,
        )
    )
    if affected_rows(result) != 1:
        await session.rollback()
        fresh = await session.scalar(
            select(models.ReviewRun.status).where(
                models.ReviewRun.id == run.id,
                models.ReviewRun.workspace_id == workspace_id,
            )
        )
        if fresh == RunStatus.CANCELLED.value:
            raise RunCancelled("run cancelled")
        if fresh == RunStatus.SUPERSEDED.value:
            raise RunSuperseded("run superseded")
        return
    await session.commit()
    await session.refresh(run)
    artifacts = ArtifactStore(settings)

    # ---------------------------------------------------------------- fetch
    with traced_span("review.fetch", {"run_id": str(run.id)}):
        fetch_started = time.perf_counter()
        await _ensure_active(session, run, settings, started_at)
        snapshot, diffs, diagnostics = await _prepare_artifacts(
            session,
            run,
            settings,
            artifacts=artifacts,
            github_client=github_client,
        )
        await _ensure_active(session, run, settings, started_at)
        run.progress = {
            "stage": "fetching",
            "files_changed": len(diffs),
            "partial_reasons": snapshot.partial_reasons,
        }
        run.coverage = {
            "languages": snapshot.languages,
            "partial": snapshot.partial,
            "partial_reasons": list(snapshot.partial_reasons),
            "files_changed": len(diffs),
            "excluded_files": len(snapshot.skipped),
            "excluded_reasons": [
                {"path": s.path, "reason": s.reason} for s in snapshot.skipped[:50]
            ],
            "diff_diagnostics": diagnostics[:20],
            "analyzer_config_version": ANALYZER_CONFIG_VERSION,
        }
        run.heartbeat_at = _now()
        run.lease_expires_at = _lease_until(settings)
        await session.commit()
        STAGE_DURATION.labels("fetch").observe(time.perf_counter() - fetch_started)

    # -------------------------------------------------------------- scanning
    scan_started = time.perf_counter()
    await _cas_transition(
        session,
        run,
        from_statuses={RunStatus.FETCHING.value},
        to_status=RunStatus.SCANNING.value,
        extra_values={
            "progress": {"stage": "scanning"},
            "heartbeat_at": _now(),
            "lease_expires_at": _lease_until(settings),
        },
    )

    async def cancel_check() -> bool:
        await _ensure_active(session, run, settings, started_at)
        return False

    with traced_span("review.scanning", {"run_id": str(run.id)}):
        try:
            if settings.scanner_service_url:
                scan_result: ScannerOrchestrationResult = await run_scanners_remote(
                    snapshot=snapshot,
                    diffs=diffs,
                    policy=run.policy_snapshot or {},
                    settings=settings,
                    workspace_id=str(run.workspace_id),
                    run_id=str(run.id),
                )
            else:
                scan_result = await run_scanners(
                    snapshot=snapshot,
                    diffs=diffs,
                    policy=run.policy_snapshot or {},
                    settings=settings,
                    workspace_id=str(run.workspace_id),
                    run_id=str(run.id),
                    cancel_check=cancel_check,
                )
        finally:
            STAGE_DURATION.labels("scanning").observe(time.perf_counter() - scan_started)
        await _ensure_active(session, run, settings, started_at)
        for outcome in scan_result.outcomes:
            session.add(
                models.ScannerRun(
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    adapter=outcome.adapter,
                    adapter_version=outcome.adapter_version[:80],
                    status=outcome.status,
                    elapsed_ms=outcome.elapsed_ms,
                    error_code=outcome.error_code,
                    coverage=outcome.coverage,
                    finding_count=outcome.finding_count,
                    diagnostics=outcome.diagnostics[:25],
                )
            )
            SCANNER_RUNS.labels(outcome.adapter, outcome.status).inc()
            SCANNER_DURATION.labels(outcome.adapter, outcome.status).observe(
                max(0, outcome.elapsed_ms) / 1000.0
            )
        run.coverage = {
            **(run.coverage or {}),
            "scanners": scan_result.coverage.get("scanners", {}),
            "scanner_coverage": scan_result.coverage,
            "files_changed_scannable": scan_result.coverage.get("files_changed_scannable", 0),
            "rejected_candidates": scan_result.rejected_count,
        }
        run.progress = {
            "stage": "scanning",
            "scanners_completed": sum(
                1 for o in scan_result.outcomes if o.status in {"completed", "skipped"}
            ),
            "scanners_total": len(scan_result.outcomes),
        }
        run.heartbeat_at = _now()
        run.lease_expires_at = _lease_until(settings)
        await session.commit()

    static_findings = scan_result.findings
    ai_findings: list[ValidatedFinding] = []
    ai_result: AIReviewResult | None = None
    ai_partial = False
    ai_reasons: list[str] = []

    # -------------------------------------------------------------------- ai
    policy = run.policy_snapshot or {}
    ai_enabled = bool(policy.get("ai_enabled", True))
    if ai_enabled and snapshot.files:
        ai_started = time.perf_counter()
        await _cas_transition(
            session,
            run,
            from_statuses={RunStatus.SCANNING.value},
            to_status=RunStatus.AI_REVIEW.value,
            extra_values={
                "progress": {"stage": "ai_review"},
                "heartbeat_at": _now(),
                "lease_expires_at": _lease_until(settings),
            },
        )
        with traced_span("review.ai", {"run_id": str(run.id)}):
            try:
                await _ensure_active(session, run, settings, started_at)
                from reviewlens.agents.prompts import select_prompt_version

                selected_prompt = select_prompt_version(settings, str(run.id))
                ai_settings = (
                    settings
                    if selected_prompt == settings.llm_prompt_version
                    else settings.model_copy(update={"llm_prompt_version": selected_prompt})
                )
                ai_result = await run_ai_review(
                    snapshot=snapshot,
                    diffs=diffs,
                    static_findings=static_findings,
                    settings=ai_settings,
                    provider=provider,
                )
                await _ensure_active(session, run, settings, started_at)
                for record in ai_result.agents:
                    session.add(
                        models.AgentRun(
                            workspace_id=run.workspace_id,
                            run_id=run.id,
                            agent=record.agent,
                            status=record.status,
                            model=record.model[:120],
                            model_digest=record.model_digest[:120],
                            prompt_version=record.prompt_version[:40],
                            prompt_hash=record.prompt_hash[:64],
                            token_estimate=record.token_estimate,
                            input_token_estimate=record.input_token_estimate,
                            output_token_estimate=record.output_token_estimate,
                            schema_failure_count=record.schema_failure_count,
                            validation_error_count=record.validation_error_count,
                            elapsed_ms=record.elapsed_ms,
                            candidate_count=record.candidate_count,
                            error_code=record.error_code,
                        )
                    )
                ai_findings = ai_result.findings
                ai_partial = ai_result.partial
                ai_reasons = ai_result.partial_reasons
                run.coverage = {
                    **(run.coverage or {}),
                    "ai": ai_result.coverage,
                }
                run.progress = {"stage": "ai_review", "ai_agents": len(ai_result.agents)}
                run.heartbeat_at = _now()
                run.lease_expires_at = _lease_until(settings)
                await session.commit()
            finally:
                STAGE_DURATION.labels("ai_review").observe(time.perf_counter() - ai_started)
        await _cas_transition(
            session,
            run,
            from_statuses={RunStatus.AI_REVIEW.value},
            to_status=RunStatus.VALIDATING.value,
            extra_values={
                "progress": {"stage": "validating"},
                "heartbeat_at": _now(),
                "lease_expires_at": _lease_until(settings),
            },
        )
    else:
        run.coverage = {
            **(run.coverage or {}),
            "ai": {"status": "disabled" if not ai_enabled else "skipped"},
        }
        await _cas_transition(
            session,
            run,
            from_statuses={RunStatus.SCANNING.value},
            to_status=RunStatus.VALIDATING.value,
            extra_values={
                "progress": {"stage": "validating"},
                "heartbeat_at": _now(),
                "lease_expires_at": _lease_until(settings),
            },
        )

    # ------------------------------------------------------------ validation
    validate_started = time.perf_counter()
    with traced_span("review.validate", {"run_id": str(run.id)}):
        await _ensure_active(session, run, settings, started_at)
        overrides_value = policy.get("severity_overrides", {})
        overrides = (
            {str(k): str(v) for k, v in overrides_value.items()}
            if isinstance(overrides_value, dict)
            else {}
        )
        merged = merge_findings([*static_findings, *ai_findings], severity_overrides=overrides)
        merged.sort(
            key=lambda f: (
                f.path,
                f.start_line,
                -{"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}.get(f.severity, 0),
                f.rule_id,
            )
        )
        analysis_partial = bool(snapshot.partial or ai_partial)
        analysis_reasons = sorted(
            {
                    *snapshot.partial_reasons,
                    *ai_reasons,
                }
        )[:10]
        if len(merged) > 500:
            merged = merged[:500]
            analysis_partial = True
            analysis_reasons = sorted({*analysis_reasons, "findings_limit"})[:10]

        by_severity: dict[str, int] = {}
        for finding in merged:
            by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
        ai_coverage = (ai_result.coverage if ai_result else {"status": "disabled"})
        try:
            from reviewlens.mlops.features import extract_features
            from reviewlens.mlops.inference import predict_needs_extra_review

            if settings.ml_advisory_enabled:
                ml_features = extract_features(
                    diffs=diffs,
                    findings=static_findings,
                    scanner_statuses={o.adapter: o.status for o in scan_result.outcomes},
                )
                ml_advisory = predict_needs_extra_review(
                    ml_features, model_path=settings.ml_model_path
                )
            else:
                ml_advisory = {
                    "status": "disabled",
                    "advisory": True,
                    "label_name": "unknown",
                    "score": None,
                    "label": None,
                }
        except Exception as exc:
            ml_advisory = {
                "status": "unavailable",
                "reason": f"advisory_error:{type(exc).__name__}",
                "advisory": True,
                "label_name": "unknown",
                "score": None,
                "label": None,
            }
        ML_ADVISORY_PREDICTIONS.labels(
            str(ml_advisory.get("status", "unknown"))[:30],
            str(ml_advisory.get("label_name", "unknown"))[:40],
        ).inc()
        ml_score = ml_advisory.get("score")
        if isinstance(ml_score, (int, float)):
            ML_ADVISORY_SCORE.labels(
                str(ml_advisory.get("model_version", "none"))[:80]
            ).observe(float(ml_score))
        final_coverage = {
            **(run.coverage or {}),
            "partial": snapshot.partial,
            "partial_reasons": snapshot.partial_reasons,
            "analysis_partial": analysis_partial,
            "analysis_partial_reasons": analysis_reasons,
            "files_changed": len(diffs),
            "files_excluded": len(snapshot.skipped),
            "findings_total": len(merged),
            "findings_by_severity": by_severity,
            "inline_ready": sum(
                1 for f in merged if f.anchorable and not f.is_contextual
            ),
            "ai": ai_coverage,
            "ml_advisory": ml_advisory,
            "analyzer_config_version": ANALYZER_CONFIG_VERSION,
        }
        scanner_dicts = [
            {"adapter": o.adapter, "status": o.status, "finding_count": o.finding_count}
            for o in scan_result.outcomes
        ]
        finding_dicts = [
            {
                "severity": f.severity,
                "rule_id": f.rule_id,
                "status": "draft",
                "is_contextual": f.is_contextual,
                "sources": f.sources,
            }
            for f in merged
        ]
        gate_result = evaluate_gate(
            policy=policy,
            run_status=RunStatus.COMPLETED.value,
            snapshot=snapshot,
            scanner_runs=scanner_dicts,
            findings=finding_dicts,
        )
        final_status = (
            RunStatus.PARTIAL.value
            if (analysis_partial or gate_result.state.value == "inconclusive")
            else RunStatus.COMPLETED.value
        )
        ai_summary = ai_result.summary if ai_result else ""
        if ai_result and ai_result.coverage.get("status") == "unavailable":
            ai_summary = "AI review unavailable; deterministic scanners only."
        summary = _compose_summary(merged, gate_result.state.value, ai_summary)

        for finding in merged:
            session.add(
                models.Finding(
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    fingerprint=finding.fingerprint,
                    path=finding.path,
                    symbol=finding.symbol,
                    old_start_line=finding.start_line if finding.side == "LEFT" else None,
                    old_end_line=finding.end_line if finding.side == "LEFT" else None,
                    start_line=finding.start_line,
                    end_line=finding.end_line,
                    side=finding.side,
                    category=finding.category,
                    severity=finding.severity,
                    rule_id=finding.rule_id,
                    source=finding.source,
                    sources=finding.sources,
                    confidence=finding.confidence,
                    title=finding.title,
                    message=finding.message,
                    evidence=finding.evidence,
                    evidence_digest=finding.evidence_digest,
                    suggestion=finding.suggestion,
                    provenance=finding.provenance,
                    status="draft",
                    is_contextual=finding.is_contextual,
                    anchorable=finding.anchorable,
                )
            )
            FINDINGS_CREATED.labels(
                finding.severity,
                "ai" if finding.source.startswith("ai.") else "static",
            ).inc()
        await session.flush()
        final_result = await session.execute(
            update(models.ReviewRun)
            .where(
                models.ReviewRun.id == run.id,
                models.ReviewRun.workspace_id == run.workspace_id,
                models.ReviewRun.status == RunStatus.VALIDATING.value,
            )
            .values(
                status=final_status,
                gate_state=gate_result.state.value,
                gate_reason=gate_result.reason,
                summary=summary,
                coverage=final_coverage,
                progress={"stage": "completed" if final_status == "completed" else "partial"},
                completed_at=_now(),
                heartbeat_at=_now(),
                lease_expires_at=None,
                error_code=None,
                error_message_safe=None,
            )
        )
        if affected_rows(final_result) != 1:
            await session.rollback()
            fresh = await session.scalar(
                select(models.ReviewRun.status).where(
                    models.ReviewRun.id == run.id,
                    models.ReviewRun.workspace_id == run.workspace_id,
                )
            )
            if fresh == RunStatus.CANCELLED.value:
                raise RunCancelled("run cancelled before validation commit")
            if fresh == RunStatus.SUPERSEDED.value:
                raise RunSuperseded("run superseded before validation commit")
            raise TerminalError("run_status_conflict")
        await session.commit()
        GATE_OUTCOMES.labels(gate_result.state.value).inc()
        REVIEW_OUTCOMES.labels(final_status).inc()
        STAGE_DURATION.labels("validate").observe(time.perf_counter() - validate_started)
        logger.info(
            "review_completed",
            extra={
                "stage": "validate",
                "status": final_status,
                "error_code": None,
            },
        )
