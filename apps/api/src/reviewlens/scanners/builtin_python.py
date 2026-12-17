from __future__ import annotations

import ast
import time
from typing import Any

from reviewlens.review.diffparse import detect_language
from reviewlens.review.evidence import RawFinding
from reviewlens.review.redaction import redact_text, redacted_line, scan_secrets_text
from reviewlens.scanners.base import AdapterOutput, ScannerContext

VERSION = "1.1.0"
RULE_VERSION = "python-ast-rules-1"

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "request"}
_HTTP_MODULES = {"requests", "httpx"}
_SECRET_NAME_HINTS = ("password", "passwd", "secret", "token", "api_key", "apikey", "access_key", "private_key")
_PLACEHOLDERS = {"", "changeme", "change_me", "password", "example", "placeholder", "[redacted]"}


class PythonAstAdapter:
    name = "python_ast"

    def version(self) -> str:
        return f"{VERSION}/{RULE_VERSION}"

    def is_available(self) -> bool:
        return True

    def applicable(self, files: list[str]) -> list[str]:
        return [f for f in files if detect_language(f) == "python"]

    def _line(self, content: str, line: int) -> str:
        return redacted_line("", content, line).strip()[:2000]

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        started = time.perf_counter()
        files = self.applicable(ctx.files_to_scan)
        findings: list[RawFinding] = []
        diagnostics: list[str] = []
        parsed = 0
        for path in files:
            content = ctx.snapshot.files.get(path)
            if content is None:
                continue
            try:
                tree = ast.parse(content)
            except SyntaxError as exc:
                diagnostics.append(f"parse_error:{path}:{exc.lineno or 0}")
                continue
            parsed += 1
            findings.extend(self._scan_tree(path, content, tree, diagnostics))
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
            coverage={"files_considered": len(files), "files_parsed": parsed},
            diagnostics=diagnostics[:20],
        )

    def _scan_tree(
        self, path: str, content: str, tree: ast.AST, diagnostics: list[str]
    ) -> list[RawFinding]:
        findings: list[RawFinding] = []
        lines = content.split("\n")

        def add(
            node: ast.AST,
            *,
            rule_id: str,
            category: str,
            severity: str,
            title: str,
            message: str,
            suggestion: str,
            confidence: str = "high",
            evidence: str | None = None,
        ) -> None:
            line_no = getattr(node, "lineno", None)
            if not isinstance(line_no, int) or line_no < 1:
                return
            end_lineno = getattr(node, "end_lineno", None)
            end = int(end_lineno) if isinstance(end_lineno, int) and end_lineno >= line_no else line_no
            if end - line_no > 5:
                end = line_no
            line_evidence = evidence if evidence is not None else self._line(content, line_no)
            if not line_evidence:
                return
            findings.append(
                RawFinding(
                    path=path,
                    start_line=line_no,
                    end_line=end,
                    side="RIGHT",
                    category=category,
                    severity=severity,
                    rule_id=rule_id,
                    title=title,
                    message=message,
                    evidence=line_evidence,
                    suggestion=suggestion,
                    confidence=confidence,
                    source=self.name,
                    source_version=self.version(),
                )
            )

        class Visitor(ast.NodeVisitor):
            def visit_Call(self, node: ast.Call) -> None:
                func = node.func
                func_name = ""
                module_name = ""
                if isinstance(func, ast.Name):
                    func_name = func.id
                elif isinstance(func, ast.Attribute):
                    func_name = func.attr
                    if isinstance(func.value, ast.Name):
                        module_name = func.value.id
                    elif isinstance(func.value, ast.Attribute) and isinstance(func.value.value, ast.Name):
                        module_name = func.value.value.id

                if isinstance(func, ast.Name) and func_name in {"eval", "exec", "compile"}:
                    add(
                        node,
                        rule_id="python.dangerous-eval",
                        category="security",
                        severity="high",
                        title=f"Dynamic code execution via {func_name}()",
                        message=f"Calling {func_name}() on untrusted input can execute arbitrary code.",
                        suggestion="Avoid dynamic execution; use explicit parsing or a safe whitelist.",
                    )
                if isinstance(func, ast.Attribute) and module_name == "os" and func_name == "system":
                    add(
                        node,
                        rule_id="python.os-system",
                        category="security",
                        severity="high",
                        title="Shell command via os.system()",
                        message="os.system invokes a shell and can lead to command injection.",
                        suggestion="Use subprocess with a fixed argument list and no shell.",
                    )
                if (
                    isinstance(func, ast.Attribute)
                    and func_name in {"run", "call", "check_call", "check_output", "Popen"}
                    and (module_name == "subprocess" or func_name == "Popen")
                ):
                    shell_true = any(
                        kw.arg == "shell"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                        for kw in node.keywords
                    )
                    if shell_true:
                            add(
                                node,
                                rule_id="python.subprocess-shell",
                                category="security",
                                severity="high",
                                title="subprocess called with shell=True",
                                message="Shell interpretation of untrusted input enables command injection.",
                                suggestion="Pass an argument list and keep shell=False.",
                            )
                if isinstance(func, ast.Attribute) and module_name in _HTTP_MODULES and func_name in _HTTP_METHODS:
                    has_timeout = any(kw.arg == "timeout" for kw in node.keywords)
                    if not has_timeout:
                        add(
                            node,
                            rule_id="python.http-missing-timeout",
                            category="reliability",
                            severity="medium",
                            title="HTTP request has no explicit timeout",
                            message="A network failure could hold this worker indefinitely.",
                            suggestion="Set an explicit timeout appropriate to the service.",
                        )
                if isinstance(func, ast.Attribute) and module_name == "yaml" and func_name == "load":
                    loader = node.keywords[0].value if node.keywords else None
                    loader_name = ""
                    if isinstance(loader, ast.Name):
                        loader_name = loader.id
                    elif isinstance(loader, ast.Attribute):
                        loader_name = loader.attr
                    if loader_name not in {"SafeLoader", "CSafeLoader", "BaseLoader"}:
                        add(
                            node,
                            rule_id="python.yaml-unsafe-load",
                            category="security",
                            severity="high",
                            title="yaml.load() without a safe loader",
                            message="Unsafe YAML loading can construct arbitrary Python objects.",
                            suggestion="Use yaml.safe_load() or specify SafeLoader.",
                        )
                if isinstance(func, ast.Attribute) and module_name == "hashlib" and func_name in {"md5", "sha1"}:
                    if any(
                        kw.arg == "usedforsecurity"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is False
                        for kw in node.keywords
                    ):
                        self.generic_visit(node)
                        return
                    add(
                        node,
                        rule_id="python.weak-hash",
                        category="security",
                        severity="medium",
                        title=f"Weak hash algorithm ({func_name})",
                        message="MD5/SHA-1 are unsuitable for security-sensitive hashing.",
                        suggestion="Use SHA-256 or stronger for integrity and password hashing via Argon2/bcrypt.",
                    )
                if (
                    isinstance(func, ast.Attribute)
                    and module_name == "hashlib"
                    and func_name == "new"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and str(node.args[0].value).lower() in {"md5", "sha1"}
                ):
                    add(
                            node,
                            rule_id="python.weak-hash",
                            category="security",
                            severity="medium",
                            title="Weak hash algorithm",
                            message="MD5/SHA-1 are unsuitable for security-sensitive hashing.",
                            suggestion="Use SHA-256 or stronger.",
                        )
                if isinstance(func, ast.Attribute) and module_name == "pickle" and func_name in {"loads", "load"}:
                    add(
                        node,
                        rule_id="python.pickle-deserialization",
                        category="security",
                        severity="high",
                        title="Unsafe pickle deserialization",
                        message="Unpickling untrusted data can execute arbitrary code.",
                        suggestion="Use a safe serialization format such as JSON.",
                    )
                if isinstance(func, ast.Attribute) and func_name in {"execute", "executemany", "raw"} and node.args:
                    arg = node.args[0]
                    is_dynamic = isinstance(arg, (ast.JoinedStr, ast.BinOp))
                    is_format = (
                        isinstance(arg, ast.Call)
                        and isinstance(arg.func, ast.Attribute)
                        and arg.func.attr == "format"
                    )
                    is_percent = isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Mod)
                    if is_dynamic or is_format or is_percent:
                        add(
                            node,
                            rule_id="python.sql-injection",
                            category="security",
                            severity="high",
                            title="SQL query built with dynamic strings",
                            message="String-built SQL can enable SQL injection.",
                            suggestion="Use parameterized queries with bound parameters.",
                        )
                self.generic_visit(node)

            def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
                if node.type is None:
                    add(
                        node,
                        rule_id="python.bare-except",
                        category="reliability",
                        severity="low",
                        title="Bare except clause",
                        message="A bare except catches SystemExit and KeyboardInterrupt and hides failures.",
                        suggestion="Catch specific exceptions and handle or log them.",
                        confidence="high",
                    )
                self.generic_visit(node)

            def visit_Assign(self, node: ast.Assign) -> None:
                self._check_secret_assignment(node)
                self.generic_visit(node)

            def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
                self._check_secret_assignment(node)
                self.generic_visit(node)

            def _check_secret_assignment(self, node: ast.Assign | ast.AnnAssign) -> None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                    return
                candidate = value.value.strip()
                if len(candidate) < 8 or candidate.lower() in _PLACEHOLDERS:
                    return
                for target in targets:
                    name = ""
                    if isinstance(target, ast.Name):
                        name = target.id
                    elif isinstance(target, ast.Attribute):
                        name = target.attr
                    if not name or not any(hint in name.lower() for hint in _SECRET_NAME_HINTS):
                        continue
                    line_no = getattr(node, "lineno", 0)
                    if line_no < 1 or line_no > len(lines):
                        continue
                    raw_line = lines[line_no - 1]
                    evidence = redact_text(raw_line).strip()[:2000]
                    matches = scan_secrets_text(path, raw_line)
                    secret_rule = (
                        f"secrets.{matches[0].rule}"
                        if matches
                        else "secrets.hardcoded_secret_assignment"
                    )
                    add(
                        node,
                        rule_id=secret_rule,
                        category="secrets",
                        severity="high",
                        title="Hardcoded credential in source",
                        message=(
                            "A credential-like value is embedded in source code. "
                            "The value has been redacted."
                        ),
                        suggestion=(
                            "Load secrets from environment variables or a secret manager "
                            "and rotate the exposed value."
                        ),
                        evidence=evidence,
                    )

        Visitor().visit(tree)
        return findings


def get_adapter() -> PythonAstAdapter:
    return PythonAstAdapter()


__all__ = ["PythonAstAdapter", "get_adapter"]
Any  # noqa: B018 - keep typing import for annotations
