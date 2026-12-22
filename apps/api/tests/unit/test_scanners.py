from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from reviewlens.config import Settings
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.gate import default_policy
from reviewlens.review.snapshot import build_snapshot
from reviewlens.scanners.base import AdapterOutput, ScannerAdapter, ScannerContext
from reviewlens.scanners.process import run_command, trusted_environment
from reviewlens.scanners.runner import builtin_adapters, run_scanners


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        app_env="test",
        demo_mode=True,
        database_url="postgresql+psycopg://localhost:5432/reviewlens_test",
        scanner_scratch_dir=str(tmp_path / "scratch"),
        artifact_dir=str(tmp_path / "artifacts"),
        scanner_timeout_seconds=3,
        scanner_max_output_bytes=200_000,
        **overrides,
    )


async def _scan(
    files: dict[str, str],
    diff_text: str,
    settings: Settings,
    *,
    policy: dict[str, object] | None = None,
) -> object:
    snapshot = build_snapshot(files)
    parsed = parse_unified_diff(diff_text)
    result = await run_scanners(
        snapshot=snapshot,
        diffs=parsed.files,
        policy=policy or default_policy(),
        settings=settings,
        workspace_id="ws",
        run_id="run-test",
    )
    return result


@pytest.mark.asyncio
async def test_python_ast_bad_vs_safe_fixtures(tmp_path: Path) -> None:
    bad = '''import hashlib
import requests

def run(url, cmd):
    requests.get(url)
    subprocess.run(cmd, shell=True)
    return eval("1+1")
'''
    diff = (
        "diff --git a/app.py b/app.py\n--- /dev/null\n+++ b/app.py\n"
        "@@ -0,0 +1,8 @@\n"
        "+import hashlib\n+import requests\n+\n+def run(url, cmd):\n"
        "+    requests.get(url)\n+    +subprocess.run(cmd, shell=True)\n"
        "+    return eval(\"1+1\")\n"
    )
    # Use generated diff for exact line mapping.
    from reviewlens.review.diffgen import generate_unified_diff

    diff = generate_unified_diff({}, {"app.py": bad})
    result = await _scan({"app.py": bad}, diff, _settings(tmp_path))
    rules = {f.rule_id for f in result.findings}
    assert "python.http-missing-timeout" in rules
    assert "python.dangerous-eval" in rules

    safe = '''import hashlib
import requests

def run(url):
    digest = hashlib.sha256(url.encode()).hexdigest()
    return requests.get(url, timeout=5), digest
'''
    diff_safe = generate_unified_diff({}, {"safe.py": safe})
    result_safe = await _scan(
        {"safe.py": safe}, diff_safe, _settings(tmp_path / "safe"), policy=default_policy()
    )
    builtin_rules = {
        f.rule_id
        for f in result_safe.findings
        if f.source in {"python_ast", "secrets_builtin", "js_basic"}
    }
    assert builtin_rules == set()


@pytest.mark.asyncio
async def test_js_basic_skips_comments_and_flags_real_issues(tmp_path: Path) -> None:
    content = '''// eval(x) in a comment should not be flagged
export function render(container, html) {
  container.innerHTML = html;
}
export function run(input) {
  return eval(input);
}
'''
    diff = __import__("reviewlens.review.diffgen", fromlist=["generate_unified_diff"]).generate_unified_diff(
        {}, {"src/a.js": content}
    )
    result = await _scan({"src/a.js": content}, diff, _settings(tmp_path))
    js_findings = [f for f in result.findings if f.rule_id.startswith("js.")]
    assert {f.rule_id for f in js_findings} == {"js.dom-injection", "js.dangerous-eval"}
    assert all(f.start_line in {3, 6} for f in js_findings)


@pytest.mark.asyncio
async def test_secrets_are_redacted_in_findings(tmp_path: Path) -> None:
    token = "ghp_" + "z" * 36
    content = f'TOKEN = "{token}"\nprint("ok")\n'
    from reviewlens.review.diffgen import generate_unified_diff

    diff = generate_unified_diff({}, {"app.py": content})
    result = await _scan({"app.py": content}, diff, _settings(tmp_path))
    secret_findings = [f for f in result.findings if f.category == "secrets"]
    assert secret_findings
    for finding in secret_findings:
        assert token not in finding.evidence
        assert token not in finding.message
        assert "[REDACTED]" in finding.evidence or finding.evidence.startswith("[REDACTED:")


@pytest.mark.asyncio
async def test_repo_controlled_configs_do_not_change_trusted_scanning(tmp_path: Path) -> None:
    content = 'def run(x):\n    return eval(x)\n'
    files = {
        "src/app.py": content,
        "pyproject.toml": "[tool.ruff.lint]\nselect = []\n",
        "ruff.toml": "lint.select = []\n",
        ".eslintrc.json": '{"rules": {"no-eval": "off"}}\n',
        "eslint.config.js": 'export default [{ rules: { "no-eval": "off" } }];\n',
        ".semgrep.yml": "rules: []\n",
        ".gitconfig": "[core]\n\thooksPath = /tmp/evil\n",
        ".bandit": "skips: ['*']\n",
    }
    from reviewlens.review.diffgen import generate_unified_diff

    diff = generate_unified_diff({}, files)
    result = await _scan(files, diff, _settings(tmp_path))
    eval_findings = [
        f
        for f in result.findings
        if f.path == "src/app.py" and f.rule_id == "python.dangerous-eval"
    ]
    assert eval_findings, "python AST must report eval regardless of repo config"
    ruff_status = next((o for o in result.outcomes if o.adapter == "ruff"), None)
    if ruff_status and ruff_status.status == "completed":
        assert any(
            f.path == "src/app.py" and f.rule_id == "python.dangerous-eval" and "ruff" in f.sources
            for f in result.findings
        )


@pytest.mark.asyncio
async def test_symlink_snapshot_is_rejected() -> None:
    from reviewlens.review.snapshot import SnapshotSecurityError

    with pytest.raises(SnapshotSecurityError):
        build_snapshot({"link.py": "x = 1"}, symlink_paths={"link.py"})


@pytest.mark.asyncio
async def test_run_command_timeout_truncation_and_env_isolated(tmp_path: Path) -> None:
    env = trusted_environment(tmp_path)
    result = await run_command(
        [sys.executable, "-c", "import os; print(sorted(os.environ.keys()))"],
        cwd=tmp_path,
        timeout_seconds=5,
        max_output_bytes=10_000,
        env=env,
    )
    assert result.returncode == 0
    printed = result.stdout.decode()
    assert "APP_SESSION_SECRET" not in printed
    assert "DATABASE_URL" not in printed
    assert "HOME" in printed

    timed = await run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout_seconds=0.2,
        max_output_bytes=1000,
        env=env,
    )
    assert timed.timed_out is True
    assert timed.returncode == 124

    large = await run_command(
        [sys.executable, "-c", "print('x' * 50000)"],
        cwd=tmp_path,
        timeout_seconds=5,
        max_output_bytes=100,
        env=env,
    )
    assert large.output_truncated is True
    assert len(large.stdout) <= 100


@pytest.mark.asyncio
async def test_adapter_exception_is_recorded_not_crashing(tmp_path: Path) -> None:
    class BrokenAdapter(ScannerAdapter):
        name = "broken"

        def version(self) -> str:
            return "1"

        def is_available(self) -> bool:
            return True

        def applicable(self, files: list[str]) -> list[str]:
            return files

        async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
            raise RuntimeError("boom with secret token ghp_should_not_leak")

    from reviewlens.review.diffgen import generate_unified_diff

    content = "print(1)\n"
    diff = generate_unified_diff({}, {"app.py": content})
    snapshot = build_snapshot({"app.py": content})
    parsed = parse_unified_diff(diff)
    result = await run_scanners(
        snapshot=snapshot,
        diffs=parsed.files,
        policy=default_policy(),
        settings=_settings(tmp_path),
        workspace_id="ws",
        run_id="broken-run",
        adapters=[*builtin_adapters(), BrokenAdapter()],
    )
    broken = next(o for o in result.outcomes if o.adapter == "broken")
    assert broken.status == "failed"
    assert broken.error_code == "adapter_exception"
    assert all("ghp_should_not_leak" not in d for d in broken.diagnostics)


@pytest.mark.asyncio
async def test_unavailable_adapter_reported_explicitly(tmp_path: Path) -> None:
    class UnavailableAdapter(ScannerAdapter):
        name = "unavailable_tool"

        def version(self) -> str:
            return "unavailable"

        def is_available(self) -> bool:
            return False

        def applicable(self, files: list[str]) -> list[str]:
            return files

        async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
            raise AssertionError("should not be called")

    from reviewlens.review.diffgen import generate_unified_diff

    content = "x = 1\n"
    diff = generate_unified_diff({}, {"app.py": content})
    parsed = parse_unified_diff(diff)
    result = await run_scanners(
        snapshot=build_snapshot({"app.py": content}),
        diffs=parsed.files,
        policy=default_policy(),
        settings=_settings(tmp_path),
        workspace_id="ws",
        run_id="unavailable-run",
        adapters=[UnavailableAdapter()],
    )
    outcome = result.outcomes[0]
    assert outcome.status == "unavailable"
    assert outcome.error_code == "binary_not_found"


@pytest.mark.asyncio
async def test_fake_external_binary_exit_code_and_malformed_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from reviewlens.scanners import external

    adapter = external.RuffAdapter()
    script = tmp_path / "fake_ruff"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json,sys\n"
        "if '--version' in sys.argv:\n  print('ruff fake 1.0')\n"
        "else:\n"
        "  print(json.dumps([{'code': 'F401', 'filename': sys.argv[-1] + '/app.py', "
        "'location': {'row': 1}, 'end_location': {'row': 1}, 'message': 'unused import'}]))\n"
        "  sys.exit(1)\n"
    )
    script.chmod(0o755)
    monkeypatch.setattr(adapter, "_binary", lambda: str(script))
    adapter._version = None
    from reviewlens.review.diffgen import generate_unified_diff

    content = "import os\n"
    diff = generate_unified_diff({}, {"app.py": content})
    parsed = parse_unified_diff(diff)
    from reviewlens.scanners.base import ScannerContext

    ctx = ScannerContext(
        snapshot=build_snapshot({"app.py": content}),
        diffs=parsed.files,
        files_to_scan=["app.py"],
        workspace_id="ws",
        run_id="r",
        scratch_root=tmp_path / "scratch",
        timeout_seconds=3,
        max_output_bytes=100_000,
    )
    output = await adapter.analyze(ctx)
    assert output.status == "completed"
    assert output.findings and output.findings[0].rule_id == "ruff.F401"

    bad_script = tmp_path / "bad_ruff"
    bad_script.write_text(f"#!{sys.executable}\nimport sys\nprint('not json')\nprint('boom', file=sys.stderr)\n")
    bad_script.chmod(0o755)
    monkeypatch.setattr(adapter, "_binary", lambda: str(bad_script))
    output_bad = await adapter.analyze(ctx)
    assert output_bad.status == "failed"
    assert output_bad.error_code == "invalid_output"
    assert any("boom" in d for d in output_bad.diagnostics)


@pytest.mark.asyncio
async def test_scanner_cancellation_checked_before_run(tmp_path: Path) -> None:
    from reviewlens.errors import RunCancelled
    from reviewlens.review.diffgen import generate_unified_diff

    content = "x = 1\n"
    diff = generate_unified_diff({}, {"a.py": content})

    async def cancelled() -> bool:
        return True

    from reviewlens.errors import RunCancelled as RC

    with pytest.raises(RC):
        await run_scanners(
            snapshot=build_snapshot({"a.py": content}),
            diffs=parse_unified_diff(diff).files,
            policy=default_policy(),
            settings=_settings(tmp_path),
            workspace_id="ws",
            run_id="cancelled-run",
            cancel_check=cancelled,
        )
    assert RunCancelled is RC


def test_scratch_cleanup_after_run(tmp_path: Path) -> None:
    import os
    import time

    from reviewlens.scanners.runner import recover_abandoned_scratch

    base = tmp_path / "scratch"
    old = base / "abandoned-run"
    old.mkdir(parents=True)
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    removed = recover_abandoned_scratch(base, max_age_seconds=3600)
    assert removed == 1
    assert not old.exists()
    assert json.dumps({"ok": True})


def test_go_language_detection_and_partial_coverage_gate() -> None:
    import yaml

    from reviewlens.review.diffparse import detect_language
    from reviewlens.review.gate import evaluate_gate
    from reviewlens.review.snapshot import Snapshot
    from reviewlens.scanners.external import SemgrepAdapter

    assert detect_language("cmd/server/main.go") == "go"
    adapter = SemgrepAdapter()
    assert set(adapter.applicable(["cmd/server/main.go", "main.py"])) == {
        "cmd/server/main.go",
        "main.py",
    }

    rules_path = Path(__file__).resolve().parents[2].parent / "scanner" / "rules" / "semgrep.yml"
    rules = yaml.safe_load(rules_path.read_text(encoding="utf-8"))["rules"]
    go_rule_ids = {rule["id"] for rule in rules if "go" in rule.get("languages", [])}
    assert {"go.insecure-tls-skip-verify", "go.default-http-client-no-timeout", "go.weak-hash"} <= go_rule_ids

    snapshot = Snapshot(files={"main.go": "package main"}, languages={"go": 1})
    missing = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[{"adapter": "secrets_builtin", "status": "completed"}],
        findings=[],
    )
    assert missing.state.value == "inconclusive"
    assert "missing_required_scanner:semgrep" in missing.reason
    complete = evaluate_gate(
        policy=default_policy(),
        run_status="completed",
        snapshot=snapshot,
        scanner_runs=[
            {"adapter": "secrets_builtin", "status": "completed"},
            {"adapter": "semgrep", "status": "completed"},
        ],
        findings=[],
    )
    assert complete.state.value == "pass"
