from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from reviewlens.mlops.features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION, validate_feature_vector


def unavailable(reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "reason": reason,
        "advisory": True,
        "label_name": "unknown",
        "score": None,
        "label": None,
    }


def predict_needs_extra_review(
    features: Mapping[str, Any], *, model_path: str | Path
) -> dict[str, Any]:
    """Bounded advisory inference using only stdlib; never raises or affects the gate."""
    try:
        path = Path(model_path)
        if not path.exists():
            return unavailable("model_unavailable")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return unavailable("model_invalid")
        if payload.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
            return unavailable("feature_schema_mismatch")
        if list(payload.get("feature_names", [])) != list(FEATURE_NAMES):
            return unavailable("feature_order_mismatch")
        vector = validate_feature_vector(features)
        means = [float(value) for value in payload["scaler_mean"]]
        scales = [float(value) if float(value) != 0.0 else 1.0 for value in payload["scaler_scale"]]
        coefficients = [float(value) for value in payload["coefficients"]]
        if not (len(means) == len(scales) == len(coefficients) == len(vector)):
            return unavailable("model_shape_mismatch")
        logit = float(payload["intercept"])
        for value, mean, scale, coefficient in zip(vector, means, scales, coefficients, strict=True):
            logit += coefficient * ((value - mean) / scale)
        clipped = max(-30.0, min(30.0, logit))
        probability = 1.0 / (1.0 + math.exp(-clipped))
        threshold = float(payload.get("threshold", 0.5))
        positive = probability >= threshold
        return {
            "status": "ok",
            "advisory": True,
            "model_version": str(payload.get("model_version", ""))[:120],
            "dataset_digest": str(payload.get("dataset_digest", ""))[:64],
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "threshold": threshold,
            "score": round(probability, 6),
            "label": positive,
            "label_name": "needs_extra_review" if positive else "routine_review",
            "note": "Advisory triage hint only; never a merge/approve decision.",
        }
    except Exception as exc:
        return unavailable(f"inference_error:{type(exc).__name__}")
