from __future__ import annotations

import statistics
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

# Explicit deterministic thresholds for known metric families; anomalies are never incidents.
METRIC_RULES: dict[str, dict[str, Any]] = {
    "service_up": {
        "category": "availability",
        "rule": "service_up_below_1",
        "direction": "below",
        "threshold": 1.0,
    },
    "queue_depth": {
        "category": "resource_saturation",
        "rule": "queue_depth_above_5",
        "direction": "above",
        "threshold": 5.0,
    },
    "queue_oldest_age": {
        "category": "resource_saturation",
        "rule": "oldest_age_above_60s",
        "direction": "above",
        "threshold": 60.0,
    },
    "error_ratio": {
        "category": "error_rate",
        "rule": "error_ratio_above_5pct",
        "direction": "above",
        "threshold": 0.05,
    },
    "llm_p95": {
        "category": "latency",
        "rule": "llm_p95_above_30s",
        "direction": "above",
        "threshold": 30.0,
    },
    "failed_outcomes": {
        "category": "error_rate",
        "rule": "failed_outcome_rate_above_0.1",
        "direction": "above",
        "threshold": 0.1,
    },
}


def _minute_buckets(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    buckets: dict[int, list[float]] = {}
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        try:
            timestamp = float(point[0])
            value = float(point[1])
        except (TypeError, ValueError):
            continue
        if value != value:  # NaN
            continue
        buckets.setdefault(int(timestamp // 60), []).append(value)
    return [(float(minute * 60), statistics.mean(values)) for minute, values in sorted(buckets.items())]


def detect_anomalies(
    evidence_id: str, metric: str, points: Sequence[Sequence[float]]
) -> list[dict[str, Any]]:
    buckets = _minute_buckets(points)
    if not buckets:
        return []
    values = [value for _ts, value in buckets]
    rule = METRIC_RULES.get(metric)
    median = statistics.median(values)
    deviations = [abs(value - median) for value in values]
    mad = statistics.median(deviations) if deviations else 0.0
    anomalies: list[dict[str, Any]] = []
    for bucket_ts, value in buckets:
        timestamp = datetime.fromtimestamp(bucket_ts, tz=UTC).isoformat()
        if rule is not None:
            threshold = float(rule["threshold"])
            is_anomaly = value < threshold if rule["direction"] == "below" else value > threshold
            if not is_anomaly:
                continue
            anomalies.append(
                {
                    "evidence_id": evidence_id,
                    "metric": metric,
                    "category": rule["category"],
                    "rule": rule["rule"],
                    "threshold": threshold,
                    "value": round(value, 6),
                    "bucket_start": timestamp,
                    "baseline_median": round(median, 6),
                    "baseline_mad": round(mad, 6),
                }
            )
        else:
            threshold = median + max(3.0 * 1.4826 * mad, abs(median) * 0.5, 0.5)
            if value <= threshold:
                continue
            anomalies.append(
                {
                    "evidence_id": evidence_id,
                    "metric": metric,
                    "category": "other",
                    "rule": "minute_baseline_median_mad",
                    "threshold": round(threshold, 6),
                    "value": round(value, 6),
                    "bucket_start": timestamp,
                    "baseline_median": round(median, 6),
                    "baseline_mad": round(mad, 6),
                }
            )
    return anomalies[:20]
