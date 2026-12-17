from __future__ import annotations

import fnmatch
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from reviewlens.review.diffparse import (
    FileDiff,
    PathSecurityError,
    detect_language,
    normalize_repo_path,
)
from reviewlens.review.redaction import normalize_newlines

DEFAULT_EXCLUDED_PATTERNS = [
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "uv.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
    "dist/*",
    "build/*",
    "node_modules/*",
    "vendor/*",
    "__pycache__/*",
    "*.pyc",
    ".venv/*",
    "venv/*",
    "generated/*",
    "*_generated.py",
]


class SnapshotSecurityError(ValueError):
    pass


@dataclass
class SkippedFile:
    path: str
    reason: str


@dataclass
class Snapshot:
    files: dict[str, str] = field(default_factory=dict)
    base_files: dict[str, str] = field(default_factory=dict)
    skipped: list[SkippedFile] = field(default_factory=list)
    partial: bool = False
    partial_reasons: list[str] = field(default_factory=list)
    total_bytes: int = 0
    languages: dict[str, int] = field(default_factory=dict)

    def paths(self) -> list[str]:
        return sorted(self.files)

    def languages_present(self) -> set[str]:
        return set(self.languages)

    def get(self, path: str) -> str | None:
        return self.files.get(path)

    def line_count(self, path: str, side: str = "RIGHT") -> int:
        source = self.files if side == "RIGHT" else self.base_files
        content = source.get(path)
        if content is None:
            return 0
        return len(normalize_newlines(content).split("\n"))

    def redacted_files(self) -> dict[str, str]:
        from reviewlens.review.redaction import redact_text

        return {path: redact_text(content) for path, content in self.files.items()}

    def to_artifact(self, diffs: list[FileDiff], diagnostics: list[str]) -> dict[str, Any]:
        return {
            "version": 1,
            "files": self.files,
            "base_files": self.base_files,
            "skipped": [{"path": s.path, "reason": s.reason} for s in self.skipped],
            "partial": self.partial,
            "partial_reasons": self.partial_reasons,
            "languages": self.languages,
            "diffs": [d.to_detail() for d in diffs],
            "diff_diagnostics": diagnostics,
            "snapshot_digest": hashlib.sha256(
                "\n".join(
                    f"{path}:{hashlib.sha256(content.encode()).hexdigest()}"
                    for path, content in sorted(self.files.items())
                ).encode()
            ).hexdigest(),
        }

    @classmethod
    def from_artifact(cls, artifact: dict[str, Any]) -> tuple[Snapshot, list[FileDiff], list[str]]:
        files = artifact.get("files", {})
        base_files = artifact.get("base_files", {})
        snapshot = cls(
            files={str(k): str(v) for k, v in files.items()},
            base_files={str(k): str(v) for k, v in base_files.items()},
            skipped=[
                SkippedFile(path=str(s.get("path", "")), reason=str(s.get("reason", "")))
                for s in artifact.get("skipped", [])
            ],
            partial=bool(artifact.get("partial", False)),
            partial_reasons=[str(r) for r in artifact.get("partial_reasons", [])],
            languages={str(k): int(v) for k, v in artifact.get("languages", {}).items()},
        )
        diffs: list[FileDiff] = []
        from reviewlens.review.diffparse import DiffLine, Hunk

        for raw in artifact.get("diffs", []):
            diff = FileDiff(
                old_path=raw.get("old_path"),
                new_path=raw.get("new_path"),
                status=raw.get("status", "modified"),
                is_binary=bool(raw.get("is_binary", False)),
                is_truncated=bool(raw.get("is_truncated", False)),
                language=str(raw.get("language", "other")),
                file_id=str(raw.get("file_id", "")),
            )
            for raw_hunk in raw.get("hunk_details", []):
                hunk = Hunk(
                    old_start=int(raw_hunk.get("old_start", 0)),
                    old_count=int(raw_hunk.get("old_count", 0)),
                    new_start=int(raw_hunk.get("new_start", 0)),
                    new_count=int(raw_hunk.get("new_count", 0)),
                    section=str(raw_hunk.get("section", "")),
                    lines=[
                        DiffLine(
                            kind=line.get("kind", "context"),
                            old_line=line.get("old_line"),
                            new_line=line.get("new_line"),
                            content=str(line.get("content", "")),
                        )
                        for line in raw_hunk.get("lines", [])
                    ],
                )
                diff.hunks.append(hunk)
            diffs.append(diff)
        return snapshot, diffs, [str(d) for d in artifact.get("diff_diagnostics", [])]


def is_excluded_path(path: str, *, policy_exclusions: list[str] | None = None) -> str | None:
    patterns = [*DEFAULT_EXCLUDED_PATTERNS, *(policy_exclusions or [])]
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path, f"*/{pattern}"):
            return f"excluded:{pattern}"
    return None


def build_snapshot(
    head_files: Mapping[str, str | bytes],
    base_files: Mapping[str, str | bytes] | None = None,
    *,
    symlink_paths: set[str] | None = None,
    policy_exclusions: list[str] | None = None,
    max_files: int = 100,
    max_snapshot_bytes: int = 25 * 1024 * 1024,
    max_file_bytes: int = 1024 * 1024,
    skip_excluded: bool = True,
) -> Snapshot:
    snapshot = Snapshot()
    symlinks = symlink_paths or set()
    normalized_seen: dict[str, str] = {}
    processed = 0
    omitted = 0

    def add_source(
        source: Mapping[str, str | bytes], target: dict[str, str], *, count_limits: bool
    ) -> None:
        nonlocal processed, omitted
        for raw_path, raw_content in source.items():
            try:
                path = normalize_repo_path(raw_path)
            except PathSecurityError as exc:
                raise SnapshotSecurityError(f"invalid path {raw_path!r}: {exc}") from exc
            if path in symlinks:
                raise SnapshotSecurityError(f"symlink not allowed: {path}")
            lowered = path.lower()
            if lowered in normalized_seen and normalized_seen[lowered] != path:
                raise SnapshotSecurityError(f"case collision in snapshot: {path}")
            normalized_seen[lowered] = path
            if skip_excluded and target is snapshot.files:
                excluded = is_excluded_path(path, policy_exclusions=policy_exclusions)
                if excluded:
                    snapshot.skipped.append(SkippedFile(path=path, reason=excluded))
                    continue
            content_bytes: bytes
            content_bytes = raw_content if isinstance(raw_content, bytes) else raw_content.encode("utf-8")
            if b"\x00" in content_bytes:
                snapshot.skipped.append(SkippedFile(path=path, reason="binary"))
                continue
            try:
                text = content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                snapshot.skipped.append(SkippedFile(path=path, reason="binary"))
                continue
            if count_limits:
                if len(content_bytes) > max_file_bytes:
                    snapshot.skipped.append(SkippedFile(path=path, reason="file_size_limit"))
                    snapshot.partial = True
                    snapshot.partial_reasons.append(f"file_size_limit:{path}")
                    continue
                if processed >= max_files:
                    omitted += 1
                    if omitted == 1:
                        snapshot.partial = True
                        snapshot.partial_reasons.append("file_count_limit")
                        snapshot.skipped.append(SkippedFile(path=path, reason="file_count_limit"))
                    continue
                if snapshot.total_bytes + len(content_bytes) > max_snapshot_bytes:
                    snapshot.partial = True
                    snapshot.partial_reasons.append("snapshot_size_limit")
                    snapshot.skipped.append(SkippedFile(path=path, reason="snapshot_size_limit"))
                    continue
                processed += 1
                snapshot.total_bytes += len(content_bytes)
            target[path] = normalize_newlines(text)
            language = detect_language(path)
            if target is snapshot.files:
                snapshot.languages[language] = snapshot.languages.get(language, 0) + 1

    add_source(head_files, snapshot.files, count_limits=True)
    if base_files:
        add_source(base_files, snapshot.base_files, count_limits=False)
    return snapshot


def file_lines(content: str) -> list[str]:
    return normalize_newlines(content).split("\n")
