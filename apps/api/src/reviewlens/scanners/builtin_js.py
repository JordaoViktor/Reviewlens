from __future__ import annotations

import re
import time

from reviewlens.review.diffparse import detect_language
from reviewlens.review.evidence import RawFinding
from reviewlens.review.redaction import redact_text, scan_secrets_text
from reviewlens.scanners.base import AdapterOutput, ScannerContext

VERSION = "1.0.0"
RULE_VERSION = "js-basic-rules-1"

_EVAL_RE = re.compile(r"\b(?:eval|Function)\s*\(")
_DOM_RE = re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML")
_HASH_RE = re.compile(r"createHash\s*\(\s*['\"](md5|sha1)['\"]", re.IGNORECASE)
_SHELL_RE = re.compile(r"\bexec(?:Sync)?\s*\(")
_CHILD_PROCESS_RE = re.compile(r"child_process")
_SQL_RE = re.compile(r"\.query\s*\(\s*`[^`]*\$\{")


class JsBasicAdapter:
    name = "js_basic"

    def version(self) -> str:
        return f"{VERSION}/{RULE_VERSION}"

    def is_available(self) -> bool:
        return True

    def applicable(self, files: list[str]) -> list[str]:
        return [
            f
            for f in files
            if detect_language(f) in {"javascript", "typescript"}
        ]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        started = time.perf_counter()
        files = self.applicable(ctx.files_to_scan)
        findings: list[RawFinding] = []
        diagnostics: list[str] = []
        for path in files:
            content = ctx.snapshot.files.get(path)
            if content is None:
                continue
            lines = content.split("\n")
            has_child_process = bool(_CHILD_PROCESS_RE.search(content))
            for index, raw_line in enumerate(lines, start=1):
                line = raw_line
                stripped = line.strip()
                if not stripped or stripped.startswith(("//", "/*", "*")):
                    continue
                evidence = redact_text(stripped)[:2000]

                def add(
                    rule_id: str,
                    category: str,
                    severity: str,
                    title: str,
                    message: str,
                    suggestion: str,
                    confidence: str = "high",
                ) -> None:
                    findings.append(
                        RawFinding(
                            path=path,
                            start_line=index,
                            end_line=index,
                            side="RIGHT",
                            category=category,
                            severity=severity,
                            rule_id=rule_id,
                            title=title,
                            message=message,
                            evidence=evidence,
                            suggestion=suggestion,
                            confidence=confidence,
                            source=self.name,
                            source_version=self.version(),
                        )
                    )

                if _EVAL_RE.search(line):
                    add(
                        "js.dangerous-eval",
                        "security",
                        "high",
                        "Dynamic JavaScript evaluation",
                        "eval() or the Function constructor can execute arbitrary code.",
                        "Avoid dynamic evaluation; parse or validate input explicitly.",
                    )
                if _DOM_RE.search(line):
                    add(
                        "js.dom-injection",
                        "security",
                        "medium",
                        "Unsafe HTML sink assignment",
                        "Assigning untrusted content to innerHTML can cause DOM XSS.",
                        "Use textContent or sanitize with a trusted sanitizer.",
                    )
                if _HASH_RE.search(line):
                    add(
                        "js.weak-hash",
                        "security",
                        "medium",
                        "Weak hash algorithm in crypto.createHash",
                        "MD5/SHA-1 are unsuitable for security-sensitive hashing.",
                        "Use SHA-256 or stronger.",
                    )
                if has_child_process and _SHELL_RE.search(line):
                    add(
                        "js.shell-exec",
                        "security",
                        "high",
                        "Shell execution via child_process",
                        "Command construction with untrusted input enables command injection.",
                        "Use execFile/spawn with a fixed argument list and validate input.",
                    )
                if _SQL_RE.search(line):
                    add(
                        "js.sql-injection",
                        "security",
                        "high",
                        "Dynamic SQL query string",
                        "Template interpolation in SQL can enable injection.",
                        "Use parameterized queries.",
                    )
                for _match in scan_secrets_text(path, line):
                    findings.append(
                        RawFinding(
                            path=path,
                            start_line=index,
                            end_line=index,
                            side="RIGHT",
                            category="secrets",
                            severity="high",
                            rule_id="js.hardcoded-secret",
                            title="Potential hardcoded secret in source",
                            message="A credential-like value is embedded in source code. The value has been redacted.",
                            evidence=evidence,
                            suggestion="Load secrets from the environment or a secret manager and rotate the value.",
                            confidence="high",
                            source=self.name,
                            source_version=self.version(),
                        )
                    )
                    break
        elapsed = int((time.perf_counter() - started) * 1000)
        if not files:
            return AdapterOutput(
                adapter=self.name,
                adapter_version=self.version(),
                status="skipped",
                elapsed_ms=elapsed,
                coverage={"files_considered": 0, "reason": "no_matching_files"},
            )
        return AdapterOutput(
            adapter=self.name,
            adapter_version=self.version(),
            status="completed",
            elapsed_ms=elapsed,
            findings=findings,
            coverage={"files_considered": len(files), "files_parsed": len(files)},
            diagnostics=diagnostics[:20],
        )


def get_adapter() -> JsBasicAdapter:
    return JsBasicAdapter()


__all__ = ["JsBasicAdapter", "get_adapter"]
