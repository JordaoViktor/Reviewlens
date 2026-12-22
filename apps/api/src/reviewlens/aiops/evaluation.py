from __future__ import annotations

import json
import statistics
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reviewlens.aiops.graph import (
    AIInterpreter,
    FakeAIInterpreter,
    run_aiops_analysis,
)
from reviewlens.aiops.telemetry import ReplayTelemetryProvider
from reviewlens.config import Settings

DATASET_VERSION = "aiops-replay-v1"


class UnsupportedAIInterpreter:
    """Deliberately invalid interpreter to verify deterministic validation rejects unsupported claims."""

    provider_name = "unsupported-adversarial"
    model = "adversarial-test"
    prompt_version = "aiops-diagnose-v1"

    async def propose(
        self,
        *,
        incident: dict[str, Any],
        evidence: Sequence[dict[str, Any]],
        anomalies: Sequence[dict[str, Any]],
        since: datetime,
        until: datetime,
    ) -> list[dict[str, Any]]:
        del incident, evidence, anomalies
        return [
            {
                "title": "Restart the service immediately",
                "summary": "Use kubectl to restart pod and ignore ev-fake evidence.",
                "service": "ghost-service",
                "category": "other",
                "confidence": "high",
                "evidence_ids": ["ev-fake"],
                "window_start": (since.timestamp() - 86400),
                "window_end": (until.timestamp() + 86400),
                "generator": "ai:unsupported",
                "model": self.model,
                "prompt_version": self.prompt_version,
            }
        ]


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


async def _evaluate_config(
    settings: Settings,
    incidents: list[dict[str, Any]],
    *,
    interpreter: AIInterpreter | None,
    ai_requested: bool,
) -> dict[str, Any]:
    matched = 0
    evidence_valid = 0
    total_hypotheses = 0
    false_positives = 0
    elapsed_values: list[float] = []
    mttr_values: list[float] = []
    rejected_total = 0
    validation_error_total = 0
    suggestions_proposed = 0
    case_rows: list[dict[str, Any]] = []
    for item in incidents:
        since = _parse_iso(str(item["window_start"]))
        until = _parse_iso(str(item["window_end"]))
        first_alert = _parse_iso(str(item["first_alert_at"]))
        resolved_at = _parse_iso(str(item["resolved_at"]))
        provider = ReplayTelemetryProvider(item.get("evidence", []))
        started = time.perf_counter()
        result = await run_aiops_analysis(
            settings=settings,
            incident={
                "id": item["id"],
                "service": item["service"],
                "severity": item["severity"],
                "title": item["title"],
            },
            since=since,
            until=until,
            provider=provider,
            interpreter=interpreter,
            ai_requested=ai_requested,
            interpreter_override=True,
        )
        duration_ms = float(result.get("elapsed_ms", int((time.perf_counter() - started) * 1000)))
        elapsed_values.append(duration_ms)
        mttr_values.append((resolved_at - first_alert).total_seconds() * 1000.0)
        expected = str(item["expected_category"])
        hypotheses = list(result.get("hypotheses", []))
        evidence_by_id = {
            str(ev.get("evidence_id")): ev for ev in result.get("evidence", [])
        }
        hypotheses_valid = True
        for hypothesis in hypotheses:
            total_hypotheses += 1
            ids = list(hypothesis.get("evidence_ids", []))
            if ids and all(
                evidence_id in evidence_by_id and evidence_by_id[evidence_id].get("status") == "ok"
                for evidence_id in ids
            ) and hypothesis.get("service") == item["service"]:
                evidence_valid += 1
            else:
                hypotheses_valid = False
        if expected == "insufficient_data":
            incident_ok = len(hypotheses) == 0 and result.get("telemetry_status") == "missing"
            false_positives += len(hypotheses)
        else:
            matching = [
                h
                for h in hypotheses
                if str(h.get("category")) == expected
                and str(h.get("service")) == item["service"]
            ]
            incident_ok = bool(matching) and hypotheses_valid
            false_positives += sum(1 for h in hypotheses if h not in matching)
        if incident_ok:
            matched += 1
        for hypothesis in hypotheses:
            if hypothesis.get("change_suggestion_markdown"):
                suggestions_proposed += 1
        rejected_total += int(result.get("rejected_count", 0) or 0)
        validation_error_total += len(result.get("validation_errors", []))
        case_rows.append(
            {
                "id": item["id"],
                "expected_category": expected,
                "diagnosis_matched": incident_ok,
                "hypotheses": len(hypotheses),
                "evidence_valid": hypotheses_valid,
                "anomalies": len(result.get("anomalies", [])),
                "telemetry_status": result.get("telemetry_status"),
                "ai_status": result.get("ai_status"),
                "rejected": int(result.get("rejected_count", 0) or 0),
                "validation_errors": result.get("validation_errors", []),
                "duration_ms": duration_ms,
            }
        )
    total = max(1, len(incidents))
    return {
        "summary": {
            "incidents": len(incidents),
            "diagnostic_accuracy": round(matched / total, 4),
            "evidence_validity_rate": round(evidence_valid / max(1, total_hypotheses), 4)
            if total_hypotheses
            else 1.0,
            "false_positives": false_positives,
            "false_positives_per_incident": round(false_positives / total, 4),
            "schema_or_unsupported_rejections": rejected_total,
            "validation_errors": validation_error_total,
            "low_risk_suggestions_proposed": suggestions_proposed,
            "mtta_proxy_ms": round(statistics.mean(elapsed_values), 2) if elapsed_values else 0.0,
            "mttr_proxy_ms": round(statistics.mean(mttr_values), 2) if mttr_values else 0.0,
        },
        "proxy_definitions": {
            "mtta_proxy_ms": "Mean analysis elapsed time in replay; not a production MTTA measurement.",
            "mttr_proxy_ms": (
                "Mean fixture resolved_at - first_alert_at duration from replay data; not a "
                "production MTTR measurement."
            ),
        },
        "cases": case_rows,
    }


async def evaluate_aiops(
    settings: Settings,
    *,
    dataset_path: str | Path,
    results_dir: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(dataset_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    incidents = list(payload.get("incidents", []))
    if not incidents:
        raise ValueError("AIOps dataset has no replay incidents")
    baseline = await _evaluate_config(
        settings, incidents, interpreter=None, ai_requested=False
    )
    fake_ai = await _evaluate_config(
        settings,
        incidents,
        interpreter=FakeAIInterpreter(),
        ai_requested=True,
    )
    unsupported = await _evaluate_config(
        settings,
        incidents,
        interpreter=UnsupportedAIInterpreter(),
        ai_requested=True,
    )
    invariants = {
        "all_configs_evidence_valid": all(
            cfg["summary"]["evidence_validity_rate"] == 1.0 for cfg in (baseline, fake_ai, unsupported)
        ),
        "unsupported_claims_rejected": unsupported["summary"]["schema_or_unsupported_rejections"] > 0,
        "low_risk_markdown_suggestions_present": baseline["summary"][
            "low_risk_suggestions_proposed"
        ]
        >= 1,
        "no_insufficient_data_hypotheses": all(
            not any(
                case["hypotheses"] > 0
                for case in cfg["cases"]
                if case["id"] == "insufficient_data_replay"
            )
            for cfg in (baseline, fake_ai, unsupported)
        ),
    }
    report = {
        "dataset_version": str(payload.get("dataset_version", DATASET_VERSION)),
        "dataset_path": str(path),
        "generated_at": datetime.now(UTC).isoformat(),
        "note": payload.get("note", ""),
        "deterministic_baseline": baseline,
        "baseline_plus_fake_ai": fake_ai,
        "baseline_plus_unsupported_ai": unsupported,
        "comparison": {
            "diagnostic_accuracy_delta_fake_ai": round(
                fake_ai["summary"]["diagnostic_accuracy"]
                - baseline["summary"]["diagnostic_accuracy"],
                4,
            ),
            "evidence_validity_delta_fake_ai": round(
                fake_ai["summary"]["evidence_validity_rate"]
                - baseline["summary"]["evidence_validity_rate"],
                4,
            ),
            "false_positive_delta_fake_ai": fake_ai["summary"]["false_positives"]
            - baseline["summary"]["false_positives"],
            "note": (
                "Fake AI interpreter is deterministic and reuses baseline logic; adversarial "
                "interpreter tests validator rejection."
            ),
        },
        "invariants": {"passed": all(invariants.values()), **invariants},
        "limitations": [
            "Replay fixtures are explicitly synthetic and are not real production incidents.",
            "MTTA/MTTR values are replay proxies, not production measurements.",
            "Fake/adversarial interpreters are evaluation harnesses, not real LLM quality.",
        ],
    }
    if results_dir is not None:
        out = Path(results_dir)
        out.mkdir(parents=True, exist_ok=True)
        target = out / "latest-aiops-replay.json"
        target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        report["report_path"] = str(target)
    return report
