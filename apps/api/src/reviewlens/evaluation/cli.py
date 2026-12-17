from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select

from reviewlens.config import Settings, get_settings
from reviewlens.evaluation.runner import (
    DATASET_VERSION,
    evaluate_dataset,
    write_report,
)
from reviewlens.infrastructure import models
from reviewlens.infrastructure.db import Database

logger = logging.getLogger(__name__)


def _summary_text(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(
        f"Dataset {report['dataset_version']} ({report['cases_total']} cases, "
        f"digest {report['fixture_set_digest'][:12]})"
    )
    for key in ("static_only", "static_plus_ai"):
        metrics = report.get(key)
        if not isinstance(metrics, dict) or metrics.get("skipped"):
            lines.append(f"{key}: skipped ({metrics.get('reason') if isinstance(metrics, dict) else 'n/a'})")
            continue
        s = metrics["summary"]
        lines.append(
            f"{key}: TP={s['tp']} FP={s['fp']} FN={s['fn']} "
            f"precision={s['precision']} recall={s['recall']} f1={s['f1']} "
            f"anchor_rate={s['correct_anchor_rate']} valid_evidence={s['valid_evidence_rate']} "
            f"p50={metrics['latency_ms']['p50']}ms p95={metrics['latency_ms']['p95']}ms"
        )
    if report.get("comparison"):
        lines.append(f"comparison: {json.dumps(report['comparison'], sort_keys=True)}")
    inv = report.get("invariants", {})
    lines.append(f"invariants: passed={inv.get('passed')} failures={inv.get('failures')}")
    return "\n".join(lines)


async def _store_evaluation(report: dict[str, Any]) -> str | None:
    try:
        db = Database(get_settings())
        try:
            async with db.session_factory() as session:
                workspace = await session.scalar(
                    select(models.Workspace).where(models.Workspace.slug == "demo")
                )
                entity = models.EvaluationRun(
                    workspace_id=workspace.id if workspace else None,
                    dataset_version=report["dataset_version"],
                    fixture_set_digest=report["fixture_set_digest"],
                    model_provider=report["model"]["provider"],
                    model_name=report["model"]["name"],
                    config={
                        "provider_available": report["model"]["available"],
                        "health_detail": report["model"]["health_detail"],
                        "comparison": report.get("comparison"),
                        "limitations": report["limitations"],
                    },
                    metrics={
                        "static_only": report["static_only"]["summary"],
                        "static_plus_ai": (
                            report["static_plus_ai"]["summary"]
                            if report.get("static_plus_ai") and not report["static_plus_ai"].get("skipped")
                            else None
                        ),
                        "latency_ms": {
                            "static_only": report["static_only"]["latency_ms"],
                            "static_plus_ai": (
                                report["static_plus_ai"]["latency_ms"]
                                if report.get("static_plus_ai") and not report["static_plus_ai"].get("skipped")
                                else None
                            ),
                        },
                        "invariants": report["invariants"],
                    },
                    status="completed" if report["invariants"]["passed"] else "failed",
                )
                session.add(entity)
                await session.commit()
                return str(entity.id)
        finally:
            await db.dispose()
    except Exception as exc:
        logger.warning("evaluation_store_skipped", extra={"error_code": type(exc).__name__})
        return None


async def _main_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    report = await evaluate_dataset(
        settings,
        dataset_version=args.dataset,
        provider_name=args.provider,
        max_cases=args.cases,
    )
    results_dir = Path(args.results_dir or (Path(__file__).resolve().parents[5] / "evals" / "results"))
    if not results_dir.is_absolute():
        results_dir = Path.cwd() / results_dir
    path = write_report(report, results_dir)
    stored_id = await _store_evaluation(report) if args.store else None
    print(_summary_text(report))
    print(f"Report written: {path}")
    if stored_id:
        print(f"Stored evaluation_run_id={stored_id}")
    return 0 if report["invariants"]["passed"] else 1


def run_eval_cli(settings: Settings) -> int:
    del settings
    return main([])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ReviewLens evaluation harness")
    parser.add_argument("--provider", default=None, choices=["fake", "ollama"])
    parser.add_argument("--dataset", default=DATASET_VERSION)
    parser.add_argument("--results-dir", default=None)
    parser.add_argument(
        "--cases",
        type=int,
        default=None,
        help="Limit the number of fixture cases (for slow local models)",
    )
    parser.add_argument("--store", action="store_true", help="Store results in evaluation_runs")
    parser.add_argument("--no-store", action="store_true")
    args = parser.parse_args(argv)
    if args.no_store:
        args.store = False
    elif not args.store:
        args.store = True
    return asyncio.run(_main_async(args))


if __name__ == "__main__":
    sys.exit(main())
