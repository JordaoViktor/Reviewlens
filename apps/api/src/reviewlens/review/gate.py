from __future__ import annotations

import logging
from dataclasses import dataclass

from reviewlens.domain.enums import GateState, Severity
from reviewlens.review.snapshot import Snapshot

logger = logging.getLogger(__name__)

DEFAULT_POLICY: dict[str, object] = {
    "required_scanners_by_language": {
        "python": ["python_ast", "secrets_builtin"],
        "javascript": ["js_basic", "secrets_builtin"],
        "typescript": ["js_basic", "secrets_builtin"],
        "go": ["semgrep", "secrets_builtin"],
    },
    "blocking_severities": ["critical", "high"],
    "blocking_rule_ids": [],
    "human_confirmed_ai_blocks": False,
    "excluded_paths": [],
    "severity_overrides": {},
    "max_inline_comments": 10,
    "ai_enabled": True,
    "custom_rules": [],
    "retention_days": 30,
}


def default_policy() -> dict[str, object]:
    import copy

    return copy.deepcopy(DEFAULT_POLICY)


def normalize_policy(policy: dict[str, object]) -> dict[str, object]:
    normalized = default_policy()
    for key, value in policy.items():
        if key not in normalized:
            continue
        normalized[key] = value
    return normalized


@dataclass
class GateResult:
    state: GateState
    reason: str
    details: dict[str, object]


def evaluate_gate(
    *,
    policy: dict[str, object],
    run_status: str,
    snapshot: Snapshot | None,
    scanner_runs: list[dict[str, object]],
    findings: list[dict[str, object]],
) -> GateResult:
    normalized = normalize_policy(policy)
    max_inline = normalized["max_inline_comments"]
    if not isinstance(max_inline, int):
        max_inline = 10
    del max_inline
    if run_status in {"cancelled", "superseded", "failed"}:
        return GateResult(
            state=GateState.INCONCLUSIVE,
            reason=f"run_{run_status}",
            details={"run_status": run_status},
        )
    if snapshot is None:
        return GateResult(
            state=GateState.INCONCLUSIVE,
            reason="snapshot_unavailable",
            details={},
        )
    reasons: list[str] = []
    if snapshot.partial:
        reasons.append("snapshot_incomplete")
    required_by_lang = normalized.get("required_scanners_by_language", {})
    if not isinstance(required_by_lang, dict):
        reasons.append("policy_unavailable")
        required_by_lang = {}
    scanners_by_adapter: dict[str, list[str]] = {}
    for scanner in scanner_runs:
        adapters = scanners_by_adapter.setdefault(str(scanner.get("adapter", "")), [])
        adapters.append(str(scanner.get("status", "")))
    languages = snapshot.languages_present()
    required_adapters: set[str] = set()
    for language in languages:
        if language == "other":
            continue
        language_required = required_by_lang.get(language, [])
        if not isinstance(language_required, list):
            continue
        for adapter in language_required:
            required_adapters.add(str(adapter))
    for adapter in sorted(required_adapters):
        statuses = scanners_by_adapter.get(adapter)
        if not statuses:
            reasons.append(f"missing_required_scanner:{adapter}")
        elif any(status not in {"completed", "skipped"} for status in statuses):
            reasons.append(f"required_scanner_failed:{adapter}")
    if reasons:
        return GateResult(
            state=GateState.INCONCLUSIVE,
            reason=",".join(sorted(set(reasons))[:6]),
            details={
                "partial": snapshot.partial,
                "partial_reasons": snapshot.partial_reasons,
                "required_scanners": sorted(required_adapters),
                "reasons": sorted(set(reasons)),
            },
        )

    raw_blocking_severities = normalized.get("blocking_severities", [])
    blocking_severities = {
        str(item).lower()
        for item in (raw_blocking_severities if isinstance(raw_blocking_severities, list) else [])
        if str(item).lower() in {v.value for v in Severity}
    }
    raw_blocking_rules = normalized.get("blocking_rule_ids", [])
    blocking_rules = {
        str(rule) for rule in (raw_blocking_rules if isinstance(raw_blocking_rules, list) else [])
    }
    human_ai_blocks = bool(normalized.get("human_confirmed_ai_blocks", False))
    blocking: list[dict[str, object]] = []
    for finding in findings:
        status = str(finding.get("status", "draft"))
        if status in {"dismissed", "false_positive"}:
            continue
        if finding.get("is_contextual"):
            continue
        raw_sources = finding.get("sources")
        sources = raw_sources if isinstance(raw_sources, list) else []
        is_ai_only = bool(sources) and all(str(s).startswith("ai.") or str(s) == "ai" for s in sources)
        if is_ai_only and (status != "accepted" or not human_ai_blocks):
            continue
        severity = str(finding.get("severity", "")).lower()
        rule_id = str(finding.get("rule_id", ""))
        if severity in blocking_severities or rule_id in blocking_rules or status == "accepted":
            blocking.append(finding)
    if blocking:
        return GateResult(
            state=GateState.FAIL,
            reason="blocking_findings",
            details={
                "blocking_count": len(blocking),
                "blocking_rule_ids": sorted({str(f.get("rule_id")) for f in blocking})[:20],
                "blocking_severities": sorted(
                    {str(f.get("severity")) for f in blocking}
                ),
            },
        )
    return GateResult(
        state=GateState.PASS,
        reason="no_blocking_findings",
        details={"blocking_count": 0},
    )
