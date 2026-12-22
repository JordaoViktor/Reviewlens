from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass, field
from typing import Literal

from reviewlens.review.redaction import normalize_newlines


class DiffParseError(ValueError):
    pass


class PathSecurityError(ValueError):
    pass


MAX_PATH_LENGTH = 500
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def normalize_repo_path(raw: str, *, allow_dev_null: bool = False) -> str:
    if raw is None:
        raise PathSecurityError("empty path")
    path = raw.strip()
    if allow_dev_null and path == "/dev/null":
        return "/dev/null"
    if not path:
        raise PathSecurityError("empty path")
    if "\x00" in path or _CONTROL_CHARS.search(path):
        raise PathSecurityError("path contains control characters")
    if path.startswith("./"):
        path = path[2:]
    if "\\" in path:
        raise PathSecurityError("backslash paths are not allowed")
    if path.startswith("/"):
        raise PathSecurityError("absolute paths are not allowed")
    normalized = posixpath.normpath(path)
    if normalized in {".", ""} or normalized.startswith("../") or normalized == "..":
        raise PathSecurityError("path traversal is not allowed")
    if normalized.startswith("/") or "/../" in f"/{normalized}/":
        raise PathSecurityError("path traversal is not allowed")
    if len(normalized) > MAX_PATH_LENGTH:
        raise PathSecurityError("path too long")
    return normalized


def _strip_diff_prefix(path: str, prefix: str) -> str:
    if path.startswith(prefix):
        return path[len(prefix) :]
    return path


def _clean_diff_path(raw: str) -> str:
    value = raw.split("\t", 1)[0].strip()
    if value == "/dev/null":
        return value
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        value = value[1:-1]
    if value.startswith("a/") or value.startswith("b/"):
        value = value[2:]
    return value


@dataclass(frozen=True)
class DiffLine:
    kind: Literal["add", "del", "context"]
    old_line: int | None
    new_line: int | None
    content: str


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    section: str = ""
    lines: list[DiffLine] = field(default_factory=list)

    @property
    def additions(self) -> int:
        return sum(1 for line in self.lines if line.kind == "add")

    @property
    def deletions(self) -> int:
        return sum(1 for line in self.lines if line.kind == "del")


@dataclass
class FileDiff:
    old_path: str | None
    new_path: str | None
    status: Literal["modified", "added", "deleted", "renamed", "binary"]
    is_binary: bool = False
    is_truncated: bool = False
    hunks: list[Hunk] = field(default_factory=list)
    language: str = "other"
    file_id: str = ""

    def __post_init__(self) -> None:
        if not self.file_id:
            key = self.new_path or self.old_path or "unknown"
            self.file_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    @property
    def path(self) -> str:
        return self.new_path or self.old_path or ""

    @property
    def additions(self) -> int:
        return sum(h.additions for h in self.hunks)

    @property
    def deletions(self) -> int:
        return sum(h.deletions for h in self.hunks)

    def added_new_lines(self) -> set[int]:
        return {
            line.new_line
            for hunk in self.hunks
            for line in hunk.lines
            if line.kind == "add" and line.new_line is not None
        }

    def deleted_old_lines(self) -> set[int]:
        return {
            line.old_line
            for hunk in self.hunks
            for line in hunk.lines
            if line.kind == "del" and line.old_line is not None
        }

    def new_lines_in_diff(self) -> set[int]:
        return {
            line.new_line
            for hunk in self.hunks
            for line in hunk.lines
            if line.new_line is not None
        }

    def old_lines_in_diff(self) -> set[int]:
        return {
            line.old_line
            for hunk in self.hunks
            for line in hunk.lines
            if line.old_line is not None
        }

    def is_anchorable(self, side: str, line: int) -> bool:
        if side == "LEFT":
            return line in self.deleted_old_lines()
        return line in self.added_new_lines()

    def to_metadata(self) -> dict[str, object]:
        return {
            "file_id": self.file_id,
            "path": self.path,
            "old_path": self.old_path,
            "new_path": self.new_path,
            "status": self.status,
            "is_binary": self.is_binary,
            "is_truncated": self.is_truncated,
            "additions": self.additions,
            "deletions": self.deletions,
            "hunks": len(self.hunks),
            "language": self.language,
        }

    def to_detail(self) -> dict[str, object]:
        data = self.to_metadata()
        data["hunk_details"] = [
            {
                "old_start": h.old_start,
                "old_count": h.old_count,
                "new_start": h.new_start,
                "new_count": h.new_count,
                "section": h.section,
                "lines": [
                    {
                        "kind": line.kind,
                        "old_line": line.old_line,
                        "new_line": line.new_line,
                        "content": line.content,
                    }
                    for line in h.lines
                ],
            }
            for h in self.hunks
        ]
        return data


@dataclass
class DiffParseResult:
    files: list[FileDiff]
    diagnostics: list[str] = field(default_factory=list)


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


def detect_language(path: str) -> str:
    lower = path.lower()
    if lower.endswith(".py"):
        return "python"
    if lower.endswith((".js", ".jsx", ".mjs", ".cjs")):
        return "javascript"
    if lower.endswith((".ts", ".tsx")):
        return "typescript"
    if lower.endswith(".go"):
        return "go"
    return "other"


def parse_unified_diff(text: str) -> DiffParseResult:
    if not isinstance(text, str):
        raise DiffParseError("diff must be text")
    normalized = normalize_newlines(text)
    lines = normalized.split("\n")
    diagnostics: list[str] = []
    files: list[FileDiff] = []
    current: FileDiff | None = None
    current_hunk: Hunk | None = None
    old_line_cursor = 0
    new_line_cursor = 0
    old_path: str | None = None
    new_path: str | None = None
    rename_from: str | None = None
    rename_to: str | None = None
    binary = False
    index = 0

    def finish_file() -> None:
        nonlocal current, current_hunk, old_path, new_path, rename_from, rename_to, binary
        if current is None:
            return
        old_final = rename_from or old_path
        new_final = rename_to or new_path
        if binary:
            current.status = "binary"
            current.is_binary = True
        elif old_final is None or old_final == "/dev/null":
            current.status = "deleted" if new_final in (None, "/dev/null") else "added"
        elif new_final is None or new_final == "/dev/null":
            current.status = "deleted"
        elif rename_from or rename_to or old_final != new_final:
            current.status = "renamed"
        else:
            current.status = "modified"
        current.old_path = None if old_final in (None, "/dev/null") else old_final
        current.new_path = None if new_final in (None, "/dev/null") else new_final
        current.language = detect_language(current.path)
        current.file_id = hashlib.sha256(
            (current.new_path or current.old_path or "unknown").encode("utf-8")
        ).hexdigest()[:16]
        files.append(current)
        current = None
        current_hunk = None
        old_path = new_path = rename_from = rename_to = None
        binary = False

    def ensure_current() -> FileDiff:
        nonlocal current
        if current is None:
            current = FileDiff(old_path=None, new_path=None, status="modified")
        return current

    for raw_line in lines:
        line = raw_line
        if line.startswith("diff --git "):
            finish_file()
            parts = line.split(" ", 3)
            if len(parts) >= 4:
                old_path = _clean_diff_path(parts[2])
                new_path = _clean_diff_path(parts[3])
            ensure_current()
            continue
        if line.startswith("--- "):
            if current is not None and current_hunk is not None:
                finish_file()
            target = _clean_diff_path(line[4:])
            old_path = "/dev/null" if target == "/dev/null" else normalize_repo_path(_strip_diff_prefix(target, "a/"))
            ensure_current()
            continue
        if line.startswith("+++ "):
            target = _clean_diff_path(line[4:])
            new_path = "/dev/null" if target == "/dev/null" else normalize_repo_path(_strip_diff_prefix(target, "b/"))
            ensure_current()
            continue
        if line.startswith("rename from "):
            rename_from = normalize_repo_path(_clean_diff_path(line[len("rename from ") :]))
            ensure_current()
            continue
        if line.startswith("rename to "):
            rename_to = normalize_repo_path(_clean_diff_path(line[len("rename to ") :]))
            ensure_current()
            continue
        if line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            binary = True
            ensure_current()
            continue
        if line.startswith("new file mode") or line.startswith("deleted file mode"):
            ensure_current()
            continue
        if line.startswith("similarity index") or line.startswith("index "):
            ensure_current()
            continue
        hunk_match = _HUNK_RE.match(line)
        if hunk_match:
            ensure_current()
            old_start = int(hunk_match.group(1))
            old_count = int(hunk_match.group(2) or "1")
            new_start = int(hunk_match.group(3))
            new_count = int(hunk_match.group(4) or "1")
            section = hunk_match.group(5).strip()
            current_hunk = Hunk(
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
                section=section,
            )
            assert current is not None
            current.hunks.append(current_hunk)
            old_line_cursor = old_start
            new_line_cursor = new_start
            index = 0
            continue
        if current_hunk is None:
            if line.strip():
                diagnostics.append(f"line {index + 1}: ignored outside hunk")
            index += 1
            continue
        if line.startswith("\\ No newline at end of file"):
            index += 1
            continue
        if line.startswith("+"):
            content = line[1:]
            current_hunk.lines.append(
                DiffLine("add", None, new_line_cursor, content)
            )
            new_line_cursor += 1
        elif line.startswith("-"):
            content = line[1:]
            current_hunk.lines.append(
                DiffLine("del", old_line_cursor, None, content)
            )
            old_line_cursor += 1
        elif line.startswith(" ") or line == "":
            content = line[1:] if line.startswith(" ") else ""
            current_hunk.lines.append(
                DiffLine("context", old_line_cursor, new_line_cursor, content)
            )
            old_line_cursor += 1
            new_line_cursor += 1
        elif line == "" and index == len(lines) - 1:
            pass
        else:
            current_hunk.lines.append(
                DiffLine("context", old_line_cursor, new_line_cursor, line)
            )
            old_line_cursor += 1
            new_line_cursor += 1
            diagnostics.append(f"line {index + 1}: unexpected hunk line prefix")
        index += 1
    finish_file()
    return DiffParseResult(files=files, diagnostics=diagnostics)
