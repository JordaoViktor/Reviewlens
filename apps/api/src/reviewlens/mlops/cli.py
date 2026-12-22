from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from reviewlens.config import Settings, get_settings
from reviewlens.mlops.dataset import (
    DATASET_VERSION,
    build_dataset,
    load_dataset,
    write_dataset,
)
from reviewlens.mlops.drift import compute_drift
from reviewlens.mlops.inference import predict_needs_extra_review
from reviewlens.mlops.registry import (
    load_registry,
    promote_model,
    rollback_model,
)
from reviewlens.mlops.training import train_model


def _registry_path(settings: Settings, override: str | None) -> Path:
    return Path(override or settings.ml_registry_path)


def _active_model_path(settings: Settings, override: str | None) -> Path:
    return Path(override or settings.ml_model_path)


async def _dataset_command(settings: Settings, args: argparse.Namespace) -> int:
    payload = await build_dataset(
        settings,
        dataset_version=args.dataset,
        version=args.version,
        evals_root=Path(args.evals_root) if args.evals_root else None,
    )
    if args.output:
        write_dataset(payload, Path(args.output))
    print(
        json.dumps(
            {
                **payload["summary"],
                "dataset_version": payload["dataset_version"],
                "dataset_digest": payload["dataset_digest"],
                "output": args.output,
            },
            indent=2,
        )
    )
    return 0


def _train_command(settings: Settings, args: argparse.Namespace) -> int:
    result = train_model(
        settings,
        dataset_path=args.dataset,
        seed=args.seed,
        log_mlflow=not args.no_mlflow,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "candidate" else 1


def _status_command(settings: Settings, args: argparse.Namespace) -> int:
    registry = load_registry(_registry_path(settings, args.registry))
    print(json.dumps(registry, indent=2, sort_keys=True))
    return 0


def _promote_command(settings: Settings, args: argparse.Namespace) -> int:
    try:
        registry = promote_model(
            _registry_path(settings, args.registry),
            _active_model_path(settings, args.model_path),
            args.model_version,
        )
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps({"active": registry["active"], "previous": registry["previous"]}, indent=2, sort_keys=True))
    return 0


def _rollback_command(settings: Settings, args: argparse.Namespace) -> int:
    try:
        registry = rollback_model(
            _registry_path(settings, args.registry),
            _active_model_path(settings, args.model_path),
        )
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps({"active": registry["active"], "previous": registry["previous"]}, indent=2, sort_keys=True))
    return 0


def _drift_command(settings: Settings, args: argparse.Namespace) -> int:
    dataset = load_dataset(Path(args.dataset))
    registry = load_registry(_registry_path(settings, args.registry))
    active = registry.get("active")
    if not isinstance(active, dict):
        print(json.dumps({"error": "no_active_model"}))
        return 1
    report_path = Path(str(active.get("report_path", "")))
    if not report_path.exists():
        print(json.dumps({"error": "active_report_missing"}))
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    model_path = Path(str(active.get("model_path", "")))
    reference_means: dict[str, float] = {}
    if model_path.exists():
        model_payload = json.loads(model_path.read_text(encoding="utf-8"))
        reference_means = dict(zip(model_payload["feature_names"], model_payload["scaler_mean"], strict=False))
    result = compute_drift(reference_means, list(dataset["rows"]))
    result["model_version"] = active.get("model_version")
    result["active_metrics"] = report.get("metrics")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _predict_command(settings: Settings, args: argparse.Namespace) -> int:
    features = json.loads(Path(args.features).read_text(encoding="utf-8"))
    result = predict_needs_extra_review(
        features, model_path=_active_model_path(settings, args.model_path)
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ReviewLens local MLOps CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    dataset_parser = sub.add_parser("dataset", help="Build versioned deterministic feature dataset")
    dataset_parser.add_argument("--dataset", default="v2")
    dataset_parser.add_argument("--version", default=DATASET_VERSION)
    dataset_parser.add_argument("--output", default="")
    dataset_parser.add_argument("--evals-root", default="")
    train_parser = sub.add_parser("train", help="Train baseline vs dummy and register candidate")
    train_parser.add_argument("--dataset", default="mlops/datasets/needs-review-v1.json")
    train_parser.add_argument("--seed", type=int, default=42)
    train_parser.add_argument("--no-mlflow", action="store_true")
    promote_parser = sub.add_parser("promote", help="Manually promote a registered candidate")
    promote_parser.add_argument("--model-version", required=True)
    promote_parser.add_argument("--registry", default=None)
    promote_parser.add_argument("--model-path", default=None)
    rollback_parser = sub.add_parser("rollback", help="Manually restore previous model")
    rollback_parser.add_argument("--registry", default=None)
    rollback_parser.add_argument("--model-path", default=None)
    status_parser = sub.add_parser("status", help="Show local registry state")
    status_parser.add_argument("--registry", default=None)
    drift_parser = sub.add_parser("drift", help="Run explainable mean-shift drift report")
    drift_parser.add_argument("--dataset", default="mlops/datasets/needs-review-v1.json")
    drift_parser.add_argument("--registry", default=None)
    predict_parser = sub.add_parser("predict", help="Run bounded advisory inference")
    predict_parser.add_argument("--features", required=True)
    predict_parser.add_argument("--model-path", default=None)
    args = parser.parse_args(argv)
    settings = get_settings()
    if args.command == "dataset":
        return asyncio.run(_dataset_command(settings, args))
    if args.command == "train":
        return _train_command(settings, args)
    if args.command == "status":
        return _status_command(settings, args)
    if args.command == "promote":
        return _promote_command(settings, args)
    if args.command == "rollback":
        return _rollback_command(settings, args)
    if args.command == "drift":
        return _drift_command(settings, args)
    if args.command == "predict":
        return _predict_command(settings, args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
