from __future__ import annotations

import difflib


def generate_unified_diff(
    base_files: dict[str, str],
    head_files: dict[str, str],
    *,
    renames: dict[str, str] | None = None,
    include_git_header: bool = True,
) -> str:
    """Create deterministic unified diff text for fixtures and tests.

    The output is compatible with `parse_unified_diff` and covers additions,
    modifications, deletions and optional rename metadata.
    """
    rename_map = renames or {}
    renamed_targets = set(rename_map.values())
    chunks: list[str] = []
    for path in sorted(set(base_files) | set(head_files)):
        if path in renamed_targets:
            continue
        old = base_files.get(path)
        new = head_files.get(path)
        old_path = path
        new_path = path
        extra: list[str] = []
        if path in rename_map:
            new_path = rename_map[path]
            new = head_files.get(new_path)
            extra = [
                "similarity index 90%",
                f"rename from {path}",
                f"rename to {new_path}",
            ]
        if old == new:
            continue
        if include_git_header:
            chunks.append(f"diff --git a/{old_path} b/{new_path}")
        if old is None:
            chunks.append("new file mode 100644")
            fromfile = "/dev/null"
        elif new is None:
            chunks.append("deleted file mode 100644")
            tofile = "/dev/null"
            fromfile = f"a/{old_path}"
        else:
            fromfile = f"a/{old_path}"
            tofile = f"b/{new_path}"
        if old is None:
            tofile = f"b/{new_path}"
        if new is None:
            fromfile = f"a/{old_path}"
        chunks.extend(extra)
        old_lines = (old or "").splitlines()
        new_lines = (new or "").splitlines()
        diff_lines = list(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=fromfile,
                tofile=tofile,
                lineterm="",
                n=3,
            )
        )
        if not diff_lines:
            continue
        chunks.extend(diff_lines)
    return "\n".join(chunks) + ("\n" if chunks else "")
