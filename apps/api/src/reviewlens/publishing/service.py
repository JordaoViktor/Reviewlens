from __future__ import annotations

import html
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.application.services import add_audit
from reviewlens.config import Settings
from reviewlens.domain.enums import PublicationState, Role, RunStatus
from reviewlens.domain.policies import can_publish
from reviewlens.errors import TerminalError, TransientError, ValidationError
from reviewlens.infrastructure import models
from reviewlens.infrastructure.artifacts import ArtifactStore
from reviewlens.infrastructure.db import affected_rows
from reviewlens.infrastructure.github import (
    GitHubAmbiguousError,
    GitHubClientProtocol,
    GitHubError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubValidationError,
    load_github_client,
)
from reviewlens.infrastructure.security import derive_idempotency_key
from reviewlens.infrastructure.telemetry import PUBLICATION_ATTEMPTS
from reviewlens.review.diffparse import FileDiff
from reviewlens.review.snapshot import Snapshot

logger = logging.getLogger(__name__)

_SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
_MARKDOWN_ESCAPE = re.compile(r"([\\`*_{}\[\]()#+\-.!|>])")


def escape_untrusted(text: str, *, max_chars: int = 4000) -> str:
    escaped = html.escape(text, quote=False)
    escaped = _MARKDOWN_ESCAPE.sub(r"\\\1", escaped)
    return escaped[:max_chars]


def escape_code_block(text: str, *, max_chars: int = 2000) -> str:
    escaped = html.escape(text, quote=False)
    escaped = escaped.replace("`", "'")
    return escaped[:max_chars]


def selection_digest(
    *, run_id: uuid.UUID, head_sha: str, policy_digest: str, fingerprints: list[str]
) -> str:
    return derive_idempotency_key(
        *sorted(fingerprints), run_id.hex, head_sha, policy_digest
    )


def marker_for(digest: str) -> str:
    return derive_idempotency_key("publication-marker", digest)[:32]


def publication_idempotency_key(*, run_id: uuid.UUID, head_sha: str, digest: str) -> str:
    return derive_idempotency_key("publication", run_id.hex, head_sha, digest)


def _finding_body(finding: models.Finding) -> str:
    sources = ", ".join(finding.sources or [finding.source])
    provenance = (
        f"{escape_untrusted(finding.severity.upper())} · {escape_untrusted(finding.category)} · "
        f"{escape_untrusted(finding.rule_id)} · source: {escape_untrusted(sources)}"
    )
    lines = [
        f"**{escape_untrusted(finding.title)}**",
        "",
        provenance,
        "",
        escape_untrusted(finding.message),
        "",
        "Evidence:",
        "```text",
        escape_code_block(finding.evidence),
        "```",
    ]
    if finding.suggestion:
        lines.extend(["", f"Suggestion: {escape_untrusted(finding.suggestion)}"])
    return "\n".join(lines)[:6000]


@dataclass
class PublicationPayload:
    selected: list[models.Finding]
    selected_fingerprints: list[str]
    inline_comments: list[dict[str, Any]] = field(default_factory=list)
    summary_entries: list[models.Finding] = field(default_factory=list)
    body: str = ""
    digest: str = ""
    marker: str = ""
    warnings: list[str] = field(default_factory=list)


async def _load_artifact_diffs(
    settings: Settings, run: models.ReviewRun
) -> tuple[Snapshot | None, dict[str, FileDiff]]:
    store = ArtifactStore(settings)
    artifact = store.load(run.workspace_id, run.id)
    if artifact is None:
        return None, {}
    snapshot, diffs, _ = Snapshot.from_artifact(artifact)
    return snapshot, {diff.path: diff for diff in diffs}


async def build_publication_payload(
    session: AsyncSession,
    *,
    settings: Settings,
    run: models.ReviewRun,
    selected_fingerprints: list[str] | None,
    include_summary: bool = True,
    marker: str | None = None,
) -> PublicationPayload:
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
    by_fingerprint = {f.fingerprint: f for f in findings}
    if selected_fingerprints is not None:
        if len(selected_fingerprints) > 200:
            raise ValidationError("too_many_selected_findings")
        deduped = sorted(set(selected_fingerprints))
        missing = [fp for fp in deduped if fp not in by_fingerprint]
        if missing:
            raise ValidationError("unknown_finding_fingerprint")
        selected = [by_fingerprint[fp] for fp in deduped]
        for finding in selected:
            if finding.status in {"dismissed", "false_positive"}:
                raise ValidationError("finding_not_publishable")
    else:
        selected = [
            f for f in findings if f.status not in {"dismissed", "false_positive"}
        ]
    selected.sort(
        key=lambda f: (
            -_SEVERITY_RANK.get(f.severity, 0),
            f.path,
            f.start_line,
            f.rule_id,
            f.fingerprint,
        )
    )
    fingerprints = sorted(f.fingerprint for f in selected)
    digest = selection_digest(
        run_id=run.id,
        head_sha=run.head_sha,
        policy_digest=run.policy_digest,
        fingerprints=fingerprints,
    )
    final_marker = marker or marker_for(digest)
    policy = run.policy_snapshot or {}
    max_inline = policy.get("max_inline_comments", 10)
    if not isinstance(max_inline, int) or max_inline < 0:
        max_inline = 10
    max_inline = min(max_inline, 50)
    _, diffs = await _load_artifact_diffs(settings, run)
    inline: list[dict[str, Any]] = []
    summary_entries: list[models.Finding] = []
    warnings: list[str] = []
    for finding in selected:
        diff = diffs.get(finding.path)
        anchor_ok = False
        if (
            diff is not None
            and not finding.is_contextual
            and finding.side in {"RIGHT", "LEFT"}
            and finding.start_line == finding.end_line
        ):
            if finding.side == "RIGHT":
                anchor_ok = diff.is_anchorable("RIGHT", finding.start_line)
            else:
                anchor_ok = diff.is_anchorable("LEFT", finding.start_line)
        if anchor_ok and len(inline) < max_inline:
            inline.append(
                {
                    "path": finding.path,
                    "line": finding.start_line,
                    "side": finding.side,
                    "body": _finding_body(finding),
                    "fingerprint": finding.fingerprint,
                }
            )
        else:
            summary_entries.append(finding)
            if anchor_ok and len(inline) >= max_inline:
                warnings.append("inline_comment_limit_reached")
    await session.scalar(
        select(models.Repository).where(
            models.Repository.id == run.repository_id,
            models.Repository.workspace_id == run.workspace_id,
        )
    )
    await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == run.workspace_id,
        )
    )
    selected_count = len(selected)
    summary_lines = [
        f"<!-- reviewlens:publication:{final_marker} -->",
        "## ReviewLens automated review (human-approved)",
        "",
        f"Reviewed commit: `{run.head_sha}`",
        f"Gate (deterministic): **{escape_untrusted(run.gate_state or 'inconclusive')}**"
        + (f" — {escape_untrusted(run.gate_reason or '')}" if run.gate_reason else ""),
        f"Selected findings: {selected_count} · inline comments: {len(inline)} · "
        f"summary-only: {len(summary_entries)}",
        "",
    ]
    if include_summary:
        if summary_entries:
            summary_lines.append("### Findings not attached inline")
            summary_lines.append("")
            for finding in summary_entries:
                location = f"`{finding.path}:{finding.start_line}`"
                summary_lines.append(
                    f"- **{escape_untrusted(finding.severity.upper())}** "
                    f"{location} — {escape_untrusted(finding.title)} "
                    f"(`{escape_untrusted(finding.rule_id)}`)"
                )
        else:
            summary_lines.append(
                "All selected findings are attached as inline comments on changed lines."
            )
    else:
        summary_lines.append("Summary section disabled for this publication.")
    summary_lines.append("")
    summary_lines.append(
        "_This is a COMMENT review generated from validated evidence. It does not approve or merge._"
    )
    body = "\n".join(summary_lines)[:12000]
    return PublicationPayload(
        selected=selected,
        selected_fingerprints=fingerprints,
        inline_comments=inline,
        summary_entries=summary_entries,
        body=body,
        digest=digest,
        marker=final_marker,
        warnings=sorted(set(warnings)),
    )


async def _set_publication_state(
    session: AsyncSession,
    publication: models.ReviewPublication,
    *,
    state: str,
    error_code: str | None = None,
    error_message_safe: str | None = None,
    remote_review_id: str | None = None,
    remote_url: str | None = None,
) -> None:
    values: dict[str, Any] = {
        "state": state,
        "error_code": error_code,
        "error_message_safe": error_message_safe,
        "updated_at": datetime.now(UTC),
    }
    if remote_review_id is not None:
        values["remote_review_id"] = remote_review_id
    if remote_url is not None:
        values["remote_url"] = remote_url
    if state == PublicationState.PUBLISHED.value:
        values["published_at"] = datetime.now(UTC)
    await session.execute(
        update(models.ReviewPublication)
        .where(
            models.ReviewPublication.id == publication.id,
            models.ReviewPublication.workspace_id == publication.workspace_id,
        )
        .values(**values)
    )
    publication.state = state
    publication.error_code = error_code
    publication.error_message_safe = error_message_safe
    if remote_review_id is not None:
        publication.remote_review_id = remote_review_id
    if remote_url is not None:
        publication.remote_url = remote_url


async def _reconcile_by_marker(
    session: AsyncSession,
    publication: models.ReviewPublication,
    *,
    settings: Settings,
    client: GitHubClientProtocol,
    installation_id: int,
    repo_slug: str,
    number: int,
) -> bool:
    marker_token = f"reviewlens:publication:{publication.marker}"
    matches: list[dict[str, Any]] = []
    for page in range(1, 6):
        reviews = await client.list_reviews(installation_id, repo_slug, number, page=page)
        if not reviews:
            break
        for review in reviews:
            body = str(review.get("body") or "")
            if marker_token in body:
                matches.append(review)
        if len(reviews) < 100:
            break
    if len(matches) == 1:
        match = matches[0]
        await _set_publication_state(
            session,
            publication,
            state=PublicationState.PUBLISHED.value,
            remote_review_id=str(match.get("id", "")),
            remote_url=str(match.get("html_url", ""))[:500],
        )
        add_audit(
            session,
            workspace_id=publication.workspace_id,
            action="publication.reconciled",
            actor_type="system",
            target_type="publication",
            target_id=publication.id,
            metadata={"run_id": str(publication.run_id), "outcome": "found_single"},
        )
        PUBLICATION_ATTEMPTS.labels("reconciled_published").inc()
        return True
    await _set_publication_state(
        session,
        publication,
        state=PublicationState.UNKNOWN.value,
        error_code="duplicate_markers" if len(matches) > 1 else "ambiguous_outcome",
        error_message_safe=(
            "Multiple remote reviews matched the publication marker."
            if len(matches) > 1
            else "Publication outcome could not be established; operator review required."
        ),
    )
    add_audit(
        session,
        workspace_id=publication.workspace_id,
        action="publication.unknown",
        actor_type="system",
        target_type="publication",
        target_id=publication.id,
        metadata={"run_id": str(publication.run_id), "matches": len(matches)},
    )
    PUBLICATION_ATTEMPTS.labels("unknown").inc()
    return False


async def process_publication_job(
    session: AsyncSession,
    *,
    settings: Settings,
    payload: dict[str, Any],
    worker_id: str,
    github_client: GitHubClientProtocol | None = None,
) -> None:
    del worker_id
    publication_id = uuid.UUID(str(payload["publication_id"]))
    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    publication = await session.scalar(
        select(models.ReviewPublication).where(
            models.ReviewPublication.id == publication_id,
            models.ReviewPublication.workspace_id == workspace_id,
        )
    )
    if publication is None:
        raise TerminalError("publication_not_found")
    if publication.state in {
        PublicationState.PUBLISHED.value,
        PublicationState.UNKNOWN.value,
        PublicationState.FAILED.value,
        PublicationState.REFUSED.value,
    }:
        return
    run = await session.scalar(
        select(models.ReviewRun).where(
            models.ReviewRun.id == publication.run_id,
            models.ReviewRun.workspace_id == workspace_id,
        )
    )
    if run is None:
        raise TerminalError("run_not_found")
    repo = await session.scalar(
        select(models.Repository).where(
            models.Repository.id == run.repository_id,
            models.Repository.workspace_id == workspace_id,
        )
    )
    pr = await session.scalar(
        select(models.PullRequest).where(
            models.PullRequest.id == run.pull_request_id,
            models.PullRequest.workspace_id == workspace_id,
        )
    )
    if repo is None or pr is None:
        raise TerminalError("repository_or_pr_missing")
    if repo.installation_id is None:
        await _refuse(session, publication, "installation_missing")
        return
    installation = await session.scalar(
        select(models.Installation).where(
            models.Installation.id == repo.installation_id,
            models.Installation.workspace_id == workspace_id,
        )
    )
    if installation is None or installation.state != "verified":
        await _refuse(session, publication, "installation_not_verified")
        return
    client = github_client or load_github_client(settings)

    if publication.state == PublicationState.PUBLISHING.value:
        # A previous attempt claimed the publication but crashed before recording an outcome.
        # Reconcile rather than blindly posting a duplicate review.
        try:
            await _reconcile_by_marker(
                session,
                publication,
                settings=settings,
                client=client,
                installation_id=installation.github_installation_id,
                repo_slug=repo.slug,
                number=pr.number,
            )
        except GitHubError as exc:
            await _set_publication_state(
                session,
                publication,
                state=PublicationState.UNKNOWN.value,
                error_code="reconcile_failed",
                error_message_safe=f"Reconciliation failed ({exc.code}); operator review required.",
            )
        await session.commit()
        return

    # Revalidate explicit human authorization at execution time.
    if publication.user_id is not None:
        membership = await session.scalar(
            select(models.Membership).where(
                models.Membership.workspace_id == workspace_id,
                models.Membership.user_id == publication.user_id,
            )
        )
        if membership is None or not can_publish(Role(membership.role)):
            await _refuse(session, publication, "publisher_not_authorized")
            return
    else:
        await _refuse(session, publication, "publisher_not_authorized")
        return
    if not settings.publishing_enabled:
        await _refuse(session, publication, "publishing_disabled")
        return
    if run.status not in {RunStatus.COMPLETED.value, RunStatus.PARTIAL.value}:
        await _refuse(session, publication, "run_not_publishable")
        return
    if publication.head_sha != run.head_sha or pr.head_sha != publication.head_sha:
        await _refuse(session, publication, "stale_head")
        return
    if pr.state != "open" or repo.enabled is False:
        await _refuse(session, publication, "repository_or_pr_unavailable")
        return
    recomputed_digest = selection_digest(
        run_id=run.id,
        head_sha=publication.head_sha,
        policy_digest=run.policy_digest,
        fingerprints=publication.selected_fingerprints,
    )
    if recomputed_digest != publication.preview_digest:
        await _refuse(session, publication, "selection_mismatch")
        return

    try:
        installation_info = await client.get_installation(installation.github_installation_id)
    except GitHubPermissionError:
        await _refuse(session, publication, "installation_invalid")
        return
    except GitHubError as exc:
        if exc.retryable:
            raise TransientError(exc.code) from exc
        await _refuse(session, publication, "installation_invalid")
        return
    if installation_info.get("suspended_at"):
        await _refuse(session, publication, "installation_suspended")
        return

    try:
        remote_pr = await client.get_pull_request(
            installation.github_installation_id, repo.slug, pr.number
        )
    except GitHubPermissionError:
        await _refuse(session, publication, "github_permission_denied")
        return
    except GitHubNotFoundError:
        await _refuse(session, publication, "pull_request_not_found")
        return
    except GitHubError as exc:
        if exc.retryable:
            raise TransientError(exc.code) from exc
        await _refuse(session, publication, exc.code)
        return
    if remote_pr.head_sha != publication.head_sha:
        await _refuse(session, publication, "stale_head")
        return
    if remote_pr.state != "open" or remote_pr.merged:
        await _refuse(session, publication, "pull_request_closed")
        return

    try:
        payload_data = await build_publication_payload(
            session,
            settings=settings,
            run=run,
            selected_fingerprints=publication.selected_fingerprints,
            include_summary=True,
            marker=publication.marker,
        )
    except ValidationError:
        await _refuse(session, publication, "findings_changed_requires_new_preview")
        return
    if payload_data.digest != publication.preview_digest:
        await _refuse(session, publication, "selection_mismatch")
        return

    # Claim the publication transactionally before the non-idempotent POST.
    claim = await session.execute(
        update(models.ReviewPublication)
        .where(
            models.ReviewPublication.id == publication.id,
            models.ReviewPublication.workspace_id == workspace_id,
            models.ReviewPublication.state == PublicationState.PENDING.value,
        )
        .values(
            state=PublicationState.PUBLISHING.value,
            attempts=models.ReviewPublication.attempts + 1,
            updated_at=datetime.now(UTC),
        )
    )
    if affected_rows(claim) != 1:
        await session.rollback()
        return
    publication.state = PublicationState.PUBLISHING.value
    await session.commit()

    try:
        result = await client.create_review(
            installation.github_installation_id,
            repo.slug,
            pr.number,
            commit_id=publication.head_sha,
            body=payload_data.body,
            comments=[
                {
                    "path": c["path"],
                    "line": c["line"],
                    "side": c["side"],
                    "body": c["body"],
                }
                for c in payload_data.inline_comments
            ],
        )
    except GitHubAmbiguousError:
        try:
            await _reconcile_by_marker(
                session,
                publication,
                settings=settings,
                client=client,
                installation_id=installation.github_installation_id,
                repo_slug=repo.slug,
                number=pr.number,
            )
        except GitHubError:
            await _set_publication_state(
                session,
                publication,
                state=PublicationState.UNKNOWN.value,
                error_code="reconcile_failed",
                error_message_safe="Publication outcome ambiguous and reconciliation failed.",
            )
        await session.commit()
        return
    except GitHubValidationError:
        await _set_publication_state(
            session,
            publication,
            state=PublicationState.FAILED.value,
            error_code="anchor_rejected",
            error_message_safe="GitHub rejected a review anchor. Create a new preview before retrying.",
        )
        add_audit(
            session,
            workspace_id=workspace_id,
            action="publication.failed",
            actor_type="system",
            target_type="publication",
            target_id=publication.id,
            metadata={"reason": "anchor_rejected"},
        )
        PUBLICATION_ATTEMPTS.labels("failed").inc()
        await session.commit()
        return
    except GitHubPermissionError:
        await _set_publication_state(
            session,
            publication,
            state=PublicationState.FAILED.value,
            error_code="permission_denied",
            error_message_safe="GitHub denied publishing for this installation.",
        )
        PUBLICATION_ATTEMPTS.labels("failed").inc()
        await session.commit()
        return
    except GitHubError as exc:
        await _set_publication_state(
            session,
            publication,
            state=PublicationState.FAILED.value,
            error_code=exc.code,
            error_message_safe="GitHub rejected or failed the publication request.",
        )
        PUBLICATION_ATTEMPTS.labels("failed").inc()
        await session.commit()
        return

    await _set_publication_state(
        session,
        publication,
        state=PublicationState.PUBLISHED.value,
        remote_review_id=str(result.get("id", "")),
        remote_url=str(result.get("html_url", ""))[:500],
    )
    add_audit(
        session,
        workspace_id=workspace_id,
        action="publication.published",
        actor_id=publication.user_id,
        target_type="publication",
        target_id=publication.id,
        metadata={
            "run_id": str(publication.run_id),
            "head_sha": publication.head_sha,
            "remote_review_id": publication.remote_review_id,
            "inline_comments": len(payload_data.inline_comments),
            "selected": len(publication.selected_fingerprints),
        },
    )
    PUBLICATION_ATTEMPTS.labels("published").inc()
    await session.commit()


async def _refuse(
    session: AsyncSession, publication: models.ReviewPublication, reason: str
) -> None:
    await _set_publication_state(
        session,
        publication,
        state=PublicationState.REFUSED.value,
        error_code=reason,
        error_message_safe="Publication refused by server-side safety checks.",
    )
    add_audit(
        session,
        workspace_id=publication.workspace_id,
        action="publication.refused",
        actor_type="system",
        target_type="publication",
        target_id=publication.id,
        metadata={"reason": reason, "run_id": str(publication.run_id)},
    )
    PUBLICATION_ATTEMPTS.labels("refused").inc()
    await session.commit()
