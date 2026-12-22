from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.domain.enums import ACTIVE_RUN_STATUSES, FindingDecision, RunStatus
from reviewlens.domain.policies import finding_status_for
from reviewlens.errors import ValidationError
from reviewlens.infrastructure import models
from reviewlens.infrastructure.security import (
    derive_idempotency_key,
    generate_token,
    hash_password,
    hash_token,
)
from reviewlens.infrastructure.telemetry import with_trace_context
from reviewlens.review.gate import GateResult, evaluate_gate, normalize_policy
from reviewlens.review.snapshot import Snapshot

logger = logging.getLogger(__name__)

ANALYZER_CONFIG_VERSION = "scanners-v1+ai-v1"


def policy_digest(policy: dict[str, Any]) -> str:
    canonical = json.dumps(normalize_policy(policy), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def add_audit(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None,
    action: str,
    actor_id: uuid.UUID | None = None,
    actor_type: str = "user",
    target_type: str = "",
    target_id: str | uuid.UUID = "",
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        models.audit(
            workspace_id=workspace_id,
            action=action,
            actor_id=actor_id,
            actor_type=actor_type,
            target_type=target_type,
            target_id=str(target_id),
            metadata=metadata or {},
        )
    )


# ---------------------------------------------------------------- auth helpers


async def create_session(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    ttl_minutes: int,
) -> tuple[str, models.Session]:
    token = generate_token(32)
    csrf = generate_token(24)
    entity = models.Session(
        user_id=user_id,
        workspace_id=workspace_id,
        token_hash=hash_token(token),
        csrf_token=csrf,
        expires_at=datetime.now(UTC) + timedelta(minutes=ttl_minutes),
    )
    session.add(entity)
    await session.flush()
    return token, entity


async def rotate_session(
    session: AsyncSession, existing: models.Session, *, ttl_minutes: int
) -> tuple[str, models.Session]:
    if existing.workspace_id is None:
        raise ValueError("session workspace missing")
    now = datetime.now(UTC)
    existing.revoked_at = now
    token, new_session = await create_session(
        session,
        user_id=existing.user_id,
        workspace_id=existing.workspace_id,
        ttl_minutes=ttl_minutes,
    )
    return token, new_session


async def switch_session_workspace(
    session: AsyncSession,
    *,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> bool:
    membership = await session.scalar(
        select(models.Membership).where(
            models.Membership.workspace_id == workspace_id,
            models.Membership.user_id == user_id,
        )
    )
    if membership is None:
        return False
    await session.execute(
        update(models.Session)
        .where(
            models.Session.id == session_id,
            models.Session.user_id == user_id,
            models.Session.revoked_at.is_(None),
        )
        .values(workspace_id=workspace_id, last_used_at=datetime.now(UTC))
    )
    add_audit(
        session,
        workspace_id=workspace_id,
        action="auth.workspace_switched",
        actor_id=user_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata={"role": membership.role},
    )
    return True


async def revoke_session(session: AsyncSession, session_id: uuid.UUID) -> None:
    await session.execute(
        update(models.Session)
        .where(models.Session.id == session_id)
        .values(revoked_at=datetime.now(UTC))
    )


# -------------------------------------------------------------------- policy


async def get_latest_policy(
    session: AsyncSession, workspace_id: uuid.UUID, repository_id: uuid.UUID
) -> models.Policy | None:
    result = await session.execute(
        select(models.Policy)
        .where(
            models.Policy.workspace_id == workspace_id,
            models.Policy.repository_id == repository_id,
        )
        .order_by(models.Policy.revision.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def ensure_default_policy(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    repository_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> models.Policy:
    existing = await get_latest_policy(session, workspace_id, repository_id)
    if existing is not None:
        return existing
    policy = models.Policy(
        workspace_id=workspace_id,
        repository_id=repository_id,
        revision=1,
        policy_json=normalize_policy({}),
        created_by=user_id,
    )
    session.add(policy)
    await session.flush()
    return policy


async def update_policy(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    repository_id: uuid.UUID,
    patch: dict[str, Any],
    user_id: uuid.UUID,
) -> models.Policy:
    current = await ensure_default_policy(
        session, workspace_id=workspace_id, repository_id=repository_id, user_id=user_id
    )
    merged = dict(current.policy_json)
    merged.update({k: v for k, v in patch.items() if v is not None})
    normalized = normalize_policy(merged)
    new_policy = models.Policy(
        workspace_id=workspace_id,
        repository_id=repository_id,
        revision=current.revision + 1,
        policy_json=normalized,
        created_by=user_id,
    )
    session.add(new_policy)
    await session.flush()
    add_audit(
        session,
        workspace_id=workspace_id,
        action="policy.updated",
        actor_id=user_id,
        target_type="repository",
        target_id=repository_id,
        metadata={
            "revision": new_policy.revision,
            "digest": policy_digest(normalized),
            "changed_keys": sorted(k for k in patch if patch[k] is not None),
        },
    )
    return new_policy


# ---------------------------------------------------------------- review runs


async def create_review_run(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    repository: models.Repository,
    pull_request: models.PullRequest,
    source: str,
    input_ref: dict[str, Any],
    actor_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    force_new: bool = False,
    max_active_runs_per_workspace: int = 10,
) -> tuple[models.ReviewRun, bool]:
    policy_row = await ensure_default_policy(
        session,
        workspace_id=workspace_id,
        repository_id=repository.id,
        user_id=actor_id,
    )
    snapshot_policy = normalize_policy(dict(policy_row.policy_json))
    digest = policy_digest(snapshot_policy)
    explicit_key = (
        derive_idempotency_key("client", str(workspace_id), idempotency_key)
        if idempotency_key
        else None
    )
    if explicit_key is not None:
        existing = await session.scalar(
            select(models.ReviewRun).where(models.ReviewRun.idempotency_key == explicit_key)
        )
        if existing is not None:
            return existing, False
    base_key = explicit_key or derive_idempotency_key(
        "review", str(pull_request.id), pull_request.head_sha, digest, ANALYZER_CONFIG_VERSION
    )
    if not force_new and explicit_key is None:
        existing = await session.scalar(
            select(models.ReviewRun).where(models.ReviewRun.idempotency_key == base_key)
        )
        if existing is not None:
            return existing, False

    attempt_result = await session.execute(
        select(models.ReviewRun.attempt)
        .where(models.ReviewRun.pull_request_id == pull_request.id)
        .order_by(models.ReviewRun.attempt.desc())
        .limit(1)
    )
    previous_attempt = attempt_result.scalar_one_or_none() or 0
    key = base_key
    if force_new and explicit_key is None:
        key = derive_idempotency_key(
            "rerun", str(pull_request.id), pull_request.head_sha, digest, uuid.uuid4().hex
        )

    # Per-workspace concurrency quota (excluding runs of this PR that will be superseded).
    active_elsewhere = await session.scalar(
        select(func.count(models.ReviewRun.id)).where(
            models.ReviewRun.workspace_id == workspace_id,
            models.ReviewRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES]),
            models.ReviewRun.pull_request_id != pull_request.id,
        )
    )
    if int(active_elsewhere or 0) >= max_active_runs_per_workspace:
        raise ValidationError("workspace_active_run_limit")

    # Supersede active runs for the same PR (new head or explicit re-run).
    await supersede_active_runs(
        session, workspace_id=workspace_id, pull_request_id=pull_request.id
    )

    run = models.ReviewRun(
        workspace_id=workspace_id,
        repository_id=repository.id,
        pull_request_id=pull_request.id,
        head_sha=pull_request.head_sha,
        base_sha=pull_request.base_sha,
        policy_id=policy_row.id,
        policy_snapshot=snapshot_policy,
        policy_digest=digest,
        analyzer_config_version=ANALYZER_CONFIG_VERSION,
        status=RunStatus.QUEUED.value,
        attempt=previous_attempt + 1,
        idempotency_key=key,
        source=source,
        input_ref=input_ref,
        progress={"stage": "queued"},
    )
    session.add(run)
    await session.flush()
    session.add(
        models.OutboxEvent(
            workspace_id=workspace_id,
            event_type="review.requested",
            aggregate_id=run.id,
            payload=with_trace_context(
                {
                    "run_id": str(run.id),
                    "workspace_id": str(workspace_id),
                    "queue": "review",
                }
            ),
        )
    )
    add_audit(
        session,
        workspace_id=workspace_id,
        action="review.requested",
        actor_id=actor_id,
        target_type="review_run",
        target_id=run.id,
        metadata={
            "repository_id": str(repository.id),
            "pull_request_id": str(pull_request.id),
            "head_sha": pull_request.head_sha,
            "attempt": run.attempt,
            "source": source,
        },
    )
    return run, True


async def supersede_active_runs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    pull_request_id: uuid.UUID,
    except_run_id: uuid.UUID | None = None,
) -> int:
    query = select(models.ReviewRun).where(
        models.ReviewRun.workspace_id == workspace_id,
        models.ReviewRun.pull_request_id == pull_request_id,
        models.ReviewRun.status.in_([s.value for s in ACTIVE_RUN_STATUSES]),
    )
    if except_run_id is not None:
        query = query.where(models.ReviewRun.id != except_run_id)
    runs = list((await session.execute(query)).scalars())
    now = datetime.now(UTC)
    for run in runs:
        run.status = RunStatus.SUPERSEDED.value
        run.completed_at = now
        run.gate_state = "inconclusive"
        run.gate_reason = "run_superseded"
        add_audit(
            session,
            workspace_id=workspace_id,
            action="review.superseded",
            actor_type="system",
            target_type="review_run",
            target_id=run.id,
            metadata={"reason": "newer_run"},
        )
    if runs:
        run_ids = [run.id for run in runs]
        publications = list(
            (
                await session.execute(
                    select(models.ReviewPublication).where(
                        models.ReviewPublication.run_id.in_(run_ids),
                        models.ReviewPublication.state.in_(["pending", "publishing"]),
                    )
                )
            ).scalars()
        )
        for publication in publications:
            publication.state = "refused"
            publication.error_code = "superseded_run"
            publication.error_message_safe = "Run was superseded by a newer review; create a new preview."
    return len(runs)


def snapshot_from_coverage(coverage: dict[str, Any]) -> Snapshot:
    languages = coverage.get("languages", {})
    if not isinstance(languages, dict):
        languages = {}
    return Snapshot(
        partial=bool(coverage.get("partial", False)),
        partial_reasons=[str(r) for r in coverage.get("partial_reasons", [])],
        languages={str(k): int(v) for k, v in languages.items()},
    )


async def evaluate_run_gate(session: AsyncSession, run: models.ReviewRun) -> GateResult:
    scanners = list(
        (
            await session.execute(
                select(models.ScannerRun).where(
                    models.ScannerRun.run_id == run.id,
                    models.ScannerRun.workspace_id == run.workspace_id,
                )
            )
        ).scalars()
    )
    findings = list(
        (
            await session.execute(
                select(models.Finding).where(
                    models.Finding.run_id == run.id,
                    models.Finding.workspace_id == run.workspace_id,
                )
            )
        ).scalars()
    )
    scanner_dicts = [
        {
            "adapter": s.adapter,
            "status": s.status,
            "finding_count": s.finding_count,
        }
        for s in scanners
    ]
    finding_dicts = [
        {
            "severity": f.severity,
            "rule_id": f.rule_id,
            "status": f.status,
            "is_contextual": f.is_contextual,
            "sources": f.sources or [f.source],
        }
        for f in findings
    ]
    snapshot = snapshot_from_coverage(run.coverage or {})
    if not run.coverage or "partial" not in run.coverage:
        snapshot.partial = True
        snapshot.partial_reasons = [*list(snapshot.partial_reasons), "coverage_missing"]
    return evaluate_gate(
        policy=run.policy_snapshot or {},
        run_status=run.status,
        snapshot=snapshot,
        scanner_runs=scanner_dicts,
        findings=finding_dicts,
    )


async def recompute_run_gate(session: AsyncSession, run: models.ReviewRun) -> GateResult:
    result = await evaluate_run_gate(session, run)
    run.gate_state = result.state.value
    run.gate_reason = result.reason
    return result


async def apply_finding_decision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    finding: models.Finding,
    user_id: uuid.UUID,
    decision: FindingDecision,
    reason: str,
) -> tuple[models.Finding, models.FindingAction]:
    new_status = finding_status_for(decision)
    finding.status = new_status.value
    action = models.FindingAction(
        workspace_id=workspace_id,
        finding_id=finding.id,
        user_id=user_id,
        action=decision.value,
        reason=reason[:500],
    )
    session.add(action)
    add_audit(
        session,
        workspace_id=workspace_id,
        action=f"finding.{decision.value}",
        actor_id=user_id,
        target_type="finding",
        target_id=finding.id,
        metadata={
            "run_id": str(finding.run_id),
            "fingerprint": finding.fingerprint,
            "reason_length": len(reason),
        },
    )
    await session.flush()
    run = await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == finding.run_id,
            models.ReviewRun.workspace_id == workspace_id,
        )
    )
    if run is not None and run.status in {"completed", "partial"}:
        await recompute_run_gate(session, run)
    return finding, action


async def delete_run_outputs(session: AsyncSession, run_id: uuid.UUID) -> None:
    for table_model in (models.Finding, models.ScannerRun, models.AgentRun):
        await session.execute(delete(table_model).where(table_model.run_id == run_id))


async def ensure_api_token(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    name: str,
    token: str,
    scope: str = "read",
) -> models.ApiToken:
    token_hash = hash_token(token)
    existing = await session.scalar(
        select(models.ApiToken).where(models.ApiToken.token_hash == token_hash)
    )
    if existing is not None:
        if existing.revoked_at is not None:
            existing.revoked_at = None
        if existing.workspace_id != workspace_id:
            existing.workspace_id = workspace_id
        return existing
    entity = models.ApiToken(
        workspace_id=workspace_id,
        name=name,
        token_hash=token_hash,
        scope=scope,
    )
    session.add(entity)
    await session.flush()
    return entity


def hash_password_for_seed(password: str) -> str:
    return hash_password(password)
