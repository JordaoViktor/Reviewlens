from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reviewlens.config import Settings
from reviewlens.mlops.dataset import load_dataset
from reviewlens.mlops.features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION, features_vector
from reviewlens.mlops.registry import register_candidate
from reviewlens.mlops.tracking import log_training_run

MODEL_FAMILY = "logistic_regression"
MODEL_VERSION_PREFIX = "needs-review-logreg"


def _metric_block(y_true: list[int], y_pred: list[int], y_score: list[float] | None) -> dict[str, Any]:
    from sklearn.metrics import (
        accuracy_score,
        confusion_matrix,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    positives = sum(y_true)
    metrics: dict[str, Any] = {
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "support": len(y_true),
        "predicted_positives": int(sum(y_pred)),
        "actual_positives": int(positives),
        "confusion_matrix": confusion_matrix(y_true, y_pred, labels=[0, 1]).tolist(),
    }
    if y_score is not None and len(set(y_true)) == 2:
        metrics["roc_auc"] = round(float(roc_auc_score(y_true, y_score)), 4)
    else:
        metrics["roc_auc"] = None
    return metrics


def _split_rows(dataset: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = list(dataset["rows"])
    train = [row for row in rows if row.get("split") == "dev"]
    test = [row for row in rows if row.get("split") == "heldout"]
    if not train or not test:
        unique_groups = sorted({str(row.get("group", row["case_id"])) for row in rows})
        if len(unique_groups) < 2:
            raise ValueError("dataset needs at least two groups for leak-free split")
        boundary = max(1, len(unique_groups) // 2)
        train_groups = set(unique_groups[:boundary])
        train = [row for row in rows if str(row.get("group", row["case_id"])) in train_groups]
        test = [row for row in rows if str(row.get("group", row["case_id"])) not in train_groups]
    return train, test


def train_model(
    settings: Settings,
    *,
    dataset_path: str | Path,
    seed: int = 42,
    log_mlflow: bool = True,
) -> dict[str, Any]:
    from sklearn.dummy import DummyClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    dataset = load_dataset(Path(dataset_path))
    rows = list(dataset["rows"])
    dataset_version = str(dataset["dataset_version"])
    dataset_digest = str(dataset["dataset_digest"])
    schema_version = str(dataset.get("feature_schema_version", FEATURE_SCHEMA_VERSION))
    train_rows, test_rows = _split_rows(dataset)
    train_groups = {str(row.get("group", row["case_id"])) for row in train_rows}
    test_groups = {str(row.get("group", row["case_id"])) for row in test_rows}
    group_overlap = sorted(train_groups & test_groups)
    labels_binary = all(int(row["label"]) in {0, 1} for row in rows)
    schema_matches = schema_version == FEATURE_SCHEMA_VERSION and all(
        set(FEATURE_NAMES).issubset(set(row.get("features", {}))) for row in rows
    )
    if group_overlap:
        raise ValueError(f"group leakage detected: {group_overlap[:3]}")

    x_train = [features_vector(row["features"]) for row in train_rows]
    y_train = [int(row["label"]) for row in train_rows]
    x_test = [features_vector(row["features"]) for row in test_rows]
    y_test = [int(row["label"]) for row in test_rows]

    model = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "classifier",
                LogisticRegression(
                    class_weight="balanced",
                    max_iter=1000,
                    random_state=seed,
                    solver="lbfgs",
                ),
            ),
        ]
    )
    dummy = DummyClassifier(strategy="most_frequent", random_state=seed)
    model.fit(x_train, y_train)
    dummy.fit(x_train, y_train)
    test_pred = [int(value) for value in model.predict(x_test)]
    test_score = [float(value) for value in model.predict_proba(x_test)[:, 1]]
    dummy_pred = [int(value) for value in dummy.predict(x_test)]
    metrics = _metric_block(y_test, test_pred, test_score)
    dummy_metrics = _metric_block(y_test, dummy_pred, None)
    train_metrics = _metric_block(
        y_train,
        [int(value) for value in model.predict(x_train)],
        [float(value) for value in model.predict_proba(x_train)[:, 1]],
    )
    classifier = model.named_steps["classifier"]
    scaler = model.named_steps["scaler"]
    coefficients = [float(value) for value in classifier.coef_[0]]
    intercept = float(classifier.intercept_[0])
    numeric_values = [*coefficients, intercept] + [
        float(value)
        for key, value in metrics.items()
        if key != "confusion_matrix" and isinstance(value, (int, float))
    ]
    finite = all(math.isfinite(value) for value in numeric_values)
    invariants = {
        "labels_binary": labels_binary,
        "group_split_disjoint": not group_overlap,
        "feature_schema_matches": schema_matches,
        "finite_values": finite,
        "train_rows": len(train_rows),
        "test_rows": len(test_rows),
        "positive_rate_train": round(
            sum(y_train) / max(1, len(y_train)), 4
        ),
        "positive_rate_test": round(sum(y_test) / max(1, len(y_test)), 4),
    }
    tests_passed = bool(
        labels_binary and not group_overlap and schema_matches and len(train_rows) > 0 and len(test_rows) > 0
    )
    model_version = f"{MODEL_VERSION_PREFIX}-{dataset_digest[:8]}-s{seed}"
    model_payload = {
        "model_family": MODEL_FAMILY,
        "model_version": model_version,
        "feature_schema_version": schema_version,
        "feature_names": list(FEATURE_NAMES),
        "coefficients": coefficients,
        "intercept": intercept,
        "scaler_mean": [float(value) for value in scaler.mean_],
        "scaler_scale": [float(value) for value in scaler.scale_],
        "threshold": 0.5,
        "dataset_version": dataset_version,
        "dataset_digest": dataset_digest,
        "seed": seed,
        "advisory_only": True,
    }
    registry_path = Path(settings.ml_registry_path)
    base_dir = registry_path.parent
    model_path = base_dir / "models" / f"{model_version}.json"
    report_path = base_dir / "reports" / f"{model_version}.json"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    model_path.write_text(json.dumps(model_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = {
        "model_version": model_version,
        "model_family": MODEL_FAMILY,
        "model_type": "StandardScaler + LogisticRegression(class_weight=balanced)",
        "dummy_baseline": "DummyClassifier(strategy=most_frequent)",
        "seed": seed,
        "dataset_version": dataset_version,
        "dataset_digest": dataset_digest,
        "feature_schema_version": schema_version,
        "label_rubric_version": dataset.get("label_rubric_version"),
        "label_definition": dataset.get("label_definition"),
        "train_rows": len(train_rows),
        "test_rows": len(test_rows),
        "positive_rate_train": invariants["positive_rate_train"],
        "positive_rate_test": invariants["positive_rate_test"],
        "metrics": metrics,
        "dummy_metrics": dummy_metrics,
        "train_metrics": train_metrics,
        "improvement_over_dummy_f1": round(
            float(metrics["f1"]) - float(dummy_metrics["f1"]), 4
        ),
        "feature_names": list(FEATURE_NAMES),
        "coefficients": dict(zip(FEATURE_NAMES, coefficients, strict=True)),
        "intercept": intercept,
        "invariants": invariants,
        "tests_passed": tests_passed,
        "advisory_only": True,
        "cost_basis": "local offline training; no paid tracking or model APIs",
        "created_at": datetime.now(UTC).isoformat(),
        "limitations": [
            "Small synthetic/curated dataset; not representative of production repositories.",
            "Label is a curated rubric proxy, not a human production outcome.",
            "Model output is advisory triage only; never auto-approves, merges or rewrites code.",
        ],
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tracking = {"status": "disabled"}
    if log_mlflow:
        tracking = log_training_run(
            settings,
            run_name=model_version,
            params={
                "dataset_digest": dataset_digest,
                "dataset_version": dataset_version,
                "feature_schema_version": schema_version,
                "seed": seed,
                "model_family": MODEL_FAMILY,
                "class_weight": "balanced",
            },
            metrics={
                **{f"test_{k}": float(v) for k, v in metrics.items() if isinstance(v, (int, float))},
                **{
                    f"dummy_{k}": float(v)
                    for k, v in dummy_metrics.items()
                    if isinstance(v, (int, float))
                },
            },
            artifacts=[model_path, report_path],
        )
    entry = {
        "model_version": model_version,
        "model_family": MODEL_FAMILY,
        "model_path": str(model_path),
        "report_path": str(report_path),
        "dataset_version": dataset_version,
        "dataset_digest": dataset_digest,
        "feature_schema_version": schema_version,
        "seed": seed,
        "metrics": metrics,
        "dummy_metrics": dummy_metrics,
        "tests_passed": tests_passed,
        "status": "candidate" if tests_passed else "rejected",
        "advisory_only": True,
        "mlflow": tracking,
        "created_at": report["created_at"],
    }
    register_candidate(
        registry_path,
        entry,
        history_action="candidate_registered" if tests_passed else "candidate_rejected",
    )
    report["mlflow"] = tracking
    report["status"] = entry["status"]
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "model_version": model_version,
        "model_path": str(model_path),
        "report_path": str(report_path),
        "status": entry["status"],
        "metrics": metrics,
        "dummy_metrics": dummy_metrics,
        "improvement_over_dummy_f1": report["improvement_over_dummy_f1"],
        "invariants": invariants,
        "mlflow": tracking,
        "advisory_only": True,
    }
