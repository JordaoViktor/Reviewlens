from __future__ import annotations

import pytest

from reviewlens.review.evidence import (
    EvidenceValidationError,
    RawFinding,
    compute_fingerprint,
    merge_findings,
    validate_finding,
)
from reviewlens.review.redaction import (
    has_secret,
    redact_text,
    scan_secrets_text,
)
from reviewlens.review.snapshot import (
    SnapshotSecurityError,
    build_snapshot,
    is_excluded_path,
)


def test_redaction_masks_known_secret_patterns_and_assignments() -> None:
    token = "ghp_" + "a" * 36
    text = f'API_PASSWORD = "{token}"\nDB_SECRET = "super-secret-value"\npassword = "hunter22"\n'
    redacted = redact_text(text)
    assert token not in redacted
    assert "super-secret-value" not in redacted
    assert "hunter22" not in redacted
    assert redacted.count("[REDACTED]") >= 3
    assert has_secret(text)
    matches = scan_secrets_text("app.py", text)
    assert {m.rule for m in matches} >= {"github_token", "hardcoded_secret_assignment"}
    assert not has_secret("this is ordinary code()")


def test_snapshot_rejects_traversal_symlinks_and_case_collisions() -> None:
    with pytest.raises(SnapshotSecurityError):
        build_snapshot({"../evil.py": "x = 1"})
    with pytest.raises(SnapshotSecurityError):
        build_snapshot({"link.py": "x = 1"}, symlink_paths={"link.py"})
    with pytest.raises(SnapshotSecurityError):
        build_snapshot({"App.py": "x = 1", "app.py": "x = 2"})


def test_snapshot_skips_binary_excluded_and_enforces_limits() -> None:
    snapshot = build_snapshot(
        {
            "src/app.py": "print(1)\n",
            "package-lock.json": "{}",
            "image.png": b"\x00\x01binary",
            "big.py": "a" * 200,
            "other.py": "print(2)\n",
        },
        max_files=2,
        max_file_bytes=100,
    )
    assert "src/app.py" in snapshot.files
    reasons = {s.path: s.reason for s in snapshot.skipped}
    assert reasons["package-lock.json"].startswith("excluded:")
    assert reasons["image.png"] == "binary"
    assert reasons["big.py"] == "file_size_limit"
    assert snapshot.partial is True
    assert any(reason.startswith("file_size_limit") for reason in snapshot.partial_reasons)
    assert snapshot.languages["python"] == 2
    assert is_excluded_path("node_modules/pkg/index.js")
    assert is_excluded_path("vendor/x.py")
    assert is_excluded_path("pnpm-lock.yaml")


def test_validate_finding_accepts_grounded_and_marks_anchorable() -> None:
    files = {"src/app.py": "import requests\n\ndef run(url):\n    return requests.get(url)\n"}
    snapshot = build_snapshot(files)
    diff = """
diff --git a/src/app.py b/src/app.py
--- a/src/app.py
+++ b/src/app.py
@@ -1,4 +1,4 @@
 import requests
 
 def run(url):
-    return requests.get(url, timeout=5)
+    return requests.get(url)
"""
    parsed = __import__("reviewlens.review.diffparse", fromlist=["parse_unified_diff"]).parse_unified_diff(diff)
    raw = RawFinding(
        path="src/app.py",
        start_line=4,
        end_line=4,
        side="RIGHT",
        category="reliability",
        severity="medium",
        rule_id="python.http-missing-timeout",
        title="Missing timeout",
        message="Set a timeout.",
        evidence="return requests.get(url)",
        suggestion="Pass timeout=5.",
        confidence="high",
        source="python_ast",
        source_version="1",
    )
    finding = validate_finding(raw, snapshot, parsed.files)
    assert finding.anchorable is True
    assert finding.is_contextual is False
    assert finding.evidence_digest
    assert finding.fingerprint == compute_fingerprint(
        rule_id=raw.rule_id,
        category=raw.category,
        path=raw.path,
        symbol=finding.symbol,
        evidence=raw.evidence,
    )


def test_validate_finding_rejects_fabricated_evidence_and_out_of_range() -> None:
    snapshot = build_snapshot({"a.py": "x = 1\ny = 2\n"})
    base = RawFinding(
        path="a.py",
        start_line=1,
        end_line=1,
        side="RIGHT",
        category="security",
        severity="high",
        rule_id="r.1",
        title="t",
        message="m",
        evidence="x = 1",
    )
    with pytest.raises(EvidenceValidationError):
        validate_finding(
            RawFinding(**{**base.__dict__, "evidence": "not in file"}), snapshot, []
        )
    with pytest.raises(EvidenceValidationError):
        validate_finding(RawFinding(**{**base.__dict__, "start_line": 99, "end_line": 99}), snapshot, [])
    with pytest.raises(EvidenceValidationError):
        validate_finding(RawFinding(**{**base.__dict__, "path": "../a.py"}), snapshot, [])
    with pytest.raises(EvidenceValidationError):
        validate_finding(RawFinding(**{**base.__dict__, "severity": "urgent"}), snapshot, [])


def test_secret_finding_evidence_is_redacted_and_placeholder_allowed() -> None:
    token = "ghp_" + "b" * 36
    line = f'TOKEN = "{token}"'
    snapshot = build_snapshot({"a.py": line + "\n"})
    raw = RawFinding(
        path="a.py",
        start_line=1,
        end_line=1,
        side="RIGHT",
        category="secrets",
        severity="high",
        rule_id="secrets.github_token",
        title="Token",
        message="Redacted secret detected",
        evidence="[REDACTED:secret]",
    )
    finding = validate_finding(raw, snapshot, [])
    assert finding.evidence.startswith("[REDACTED")
    assert token not in finding.evidence

    raw_redacted_line = RawFinding(
        **{**raw.__dict__, "evidence": 'TOKEN = "[REDACTED]"'}
    )
    finding2 = validate_finding(raw_redacted_line, snapshot, [])
    assert token not in finding2.evidence


def test_merge_findings_dedupes_same_fingerprint_and_preserves_provenance() -> None:
    snapshot = build_snapshot({"a.py": "eval(x)\n"})
    raw1 = RawFinding(
        path="a.py",
        start_line=1,
        end_line=1,
        side="RIGHT",
        category="security",
        severity="medium",
        rule_id="python.dangerous-eval",
        title="eval",
        message="bad",
        evidence="eval(x)",
        source="python_ast",
        source_version="1",
    )
    raw2 = RawFinding(
        **{**raw1.__dict__, "severity": "high", "source": "ruff", "confidence": "high"}
    )
    f1 = validate_finding(raw1, snapshot, [])
    f2 = validate_finding(raw2, snapshot, [])
    assert f1.fingerprint == f2.fingerprint
    merged = merge_findings([f1, f2], severity_overrides={})
    assert len(merged) == 1
    assert set(merged[0].sources) == {"python_ast", "ruff"}
    assert merged[0].severity == "high"
    assert len(merged[0].provenance) == 2


def test_distinct_rules_on_same_line_remain_distinct() -> None:
    snapshot = build_snapshot({"a.py": "eval(x)\n"})
    a = validate_finding(
        RawFinding(
            path="a.py",
            start_line=1,
            end_line=1,
            side="RIGHT",
            category="security",
            severity="high",
            rule_id="rule.one",
            title="one",
            message="m",
            evidence="eval(x)",
        ),
        snapshot,
        [],
    )
    b = validate_finding(
        RawFinding(
            path="a.py",
            start_line=1,
            end_line=1,
            side="RIGHT",
            category="quality",
            severity="low",
            rule_id="rule.two",
            title="two",
            message="m",
            evidence="eval(x)",
        ),
        snapshot,
        [],
    )
    assert a.fingerprint != b.fingerprint
    assert len(merge_findings([a, b])) == 2
