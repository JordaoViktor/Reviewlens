from __future__ import annotations

import pytest

from reviewlens.review.diffgen import generate_unified_diff
from reviewlens.review.diffparse import (
    PathSecurityError,
    detect_language,
    normalize_repo_path,
    parse_unified_diff,
)

SAMPLE_DIFF = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,4 +1,5 @@
 import os
-old_value = 1
+new_value = 2
+second_added = 3
 def run():
     return new_value
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+print("hello")
+print("world")
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-first = 1
-second = 2
diff --git a/old_name.py b/new_name.py
similarity index 90%
rename from old_name.py
rename to new_name.py
--- a/old_name.py
+++ b/new_name.py
@@ -1 +1 @@
-value = 1
+value = 10
diff --git a/image.png b/image.png
Binary files a/image.png and b/image.png differ
"""


def test_parse_unified_diff_files_and_mappings() -> None:
    result = parse_unified_diff(SAMPLE_DIFF)
    assert len(result.files) == 5
    by_path = {f.path: f for f in result.files}

    app = by_path["app.py"]
    assert app.status == "modified"
    assert app.additions == 2
    assert app.deletions == 1
    assert app.added_new_lines() == {2, 3}
    assert app.deleted_old_lines() == {2}
    assert app.new_lines_in_diff() == {1, 2, 3, 4, 5}
    assert app.is_anchorable("RIGHT", 2)
    assert not app.is_anchorable("RIGHT", 1)
    assert app.is_anchorable("LEFT", 2)
    assert not app.is_anchorable("LEFT", 1)
    lines = {line.new_line: line.content for line in app.hunks[0].lines if line.new_line}
    assert lines[2] == "new_value = 2"
    assert lines[4] == " def run():".lstrip(" ")

    new_file = by_path["new.py"]
    assert new_file.status == "added"
    assert new_file.old_path is None
    assert new_file.new_path == "new.py"
    assert new_file.added_new_lines() == {1, 2}

    deleted = by_path["old.py"]
    assert deleted.status == "deleted"
    assert deleted.new_path is None
    assert deleted.deleted_old_lines() == {1, 2}

    renamed = by_path["new_name.py"]
    assert renamed.status == "renamed"
    assert renamed.old_path == "old_name.py"
    assert renamed.new_path == "new_name.py"
    assert renamed.added_new_lines() == {1}

    binary = by_path["image.png"]
    assert binary.status == "binary"
    assert binary.is_binary


def test_diff_metadata_and_detail_are_serializable() -> None:
    result = parse_unified_diff(SAMPLE_DIFF)
    app = result.files[0]
    metadata = app.to_metadata()
    assert metadata["path"] == "app.py"
    assert metadata["language"] == "python"
    detail = app.to_detail()
    assert detail["hunk_details"][0]["old_start"] == 1
    assert detail["hunk_details"][0]["new_start"] == 1
    assert len(detail["hunk_details"][0]["lines"]) == 6


def test_path_normalization_and_traversal_rejection() -> None:
    assert normalize_repo_path("./src//app.py") == "src/app.py"
    for bad in ["../secret.py", "/etc/passwd", "a/../../b.py", "a\\b.py", "bad\x00.py", ""]:
        with pytest.raises(PathSecurityError):
            normalize_repo_path(bad)
    with pytest.raises(PathSecurityError):
        parse_unified_diff(
            "diff --git a/../evil.py b/../evil.py\n--- a/../evil.py\n+++ b/../evil.py\n"
            "@@ -1 +1 @@\n-x\n+y\n"
        )


def test_generate_diff_roundtrip_add_modify_delete() -> None:
    base = {"a.py": "x = 1\ny = 2\n", "gone.py": "z = 3\n"}
    head = {"a.py": "x = 1\ny = 4\nextra = 5\n", "added.py": "print(1)\n"}
    diff = generate_unified_diff(base, head)
    parsed = parse_unified_diff(diff)
    status_by_path = {f.path: f.status for f in parsed.files}
    assert status_by_path == {"a.py": "modified", "added.py": "added", "gone.py": "deleted"}
    by_path = {f.path: f for f in parsed.files}
    assert by_path["a.py"].added_new_lines() == {2, 3}
    assert by_path["gone.py"].deleted_old_lines() == {1}


def test_no_newline_marker_and_malformed_line_are_tolerated() -> None:
    diff = (
        "diff --git a/a.py b/a.py\n"
        "--- a/a.py\n"
        "+++ b/a.py\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "\\ No newline at end of file\n"
        "+new\n"
    )
    parsed = parse_unified_diff(diff)
    assert parsed.files[0].added_new_lines() == {1}
    assert parsed.diagnostics == []


def test_language_detection() -> None:
    assert detect_language("a.py") == "python"
    assert detect_language("a.js") == "javascript"
    assert detect_language("a.tsx") == "typescript"
    assert detect_language("README.md") == "other"
