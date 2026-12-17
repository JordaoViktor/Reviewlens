from __future__ import annotations

import time

from reviewlens.review.evidence import RawFinding
from reviewlens.review.redaction import redacted_line, scan_secrets_text
from reviewlens.scanners.base import AdapterOutput, ScannerContext

VERSION = "1.0.0"
RULE_VERSION = "builtin-secrets-1"

_SEVERITY = {
    "aws_access_key": ("high", "AWS access key pattern"),
    "github_token": ("high", "GitHub token pattern"),
    "github_pat": ("high", "GitHub fine-grained token pattern"),
    "slack_token": ("high", "Slack token pattern"),
    "google_api_key": ("high", "Google API key pattern"),
    "stripe_key": ("high", "Stripe key pattern"),
    "private_key": ("critical", "Private key material"),
    "hardcoded_secret_assignment": ("medium", "Credential-like assignment"),
}


class SecretsBuiltinAdapter:
    name = "secrets_builtin"

    def version(self) -> str:
        return f"{VERSION}/{RULE_VERSION}"

    def is_available(self) -> bool:
        return True

    def applicable(self, files: list[str]) -> list[str]:
        return list(files)

    async def analyze(self, ctx: ScannerContext) -> AdapterOutput:
        started = time.perf_counter()
        files = self.applicable(ctx.files_to_scan)
        findings: list[RawFinding] = []
        for path in files:
            content = ctx.snapshot.files.get(path)
            if content is None:
                continue
            seen: set[tuple[int, str]] = set()
            for match in scan_secrets_text(path, content):
                key = (match.line, match.rule)
                if key in seen:
                    continue
                seen.add(key)
                severity, description = _SEVERITY.get(match.rule, ("medium", "Potential secret"))
                if match.rule == "private_key":
                    evidence = "[REDACTED:private_key]"
                else:
                    evidence = redacted_line(path, content, match.line).strip()[:2000]
                if not evidence:
                    continue
                findings.append(
                    RawFinding(
                        path=path,
                        start_line=match.line,
                        end_line=match.line,
                        side="RIGHT",
                        category="secrets",
                        severity=severity,
                        rule_id=f"secrets.{match.rule}",
                        title=description,
                        message=(
                            f"Potential secret detected ({description}). "
                            "The secret value is redacted and was not stored."
                        ),
                        evidence=evidence,
                        suggestion="Remove the secret from the code, rotate it, and load it from a secret manager.",
                        confidence="high" if match.rule != "hardcoded_secret_assignment" else "medium",
                        source=self.name,
                        source_version=self.version(),
                    )
                )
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
            coverage={"files_considered": len(files)},
        )


def get_adapter() -> SecretsBuiltinAdapter:
    return SecretsBuiltinAdapter()


__all__ = ["SecretsBuiltinAdapter", "get_adapter"]
