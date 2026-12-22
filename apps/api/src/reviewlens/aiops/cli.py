from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from reviewlens.aiops.evaluation import evaluate_aiops
from reviewlens.config import get_settings
from reviewlens.evaluation.runner import resolve_evals_root


async def _evaluate(args: argparse.Namespace) -> int:
    settings = get_settings()
    root = resolve_evals_root()
    dataset = Path(args.dataset) if args.dataset else root / "aiops" / "incidents-v1.json"
    results_dir = Path(args.results_dir) if args.results_dir else root / "results"
    report = await evaluate_aiops(settings, dataset_path=dataset, results_dir=results_dir)
    print(
        json.dumps(
            {
                "dataset_version": report["dataset_version"],
                "deterministic_baseline": report["deterministic_baseline"]["summary"],
                "baseline_plus_fake_ai": report["baseline_plus_fake_ai"]["summary"],
                "baseline_plus_unsupported_ai": report["baseline_plus_unsupported_ai"]["summary"],
                "comparison": report["comparison"],
                "invariants": report["invariants"],
                "report_path": report.get("report_path"),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report["invariants"]["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ReviewLens AIOps evaluation CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    eval_parser = sub.add_parser("evaluate", help="Evaluate AIOps replay incidents")
    eval_parser.add_argument("--dataset", default="")
    eval_parser.add_argument("--results-dir", default="")
    args = parser.parse_args(argv)
    if args.command == "evaluate":
        return asyncio.run(_evaluate(args))
    return 1


if __name__ == "__main__":
    sys.exit(main())
