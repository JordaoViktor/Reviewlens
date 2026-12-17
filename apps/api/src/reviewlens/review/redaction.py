from __future__ import annotations

import re
from dataclasses import dataclass

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("stripe_key", re.compile(r"\bsk_(?:live|test)_[0-9A-Za-z]{16,}\b")),
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ),
]

_ASSIGNMENT_SECRET = re.compile(
    r"""(?i)\b([A-Za-z0-9_]*?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)[A-Za-z0-9_]*)\b(\s*[:=]\s*)(["'])([^"'\n]{6,})\3"""
)

REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class SecretMatch:
    path: str
    line: int
    rule: str


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def redact_text(text: str) -> str:
    normalized = normalize_newlines(text)
    redacted = normalized
    for _, pattern in SECRET_PATTERNS:
        redacted = pattern.sub(REDACTED, redacted)
    redacted = _ASSIGNMENT_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}{m.group(3)}", redacted)
    return redacted


def has_secret(text: str) -> bool:
    return any(pattern.search(text) for _, pattern in SECRET_PATTERNS) or bool(
        _ASSIGNMENT_SECRET.search(text)
    )


def scan_secrets_text(path: str, text: str) -> list[SecretMatch]:
    """Detect secrets without returning their values."""
    matches: list[SecretMatch] = []
    lines = normalize_newlines(text).split("\n")
    for line_no, line in enumerate(lines, start=1):
        for rule, pattern in SECRET_PATTERNS:
            if pattern.search(line) or (rule == "private_key" and pattern.search(text)):
                matches.append(SecretMatch(path=path, line=line_no, rule=rule))
                break
        else:
            if _ASSIGNMENT_SECRET.search(line):
                matches.append(SecretMatch(path=path, line=line_no, rule="hardcoded_secret_assignment"))
    return matches


def redacted_line(path: str, text: str, line_no: int) -> str:
    lines = normalize_newlines(text).split("\n")
    if 1 <= line_no <= len(lines):
        return redact_text(lines[line_no - 1])
    return ""


def redacted_excerpt(text: str, line_no: int, max_chars: int = 200) -> str:
    lines = normalize_newlines(text).split("\n")
    if 1 <= line_no <= len(lines):
        return redact_text(lines[line_no - 1]).strip()[:max_chars]
    return ""
