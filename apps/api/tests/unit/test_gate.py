from __future__ import annotations

from reviewlens.domain.enums import GateState
from reviewlens.review.gate import default_policy, evaluate_gate, normalize_policy
from reviewlens.review.snapshot import Snapshot


def _scanner(adapter: str, status: str = "completed") -> dict[str, object]:
    return {"adapter": adapter, "status": status}


def _finding(
    *,
    severity: str = "high",
    status: str = "draft",
    category: str = "security",
    source: str = "python_ast",
    contextual: bool = False,
    rule_id: str = "r.1",
) -> dict[str, object]:
    return {
        "severity": severity,
        "rule_id": rule_id,
        "status": status,
        "is_contextual": contextual,
        "sources": [source],
        "category": category,
    }


def test_gate_pass_with_complete_scans_and_no_findings() -> None:
    snapshot = Snapshot(files={"a.py": "x = 1"}, languages={"python": 1})
    result = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[_scanner("python_ast"), _scanner("secrets_builtin")],
        findings=[],
    )
    assert result.state is GateState.PASS
    assert result.reason == "no_blocking_findings"


def test_gate_fail_on_blocking_deterministic_finding_and_dismiss_removes_block() -> None:
    snapshot = Snapshot(files={"a.py": "x = 1"}, languages={"python": 1})
    scanners = [_scanner("python_ast"), _scanner("secrets_builtin")]
    failing = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=scanners,
        findings=[_finding(severity="high")],
    )
    assert failing.state is GateState.FAIL
    dismissed = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=scanners,
        findings=[_finding(severity="high", status="dismissed")],
    )
    assert dismissed.state is GateState.PASS
    accepted = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=scanners,
        findings=[_finding(severity="low", status="accepted")],
    )
    assert accepted.state is GateState.FAIL


def test_gate_ignores_ai_only_low_findings_unless_human_confirmed_policy() -> None:
    snapshot = Snapshot(files={"a.py": "x = 1"}, languages={"python": 1})
    scanners = [_scanner("python_ast"), _scanner("secrets_builtin")]
    ai_high = _finding(severity="high", source="ai.security", rule_id="ai.security.rule", status="draft")
    assert (
        evaluate_gate(
            policy=default_policy(),
            run_status="completed",
            snapshot=snapshot,
            scanner_runs=scanners,
            findings=[ai_high],
        ).state
        is GateState.PASS
    )
    accepted_ai = {**ai_high, "status": "accepted"}
    assert (
        evaluate_gate(
            policy=default_policy(),
            run_status="completed",
            snapshot=snapshot,
            scanner_runs=scanners,
            findings=[accepted_ai],
        ).state
        is GateState.PASS
    )
    policy = normalize_policy({"human_confirmed_ai_blocks": True})
    assert (
        evaluate_gate(
            policy=policy,
            run_status="completed",
            snapshot=snapshot,
            scanner_runs=scanners,
            findings=[accepted_ai],
        ).state
        is GateState.FAIL
    )
    assert (
        evaluate_gate(
            policy=policy,
            run_status="completed",
            snapshot=snapshot,
            scanner_runs=scanners,
            findings=[ai_high],
        ).state
        is GateState.PASS
    )


def test_gate_inconclusive_when_required_scanner_missing_failed_or_partial() -> None:
    snapshot = Snapshot(files={"a.py": "x = 1"}, languages={"python": 1})
    missing = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[_scanner("python_ast")],
        findings=[],
    )
    assert missing.state is GateState.INCONCLUSIVE
    assert "missing_required_scanner:secrets_builtin" in missing.reason
    failed = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[_scanner("python_ast"), _scanner("secrets_builtin", "failed")],
        findings=[],
    )
    assert failed.state is GateState.INCONCLUSIVE
    assert "required_scanner_failed:secrets_builtin" in failed.reason
    partial = Snapshot(
        files={"a.py": "x = 1"},
        languages={"python": 1},
        partial=True,
        partial_reasons=["file_count_limit"],
    )
    result = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=partial,
        scanner_runs=[_scanner("python_ast"), _scanner("secrets_builtin")],
        findings=[],
    )
    assert result.state is GateState.INCONCLUSIVE
    assert "snapshot_incomplete" in result.reason


def test_contextual_findings_do_not_block_and_language_scoping_works() -> None:
    snapshot = Snapshot(files={"a.ts": "const x = 1"}, languages={"typescript": 1})
    result = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[_scanner("js_basic"), _scanner("secrets_builtin")],
        findings=[_finding(severity="critical", contextual=True)],
    )
    assert result.state is GateState.PASS
    # Python-only required scanners should not make a TypeScript PR inconclusive.
    assert (
        evaluate_gate(
            policy=default_policy(),
            run_status="completed",
            snapshot=snapshot,
            scanner_runs=[_scanner("js_basic"), _scanner("secrets_builtin")],
            findings=[],
        ).state
        is GateState.PASS
    )
    assert (
        evaluate_gate(
            policy=default_policy(),
            run_status="cancelled",
            snapshot=snapshot,
            scanner_runs=[],
            findings=[],
        ).state
        is GateState.INCONCLUSIVE
    )
