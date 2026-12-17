from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Literal

from reviewlens.domain.enums import Category, Confidence, Severity
from reviewlens.review.diffparse import FileDiff, normalize_repo_path
from reviewlens.review.redaction import (
    has_secret,
    normalize_newlines,
    redact_text,
    redacted_line,
)
from reviewlens.review.snapshot import Snapshot

MAX_EVIDENCE_CHARS = 2000
MAX_MESSAGE_CHARS = 2000
MAX_SUGGESTION_CHARS = 2000
MAX_TITLE_CHARS = 240


class EvidenceValidationError(ValueError):
    pass


@dataclass
class RawFinding:
    path: str
    start_line: int
    end_line: int
    side: Literal["LEFT", "RIGHT"]
    category: str
    severity: str
    rule_id: str
    title: str
    message: str
    evidence: str
    suggestion: str = ""
    confidence: str = "medium"
    source: str = "scanner"
    source_version: str = ""
    symbol: str = ""


@dataclass
class ValidatedFinding:
    path: str
    start_line: int
    end_line: int
    side: str
    category: str
    severity: str
    rule_id: str
    title: str
    message: str
    evidence: str
    evidence_digest: str
    suggestion: str
    confidence: str
    source: str
    source_version: str
    symbol: str = ""
    fingerprint: str = ""
    is_contextual: bool = False
    anchorable: bool = False
    sources: list[str] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "side": self.side,
            "category": self.category,
            "severity": self.severity,
            "rule_id": self.rule_id,
            "title": self.title,
            "message": self.message,
            "evidence": self.evidence,
            "evidence_digest": self.evidence_digest,
            "suggestion": self.suggestion,
            "confidence": self.confidence,
            "source": self.source,
            "source_version": self.source_version,
            "symbol": self.symbol,
            "fingerprint": self.fingerprint,
            "is_contextual": self.is_contextual,
            "anchorable": self.anchorable,
            "sources": self.sources,
            "provenance": self.provenance,
        }


def compute_fingerprint(
    *, rule_id: str, category: str, path: str, symbol: str, evidence: str
) -> str:
    normalized_evidence = " ".join(normalize_newlines(evidence).split())
    normalized = "|".join(
        [
            rule_id.strip().lower(),
            category.strip().lower(),
            path.strip(),
            symbol.strip().lower(),
            normalized_evidence,
        ]
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _lookup_symbol(lines: list[str], start_line: int, end_line: int, fallback: str) -> str:
    if fallback:
        return fallback[:200]
    # Lightweight fallback: find the nearest preceding def/class/function line.
    for index in range(min(start_line, len(lines)) - 1, -1, -1):
        stripped = lines[index].lstrip()
        for prefix in ("def ", "async def ", "class ", "function ", "export function "):
            if stripped.startswith(prefix):
                name = stripped[len(prefix) :].split("(", 1)[0].split("{", 1)[0].strip()
                if name:
                    return name[:200]
    return ""


def validate_finding(
    raw: RawFinding,
    snapshot: Snapshot,
    diffs: list[FileDiff],
    *,
    allow_redaction: bool = True,
) -> ValidatedFinding:
    try:
        path = normalize_repo_path(raw.path)
    except ValueError as exc:
        raise EvidenceValidationError(f"invalid path: {exc}") from exc
    category = raw.category.lower()
    if category not in {c.value for c in Category}:
        raise EvidenceValidationError("invalid category")
    severity = raw.severity.lower()
    if severity not in {s.value for s in Severity}:
        raise EvidenceValidationError("invalid severity")
    confidence = raw.confidence.lower()
    if confidence not in {c.value for c in Confidence}:
        raise EvidenceValidationError("invalid confidence")
    side = raw.side.upper()
    if side not in {"LEFT", "RIGHT"}:
        raise EvidenceValidationError("invalid side")
    if not raw.rule_id or len(raw.rule_id) > 160:
        raise EvidenceValidationError("invalid rule_id")
    if raw.start_line < 1 or raw.end_line < raw.start_line or raw.end_line - raw.start_line > 200:
        raise EvidenceValidationError("invalid line range")

    source_map = snapshot.files if side == "RIGHT" else snapshot.base_files
    content = source_map.get(path)
    if content is None:
        raise EvidenceValidationError("path not present in snapshot")
    normalized_content = normalize_newlines(content)
    lines = normalized_content.split("\n")
    if raw.end_line > len(lines) or raw.start_line > len(lines):
        raise EvidenceValidationError("line range outside file")

    evidence_raw = normalize_newlines(raw.evidence).strip()
    if not evidence_raw or len(evidence_raw) > MAX_EVIDENCE_CHARS:
        raise EvidenceValidationError("evidence missing or too large")
    evidence = redact_text(evidence_raw) if allow_redaction else evidence_raw
    if len(evidence.strip()) < 2:
        raise EvidenceValidationError("evidence too short")
    redacted_content = redact_text(normalized_content) if allow_redaction else normalized_content
    evidence_norm_ws = " ".join(evidence.split())
    redacted_norm_ws = " ".join(redacted_content.split())
    if evidence_norm_ws not in redacted_norm_ws and evidence.strip() not in redacted_content:
        line_evidence = redacted_line(path, content, raw.start_line).strip()
        redacted_placeholder = category == "secrets" and evidence.startswith("[REDACTED")
        if not (
            (evidence.strip() and evidence.strip() in line_evidence)
            or (
                redacted_placeholder
                and (has_secret(lines[raw.start_line - 1]) or "[REDACTED]" in line_evidence)
            )
        ):
            raise EvidenceValidationError("evidence not found in snapshot content")

    symbol = _lookup_symbol(lines, raw.start_line, raw.end_line, raw.symbol)
    diff_by_path = {d.path: d for d in diffs}
    diff = diff_by_path.get(path)
    if side == "RIGHT" and diff is not None and diff.new_path == path:
        contextual = raw.start_line not in diff.added_new_lines()
        anchorable = raw.start_line in diff.added_new_lines()
    elif side == "LEFT" and diff is not None and diff.old_path == path:
        contextual = raw.start_line not in diff.deleted_old_lines()
        anchorable = raw.start_line in diff.deleted_old_lines()
    else:
        contextual = True
        anchorable = False

    title = redact_text(raw.title.strip())[:MAX_TITLE_CHARS] or raw.rule_id
    message = redact_text(raw.message.strip())[:MAX_MESSAGE_CHARS]
    suggestion = redact_text(raw.suggestion.strip())[:MAX_SUGGESTION_CHARS]
    if not message:
        raise EvidenceValidationError("message is required")

    evidence_digest = hashlib.sha256(
        normalize_newlines(evidence).strip().encode("utf-8")
    ).hexdigest()
    fingerprint = compute_fingerprint(
        rule_id=raw.rule_id,
        category=category,
        path=path,
        symbol=symbol,
        evidence=evidence,
    )
    return ValidatedFinding(
        path=path,
        start_line=raw.start_line,
        end_line=raw.end_line,
        side=side,
        category=category,
        severity=severity,
        rule_id=raw.rule_id,
        title=title,
        message=message,
        evidence=evidence,
        evidence_digest=evidence_digest,
        suggestion=suggestion,
        confidence=confidence,
        source=raw.source[:60],
        source_version=raw.source_version[:80],
        symbol=symbol,
        fingerprint=fingerprint,
        is_contextual=contextual,
        anchorable=anchorable,
        sources=[raw.source],
        provenance=[
            {
                "source": raw.source,
                "source_version": raw.source_version,
                "rule_id": raw.rule_id,
                "severity": severity,
                "confidence": confidence,
            }
        ],
    )


_SEVERITY_RANK = {
    s.value: i
    for i, s in enumerate([Severity.INFO, Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL])
}


def merge_findings(
    findings: list[ValidatedFinding], *, severity_overrides: dict[str, str] | None = None
) -> list[ValidatedFinding]:
    merged: dict[str, ValidatedFinding] = {}
    overrides = severity_overrides or {}
    for finding in findings:
        if finding.rule_id in overrides and overrides[finding.rule_id] in _SEVERITY_RANK:
            finding.severity = overrides[finding.rule_id]
        existing = merged.get(finding.fingerprint)
        if existing is None:
            merged[finding.fingerprint] = finding
            continue
        for source in finding.sources:
            if source not in existing.sources:
                existing.sources.append(source)
        existing.provenance.extend(finding.provenance)
        if _SEVERITY_RANK.get(finding.severity, 0) > _SEVERITY_RANK.get(existing.severity, 0):
            existing.severity = finding.severity
        if Confidence(finding.confidence) == Confidence.HIGH and Confidence(existing.confidence) == Confidence.LOW:
            existing.confidence = finding.confidence
        if not existing.suggestion and finding.suggestion:
            existing.suggestion = finding.suggestion
    return list(merged.values())
