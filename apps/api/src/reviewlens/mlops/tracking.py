from __future__ import annotations

from pathlib import Path
from typing import Any

from reviewlens.config import Settings

EXPERIMENT_NAME = "reviewlens-needs-extra-review"


def tracking_uri_for(settings: Settings) -> str:
    configured = (settings.mlflow_tracking_uri or "").strip()
    if configured:
        return configured
    base = Path(settings.ml_registry_path).expanduser().resolve().parent / "mlflow"
    base.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{base / 'mlflow.db'}"


def log_training_run(
    settings: Settings,
    *,
    run_name: str,
    params: dict[str, Any],
    metrics: dict[str, float],
    artifacts: list[Path],
) -> dict[str, Any]:
    """Log a local MLflow run if the optional mlops extra is installed."""
    try:
        import os

        os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
        import mlflow

        mlflow.set_tracking_uri(tracking_uri_for(settings))
        mlflow.set_experiment(EXPERIMENT_NAME)
        with mlflow.start_run(run_name=run_name) as run:
            for key, value in params.items():
                if value is not None:
                    mlflow.log_param(str(key)[:250], str(value)[:250])
            for key, value in metrics.items():
                if isinstance(value, (int, float)):
                    mlflow.log_metric(str(key)[:250], float(value))
            for artifact in artifacts:
                if artifact.exists():
                    mlflow.log_artifact(str(artifact))
            return {
                "status": "ok",
                "run_id": run.info.run_id,
                "experiment_id": run.info.experiment_id,
                "tracking_uri": mlflow.get_tracking_uri(),
            }
    except Exception as exc:
        return {
            "status": "unavailable",
            "reason": type(exc).__name__,
            "tracking_uri": tracking_uri_for(settings),
        }
