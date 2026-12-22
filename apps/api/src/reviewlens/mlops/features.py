from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

FEATURE_SCHEMA_VERSION = "needs-review-features-v1"
LABEL_RUBRIC_VERSION = "needs-review-label-v1"

FEATURE_NAMES: tuple[str, ...] = (
    "changed_files",
    "additions",
    "deletions",
    "total_changed_lines",
    "hunks",
    "max_file_changes",
    "changed_py",
    "changed_js",
    "changed_ts",
    "changed_go",
    "changed_other",
    "touched_tests",
    "touched_config",
    "renames",
    "deleted_files",
    "findings_total",
    "findings_high_critical",
    "findings_medium",
    "findings_security",
    "findings_reliability",
    "findings_quality",
    "findings_performance",
    "findings_testing",
    "scanners_unavailable",
    "scanners_timeout",
    "scanners_failed",
)

_TEST_MARKERS = ("test_", "_test.", ".test.", ".spec.", "/tests/", "tests/")
_CONFIG_EXTENSIONS = {
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".ini",
    ".cfg",
    ".env",
    ".mod",
    ".sum",
}
_CONFIG_NAMES = {"dockerfile", "makefile", ".env", ".gitignore", "pyproject.toml", "package.json"}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _is_test_path(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in _TEST_MARKERS)


def _is_config_path(path: str) -> bool:
    pure = PurePosixPath(path.lower())
    return pure.suffix in _CONFIG_EXTENSIONS or pure.name in _CONFIG_NAMES


def extract_features(
    *,
    diffs: Sequence[Any],
    findings: Sequence[Any],
    scanner_statuses: Mapping[str, str],
) -> dict[str, float]:
    """Extract bounded deterministic pre-review features (no AI, no label fields)."""
    features: dict[str, float] = dict.fromkeys(FEATURE_NAMES, 0.0)
    for diff in diffs:
        new_path = str(_get(diff, "new_path", None) or _get(diff, "path", "") or "")
        old_path = str(_get(diff, "old_path", None) or "")
        path = new_path or old_path
        status = str(_get(diff, "status", "modified") or "modified")
        additions = int(_get(diff, "additions", 0) or 0)
        deletions = int(_get(diff, "deletions", 0) or 0)
        hunks = len(list(_get(diff, "hunks", []) or []))
        features["changed_files"] += 1
        features["additions"] += additions
        features["deletions"] += deletions
        features["hunks"] += hunks
        features["max_file_changes"] = max(
            features["max_file_changes"], float(additions + deletions)
        )
        language = str(_get(diff, "language", "other") or "other").lower()
        if language == "python" or path.endswith(".py"):
            features["changed_py"] += 1
        elif language == "javascript" or path.endswith((".js", ".jsx")):
            features["changed_js"] += 1
        elif language == "typescript" or path.endswith((".ts", ".tsx")):
            features["changed_ts"] += 1
        elif language == "go" or path.endswith(".go"):
            features["changed_go"] += 1
        else:
            features["changed_other"] += 1
        if _is_test_path(path):
            features["touched_tests"] = 1.0
        if _is_config_path(path):
            features["touched_config"] = 1.0
        if status == "renamed" or (old_path and new_path and old_path != new_path):
            features["renames"] += 1
        if status == "deleted":
            features["deleted_files"] += 1

    features["total_changed_lines"] = features["additions"] + features["deletions"]
    for finding in findings:
        severity = str(_get(finding, "severity", "") or "").lower()
        category = str(_get(finding, "category", "") or "").lower()
        features["findings_total"] += 1
        if severity in {"critical", "high"}:
            features["findings_high_critical"] += 1
        elif severity == "medium":
            features["findings_medium"] += 1
        if category in {
            "security",
            "reliability",
            "quality",
            "performance",
            "testing",
        }:
            features[f"findings_{category}"] += 1
    for status in scanner_statuses.values():
        if status == "unavailable":
            features["scanners_unavailable"] += 1
        elif status == "timeout":
            features["scanners_timeout"] += 1
        elif status in {"failed", "error"}:
            features["scanners_failed"] += 1
    return {name: float(features.get(name, 0.0)) for name in FEATURE_NAMES}


def features_vector(features: Mapping[str, Any]) -> list[float]:
    return [float(features.get(name, 0.0) or 0.0) for name in FEATURE_NAMES]


def validate_feature_vector(features: Mapping[str, Any]) -> list[float]:
    missing = [name for name in FEATURE_NAMES if name not in features]
    if missing:
        raise ValueError(f"missing features: {','.join(missing[:5])}")
    vector = features_vector(features)
    if any(value < -1_000_000 or value > 1_000_000 or value != value for value in vector):
        raise ValueError("feature values out of bounds")
    return vector
