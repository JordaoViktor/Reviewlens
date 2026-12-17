from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from reviewlens.config import Settings
from reviewlens.errors import RunCancelled
from reviewlens.review.diffparse import FileDiff
from reviewlens.review.evidence import (
    EvidenceValidationError,
    RawFinding,
    ValidatedFinding,
    merge_findings,
    validate_finding,
)
from reviewlens.review.gate import normalize_policy
from reviewlens.review.snapshot import Snapshot
from reviewlens.scanners.base import AdapterOutput, ScannerAdapter, ScannerContext
from reviewlens.scanners.builtin_js import JsBasicAdapter
from reviewlens.scanners.builtin_python import PythonAstAdapter
from reviewlens.scanners.builtin_secrets import SecretsBuiltinAdapter
from reviewlens.scanners.external import all_external_adapters
from reviewlens.scanners.process import trusted_environment

logger = logging.getLogger(__name__)


@dataclass
class ScannerOutcome:
    adapter: str
    adapter_version: str
    status: str
    elapsed_ms: int
    coverage: dict[str, object]
    diagnostics: list[str]
    error_code: str | None
    finding_count: int
    rejected_count: int = 0


@dataclass
class ScannerOrchestrationResult:
    outcomes: list[ScannerOutcome]
    findings: list[ValidatedFinding]
    rejected_count: int
    coverage: dict[str, object] = field(default_factory=dict)


def _severity_overrides(policy_norm: dict[str, object]) -> dict[str, str]:
    raw = policy_norm.get("severity_overrides", {})
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def builtin_adapters() -> list[ScannerAdapter]:
    return [PythonAstAdapter(), JsBasicAdapter(), SecretsBuiltinAdapter()]


def recover_abandoned_scratch(base: Path, *, max_age_seconds: int = 3600) -> int:
    removed = 0
    if not base.exists():
        return 0
    now = datetime.now(UTC)
    uid = os.getuid()
    for child in base.iterdir():
        try:
            stat = child.stat()
            if stat.st_uid != uid:
                continue
            modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
            if now - modified < timedelta(seconds=max_age_seconds):
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("recovered_abandoned_scanner_dirs", extra={"status": "recovered"})
    return removed


async def run_scanners(
    *,
    snapshot: Snapshot,
    diffs: list[FileDiff],
    policy: dict[str, object],
    settings: Settings,
    workspace_id: str,
    run_id: str,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
    adapters: list[ScannerAdapter] | None = None,
) -> ScannerOrchestrationResult:
    policy_norm = normalize_policy(policy)
    files_to_scan: list[str] = []
    for diff in diffs:
        if diff.is_binary or diff.status in {"deleted", "binary"}:
            continue
        path = diff.new_path or diff.old_path
        if not path:
            continue
        if path in snapshot.files and path not in files_to_scan:
            files_to_scan.append(path)
    files_to_scan.sort()
    skipped_excluded = len(snapshot.skipped)
    base = settings.scratch_path.resolve()
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    scratch_root = base / run_id
    if scratch_root.exists():
        shutil.rmtree(scratch_root, ignore_errors=True)
    scratch_root.mkdir(parents=True, mode=0o700)
    tmp_dir = scratch_root / "tmp"
    tmp_dir.mkdir(mode=0o700)
    # Touch trusted env once so HOME/TMPDIR exist.
    trusted_environment(tmp_dir)

    raw_custom_rules = policy_norm.get("custom_rules", [])
    custom_rules: list[dict[str, object]] = [
        {str(k): v for k, v in rule.items()}
        for rule in (raw_custom_rules if isinstance(raw_custom_rules, list) else [])
        if isinstance(rule, dict)
    ]
    ctx = ScannerContext(
        snapshot=snapshot,
        diffs=list(diffs),
        files_to_scan=files_to_scan,
        workspace_id=workspace_id,
        run_id=run_id,
        scratch_root=scratch_root,
        timeout_seconds=float(settings.scanner_timeout_seconds),
        max_output_bytes=settings.scanner_max_output_bytes,
        custom_rules=custom_rules,
    )
    all_adapters = adapters if adapters is not None else [
        *builtin_adapters(),
        *all_external_adapters(),
    ]
    semaphore = asyncio.Semaphore(max(1, settings.scanner_concurrency))

    async def execute(
        adapter: ScannerAdapter,
    ) -> tuple[ScannerAdapter, AdapterOutput, list[ValidatedFinding]]:
        async with semaphore:
            if cancel_check is not None and await cancel_check():
                raise RunCancelled("cancelled before scanner")
            if not adapter.is_available():
                return (
                    adapter,
                    AdapterOutput(
                        adapter=adapter.name,
                        adapter_version="unavailable",
                        status="unavailable",
                        error_code="binary_not_found",
                    ),
                    [],
                )
            applicable = adapter.applicable(files_to_scan)
            if not applicable:
                return (
                    adapter,
                    AdapterOutput(
                        adapter=adapter.name,
                        adapter_version=adapter.version(),
                        status="skipped",
                        coverage={"reason": "no_matching_files"},
                    ),
                    [],
                )
            started = time.perf_counter()
            try:
                output = await adapter.analyze(ctx)
            except RunCancelled:
                raise
            except Exception as exc:
                logger.warning(
                    "scanner_adapter_failed",
                    extra={"stage": adapter.name, "status": "failed", "error_code": type(exc).__name__},
                )
                output = AdapterOutput(
                    adapter=adapter.name,
                    adapter_version=adapter.version(),
                    status="failed",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    error_code="adapter_exception",
                    diagnostics=[f"adapter_error:{type(exc).__name__}"],
                )
            if output.status not in {"completed", "skipped"}:
                return adapter, output, []
            valid: list[ValidatedFinding] = []
            rejected = 0
            for raw in output.findings:
                try:
                    valid.append(validate_finding(raw, snapshot, diffs))
                except EvidenceValidationError:
                    rejected += 1
            merged_local = merge_findings(valid, severity_overrides=_severity_overrides(policy_norm))
            output.coverage = {**output.coverage, "accepted_findings": len(merged_local)}
            if rejected:
                output.diagnostics = [
                    *output.diagnostics,
                    f"rejected_invalid_candidates:{rejected}",
                ][:25]
            return (
                adapter,
                AdapterOutput(
                    adapter=output.adapter,
                    adapter_version=output.adapter_version,
                    status=output.status,
                    elapsed_ms=output.elapsed_ms,
                    findings=[],
                    coverage=output.coverage,
                    diagnostics=output.diagnostics[:25],
                    error_code=output.error_code,
                    rejected_candidates=rejected,
                ),
                valid,
            )

    if cancel_check is not None and await cancel_check():
        shutil.rmtree(scratch_root, ignore_errors=True)
        raise RunCancelled("cancelled before scanners")

    tasks = [execute(adapter) for adapter in all_adapters]
    try:
        results = await asyncio.gather(*tasks)
    except Exception:
        shutil.rmtree(scratch_root, ignore_errors=True)
        raise

    if cancel_check is not None and await cancel_check():
        shutil.rmtree(scratch_root, ignore_errors=True)
        raise RunCancelled("cancelled after scanners")

    outcomes: list[ScannerOutcome] = []
    all_valid: list[ValidatedFinding] = []
    total_rejected = 0
    for adapter, output, valid_list in results:
        del adapter
        all_valid.extend(valid_list)
        total_rejected += output.rejected_candidates
        accepted_count = len(merge_findings(valid_list)) if valid_list else 0
        outcomes.append(
            ScannerOutcome(
                adapter=output.adapter,
                adapter_version=output.adapter_version,
                status=output.status,
                elapsed_ms=output.elapsed_ms,
                coverage=output.coverage,
                diagnostics=output.diagnostics,
                error_code=output.error_code,
                finding_count=accepted_count,
                rejected_count=output.rejected_candidates,
            )
        )
    outcomes.sort(key=lambda o: o.adapter)
    merged = merge_findings(all_valid, severity_overrides=_severity_overrides(policy_norm))
    coverage: dict[str, object] = {
        "files_changed_scannable": len(files_to_scan),
        "files_excluded": skipped_excluded,
        "partial": snapshot.partial,
        "partial_reasons": snapshot.partial_reasons,
        "languages": snapshot.languages,
        "scanners": {
            o.adapter: {"status": o.status, "findings": o.finding_count}
            for o in outcomes
        },
        "rejected_candidates": total_rejected,
    }
    shutil.rmtree(scratch_root, ignore_errors=True)
    return ScannerOrchestrationResult(
        outcomes=outcomes,
        findings=merged,
        rejected_count=total_rejected,
        coverage=coverage,
    )


__all__ = [
    "RawFinding",
    "ScannerOrchestrationResult",
    "ScannerOutcome",
    "builtin_adapters",
    "recover_abandoned_scratch",
    "run_scanners",
]
