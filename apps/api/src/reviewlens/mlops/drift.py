from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from reviewlens.mlops.features import FEATURE_NAMES


def feature_means(rows: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    means: dict[str, float] = {}
    for name in FEATURE_NAMES:
        values = []
        for row in rows:
            features = row.get("features", row)
            if isinstance(features, Mapping):
                values.append(float(features.get(name, 0.0) or 0.0))
        means[name] = round(sum(values) / max(1, len(values)), 6) if values else 0.0
    return means


def compute_drift(
    reference_means: Mapping[str, float],
    current_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Explainable local mean-shift drift check; advisory only, no auto-retrain."""
    current_means = feature_means(current_rows)
    features: dict[str, Any] = {}
    drifted: list[str] = []
    for name in FEATURE_NAMES:
        reference = float(reference_means.get(name, 0.0) or 0.0)
        current = float(current_means.get(name, 0.0) or 0.0)
        shift = round(current - reference, 6)
        tolerance = max(0.5, abs(reference) * 0.25)
        is_drifted = abs(shift) > tolerance
        if is_drifted:
            drifted.append(name)
        features[name] = {
            "reference_mean": round(reference, 6),
            "current_mean": round(current, 6),
            "mean_shift": shift,
            "tolerance": round(tolerance, 6),
            "drifted": is_drifted,
        }
    return {
        "status": "ok",
        "method": "mean_shift",
        "threshold_rule": "abs(mean_shift) > max(0.5, 0.25 * abs(reference_mean))",
        "drift_detected": bool(drifted),
        "drifted_features": drifted,
        "drifted_count": len(drifted),
        "features": features,
        "advisory": True,
        "note": "Local monitoring signal only; rollback/retraining requires explicit human action.",
    }
