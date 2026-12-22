from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reviewlens.config import Settings
from reviewlens.mlops.features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    LABEL_RUBRIC_VERSION,
    extract_features,
)
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.gate import default_policy
from reviewlens.review.snapshot import build_snapshot
from reviewlens.scanners.runner import run_scanners

DATASET_VERSION = "needs-review-v1"
LABEL_DEFINITION = (
    "needs_extra_review=true when any authored label is critical/high OR at least 3 labels are "
    "medium/high/critical; false otherwise. Advisory triage target only."
)


def label_needs_extra_review(labels: list[dict[str, Any]]) -> bool:
    if any(str(item.get("severity", "")).lower() in {"critical", "high"} for item in labels):
        return True
    return sum(
        1
        for item in labels
        if str(item.get("severity", "")).lower() in {"critical", "high", "medium"}
    ) >= 3


def dataset_digest(rows: list[dict[str, Any]], *, version: str, schema: str) -> str:
    digest = hashlib.sha256()
    digest.update(version.encode())
    digest.update(b"\0")
    digest.update(schema.encode())
    for row in sorted(rows, key=lambda item: str(item["case_id"])):
        canonical = {
            "case_id": row["case_id"],
            "split": row["split"],
            "group": row["group"],
            "features": {name: row["features"].get(name, 0.0) for name in FEATURE_NAMES},
            "label": row["label"],
        }
        digest.update(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode())
        digest.update(b"\0")
    return digest.hexdigest()


def resolve_evals_root(explicit: Path | None = None) -> Path:
    from reviewlens.evaluation.runner import resolve_evals_root as _resolve

    return _resolve(explicit)


async def build_dataset(
    settings: Settings,
    *,
    dataset_version: str = "v2",
    version: str = DATASET_VERSION,
    evals_root: Path | None = None,
) -> dict[str, Any]:
    root = resolve_evals_root(evals_root)
    fixtures = root / "fixtures" / dataset_version / "cases"
    labels_root = root / "labels" / dataset_version
    if not fixtures.exists():
        raise FileNotFoundError(f"fixture dataset not found: {fixtures}")
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="reviewlens-mlops-") as tmp:
        eval_settings = settings.model_copy(
            update={
                "scanner_scratch_dir": str(Path(tmp) / "scratch"),
                "artifact_dir": str(Path(tmp) / "artifacts"),
                "app_env": "test",
            }
        )
        policy = default_policy()
        for case_dir in sorted(p for p in fixtures.iterdir() if p.is_dir()):
            manifest = json.loads((case_dir / "manifest.json").read_text(encoding="utf-8"))
            head_files = {
                path: (case_dir / "head" / path).read_text(encoding="utf-8")
                for path in manifest.get("head_files", [])
            }
            base_files = {
                path: (case_dir / "base" / path).read_text(encoding="utf-8")
                for path in manifest.get("base_files", [])
            }
            diff_text = (case_dir / "diff.patch").read_text(encoding="utf-8")
            parsed = parse_unified_diff(diff_text)
            snapshot = build_snapshot(head_files, base_files)
            scan_result = await run_scanners(
                snapshot=snapshot,
                diffs=parsed.files,
                policy=policy,
                settings=eval_settings,
                workspace_id="mlops",
                run_id=f"mlops-{manifest['id']}",
            )
            label_path = labels_root / f"{manifest['id']}.json"
            labels = (
                json.loads(label_path.read_text(encoding="utf-8")).get("labels", [])
                if label_path.exists()
                else []
            )
            features = extract_features(
                diffs=parsed.files,
                findings=scan_result.findings,
                scanner_statuses={o.adapter: o.status for o in scan_result.outcomes},
            )
            rows.append(
                {
                    "case_id": str(manifest["id"]),
                    "group": str(manifest.get("repository_group") or manifest["id"]),
                    "split": str(manifest.get("split", "dev")),
                    "locale": str(manifest.get("locale", "en")),
                    "language": str(manifest.get("language", "other")),
                    "tags": list(manifest.get("tags", [])),
                    "features": features,
                    "label": int(label_needs_extra_review(labels)),
                    "label_rubric_version": LABEL_RUBRIC_VERSION,
                    "feature_schema_version": FEATURE_SCHEMA_VERSION,
                }
            )
    digest = dataset_digest(rows, version=version, schema=FEATURE_SCHEMA_VERSION)
    positives = sum(row["label"] for row in rows)
    return {
        "dataset_version": version,
        "source_dataset_version": dataset_version,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "label_rubric_version": LABEL_RUBRIC_VERSION,
        "label_definition": LABEL_DEFINITION,
        "dataset_digest": digest,
        "generated_at": datetime.now(UTC).isoformat(),
        "rows": rows,
        "summary": {
            "rows": len(rows),
            "positives": positives,
            "negatives": len(rows) - positives,
            "dev_rows": sum(1 for row in rows if row["split"] == "dev"),
            "heldout_rows": sum(1 for row in rows if row["split"] == "heldout"),
            "groups": len({row["group"] for row in rows}),
        },
    }


def write_dataset(payload: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_dataset(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise ValueError("invalid MLOps dataset file")
    return payload
