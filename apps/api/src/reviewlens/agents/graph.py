from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from reviewlens.agents.candidates import Candidate
from reviewlens.agents.context import PreparedContext, prepare_context, safe_rule_component
from reviewlens.agents.prompts import GRAPH_VERSION, get_prompt_spec, prompt_digest
from reviewlens.agents.providers import LLMProvider, ReviewRequest, create_provider
from reviewlens.config import Settings
from reviewlens.infrastructure.telemetry import (
    AI_VALIDATION_ERRORS,
    LLM_CALLS,
    LLM_LATENCY,
    LLM_SCHEMA_FAILURES,
    LLM_TOKENS,
    traced_span,
)
from reviewlens.review.diffparse import FileDiff
from reviewlens.review.evidence import (
    EvidenceValidationError,
    RawFinding,
    ValidatedFinding,
    merge_findings,
    validate_finding,
)
from reviewlens.review.snapshot import Snapshot

logger = logging.getLogger(__name__)

AGENTS = ["security", "performance", "quality", "testing"]


class ReviewState(TypedDict, total=False):
    snapshot: Snapshot
    diffs: list[FileDiff]
    static_findings: list[ValidatedFinding]
    settings: Settings
    provider: LLMProvider
    prepared: PreparedContext
    ai_available: bool
    provider_detail: str
    candidates: dict[str, list[Candidate]]
    agent_records: list[dict[str, Any]]
    validated: list[ValidatedFinding]
    rejected_count: int
    merged: list[ValidatedFinding]
    summary: str
    partial: bool
    partial_reasons: list[str]
    model_name: str
    model_digest: str
    validation_errors: dict[str, int]


@dataclass
class AgentRecordData:
    agent: str
    status: str
    model: str
    model_digest: str
    prompt_version: str
    prompt_hash: str
    token_estimate: int
    input_token_estimate: int
    output_token_estimate: int
    schema_failure_count: int
    validation_error_count: int
    elapsed_ms: int
    candidate_count: int
    error_code: str | None


@dataclass
class AIReviewResult:
    findings: list[ValidatedFinding] = field(default_factory=list)
    agents: list[AgentRecordData] = field(default_factory=list)
    summary: str = ""
    coverage: dict[str, Any] = field(default_factory=dict)
    partial: bool = False
    partial_reasons: list[str] = field(default_factory=list)
    rejected_count: int = 0


def _prepare_node(state: ReviewState) -> dict[str, Any]:
    snapshot = state["snapshot"]
    settings = state["settings"]
    state["provider"]
    redacted = snapshot.redacted_files()
    static_findings = [
        {
            "path": f.path,
            "start_line": f.start_line,
            "category": f.category,
            "severity": f.severity,
            "rule_id": f.rule_id,
            "message": f.message,
            "evidence": f.evidence,
        }
        for f in state.get("static_findings", [])
    ]
    prepared = prepare_context(
        snapshot_files=snapshot.files,
        redacted_files=redacted,
        diffs=state.get("diffs", []),
        static_findings=static_findings,
        settings=settings,
    )
    return {
        "prepared": prepared,
        "partial": prepared.partial,
        "partial_reasons": list(prepared.partial_reasons),
        "candidates": {},
        "agent_records": [],
        "rejected_count": 0,
    }


async def _health_node(state: ReviewState) -> dict[str, Any]:
    provider = state["provider"]
    health = await provider.health()
    return {
        "ai_available": health.ok,
        "provider_detail": health.detail,
        "model_name": health.model or provider.model_name(),
        "model_digest": getattr(provider, "_model_digest", "") or "",
    }


async def _agent_node(state: ReviewState, agent: str) -> dict[str, Any]:
    started = time.perf_counter()
    settings = state["settings"]
    provider = state["provider"]
    prepared = state.get("prepared", PreparedContext())
    candidates: dict[str, list[Candidate]] = dict(state.get("candidates", {}))
    agent_records: list[dict[str, Any]] = list(state.get("agent_records", []))
    model_name = state.get("model_name", provider.model_name())
    model_digest = state.get("model_digest", "")
    prompt_spec = get_prompt_spec(settings.llm_prompt_version)
    prompt_hash = prompt_digest(prompt_spec.key)
    rejected_extra = 0

    if not state.get("ai_available", False):
        agent_records.append(
            {
                "agent": agent,
                "status": "skipped",
                "model": model_name,
                "model_digest": model_digest,
                "prompt_version": prompt_spec.version,
                "prompt_hash": prompt_hash,
                "token_estimate": 0,
                "input_token_estimate": 0,
                "output_token_estimate": 0,
                "schema_failure_count": 0,
                "validation_error_count": 0,
                "elapsed_ms": 0,
                "candidate_count": 0,
                "error_code": "provider_unavailable",
            }
        )
        candidates[agent] = []
        return {"candidates": candidates, "agent_records": agent_records}

    collected: list[Candidate] = []
    statuses: list[str] = []
    errors: list[str] = []
    token_estimate = 0
    input_token_estimate = 0
    output_token_estimate = 0
    schema_failure_count = 0
    elapsed_ms = 0
    batches = prepared.batches
    if not batches:
        agent_records.append(
            {
                "agent": agent,
                "status": "skipped",
                "model": model_name,
                "model_digest": model_digest,
                "prompt_version": prompt_spec.version,
                "prompt_hash": prompt_hash,
                "token_estimate": 0,
                "input_token_estimate": 0,
                "output_token_estimate": 0,
                "schema_failure_count": 0,
                "validation_error_count": 0,
                "elapsed_ms": 0,
                "candidate_count": 0,
                "error_code": "no_changed_hunks",
            }
        )
        candidates[agent] = []
        return {"candidates": candidates, "agent_records": agent_records}

    max_candidates = settings.llm_max_candidates_per_agent
    for batch in batches:
        request = ReviewRequest(
            agent=agent,
            context=batch.context,
            max_candidates=max_candidates,
            prompt_version=prompt_spec.version,
            model=model_name,
            max_output_tokens=settings.llm_max_output_tokens,
        )
        provider_name = str(getattr(provider, "provider_name", "unknown"))[:40]
        llm_started = time.perf_counter()
        try:
            with traced_span(
                f"llm.{agent}.review",
                {"llm.provider": provider_name, "llm.agent": agent, "llm.model": model_name},
            ):
                output = await provider.review(request)
        except Exception as exc:
            LLM_CALLS.labels(provider_name, "exception").inc()
            LLM_LATENCY.labels(provider_name, "exception").observe(time.perf_counter() - llm_started)
            logger.warning(
                "llm_call_failed",
                extra={"stage": f"ai.{agent}", "status": "failed", "error_code": type(exc).__name__},
            )
            statuses.append("failed")
            errors.append("provider_exception")
            continue
        LLM_CALLS.labels(provider_name, output.status).inc()
        LLM_LATENCY.labels(provider_name, output.status).observe(time.perf_counter() - llm_started)
        statuses.append(output.status)
        if output.error_code:
            errors.append(output.error_code)
        if not output.schema_valid:
            schema_failure_count += 1
            LLM_SCHEMA_FAILURES.labels(provider_name, agent).inc()
        token_estimate += output.token_estimate
        input_token_estimate += output.input_token_estimate
        output_token_estimate += output.output_token_estimate
        LLM_TOKENS.labels(provider_name, "input").inc(output.input_token_estimate)
        LLM_TOKENS.labels(provider_name, "output").inc(output.output_token_estimate)
        elapsed_ms += output.elapsed_ms
        rejected_extra += output.rejected_extra_candidates
        if output.status == "completed":
            collected.extend(output.candidates[:max_candidates])
            if len(collected) > max_candidates:
                rejected_extra += len(collected) - max_candidates
                collected = collected[:max_candidates]

    if "completed" in statuses:
        final_status = "completed"
        error_code = errors[0] if errors else None
    elif "timeout" in statuses:
        final_status = "timeout"
        error_code = errors[0] if errors else "timeout"
    else:
        final_status = "failed"
        error_code = errors[0] if errors else "failed"
    if rejected_extra:
        error_code = error_code or "candidate_limit_exceeded"
    agent_records.append(
        {
            "agent": agent,
            "status": final_status,
            "model": model_name,
            "model_digest": model_digest,
            "prompt_version": prompt_spec.version,
            "prompt_hash": prompt_hash,
            "token_estimate": token_estimate,
            "input_token_estimate": input_token_estimate,
            "output_token_estimate": output_token_estimate,
            "schema_failure_count": schema_failure_count,
            "validation_error_count": 0,
            "elapsed_ms": max(elapsed_ms, int((time.perf_counter() - started) * 1000)),
            "candidate_count": len(collected),
            "error_code": error_code,
        }
    )
    candidates[agent] = collected
    partial = bool(state.get("partial", False))
    reasons = list(state.get("partial_reasons", []))
    if (statuses and "completed" not in statuses) or rejected_extra:
        partial = True
        reasons.append(f"ai_{agent}_incomplete")
    return {
        "candidates": candidates,
        "agent_records": agent_records,
        "partial": partial,
        "partial_reasons": sorted(set(reasons))[:10],
    }


async def _security_agent(state: ReviewState) -> dict[str, Any]:
    return await _agent_node(state, "security")


async def _performance_agent(state: ReviewState) -> dict[str, Any]:
    return await _agent_node(state, "performance")


async def _quality_agent(state: ReviewState) -> dict[str, Any]:
    return await _agent_node(state, "quality")


async def _testing_agent(state: ReviewState) -> dict[str, Any]:
    return await _agent_node(state, "testing")


def _validate_node(state: ReviewState) -> dict[str, Any]:
    snapshot = state["snapshot"]
    diffs = state.get("diffs", [])
    settings = state["settings"]
    prompt_spec = get_prompt_spec(settings.llm_prompt_version)
    validated: list[ValidatedFinding] = []
    rejected = int(state.get("rejected_count", 0))
    validation_errors: dict[str, int] = {}
    for agent, candidates in state.get("candidates", {}).items():
        for candidate in candidates:
            rule_component = safe_rule_component(candidate.rule_id)
            rule_id = (
                candidate.rule_id
                if candidate.rule_id.startswith(f"ai.{agent}.")
                else f"ai.{agent}.{rule_component}"
            )
            raw = RawFinding(
                path=candidate.path,
                start_line=candidate.start_line,
                end_line=candidate.end_line,
                side=candidate.side,
                category=candidate.category,
                severity=candidate.severity,
                rule_id=rule_id[:160],
                title=candidate.title,
                message=candidate.message,
                evidence=candidate.evidence,
                suggestion=candidate.suggestion,
                confidence=candidate.confidence,
                source=f"ai.{agent}",
                source_version=prompt_spec.version,
            )
            try:
                validated.append(validate_finding(raw, snapshot, diffs))
            except EvidenceValidationError:
                rejected += 1
                validation_errors[agent] = validation_errors.get(agent, 0) + 1
    partial = bool(state.get("partial", False))
    reasons = list(state.get("partial_reasons", []))
    if rejected:
        partial = True
        reasons.append("ai_rejected_candidates")
    return {
        "validated": validated,
        "rejected_count": rejected,
        "validation_errors": validation_errors,
        "partial": partial,
        "partial_reasons": sorted(set(reasons))[:10],
    }


def _merge_node(state: ReviewState) -> dict[str, Any]:
    merged = merge_findings(state.get("validated", []))
    merged.sort(key=lambda f: (f.path, f.start_line, f.rule_id))
    return {"merged": merged}


async def _summarize_node(state: ReviewState) -> dict[str, Any]:
    merged = state.get("merged", [])
    count = len(merged)
    by_severity: dict[str, int] = {}
    for finding in merged:
        by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
    severity_text = ", ".join(f"{k}: {v}" for k, v in sorted(by_severity.items()))
    base = (
        f"AI review produced {count} validated suggestion(s)"
        + (f" ({severity_text})" if severity_text else "")
        + "."
    )
    model_note = ""
    if count:
        try:
            note = await state["provider"].summarize(
                [
                    {
                        "path": f.path,
                        "start_line": f.start_line,
                        "severity": f.severity,
                        "rule_id": f.rule_id,
                        "title": f.title,
                    }
                    for f in merged
                ]
            )
            if note:
                model_note = " " + note.strip()[:500]
        except Exception:
            model_note = ""
    return {"summary": (base + model_note)[:800]}


def _build_graph() -> Any:
    graph: StateGraph[ReviewState] = StateGraph(ReviewState)
    graph.add_node("prepare_context", _prepare_node)
    graph.add_node("provider_health", _health_node)
    graph.add_node("security_agent", _security_agent)
    graph.add_node("performance_agent", _performance_agent)
    graph.add_node("quality_agent", _quality_agent)
    graph.add_node("testing_agent", _testing_agent)
    graph.add_node("validate_candidates", _validate_node)
    graph.add_node("merge_findings", _merge_node)
    graph.add_node("summarize", _summarize_node)
    graph.set_entry_point("prepare_context")
    graph.add_edge("prepare_context", "provider_health")
    graph.add_edge("provider_health", "security_agent")
    graph.add_edge("security_agent", "performance_agent")
    graph.add_edge("performance_agent", "quality_agent")
    graph.add_edge("quality_agent", "testing_agent")
    graph.add_edge("testing_agent", "validate_candidates")
    graph.add_edge("validate_candidates", "merge_findings")
    graph.add_edge("merge_findings", "summarize")
    graph.add_edge("summarize", END)
    return graph.compile()


_COMPILED_GRAPH: Any = None


def _compiled() -> Any:
    global _COMPILED_GRAPH
    if _COMPILED_GRAPH is None:
        _COMPILED_GRAPH = _build_graph()
    return _COMPILED_GRAPH


async def run_ai_review(
    *,
    snapshot: Snapshot,
    diffs: list[FileDiff],
    static_findings: list[ValidatedFinding],
    settings: Settings,
    provider: LLMProvider | None = None,
) -> AIReviewResult:
    active_provider = provider or create_provider(settings)
    initial: ReviewState = {
        "snapshot": snapshot,
        "diffs": diffs,
        "static_findings": static_findings,
        "settings": settings,
        "provider": active_provider,
        "validation_errors": {},
    }
    final_state = await _compiled().ainvoke(initial)
    validation_errors: dict[str, int] = dict(final_state.get("validation_errors", {}) or {})
    for agent, count in validation_errors.items():
        if count:
            AI_VALIDATION_ERRORS.labels(str(agent)).inc(count)
    prompt_spec = get_prompt_spec(settings.llm_prompt_version)
    records = [
        AgentRecordData(
            agent=str(record.get("agent", "")),
            status=str(record.get("status", "")),
            model=str(record.get("model", "")),
            model_digest=str(record.get("model_digest", "")),
            prompt_version=str(record.get("prompt_version", prompt_spec.version)),
            prompt_hash=str(record.get("prompt_hash", prompt_digest(prompt_spec.key))),
            token_estimate=int(record.get("token_estimate", 0) or 0),
            input_token_estimate=int(record.get("input_token_estimate", 0) or 0),
            output_token_estimate=int(record.get("output_token_estimate", 0) or 0),
            schema_failure_count=int(record.get("schema_failure_count", 0) or 0),
            validation_error_count=int(validation_errors.get(str(record.get("agent", "")), 0) or 0),
            elapsed_ms=int(record.get("elapsed_ms", 0) or 0),
            candidate_count=int(record.get("candidate_count", 0) or 0),
            error_code=(
                str(record.get("error_code")) if record.get("error_code") else None
            ),
        )
        for record in final_state.get("agent_records", [])
    ]
    prepared: PreparedContext = final_state.get("prepared", PreparedContext())
    coverage = {
        "status": "completed" if final_state.get("ai_available", False) else "unavailable",
        "provider": active_provider.provider_name,
        "model": final_state.get("model_name", active_provider.model_name()),
        "model_digest": final_state.get("model_digest", ""),
        "prompt_version": prompt_spec.version,
        "prompt_key": prompt_spec.key,
        "prompt_hash": prompt_digest(prompt_spec.key),
        "graph_version": GRAPH_VERSION,
        "batches": len(prepared.batches),
        "token_estimate": prepared.token_estimate,
        "input_token_estimate": sum(r.input_token_estimate for r in records),
        "output_token_estimate": sum(r.output_token_estimate for r in records),
        "schema_failure_count": sum(r.schema_failure_count for r in records),
        "validation_error_count": sum(r.validation_error_count for r in records),
        "triage_mode": "human_only",
        "ai_suggestions_advisory": True,
        "validated_candidates": len(final_state.get("merged", [])),
        "rejected_candidates": int(final_state.get("rejected_count", 0) or 0),
        "agents": {
            str(r.agent): {"status": r.status, "error_code": r.error_code} for r in records
        },
        "detail": final_state.get("provider_detail", ""),
    }
    partial = bool(final_state.get("partial", False))
    if not final_state.get("ai_available", False):
        partial = True
    return AIReviewResult(
        findings=final_state.get("merged", []),
        agents=records,
        summary=str(final_state.get("summary", "")),
        coverage=coverage,
        partial=partial,
        partial_reasons=list(final_state.get("partial_reasons", []))
        + (["ai_provider_unavailable"] if not final_state.get("ai_available", False) else []),
        rejected_count=int(final_state.get("rejected_count", 0) or 0),
    )
