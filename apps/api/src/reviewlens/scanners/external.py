from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, ClassVar

from reviewlens.review.diffparse import detect_language
from reviewlens.review.evidence import RawFinding
from reviewlens.review.redaction import redact_text, redacted_line, scan_secrets_text
from reviewlens.scanners.base import AdapterOutput, ScannerContext
from reviewlens.scanners.process import run_command, trusted_environment

_VERSION_CACHE: dict[tuple[str, str], str] = {}


def assets_dir() -> Path:
    configured = os.environ.get("SCANNER_ASSETS_DIR", "").strip()
    if configured:
        return Path(configured)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "apps" / "scanner"
        if candidate.is_dir():
            return candidate
    return Path("/app/scanner")


def find_binary(name: str) -> str | None:
    adj = Path(sys.executable).parent / name
    if adj.exists() and os.access(adj, os.X_OK):
        return str(adj)
    return shutil.which(name)


async def binary_version(binary: str, args: list[str]) -> str:
    key = (binary, " ".join(args))
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    result = await run_command(
        [binary, *args],
        cwd=Path("/tmp"),
        timeout_seconds=10,
        max_output_bytes=8192,
    )
    output = (result.stdout or result.stderr).decode("utf-8", "replace").strip().splitlines()
    version = output[0] if output else "unknown"
    _VERSION_CACHE[key] = version[:80]
    return _VERSION_CACHE[key]


async def prepare_workdir(
    ctx: ScannerContext, files: list[str], prefix: str
) -> tuple[Path, Path, Path]:
    if ctx.scratch_root is None:
        raise RuntimeError("scanner scratch root not configured")
    root = ctx.scratch_root / f"{prefix}-{uuid.uuid4().hex[:8]}"
    src = root / "src"
    reports = root / "reports"
    tmp = root / "tmp"
    for directory in (src, reports, tmp):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    src_resolved = src.resolve()
    for path in files:
        content = ctx.snapshot.files.get(path)
        if content is None:
            continue
        target = (src / path).resolve()
        if not target.is_relative_to(src_resolved):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return src, reports, tmp


def _safe_diagnostics(text: str, limit: int = 5) -> list[str]:
    lines = [redact_text(line).strip()[:300] for line in text.splitlines() if line.strip()]
    return lines[:limit]


class RuffAdapter:
    name = "ruff"
    _version: ClassVar[str | None] = None

    def version(self) -> str:
        return self._version or "unavailable"

    def _binary(self) -> str | None:
        return find_binary("ruff")

    def is_available(self) -> bool:
        return self._binary() is not None

    def applicable(self, files: list[str]) -> list[str]:
        return [f for f in files if detect_language(f) == "python"]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        binary = self._binary()
        if binary is None:
            return AdapterOutput(self.name, "unavailable", "unavailable", error_code="binary_not_found")
        files = self.applicable(ctx.files_to_scan)
        if not files:
            return AdapterOutput(self.name, self.version(), "skipped", coverage={"reason": "no_matching_files"})
        type(self)._version = await binary_version(binary, ["--version"])
        config = assets_dir() / "configs" / "ruff.toml"
        src, reports, tmp = await prepare_workdir(ctx, files, "ruff")
        argv = [
            binary,
            "check",
            "--no-cache",
            "--config",
            str(config),
            "--output-format",
            "json",
            "--no-fix",
            str(src),
        ]
        result = await run_command(
            argv,
            cwd=tmp,
            timeout_seconds=ctx.timeout_seconds,
            max_output_bytes=ctx.max_output_bytes,
            env=trusted_environment(tmp),
        )
        if result.timed_out:
            return AdapterOutput(
                self.name, self.version(), "timeout", elapsed_ms=result.elapsed_ms, error_code="timeout"
            )
        try:
            payload = json.loads(result.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
                diagnostics=_safe_diagnostics(result.stderr.decode("utf-8", "replace")),
            )
        if not isinstance(payload, list):
            return AdapterOutput(
                self.name, self.version(), "failed", elapsed_ms=result.elapsed_ms, error_code="invalid_output"
            )
        findings: list[RawFinding] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code", ""))
            filename = str(item.get("filename", ""))
            try:
                rel = Path(filename).resolve().relative_to(src.resolve()).as_posix()
            except ValueError:
                continue
            location = item.get("location") or {}
            line = int(location.get("row", 0) or 0)
            end_location = item.get("end_location") or {}
            end_line = int(end_location.get("row", line) or line)
            if line < 1:
                continue
            content = ctx.snapshot.files.get(rel, "")
            evidence = redacted_line(rel, content, line).strip()[:2000]
            if not evidence:
                continue
            rule_id, category, severity, title = _map_ruff(code)
            findings.append(
                RawFinding(
                    path=rel,
                    start_line=line,
                    end_line=max(line, min(end_line, line + 5)),
                    side="RIGHT",
                    category=category,
                    severity=severity,
                    rule_id=rule_id,
                    title=title,
                    message=redact_text(str(item.get("message", "")))[:2000] or title,
                    evidence=evidence,
                    suggestion="Review the reported Ruff rule and fix the underlying issue.",
                    confidence="high",
                    source=self.name,
                    source_version=self.version(),
                )
            )
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=result.elapsed_ms,
            findings=findings,
            coverage={"files_considered": len(files), "raw_results": len(payload)},
        )


def _map_ruff(code: str) -> tuple[str, str, str, str]:
    canonical: dict[str, tuple[str, str, str, str]] = {
        "S102": ("python.dangerous-eval", "security", "high", "Dynamic code execution via exec()"),
        "S307": ("python.dangerous-eval", "security", "high", "Dynamic code execution via eval()"),
        "S113": (
            "python.http-missing-timeout",
            "reliability",
            "medium",
            "HTTP request has no explicit timeout",
        ),
        "S301": ("python.pickle-deserialization", "security", "high", "Unsafe pickle deserialization"),
        "S324": ("python.weak-hash", "security", "medium", "Weak hash algorithm"),
        "S506": ("python.yaml-unsafe-load", "security", "high", "yaml.load() without a safe loader"),
        "S608": ("python.sql-injection", "security", "high", "SQL query built with dynamic strings"),
        "S602": ("python.subprocess-shell", "security", "high", "subprocess called with shell=True"),
        "S604": ("python.subprocess-shell", "security", "high", "subprocess called with shell=True"),
        "S605": ("python.os-system", "security", "high", "Shell command via os.system()"),
    }
    if code in canonical:
        return canonical[code]
    if code.startswith("S"):
        return f"ruff.{code}", "security", "medium", f"Ruff security rule {code}"
    if code.startswith("B"):
        return f"ruff.{code}", "reliability", "low", f"Ruff bugbear rule {code}"
    if code.startswith("E9"):
        return f"ruff.{code}", "quality", "high", f"Ruff syntax error {code}"
    return f"ruff.{code}", "quality", "low", f"Ruff rule {code}"


class BanditAdapter:
    name = "bandit"
    _version: ClassVar[str | None] = None

    def version(self) -> str:
        return self._version or "unavailable"

    def _binary(self) -> str | None:
        return find_binary("bandit")

    def is_available(self) -> bool:
        return self._binary() is not None

    def applicable(self, files: list[str]) -> list[str]:
        return [f for f in files if detect_language(f) == "python"]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        binary = self._binary()
        if binary is None:
            return AdapterOutput(self.name, "unavailable", "unavailable", error_code="binary_not_found")
        files = self.applicable(ctx.files_to_scan)
        if not files:
            return AdapterOutput(self.name, self.version(), "skipped", coverage={"reason": "no_matching_files"})
        type(self)._version = await binary_version(binary, ["--version"])
        config = assets_dir() / "configs" / "bandit.yaml"
        src, reports, tmp = await prepare_workdir(ctx, files, "bandit")
        argv = [binary, "-q", "-f", "json", "-c", str(config), "-r", str(src)]
        result = await run_command(
            argv,
            cwd=tmp,
            timeout_seconds=ctx.timeout_seconds,
            max_output_bytes=ctx.max_output_bytes,
            env=trusted_environment(tmp),
        )
        if result.timed_out:
            return AdapterOutput(
                self.name, self.version(), "timeout", elapsed_ms=result.elapsed_ms, error_code="timeout"
            )
        try:
            payload = json.loads(result.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
                diagnostics=_safe_diagnostics(result.stderr.decode("utf-8", "replace")),
            )
        if not isinstance(payload, dict):
            return AdapterOutput(
                self.name, self.version(), "failed", elapsed_ms=result.elapsed_ms, error_code="invalid_output"
            )
        findings: list[RawFinding] = []
        for item in payload.get("results", []):
            if not isinstance(item, dict):
                continue
            test_id = str(item.get("test_id", ""))
            filename = str(item.get("filename", ""))
            try:
                rel = Path(filename).resolve().relative_to(src.resolve()).as_posix()
            except ValueError:
                continue
            line = int(item.get("line_number", 0) or 0)
            if line < 1:
                continue
            content = ctx.snapshot.files.get(rel, "")
            evidence = redacted_line(rel, content, line).strip()[:2000]
            if not evidence:
                continue
            rule_id, category, severity, title = _map_bandit(test_id, str(item.get("test_name", "")))
            if test_id in {"B105", "B106", "B107"}:
                line_matches = scan_secrets_text(rel, content.split("\n")[line - 1])
                rule_id = (
                    f"secrets.{line_matches[0].rule}"
                    if line_matches
                    else "secrets.hardcoded_secret_assignment"
                )
                category = "secrets"
                severity = "high"
                title = "Hardcoded credential in source"
            raw_severity = str(item.get("issue_severity", "")).upper()
            if rule_id.startswith("bandit.") or rule_id.startswith("bandit"):
                severity = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}.get(raw_severity, severity)
            severity = _max_severity(
                severity, {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}.get(raw_severity, "low")
            )
            confidence = {
                "HIGH": "high",
                "MEDIUM": "medium",
                "LOW": "low",
            }.get(str(item.get("issue_confidence", "")).upper(), "medium")
            findings.append(
                RawFinding(
                    path=rel,
                    start_line=line,
                    end_line=line,
                    side="RIGHT",
                    category=category,
                    severity=severity,
                    rule_id=rule_id,
                    title=redact_text(title)[:240],
                    message=redact_text(str(item.get("issue_text", "")))[:2000] or title,
                    evidence=evidence,
                    suggestion="Review the Bandit finding and remediate the underlying weakness.",
                    confidence=confidence,
                    source=self.name,
                    source_version=self.version(),
                )
            )
        diagnostics = _safe_diagnostics(json.dumps(payload.get("errors", [])))
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=result.elapsed_ms,
            findings=findings,
            coverage={"files_considered": len(files), "raw_results": len(payload.get("results", []))},
            diagnostics=diagnostics,
        )


def _max_severity(left: str, right: str) -> str:
    order = ["info", "low", "medium", "high", "critical"]
    return max(left, right, key=lambda value: order.index(value) if value in order else 0)


def _map_bandit(test_id: str, test_name: str) -> tuple[str, str, str, str]:
    canonical: dict[str, tuple[str, str, str, str]] = {
        "B307": ("python.dangerous-eval", "security", "high", "Dynamic code execution via eval()"),
        "B105": ("secrets.hardcoded_secret_assignment", "secrets", "high", "Hardcoded credential in source"),
        "B106": ("secrets.hardcoded_secret_assignment", "secrets", "high", "Hardcoded credential in source"),
        "B107": ("secrets.hardcoded_secret_assignment", "secrets", "high", "Hardcoded credential in source"),
        "B113": (
            "python.http-missing-timeout",
            "reliability",
            "medium",
            "HTTP request has no explicit timeout",
        ),
        "B102": ("python.dangerous-eval", "security", "high", "Dynamic code execution via exec()"),
        "B301": ("python.pickle-deserialization", "security", "high", "Unsafe pickle deserialization"),
        "B302": ("python.pickle-deserialization", "security", "high", "Unsafe pickle deserialization"),
        "B324": ("python.weak-hash", "security", "medium", "Weak hash algorithm"),
        "B506": ("python.yaml-unsafe-load", "security", "high", "yaml.load() without a safe loader"),
        "B602": ("python.subprocess-shell", "security", "high", "subprocess called with shell=True"),
        "B604": ("python.subprocess-shell", "security", "high", "subprocess called with shell=True"),
        "B605": ("python.os-system", "security", "high", "Shell command via os.system()"),
        "B608": ("python.sql-injection", "security", "high", "SQL query built with dynamic strings"),
    }
    if test_id in canonical:
        return canonical[test_id]
    return f"bandit.{test_id.lower()}", "security", "medium", test_name or f"Bandit {test_id}"


class SemgrepAdapter:
    name = "semgrep"
    _version: ClassVar[str | None] = None

    def version(self) -> str:
        return self._version or "unavailable"

    def _binary(self) -> str | None:
        return find_binary("semgrep")

    def is_available(self) -> bool:
        return self._binary() is not None

    def applicable(self, files: list[str]) -> list[str]:
        return [f for f in files if detect_language(f) in {"python", "javascript", "typescript", "go"}]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        binary = self._binary()
        if binary is None:
            return AdapterOutput(self.name, "unavailable", "unavailable", error_code="binary_not_found")
        files = self.applicable(ctx.files_to_scan)
        if not files:
            return AdapterOutput(self.name, self.version(), "skipped", coverage={"reason": "no_matching_files"})
        type(self)._version = await binary_version(binary, ["--version"])
        src, reports, tmp = await prepare_workdir(ctx, files, "semgrep")
        argv = [
            binary,
            "scan",
            "--json",
            "--metrics=off",
            "--disable-version-check",
            "--no-git-ignore",
            "--quiet",
            "--timeout",
            str(max(5, int(ctx.timeout_seconds))),
            "--config",
            str(assets_dir() / "rules" / "semgrep.yml"),
        ]
        if ctx.custom_rules:
            custom_path = reports / "custom-rules.yml"
            custom_path.write_text(_render_custom_rules(ctx.custom_rules), encoding="utf-8")
            argv.extend(["--config", str(custom_path)])
        argv.append(str(src))
        result = await run_command(
            argv,
            cwd=tmp,
            timeout_seconds=ctx.timeout_seconds,
            max_output_bytes=ctx.max_output_bytes,
            env=trusted_environment(tmp),
        )
        if result.timed_out:
            return AdapterOutput(
                self.name, self.version(), "timeout", elapsed_ms=result.elapsed_ms, error_code="timeout"
            )
        try:
            payload = json.loads(result.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
                diagnostics=_safe_diagnostics(result.stderr.decode("utf-8", "replace")),
            )
        if not isinstance(payload, dict) or "results" not in payload:
            return AdapterOutput(
                self.name, self.version(), "failed", elapsed_ms=result.elapsed_ms, error_code="invalid_output"
            )
        findings: list[RawFinding] = []
        for item in payload.get("results", []):
            if not isinstance(item, dict):
                continue
            path = str(item.get("path", ""))
            try:
                rel = Path(path).resolve().relative_to(src.resolve()).as_posix()
            except ValueError:
                rel = path
            start = item.get("start") or {}
            end = item.get("end") or {}
            line = int(start.get("line", 0) or 0)
            end_line = int(end.get("line", line) or line)
            if line < 1 or rel not in ctx.snapshot.files:
                continue
            content = ctx.snapshot.files.get(rel, "")
            evidence = redacted_line(rel, content, line).strip()[:2000]
            if not evidence:
                continue
            check_id = str(item.get("check_id", ""))
            extra = item.get("extra") or {}
            metadata = extra.get("metadata") or {}
            category = str(metadata.get("reviewlens_category", "security"))
            severity = str(metadata.get("reviewlens_severity", "")).lower()
            if severity not in {"critical", "high", "medium", "low", "info"}:
                severity = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}.get(
                    str(extra.get("severity", "")).upper(), "medium"
                )
            if check_id.startswith("custom."):
                rule_id = check_id
            else:
                leaf = check_id.rsplit(".", 1)[-1]
                rule_id = leaf if leaf.startswith(("python.", "js.")) else f"semgrep.{check_id}"
                # Rules in our trusted pack carry canonical rule ids via metadata.
                rule_id = str(metadata.get("reviewlens_rule_id", rule_id))
            findings.append(
                RawFinding(
                    path=rel,
                    start_line=line,
                    end_line=max(line, min(end_line, line + 20)),
                    side="RIGHT",
                    category=category,
                    severity=severity,
                    rule_id=rule_id,
                    title=redact_text(str(metadata.get("reviewlens_title", "Semgrep finding")))[:240],
                    message=redact_text(str(extra.get("message", "")))[:2000] or "Semgrep finding",
                    evidence=evidence,
                    suggestion=redact_text(str(metadata.get("reviewlens_suggestion", "")))[:2000],
                    confidence=str(metadata.get("reviewlens_confidence", "high")),
                    source=self.name,
                    source_version=self.version(),
                )
            )
        errors = payload.get("errors", [])
        diagnostics = _safe_diagnostics(json.dumps(errors)) if errors else []
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=result.elapsed_ms,
            findings=findings,
            coverage={"files_considered": len(files), "raw_results": len(payload.get("results", []))},
            diagnostics=diagnostics,
        )


def _render_custom_rules(rules: list[dict[str, Any]]) -> str:
    import yaml

    entries = []
    for rule in rules:
        entries.append(
            {
                "id": f"custom.{rule['id']}",
                "languages": rule.get("languages", ["python"]),
                "severity": "WARNING",
                "message": rule.get("message", "Custom rule matched"),
                "patterns": [{"pattern": rule["pattern"]}],
                "metadata": {
                    "reviewlens_category": rule.get("category", "quality"),
                    "reviewlens_severity": rule.get("severity", "medium"),
                    "reviewlens_title": rule.get("title", "Custom policy rule"),
                    "reviewlens_suggestion": rule.get("suggestion", ""),
                    "reviewlens_confidence": "medium",
                },
            }
        )
    return yaml.safe_dump({"rules": entries}, sort_keys=False)


class EslintAdapter:
    name = "eslint"
    _version: ClassVar[str | None] = None

    def version(self) -> str:
        return self._version or "unavailable"

    def _paths(self) -> tuple[str, Path, Path] | None:
        node = find_binary("node")
        base = assets_dir() / "js"
        eslint_bin = base / "node_modules" / "eslint" / "bin" / "eslint.js"
        config = base / "eslint.config.mjs"
        if not node or not eslint_bin.exists() or not config.exists():
            return None
        return node, eslint_bin, config

    def is_available(self) -> bool:
        return self._paths() is not None

    def applicable(self, files: list[str]) -> list[str]:
        return [f for f in files if detect_language(f) == "javascript"]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        paths = self._paths()
        if paths is None:
            return AdapterOutput(self.name, "unavailable", "unavailable", error_code="binary_not_found")
        node, eslint_bin, config = paths
        files = self.applicable(ctx.files_to_scan)
        ts_files = [f for f in ctx.files_to_scan if detect_language(f) == "typescript"]
        if not files:
            return AdapterOutput(
                self.name,
                self.version(),
                "skipped",
                coverage={"reason": "no_matching_files"},
                diagnostics=["typescript_not_configured"] if ts_files else [],
            )
        if self._version is None:
            type(self)._version = await binary_version(node, [str(eslint_bin), "--version"])
        src, reports, tmp = await prepare_workdir(ctx, files, "eslint")
        abs_files = []
        for path in files:
            target = (src / path).resolve()
            if target.is_relative_to(src.resolve()):
                abs_files.append(str(target))
        argv = [
            node,
            str(eslint_bin),
            "--no-config-lookup",
            "--no-cache",
            "--config",
            str(config),
            "--format",
            "json",
            *abs_files,
        ]
        result = await run_command(
            argv,
            cwd=tmp,
            timeout_seconds=ctx.timeout_seconds,
            max_output_bytes=ctx.max_output_bytes,
            env=trusted_environment(tmp),
        )
        if result.timed_out:
            return AdapterOutput(
                self.name, self.version(), "timeout", elapsed_ms=result.elapsed_ms, error_code="timeout"
            )
        try:
            payload = json.loads(result.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
                diagnostics=_safe_diagnostics(result.stderr.decode("utf-8", "replace")),
            )
        if not isinstance(payload, list):
            return AdapterOutput(
                self.name, self.version(), "failed", elapsed_ms=result.elapsed_ms, error_code="invalid_output"
            )
        findings: list[RawFinding] = []
        for file_result in payload:
            if not isinstance(file_result, dict):
                continue
            filename = str(file_result.get("filePath", ""))
            try:
                rel = Path(filename).resolve().relative_to(src.resolve()).as_posix()
            except ValueError:
                continue
            for message in file_result.get("messages", []):
                if not isinstance(message, dict):
                    continue
                rule = message.get("ruleId")
                if not rule or int(message.get("severity", 0) or 0) < 2:
                    continue
                line = int(message.get("line", 0) or 0)
                if line < 1:
                    continue
                content = ctx.snapshot.files.get(rel, "")
                evidence = redacted_line(rel, content, line).strip()[:2000]
                if not evidence:
                    continue
                rule_id = (
                    "js.dangerous-eval"
                    if rule in {"no-eval", "no-implied-eval", "no-new-func"}
                    else f"eslint.{rule}"
                )
                category = "security" if rule_id == "js.dangerous-eval" else "quality"
                severity = "high" if rule_id == "js.dangerous-eval" else "low"
                findings.append(
                    RawFinding(
                        path=rel,
                        start_line=line,
                        end_line=int(message.get("endLine", line) or line),
                        side="RIGHT",
                        category=category,
                        severity=severity,
                        rule_id=rule_id,
                        title=f"ESLint: {rule}",
                        message=redact_text(str(message.get("message", "")))[:2000],
                        evidence=evidence,
                        suggestion="Fix the reported ESLint rule violation.",
                        confidence="high",
                        source=self.name,
                        source_version=self.version(),
                    )
                )
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=result.elapsed_ms,
            findings=findings,
            coverage={"files_considered": len(files), "raw_results": len(findings)},
            diagnostics=["typescript_not_configured"] if ts_files else [],
        )


class GitleaksAdapter:
    name = "gitleaks"
    _version: ClassVar[str | None] = None

    def version(self) -> str:
        return self._version or "unavailable"

    def _binary(self) -> str | None:
        return find_binary("gitleaks")

    def is_available(self) -> bool:
        return self._binary() is not None

    def applicable(self, files: list[str]) -> list[str]:
        return list(files)

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        binary = self._binary()
        if binary is None:
            return AdapterOutput(self.name, "unavailable", "unavailable", error_code="binary_not_found")
        files = self.applicable(ctx.files_to_scan)
        if not files:
            return AdapterOutput(self.name, self.version(), "skipped", coverage={"reason": "no_matching_files"})
        type(self)._version = await binary_version(binary, ["version"])
        src, reports, tmp = await prepare_workdir(ctx, files, "gitleaks")
        report_path = reports / "gitleaks.json"
        config = assets_dir() / "configs" / "gitleaks.toml"
        argv = [
            binary,
            "detect",
            "--no-git",
            "--source",
            str(src),
            "--report-format",
            "json",
            "--report-path",
            str(report_path),
            "--redact",
            "--config",
            str(config),
            "--exit-code",
            "0",
            "--verbose",
        ]
        result = await run_command(
            argv,
            cwd=tmp,
            timeout_seconds=ctx.timeout_seconds,
            max_output_bytes=ctx.max_output_bytes,
            env=trusted_environment(tmp),
        )
        if result.timed_out:
            return AdapterOutput(
                self.name, self.version(), "timeout", elapsed_ms=result.elapsed_ms, error_code="timeout"
            )
        if not report_path.exists():
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
                diagnostics=_safe_diagnostics(result.stderr.decode("utf-8", "replace")),
            )
        try:
            payload = json.loads(report_path.read_text(encoding="utf-8") or "[]")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return AdapterOutput(
                self.name,
                self.version(),
                "failed",
                elapsed_ms=result.elapsed_ms,
                error_code="invalid_output",
            )
        if not isinstance(payload, list):
            return AdapterOutput(
                self.name, self.version(), "failed", elapsed_ms=result.elapsed_ms, error_code="invalid_output"
            )
        findings: list[RawFinding] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            rule_raw = str(item.get("RuleID", "generic")).lower()
            line = int(item.get("StartLine", 0) or 0)
            end_line = int(item.get("EndLine", line) or line)
            file_path = str(item.get("File", ""))
            try:
                rel = Path(file_path).resolve().relative_to(src.resolve()).as_posix()
            except ValueError:
                rel = file_path
            if line < 1 or rel not in ctx.snapshot.files:
                continue
            if rule_raw == "private_key":
                evidence = "[REDACTED:private_key]"
            else:
                content = ctx.snapshot.files.get(rel, "")
                evidence = redacted_line(rel, content, line).strip()[:2000] or "[REDACTED:secret]"
            description = redact_text(str(item.get("Description", "Potential secret")))[:200]
            findings.append(
                RawFinding(
                    path=rel,
                    start_line=line,
                    end_line=max(line, min(end_line, line + 20)),
                    side="RIGHT",
                    category="secrets",
                    severity="critical" if rule_raw == "private_key" else "high",
                    rule_id=f"secrets.{rule_raw}",
                    title=description,
                    message=f"Potential secret detected ({description}). The value is redacted and was not stored.",
                    evidence=evidence,
                    suggestion="Remove the secret from the code, rotate it, and load it from a secret manager.",
                    confidence="high",
                    source=self.name,
                    source_version=self.version(),
                )
            )
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=result.elapsed_ms,
            findings=findings,
            coverage={"files_considered": len(files), "raw_results": len(payload)},
        )


def all_external_adapters() -> list[Any]:
    return [RuffAdapter(), BanditAdapter(), SemgrepAdapter(), EslintAdapter(), GitleaksAdapter()]
