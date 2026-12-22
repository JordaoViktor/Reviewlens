from __future__ import annotations

import logging

import httpx

from reviewlens.config import Settings
from reviewlens.errors import TransientError
from reviewlens.infrastructure.telemetry import trace_headers, traced_span
from reviewlens.review.diffparse import FileDiff
from reviewlens.review.evidence import ValidatedFinding
from reviewlens.review.snapshot import Snapshot
from reviewlens.scanners.runner import ScannerOrchestrationResult, ScannerOutcome

logger = logging.getLogger(__name__)


def _validated_finding(payload: dict[str, object]) -> ValidatedFinding:
    raw_sources = payload.get("sources")
    sources = [str(s) for s in raw_sources] if isinstance(raw_sources, list) else []
    raw_provenance = payload.get("provenance")
    provenance = (
        [p for p in raw_provenance if isinstance(p, dict)]
        if isinstance(raw_provenance, list)
        else []
    )
    return ValidatedFinding(
        path=str(payload["path"]),
        start_line=int(str(payload["start_line"])),
        end_line=int(str(payload["end_line"])),
        side=str(payload["side"]),
        category=str(payload["category"]),
        severity=str(payload["severity"]),
        rule_id=str(payload["rule_id"]),
        title=str(payload["title"]),
        message=str(payload["message"]),
        evidence=str(payload["evidence"]),
        evidence_digest=str(payload["evidence_digest"]),
        suggestion=str(payload.get("suggestion", "")),
        confidence=str(payload["confidence"]),
        source=str(payload["source"]),
        source_version=str(payload.get("source_version", "")),
        symbol=str(payload.get("symbol", "")),
        fingerprint=str(payload["fingerprint"]),
        is_contextual=bool(payload.get("is_contextual", False)),
        anchorable=bool(payload.get("anchorable", False)),
        sources=sources,
        provenance=provenance,
    )


async def run_scanners_remote(
    *,
    snapshot: Snapshot,
    diffs: list[FileDiff],
    policy: dict[str, object],
    settings: Settings,
    workspace_id: str,
    run_id: str,
) -> ScannerOrchestrationResult:
    url = settings.scanner_service_url.rstrip("/")
    if not url:
        raise TransientError("scanner_service_url_missing")
    artifact = snapshot.to_artifact(diffs, [])
    headers = {"X-Scanner-Token": settings.scanner_service_token} if settings.scanner_service_token else {}
    headers.update(trace_headers())
    payload = {
        "workspace_id": workspace_id,
        "run_id": run_id,
        "artifact": artifact,
        "policy": policy,
    }
    try:
        with traced_span("scanner.remote_request", {"scanner.remote": True}):
            async with httpx.AsyncClient(timeout=float(settings.scanner_timeout_seconds * 4 + 30)) as client:
                response = await client.post(f"{url}/v1/scan", json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise TransientError("scanner_service_unreachable") from exc
    if response.status_code in {401, 403}:
        raise TransientError("scanner_service_unauthorized")
    if response.status_code >= 500:
        raise TransientError("scanner_service_error")
    if response.status_code != 200:
        raise TransientError("scanner_service_bad_response")
    try:
        data = response.json()
        outcomes = [
            ScannerOutcome(
                adapter=str(item["adapter"]),
                adapter_version=str(item["adapter_version"]),
                status=str(item["status"]),
                elapsed_ms=int(item["elapsed_ms"]),
                coverage=dict(item.get("coverage", {})),
                diagnostics=[str(d) for d in item.get("diagnostics", [])],
                error_code=str(item["error_code"]) if item.get("error_code") else None,
                finding_count=int(item.get("finding_count", 0)),
                rejected_count=int(item.get("rejected_count", 0)),
            )
            for item in data["outcomes"]
        ]
        findings = [
            _validated_finding(item)
            for item in data["findings"]
            if isinstance(item, dict)
        ]
        coverage = data.get("coverage", {})
        if not isinstance(coverage, dict):
            coverage = {}
        return ScannerOrchestrationResult(
            outcomes=outcomes,
            findings=findings,
            rejected_count=int(data.get("rejected_count", 0)),
            coverage=coverage,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise TransientError("scanner_service_invalid_payload") from exc
