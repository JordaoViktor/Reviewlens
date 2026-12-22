from __future__ import annotations

import json
from pathlib import Path

import pytest

from reviewlens.config import Settings
from reviewlens.mlops.dataset import (
    dataset_digest,
    label_needs_extra_review,
    load_dataset,
)
from reviewlens.mlops.drift import compute_drift, feature_means
from reviewlens.mlops.features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    extract_features,
    features_vector,
    validate_feature_vector,
)
from reviewlens.mlops.inference import predict_needs_extra_review
from reviewlens.mlops.registry import load_registry, promote_model, rollback_model
from reviewlens.mlops.training import train_model

DATASET_PATH = Path(__file__).resolve().parents[4] / "mlops" / "datasets" / "needs-review-v1.json"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        demo_mode=True,
        database_url="postgresql+psycopg://localhost:5432/reviewlens_test",
        scanner_scratch_dir=str(tmp_path / "scratch"),
        artifact_dir=str(tmp_path / "artifacts"),
        llm_provider="fake",
        ml_registry_path=str(tmp_path / "mlops" / "registry.json"),
        ml_model_path=str(tmp_path / "mlops" / "active.json"),
        mlflow_tracking_uri="",
    )


def test_feature_extraction_is_bounded_and_label_free() -> None:
    diffs = [
        {
            "new_path": "app/service.py",
            "old_path": "app/service.py",
            "status": "modified",
            "language": "python",
            "additions": 12,
            "deletions": 3,
            "hunks": [{}, {}],
        },
        {
            "new_path": "tests/test_service.py",
            "old_path": "tests/test_service.py",
            "status": "modified",
            "language": "python",
            "additions": 4,
            "deletions": 0,
            "hunks": [{}],
        },
        {
            "new_path": "config/app.yaml",
            "old_path": "config/app.yaml",
            "status": "modified",
            "language": "other",
            "additions": 1,
            "deletions": 1,
            "hunks": [{}],
        },
    ]
    findings = [
        {"severity": "high", "category": "security"},
        {"severity": "medium", "category": "reliability"},
    ]
    features = extract_features(
        diffs=diffs, findings=findings, scanner_statuses={"semgrep": "unavailable", "ruff": "completed"}
    )
    assert set(features) == set(FEATURE_NAMES)
    assert features["changed_files"] == 3
    assert features["additions"] == 17
    assert features["deletions"] == 4
    assert features["touched_tests"] == 1
    assert features["touched_config"] == 1
    assert features["findings_high_critical"] == 1
    assert features["findings_security"] == 1
    assert features["scanners_unavailable"] == 1
    assert features_vector(features) == [features[name] for name in FEATURE_NAMES]
    validate_feature_vector(features)
    with pytest.raises(ValueError):
        validate_feature_vector(dict.fromkeys(FEATURE_NAMES[:3], 0.0))


def test_label_rubric_and_committed_dataset_provenance() -> None:
    assert label_needs_extra_review([{"severity": "high"}]) is True
    assert label_needs_extra_review([{"severity": "medium"}, {"severity": "medium"}]) is False
    assert (
        label_needs_extra_review(
            [{"severity": "medium"}, {"severity": "medium"}, {"severity": "medium"}]
        )
        is True
    )
    dataset = load_dataset(DATASET_PATH)
    assert dataset["feature_schema_version"] == FEATURE_SCHEMA_VERSION
    assert dataset["label_rubric_version"] == "needs-review-label-v1"
    rows = dataset["rows"]
    assert len(rows) == 19
    assert sum(row["label"] for row in rows) == 7
    train_groups = {row["group"] for row in rows if row["split"] == "dev"}
    test_groups = {row["group"] for row in rows if row["split"] == "heldout"}
    assert train_groups and test_groups and not (train_groups & test_groups)
    for row in rows:
        assert set(row["features"]) == set(FEATURE_NAMES)
        assert "label" not in row["features"]
    assert dataset_digest(rows, version=dataset["dataset_version"], schema=FEATURE_SCHEMA_VERSION) == dataset[
        "dataset_digest"
    ]


@pytest.mark.asyncio
async def test_training_reproducible_mlflow_and_manual_promotion_rollback(tmp_path: Path) -> None:
    mlflow = pytest.importorskip("mlflow")
    settings = _settings(tmp_path)
    first = train_model(settings, dataset_path=DATASET_PATH, seed=42, log_mlflow=True)
    assert first["status"] == "candidate"
    assert first["mlflow"]["status"] == "ok", first["mlflow"]
    assert first["improvement_over_dummy_f1"] > 0
    assert first["metrics"]["f1"] > first["dummy_metrics"]["f1"]
    client = mlflow.tracking.MlflowClient(tracking_uri=first["mlflow"]["tracking_uri"])
    run = client.get_run(first["mlflow"]["run_id"])
    assert run.data.metrics["test_f1"] == first["metrics"]["f1"]
    artifacts = [item.path for item in client.list_artifacts(first["mlflow"]["run_id"])]
    assert any(path.endswith(".json") for path in artifacts)

    model_one = json.loads(Path(first["model_path"]).read_text(encoding="utf-8"))
    repeat = train_model(settings, dataset_path=DATASET_PATH, seed=42, log_mlflow=False)
    model_repeat = json.loads(Path(repeat["model_path"]).read_text(encoding="utf-8"))
    assert model_one["coefficients"] == model_repeat["coefficients"]
    assert model_one["intercept"] == model_repeat["intercept"]
    assert first["metrics"] == repeat["metrics"]

    second = train_model(settings, dataset_path=DATASET_PATH, seed=7, log_mlflow=False)
    registry = load_registry(settings.ml_registry_path)
    assert registry["active"] is None
    assert len(registry["runs"]) == 2

    promoted = promote_model(settings.ml_registry_path, settings.ml_model_path, first["model_version"])
    assert promoted["active"]["model_version"] == first["model_version"]
    assert Path(settings.ml_model_path).exists()
    promoted_two = promote_model(settings.ml_registry_path, settings.ml_model_path, second["model_version"])
    assert promoted_two["active"]["model_version"] == second["model_version"]
    assert promoted_two["previous"]["model_version"] == first["model_version"]

    rolled_back = rollback_model(settings.ml_registry_path, settings.ml_model_path)
    assert rolled_back["active"]["model_version"] == first["model_version"]
    assert rolled_back["previous"]["model_version"] == second["model_version"]
    active_payload = json.loads(Path(settings.ml_model_path).read_text(encoding="utf-8"))
    assert active_payload["model_version"] == first["model_version"]


def test_advisory_inference_bounds_and_fallback(tmp_path: Path) -> None:
    dataset = load_dataset(DATASET_PATH)
    features = dataset["rows"][0]["features"]
    missing = predict_needs_extra_review(features, model_path=tmp_path / "missing.json")
    assert missing["status"] == "unavailable"
    assert missing["advisory"] is True

    broken = tmp_path / "broken.json"
    broken.write_text("{not-json", encoding="utf-8")
    assert predict_needs_extra_review(features, model_path=broken)["status"] == "unavailable"

    wrong_schema = tmp_path / "wrong.json"
    wrong_schema.write_text(
        json.dumps({"feature_schema_version": "old", "feature_names": list(FEATURE_NAMES)}),
        encoding="utf-8",
    )
    assert predict_needs_extra_review(features, model_path=wrong_schema)["status"] == "unavailable"


def test_trained_model_inference_and_mean_shift_drift(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    trained = train_model(settings, dataset_path=DATASET_PATH, seed=42, log_mlflow=False)
    promote_model(settings.ml_registry_path, settings.ml_model_path, trained["model_version"])
    dataset = load_dataset(DATASET_PATH)
    row = next(item for item in dataset["rows"] if item["label"] == 1)
    prediction = predict_needs_extra_review(row["features"], model_path=settings.ml_model_path)
    assert prediction["status"] == "ok"
    assert prediction["advisory"] is True
    assert 0.0 <= prediction["score"] <= 1.0
    assert prediction["label"] in {True, False}

    reference = feature_means(dataset["rows"])
    stable = compute_drift(reference, dataset["rows"])
    assert stable["drift_detected"] is False
    shifted_rows = [
        {"features": {name: value * 10.0 + 100.0 for name, value in row["features"].items()}}
        for row in dataset["rows"]
    ]
    drifted = compute_drift(reference, shifted_rows)
    assert drifted["drift_detected"] is True
    assert drifted["drifted_count"] >= 3
    assert drifted["advisory"] is True
