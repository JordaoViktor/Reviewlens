"""Print a concise summary of the latest evaluation report artifacts."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    results = Path(__file__).resolve().parents[1] / "results"
    if not results.exists() or not list(results.glob("eval-*.json")):
        print("No evaluation reports found. Run `make eval-fake` first.")
        return 1
    latest = max(results.glob("eval-*.json"), key=lambda path: path.stat().st_mtime)
    report = json.loads(latest.read_text(encoding="utf-8"))
    print(f"Report: {latest}")
    print(f"Dataset: {report['dataset_version']} digest={report['fixture_set_digest'][:12]}")
    print(f"Model: {report['model']['provider']} ({report['model']['name']}) available={report['model']['available']}")
    for key in ("static_only", "static_plus_ai"):
        metrics = report.get(key)
        if not isinstance(metrics, dict) or metrics.get("skipped"):
            print(f"{key}: skipped ({metrics.get('reason') if isinstance(metrics, dict) else 'n/a'})")
            continue
        summary = metrics["summary"]
        print(
            f"{key}: TP={summary['tp']} FP={summary['fp']} FN={summary['fn']} "
            f"precision={summary['precision']} recall={summary['recall']} f1={summary['f1']} "
            f"anchor_rate={summary['correct_anchor_rate']} p50={metrics['latency_ms']['p50']}ms"
        )
    if report.get("comparison"):
        print(f"comparison: {json.dumps(report['comparison'], sort_keys=True)}")
    invariants = report.get("invariants", {})
    print(f"invariants: passed={invariants.get('passed')} failures={invariants.get('failures')}")
    return 0 if invariants.get("passed") else 1


if __name__ == "__main__":
    sys.exit(main())
