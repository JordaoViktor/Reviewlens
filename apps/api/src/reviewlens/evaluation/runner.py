from __future__ import annotations

import hashlib
import json
import os
import statistics
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reviewlens.agents.graph import AIReviewResult, run_ai_review
from reviewlens.agents.prompts import GRAPH_VERSION, get_prompt_spec, prompt_digest
from reviewlens.agents.providers import LLMProvider, create_provider
from reviewlens.config import Settings
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.evidence import ValidatedFinding, merge_findings
from reviewlens.review.gate import default_policy
from reviewlens.review.snapshot import build_snapshot
from reviewlens.scanners.runner import run_scanners

DATASET_VERSION = "v1"
SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}


@dataclass
class CaseResult:
    case_id: str
    language: str
    split: str
    locale: str
    tags: list[str]
    description: str
    findings: list[ValidatedFinding] = field(default_factory=list)
    rejected_candidates: int = 0
    scanner_statuses: dict[str, str] = field(default_factory=dict)
    scanner_versions: dict[str, str] = field(default_factory=dict)
    partial: bool = False
    partial_reasons: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    ai_status: str = "not_run"
    ai_agents: dict[str, dict[str, Any]] = field(default_factory=dict)
    ai_summary: str = ""
    labels: list[dict[str, Any]] = field(default_factory=list)
    matches: dict[str, Any] = field(default_factory=dict)
    anchor_valid: bool = True
    secret_leak: bool = False
    ai_latency_ms: float = 0.0
    repositories: list[str] = field(default_factory=list)


def resolve_evals_root(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit
    candidates: list[Path] = []
    env_dir = os.environ.get("REVIEWLENS_EVALS_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    module_path = Path(__file__).resolve()
    for parent in module_path.parents:
        candidates.append(parent / "evals")
    candidates.append(Path.cwd() / "evals")
    for candidate in candidates:
        if (candidate / "fixtures").is_dir() and (candidate / "labels").is_dir():
            return candidate
    return Path.cwd() / "evals"


def _load_case(case_dir: Path) -> tuple[dict[str, Any], dict[str, str], dict[str, str], str]:
    manifest = json.loads((case_dir / "manifest.json").read_text(encoding="utf-8"))
    base_files: dict[str, str] = {}
    head_files: dict[str, str] = {}
    for path in manifest.get("base_files", []):
        base_files[path] = (case_dir / "base" / path).read_text(encoding="utf-8")
    for path in manifest.get("head_files", []):
        head_files[path] = (case_dir / "head" / path).read_text(encoding="utf-8")
    diff_text = (case_dir / "diff.patch").read_text(encoding="utf-8")
    return manifest, base_files, head_files, diff_text


def _load_labels(labels_root: Path, case_id: str) -> list[dict[str, Any]]:
    path = labels_root / f"{case_id}.json"
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return list(payload.get("labels", []))


def _dataset_digest(fixtures_root: Path, labels_root: Path) -> str:
    digest = hashlib.sha256()
    for root in (fixtures_root, labels_root):
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def _match_candidates(
    findings: list[ValidatedFinding], labels: list[dict[str, Any]]
) -> dict[str, Any]:
    candidates = sorted(findings, key=lambda f: (f.path, f.start_line, f.rule_id))
    unmatched_labels = list(labels)
    tp_findings: list[ValidatedFinding] = []
    fps: list[ValidatedFinding] = []
    for finding in candidates:
        matched_label: dict[str, Any] | None = None
        for label in unmatched_labels:
            same_path = str(label.get("path")) == finding.path
            same_category = str(label.get("category")) == finding.category
            overlap = finding.start_line <= int(label.get("end_line", 0)) and finding.end_line >= int(
                label.get("start_line", 0)
            )
            rule_match = True
            if label.get("rule_id"):
                rule_match = str(label["rule_id"]) == finding.rule_id
            if same_path and same_category and overlap and rule_match:
                matched_label = label
                break
        if matched_label is not None:
            unmatched_labels.remove(matched_label)
            tp_findings.append(finding)
        else:
            fps.append(finding)
    duplicate_fps = 0
    for finding in fps:
        for matched_label in labels:
            if (
                str(matched_label.get("path")) == finding.path
                and str(matched_label.get("category")) == finding.category
                and finding.start_line <= int(matched_label.get("end_line", 0))
                and finding.end_line >= int(matched_label.get("start_line", 0))
            ):
                duplicate_fps += 1
                break
    return {
        "tp": len(tp_findings),
        "fp": len(fps),
        "fn": len(unmatched_labels),
        "duplicate_fps": duplicate_fps,
        "tp_findings": [
            {"rule_id": f.rule_id, "category": f.category, "severity": f.severity}
            for f in tp_findings
        ],
        "fp_findings": [
            {"rule_id": f.rule_id, "category": f.category, "severity": f.severity}
            for f in fps
        ],
        "fn_items": [
            {
                "path": str(label.get("path")),
                "start_line": int(label.get("start_line", 0)),
                "category": str(label.get("category")),
                "severity": str(label.get("severity")),
            }
            for label in unmatched_labels
        ],
        "fp_rules": [f.rule_id for f in fps],
        "fn_labels": [
            f"{label.get('path')}:{label.get('start_line')}:{label.get('category')}"
            for label in unmatched_labels
        ],
    }


def _safe_float(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _f1(precision: float, recall: float) -> float:
    if precision + recall == 0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 4)


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    index = (len(ordered) - 1) * pct
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = index - lower
    return round(ordered[lower] * (1 - fraction) + ordered[upper] * fraction, 2)


def _aggregate(
    cases: list[CaseResult], *, provider: str, model_name: str
) -> dict[str, Any]:
    tp = sum(c.matches.get("tp", 0) for c in cases)
    fp = sum(c.matches.get("fp", 0) for c in cases)
    fn = sum(c.matches.get("fn", 0) for c in cases)
    precision = _safe_float(tp, tp + fp)
    recall = _safe_float(tp, tp + fn)
    f1 = _f1(precision, recall)

    categories: dict[str, dict[str, int]] = {}
    severities: dict[str, dict[str, int]] = {}
    languages: dict[str, dict[str, int]] = {}
    splits: dict[str, dict[str, int]] = {}
    locales: dict[str, dict[str, int]] = {}
    for case in cases:
        lang = languages.setdefault(case.language, {"tp": 0, "fp": 0, "fn": 0})
        lang["tp"] += case.matches.get("tp", 0)
        lang["fp"] += case.matches.get("fp", 0)
        lang["fn"] += case.matches.get("fn", 0)
        split = splits.setdefault(case.split, {"tp": 0, "fp": 0, "fn": 0})
        split["tp"] += case.matches.get("tp", 0)
        split["fp"] += case.matches.get("fp", 0)
        split["fn"] += case.matches.get("fn", 0)
        locale = locales.setdefault(case.locale, {"tp": 0, "fp": 0, "fn": 0})
        locale["tp"] += case.matches.get("tp", 0)
        locale["fp"] += case.matches.get("fp", 0)
        locale["fn"] += case.matches.get("fn", 0)
        for item in case.matches.get("tp_findings", []):
            cat = categories.setdefault(str(item["category"]), {"tp": 0, "fp": 0, "fn": 0})
            sev = severities.setdefault(str(item["severity"]), {"tp": 0, "fp": 0, "fn": 0})
            cat["tp"] += 1
            sev["tp"] += 1
        for item in case.matches.get("fp_findings", []):
            cat = categories.setdefault(str(item["category"]), {"tp": 0, "fp": 0, "fn": 0})
            sev = severities.setdefault(str(item["severity"]), {"tp": 0, "fp": 0, "fn": 0})
            cat["fp"] += 1
            sev["fp"] += 1
        for item in case.matches.get("fn_items", []):
            cat = categories.setdefault(str(item["category"]), {"tp": 0, "fp": 0, "fn": 0})
            sev = severities.setdefault(str(item["severity"]), {"tp": 0, "fp": 0, "fn": 0})
            cat["fn"] += 1
            sev["fn"] += 1

    def enrich(bucket: dict[str, dict[str, int]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, counts in sorted(bucket.items()):
            p = _safe_float(counts["tp"], counts["tp"] + counts["fp"])
            r = _safe_float(counts["tp"], counts["tp"] + counts["fn"])
            result[key] = {**counts, "precision": p, "recall": r, "f1": _f1(p, r)}
        return result

    total_findings = sum(len(c.findings) for c in cases)
    duplicates = sum(c.matches.get("duplicate_fps", 0) for c in cases)
    rejected = sum(c.rejected_candidates for c in cases)
    valid = total_findings
    anchorable = sum(1 for c in cases for f in c.findings if f.anchorable)
    anchor_valid = sum(
        1
        for c in cases
        if c.anchor_valid
        for _f in [f for f in c.findings if f.anchorable]
    )
    latencies = [c.latency_ms for c in cases]
    ai_latencies = [c.ai_latency_ms for c in cases if c.ai_latency_ms > 0]
    scanner_statuses: dict[str, int] = {}
    scanner_full: dict[str, str] = {}
    timeouts = 0
    llm_timeouts = 0
    llm_calls = 0
    schema_failures = 0
    validation_errors = 0
    rejected_from_ai = 0
    input_tokens = 0
    output_tokens = 0
    failure_modes: dict[str, int] = {}
    for case in cases:
        for adapter, status in case.scanner_statuses.items():
            scanner_statuses[status] = scanner_statuses.get(status, 0) + 1
            if status == "timeout":
                timeouts += 1
            if status == "unavailable":
                failure_modes["scanner_unavailable"] = failure_modes.get("scanner_unavailable", 0) + 1
            scanner_full.setdefault(adapter, status)
        for _agent, data in case.ai_agents.items():
            llm_calls += 1
            status = str(data.get("status", ""))
            if status == "timeout":
                llm_timeouts += 1
                failure_modes["llm_timeout"] = failure_modes.get("llm_timeout", 0) + 1
            elif status in {"failed", "skipped"}:
                failure_modes[f"llm_{status}"] = failure_modes.get(f"llm_{status}", 0) + 1
            schema_failures += int(data.get("schema_failure_count", 0) or 0)
            validation_errors += int(data.get("validation_error_count", 0) or 0)
            input_tokens += int(data.get("input_token_estimate", 0) or 0)
            output_tokens += int(data.get("output_token_estimate", 0) or 0)
            if int(data.get("validation_error_count", 0) or 0) > 0:
                failure_modes["llm_validation_error"] = failure_modes.get("llm_validation_error", 0) + 1
        rejected_from_ai += case.rejected_candidates
        if case.partial:
            failure_modes["partial_case"] = failure_modes.get("partial_case", 0) + 1
    if schema_failures:
        failure_modes["llm_schema_failure"] = schema_failures
    if rejected_from_ai:
        failure_modes["candidate_rejected"] = rejected_from_ai
    available_adapters = {
        adapter
        for adapter, status in scanner_full.items()
        if status not in {"unavailable"}
    }
    completed_adapters = {
        adapter
        for adapter, status in scanner_full.items()
        if status in {"completed", "skipped"}
    }
    scanner_completion = _safe_float(len(completed_adapters), max(1, len(available_adapters)))
    partial_cases = sum(1 for c in cases if c.partial)
    secret_leaks = sum(1 for c in cases if c.secret_leak)
    versions: dict[str, str] = {}
    for case in cases:
        for adapter, version in case.scanner_versions.items():
            versions.setdefault(adapter, version)
    return {
        "summary": {
            "cases": len(cases),
            "findings": total_findings,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "false_positives_per_pr": round(fp / max(1, len(cases)), 4),
            "valid_evidence_rate": _safe_float(valid, valid + rejected),
            "correct_anchor_rate": _safe_float(anchor_valid, anchorable) if anchorable else 1.0,
            "duplicate_rate": _safe_float(duplicates, max(1, total_findings)),
            "scanner_completion_rate": scanner_completion,
            "partial_coverage_cases": partial_cases,
            "timeout_events": timeouts,
            "llm_timeout_events": llm_timeouts,
            "llm_calls": llm_calls,
            "schema_failures": schema_failures,
            "schema_failure_rate": _safe_float(schema_failures, max(1, llm_calls)),
            "validation_errors": validation_errors,
            "input_token_estimate": input_tokens,
            "output_token_estimate": output_tokens,
            "estimated_cost_usd": 0.0,
            "cost_basis": "local/fake provider; no paid external model calls",
            "secret_leaks": secret_leaks,
            "rejected_candidates": rejected,
        },
        "per_language": enrich(languages),
        "per_split": enrich(splits),
        "per_locale": enrich(locales),
        "per_category": enrich(categories),
        "per_severity": enrich(severities),
        "failure_modes": dict(sorted(failure_modes.items())),
        "ai_latency_ms": {
            "p50": _percentile(ai_latencies, 0.5),
            "p95": _percentile(ai_latencies, 0.95),
            "mean": round(statistics.mean(ai_latencies), 2) if ai_latencies else None,
            "max": round(max(ai_latencies), 2) if ai_latencies else None,
        },
        "latency_ms": {
            "p50": _percentile(latencies, 0.5),
            "p95": _percentile(latencies, 0.95),
            "mean": round(statistics.mean(latencies), 2) if latencies else None,
            "max": round(max(latencies), 2) if latencies else None,
        },
        "scanner_statuses": dict(sorted(scanner_statuses.items())),
        "scanner_versions": versions,
        "model": {"provider": provider, "name": model_name},
        "cases": [
            {
                "id": c.case_id,
                "language": c.language,
                "split": c.split,
                "locale": c.locale,
                "tags": c.tags,
                "description": c.description,
                "tp": c.matches.get("tp", 0),
                "fp": c.matches.get("fp", 0),
                "fn": c.matches.get("fn", 0),
                "fp_rules": c.matches.get("fp_rules", []),
                "fn_labels": c.matches.get("fn_labels", []),
                "findings": [
                    {
                        "rule_id": f.rule_id,
                        "path": f.path,
                        "start_line": f.start_line,
                        "end_line": f.end_line,
                        "category": f.category,
                        "severity": f.severity,
                        "confidence": f.confidence,
                        "source": f.source,
                        "sources": f.sources,
                        "anchorable": f.anchorable,
                        "is_contextual": f.is_contextual,
                        "evidence": f.evidence,
                    }
                    for f in c.findings
                ],
                "scanner_statuses": c.scanner_statuses,
                "partial": c.partial,
                "partial_reasons": c.partial_reasons,
                "latency_ms": round(c.latency_ms, 2),
                "ai_latency_ms": round(c.ai_latency_ms, 2),
                "ai_status": c.ai_status,
                "ai_agents": c.ai_agents,
                "anchor_valid": c.anchor_valid,
                "secret_leak": c.secret_leak,
            }
            for c in cases
        ],
    }


async def evaluate_dataset(
    settings: Settings,
    *,
    dataset_version: str = DATASET_VERSION,
    provider_name: str | None = None,
    prompt_version: str | None = None,
    evals_root: Path | None = None,
    max_cases: int | None = None,
) -> dict[str, Any]:
    root = resolve_evals_root(evals_root)
    if not root.exists():
        root = Path.cwd() / "evals"
    fixtures_root = root / "fixtures" / dataset_version / "cases"
    labels_root = root / "labels" / dataset_version
    if not fixtures_root.exists():
        raise FileNotFoundError(f"fixture dataset not found: {fixtures_root}")
    fixture_digest = _dataset_digest(root / "fixtures" / dataset_version, labels_root)
    requested_provider = provider_name or settings.llm_provider
    prompt_spec = get_prompt_spec(prompt_version or settings.llm_prompt_version)
    provider: LLMProvider = create_provider(
        settings.model_copy(
            update={
                "llm_provider": requested_provider,
                "llm_prompt_version": prompt_spec.key,
            }
        )
    )
    provider_health = await provider.health()
    ai_available = provider_health.ok
    model_name = provider_health.model or provider.model_name()

    policy = default_policy()
    static_cases: list[CaseResult] = []
    ai_cases: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="reviewlens-eval-") as tmp:
        run_settings = settings.model_copy(
            update={
                "scanner_scratch_dir": str(Path(tmp) / "scratch"),
                "artifact_dir": str(Path(tmp) / "artifacts"),
                "app_env": "test",
                "llm_provider": requested_provider,
                "llm_prompt_version": prompt_spec.key,
            }
        )
        case_dirs = sorted(p for p in fixtures_root.iterdir() if p.is_dir())
        if max_cases is not None:
            case_dirs = case_dirs[: max(1, max_cases)]
        for case_dir in case_dirs:
            manifest, base_files, head_files, diff_text = _load_case(case_dir)
            case_id = str(manifest["id"])
            from reviewlens.review.redaction import SECRET_PATTERNS

            secrets_found: list[str] = []
            for content in [*base_files.values(), *head_files.values()]:
                for _rule, pattern in SECRET_PATTERNS:
                    secrets_found.extend(pattern.findall(content))
            parsed = parse_unified_diff(diff_text)
            snapshot = build_snapshot(head_files, base_files)
            started = time.perf_counter()
            scan_result = await run_scanners(
                snapshot=snapshot,
                diffs=parsed.files,
                policy=policy,
                settings=run_settings,
                workspace_id="eval",
                run_id=f"eval-{case_id}",
            )
            scan_elapsed = (time.perf_counter() - started) * 1000
            # Static-only case
            static_findings = scan_result.findings
            labels = _load_labels(labels_root, case_id)  # loaded only after scanner/AI analysis
            base_case = CaseResult(
                case_id=case_id,
                language=str(manifest.get("language", "other")),
                split=str(manifest.get("split", "dev")),
                locale=str(manifest.get("locale", "en")),
                tags=[str(t) for t in manifest.get("tags", [])],
                description=str(manifest.get("description", "")),
                findings=static_findings,
                rejected_candidates=scan_result.rejected_count,
                scanner_statuses={o.adapter: o.status for o in scan_result.outcomes},
                scanner_versions={o.adapter: o.adapter_version for o in scan_result.outcomes},
                partial=snapshot.partial,
                partial_reasons=list(snapshot.partial_reasons),
                latency_ms=scan_elapsed,
                labels=labels,
            )
            base_case.matches = _match_candidates(static_findings, labels)
            base_case.anchor_valid = _anchors_valid(static_findings, parsed.files)
            base_case.secret_leak = _has_secret_leak(base_case, secrets_found)
            static_cases.append(base_case)

            # Static + AI case
            if ai_available:
                ai_started = time.perf_counter()
                ai_result: AIReviewResult = await run_ai_review(
                    snapshot=snapshot,
                    diffs=parsed.files,
                    static_findings=static_findings,
                    settings=run_settings.model_copy(update={"llm_provider": requested_provider}),
                    provider=provider,
                )
                combined = merge_findings([*static_findings, *ai_result.findings])
                combined.sort(key=lambda f: (f.path, f.start_line, f.rule_id))
                combined_case = CaseResult(
                    case_id=case_id,
                    language=str(manifest.get("language", "other")),
                    split=str(manifest.get("split", "dev")),
                    locale=str(manifest.get("locale", "en")),
                    tags=[str(t) for t in manifest.get("tags", [])],
                    description=str(manifest.get("description", "")),
                    findings=combined,
                    rejected_candidates=scan_result.rejected_count + ai_result.rejected_count,
                    scanner_statuses={o.adapter: o.status for o in scan_result.outcomes},
                    scanner_versions={o.adapter: o.adapter_version for o in scan_result.outcomes},
                    partial=snapshot.partial or ai_result.partial,
                    partial_reasons=sorted({*snapshot.partial_reasons, *ai_result.partial_reasons}),
                    latency_ms=(time.perf_counter() - ai_started) * 1000 + scan_elapsed,
                    ai_latency_ms=(time.perf_counter() - ai_started) * 1000,
                    ai_status=str(ai_result.coverage.get("status", "unknown")),
                    ai_agents={
                        r.agent: {
                            "status": r.status,
                            "model": r.model,
                            "model_digest": r.model_digest,
                            "prompt_version": r.prompt_version,
                            "prompt_hash": r.prompt_hash,
                            "error_code": r.error_code,
                            "candidate_count": r.candidate_count,
                            "input_token_estimate": r.input_token_estimate,
                            "output_token_estimate": r.output_token_estimate,
                            "schema_failure_count": r.schema_failure_count,
                            "validation_error_count": r.validation_error_count,
                        }
                        for r in ai_result.agents
                    },
                    ai_summary=ai_result.summary,
                    labels=labels,
                )
                combined_case.matches = _match_candidates(combined, labels)
                combined_case.anchor_valid = _anchors_valid(combined, parsed.files)
                combined_case.secret_leak = _has_secret_leak(combined_case, secrets_found)
                ai_cases.append(combined_case)

    static_metrics = _aggregate(static_cases, provider="none", model_name="static-only")
    report: dict[str, Any] = {
        "dataset_version": dataset_version,
        "fixture_set_digest": fixture_digest,
        "generated_at": datetime.now(UTC).isoformat(),
        "cases_total": len(static_cases),
        "heldout_cases": sum(1 for c in static_cases if c.split == "heldout"),
        "dev_cases": sum(1 for c in static_cases if c.split == "dev"),
        "limitations": [
            "Synthetic fixture dataset is small and is not representative of production code.",
            "Labels are authored for this project and limit absolute precision/recall interpretation.",
            "Testing heuristics are not coverage measurements.",
            "External scanners run only when installed; missing binaries are recorded as unavailable.",
            "AI confidence labels are not calibrated probabilities.",
        ],
        "model": {
            "provider": requested_provider,
            "name": model_name,
            "available": ai_available,
            "health_detail": provider_health.detail,
        },
        "prompt": {
            "key": prompt_spec.key,
            "version": prompt_spec.version,
            "hash": prompt_digest(prompt_spec.key),
        },
        "graph_version": GRAPH_VERSION,
        "triage_policy": {
            "mode": "human_only",
            "ai_suggestions_advisory": True,
            "note": "AI suggestions never set final human triage decisions.",
        },
        "static_only": static_metrics,
        "static_plus_ai": None,
        "comparison": None,
    }
    if ai_available:
        ai_metrics = _aggregate(ai_cases, provider=provider.provider_name, model_name=model_name)
        report["static_plus_ai"] = ai_metrics
        report["comparison"] = {
            "precision_delta": round(
                ai_metrics["summary"]["precision"] - static_metrics["summary"]["precision"], 4
            ),
            "recall_delta": round(
                ai_metrics["summary"]["recall"] - static_metrics["summary"]["recall"], 4
            ),
            "f1_delta": round(ai_metrics["summary"]["f1"] - static_metrics["summary"]["f1"], 4),
            "false_positives_delta": ai_metrics["summary"]["fp"] - static_metrics["summary"]["fp"],
            "note": "Measured on the same held-out+synthetic fixture set; AI is optional enrichment.",
        }
    else:
        report["static_plus_ai"] = {
            "skipped": True,
            "reason": provider_health.detail,
            "provider": requested_provider,
            "model": model_name,
            "failure_modes": {"provider_unavailable": 1},
        }
    report["invariants"] = check_invariants(report)
    return report


def _anchors_valid(findings: list[ValidatedFinding], diffs: list[Any]) -> bool:
    diff_map = {d.path: d for d in diffs}
    for finding in findings:
        if finding.anchorable:
            diff = diff_map.get(finding.path)
            if diff is None or not diff.is_anchorable(finding.side, finding.start_line):
                return False
        if finding.is_contextual and finding.anchorable:
            return False
    return True


def _has_secret_leak(case: CaseResult, secrets_found: list[str]) -> bool:
    if not secrets_found:
        return False
    haystack = json.dumps(
        [
            {
                "evidence": f.evidence,
                "message": f.message,
                "title": f.title,
                "suggestion": f.suggestion,
            }
            for f in case.findings
        ]
    )
    return any(secret and len(secret) >= 8 and secret in haystack for secret in secrets_found)


def check_invariants(report: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    for key in ("static_only", "static_plus_ai"):
        metrics = report.get(key)
        if not isinstance(metrics, dict) or metrics.get("skipped"):
            continue
        summary = metrics.get("summary", {})
        if int(summary.get("secret_leaks", 0)) > 0:
            failures.append(f"{key}:secret_leak_detected")
        if float(summary.get("correct_anchor_rate", 1.0)) != 1.0:
            failures.append(f"{key}:invalid_anchor_detected")
        for case in metrics.get("cases", []):
            if not case.get("anchor_valid", True):
                failures.append(f"{key}:case_anchor_invalid:{case.get('id')}")
            if case.get("secret_leak"):
                failures.append(f"{key}:case_secret_leak:{case.get('id')}")
    return {"passed": not failures, "failures": failures}


def write_report(report: dict[str, Any], results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    provider = report["model"]["provider"]
    prompt_key = str(report.get("prompt", {}).get("key", "v1"))
    path = results_dir / f"eval-{provider}-{report['dataset_version']}-{prompt_key}-{stamp}.json"
    payload = json.dumps(report, indent=2, sort_keys=True)
    path.write_text(payload, encoding="utf-8")
    latest = results_dir / f"latest-{provider}-{report['dataset_version']}-{prompt_key}.json"
    latest.write_text(payload, encoding="utf-8")
    legacy_latest = results_dir / f"latest-{provider}-{report['dataset_version']}.json"
    legacy_latest.write_text(payload, encoding="utf-8")
    return path
