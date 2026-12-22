from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from reviewlens.config import Settings
from reviewlens.mlops.training import train_model
from tests.conftest import login, seed_demo
from tests.helpers import run_jobs_once

DATASET_PATH = Path(__file__).resolve().parents[4] / "mlops" / "datasets" / "needs-review-v1.json"


async def _review_and_fetch(
    api_client: httpx.AsyncClient, worker_settings: Settings
) -> dict[str, object]:
    await seed_demo(worker_settings)
    await login(api_client)
    repos = await api_client.get("/api/v1/repositories")
    demo_repo = next(r for r in repos.json()["items"] if r["slug"] == "acme/payments-api")
    prs = await api_client.get(f"/api/v1/repositories/{demo_repo['id']}/pull-requests")
    pr = next(p for p in prs.json()["items"] if p["number"] == 101)
    response = await api_client.post(f"/api/v1/pull-requests/{pr['id']}/reviews", json={})
    assert response.status_code == 202, response.text
    run_id = response.json()["review_run_id"]
    await run_jobs_once(worker_settings)
    detail = await api_client.get(f"/api/v1/reviews/{run_id}")
    assert detail.status_code == 200, detail.text
    return detail.json()


@pytest.mark.asyncio
async def test_review_coverage_records_ml_advisory_without_model(
    api_client: httpx.AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    worker_settings = settings.model_copy(
        update={
            "ml_model_path": str(tmp_path / "missing" / "active.json"),
            "ml_registry_path": str(tmp_path / "missing" / "registry.json"),
        }
    )
    review = await _review_and_fetch(api_client, worker_settings)
    advisory = review["coverage"]["ml_advisory"]
    assert advisory["status"] == "unavailable"
    assert advisory["advisory"] is True
    assert review["gate_state"] in {"pass", "fail", "inconclusive"}


@pytest.mark.asyncio
async def test_review_coverage_records_advisory_prediction_with_model(
    api_client: httpx.AsyncClient, settings: Settings, tmp_path: Path
) -> None:
    trained = train_model(
        settings.model_copy(
            update={
                "ml_registry_path": str(tmp_path / "mlops" / "registry.json"),
                "ml_model_path": str(tmp_path / "mlops" / "active.json"),
            }
        ),
        dataset_path=DATASET_PATH,
        seed=42,
        log_mlflow=False,
    )
    worker_settings = settings.model_copy(
        update={
            "ml_model_path": trained["model_path"],
            "ml_registry_path": str(tmp_path / "mlops" / "registry.json"),
        }
    )
    review = await _review_and_fetch(api_client, worker_settings)
    advisory = review["coverage"]["ml_advisory"]
    assert advisory["status"] == "ok", advisory
    assert advisory["advisory"] is True
    assert advisory["model_version"] == trained["model_version"]
    assert advisory["label_name"] in {"needs_extra_review", "routine_review"}
    assert 0.0 <= advisory["score"] <= 1.0
    # Advisory model must not alter the deterministic gate or review status.
    assert review["status"] in {"completed", "partial"}
    assert review["gate_state"] in {"pass", "fail", "inconclusive"}
