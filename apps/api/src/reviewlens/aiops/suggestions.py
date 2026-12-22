from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

LOW_RISK_CATEGORIES = {"data_missing", "latency"}
MEDIUM_RISK_CATEGORIES = {"resource_saturation", "other"}

_MISSING_SETTINGS = {
    "prometheus_not_configured": "AIOPS_PROMETHEUS_URL",
    "elasticsearch_not_configured": "AIOPS_ELASTICSEARCH_URL",
    "jaeger_not_configured": "AIOPS_JAEGER_URL",
    "deployment_source_not_configured": "AIOPS_PULSEAPI_BASE_URL (optional local PulseAPI adapter)",
}


def classify_risk(hypothesis: Mapping[str, Any], incident: Mapping[str, Any]) -> str:
    """Deterministic change-risk classification; AI/confidence never lowers risk."""
    category = str(hypothesis.get("category", "other"))
    severity = str(incident.get("severity", "medium")).lower()
    if category in LOW_RISK_CATEGORIES:
        return "low"
    if category in {"availability", "error_rate"} and severity in {"high", "critical"}:
        return "high"
    if category in MEDIUM_RISK_CATEGORIES:
        return "medium"
    return "medium"


def _missing_items(evidence_by_id: Mapping[str, Mapping[str, Any]], evidence_ids: list[str]) -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    for evidence_id in evidence_ids:
        item = evidence_by_id.get(evidence_id, {})
        if item.get("status") != "ok":
            missing.append(
                {
                    "evidence_id": evidence_id,
                    "source": str(item.get("source", "unknown")),
                    "reason": str(item.get("missing_reason", "missing")),
                }
            )
    return missing


def render_suggestion_markdown(
    hypothesis: Mapping[str, Any],
    incident: Mapping[str, Any],
    evidence_by_id: Mapping[str, Mapping[str, Any]],
) -> str:
    """Render a bounded, human-reviewed Markdown change proposal. Never applies changes."""
    risk = classify_risk(hypothesis, incident)
    if risk != "low":
        return ""
    category = str(hypothesis.get("category", "other"))
    service = str(incident.get("service", "unknown"))
    evidence_ids = [str(item) for item in hypothesis.get("evidence_ids", [])]
    missing = _missing_items(evidence_by_id, evidence_ids)
    lines = [
        f"# Suggested low-risk change: {str(hypothesis.get('title', 'Incident follow-up'))[:200]}",
        "",
        "**Status:** proposal only — **not applied**. Requires explicit operator review and approval.",
        "",
        "## Incident context",
        f"- Service: `{service}`",
        f"- Incident severity: `{incident.get('severity', 'medium')}`",
        f"- Hypothesis category: `{category}`",
        f"- Risk classification: **low** (deterministic rule: category `{category}` is limited to "
        "observability/runbook/alert-threshold documentation proposals)",
        f"- Generator: `{hypothesis.get('generator', 'deterministic_baseline')}`",
        f"- Evidence linked: {', '.join(f'`{item}`' for item in evidence_ids)}",
        f"- Generated at: {datetime.now(UTC).isoformat()}",
        "",
        "## Evidence summary",
        f"{str(hypothesis.get('summary', ''))[:1500]}",
        "",
        "## Proposed change (Markdown/config documentation only)",
    ]
    if category == "data_missing":
        if missing:
            lines.append(
                "The diagnosis is limited by missing telemetry. Add the missing local telemetry "
                "configuration as a reviewed documentation/config change:"
            )
            lines.append("")
            for item in missing:
                setting = _MISSING_SETTINGS.get(item["reason"], "appropriate local telemetry setting")
                lines.append(
                    f"- `{item['evidence_id']}` ({item['source']}): `{item['reason']}` → document/configure "
                    f"`{setting}` in the local environment and add a runbook validation step."
                )
        else:
            lines.append(
                "Document the minimal telemetry check needed to validate this low-risk lead, including "
                "the evidence window and source already linked above."
            )
        lines.extend(
            [
                "",
                "Suggested runbook note (example only; adapt to your local environment):",
                "```markdown",
                f"### Telemetry check for {service}",
                "- Verify the missing source is configured and reachable.",
                "- Re-run the bounded incident analysis and confirm the missing evidence becomes `ok`.",
                "- Keep the change documentation/config-only; do not change application code as part of this proposal.",
                "```",
            ]
        )
    else:  # latency
        lines.extend(
            [
                "The linked evidence indicates elevated latency. A low-risk first step is to document "
                "and review the alert threshold/runbook before any production configuration change:",
                "",
                "```markdown",
                f"### Latency follow-up runbook for {service}",
                "- Confirm the incident window and the linked latency evidence are reproducible.",
                "- Review the local alert threshold in `infra/prometheus/alerts.yml` with the on-call owner.",
                "- Document the expected latency budget and a manual validation step; do not apply changes "
                "automatically.",
                "```",
            ]
        )
    lines.extend(
        [
            "",
            "## Risk assessment",
            "- Change type: documentation/observability/runbook proposal only.",
            "- No code edits, restarts, deletions, scaling or commands are executed by ReviewLens.",
            "- Applying any suggestion requires a human owner to review, edit and commit outside this system.",
            "",
            "## Validation and rollback",
            "- Validate in a local/non-production environment; re-run bounded analysis after applying manually.",
            "- Rollback is a normal manual documentation/config revert if the suggestion is adopted.",
            "",
            "## Approval",
            "- Operator approval of the linked hypothesis does not apply this proposal. It only records triage review.",
        ]
    )
    return "\n".join(lines) + "\n"
