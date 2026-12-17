from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from reviewlens.config import Settings
from reviewlens.evaluation import cli as eval_cli
from reviewlens.evaluation.runner import evaluate_dataset, write_report
from reviewlens.infrastructure import models
from tests.conftest import seed_demo
from tests.helpers import session_scope


@pytest.mark.asyncio
async def test_evaluation_dataset_invariants_and_labels_separation(
    settings: Settings, tmp_path: Path
) -> None:
    report = await evaluate_dataset(settings, provider_name="fake")
    assert report["dataset_version"] == "v1"
    assert report["cases_total"] == 12
    assert report["dev_cases"] == 10
    assert report["heldout_cases"] == 2
    assert report["invariants"]["passed"] is True
    assert report["invariants"]["failures"] == []

    static = report["static_only"]["summary"]
    combined = report["static_plus_ai"]["summary"]
    assert static["precision"] == 1.0
    assert static["recall"] > 0.5
    assert combined["precision"] == 1.0
    assert combined["recall"] == 1.0
    assert static["secret_leaks"] == 0
    assert combined["secret_leaks"] == 0
    assert static["correct_anchor_rate"] == 1.0
    assert combined["correct_anchor_rate"] == 1.0
    assert static["valid_evidence_rate"] == 1.0
    assert static["duplicate_rate"] == 0.0
    assert report["comparison"]["recall_delta"] >= 0
    assert report["static_only"]["model"] == {"provider": "none", "name": "static-only"}
    assert report["static_plus_ai"]["model"]["provider"] == "fake"
    assert report["static_only"]["latency_ms"]["p50"] is not None
    assert report["static_only"]["scanner_versions"]
    assert report["limitations"]
    assert report["static_plus_ai"]["per_language"]
    assert report["static_plus_ai"]["per_category"]
    assert report["static_plus_ai"]["per_severity"]

    # Labels live outside fixture inputs and manifests.
    evals_root = Path(__file__).resolve().parents[4] / "evals"
    fixture_dir = evals_root / "fixtures" / "v1" / "cases"
    for manifest in fixture_dir.glob("*/manifest.json"):
        data = json.loads(manifest.read_text())
        assert "labels" not in data
    assert not any(fixture_dir.rglob("*.label.json"))
    labels_dir = evals_root / "labels" / "v1"
    assert len(list(labels_dir.glob("*.json"))) == 12

    # Report serializes safely and excludes raw synthetic secrets.
    target = write_report(report, tmp_path)
    serialized = target.read_text()
    assert "ghp_evalfake" not in serialized
    assert "ghp_qqqq" not in serialized
    parsed = json.loads(serialized)
    assert parsed["invariants"]["passed"] is True


@pytest.mark.asyncio
async def test_evaluation_cli_stores_tenant_scoped_synthetic_run(
    settings: Settings, tmp_path: Path
) -> None:
    seeded = await seed_demo(settings)
    import asyncio

    code = await asyncio.to_thread(
        eval_cli.main,
        [
            "--provider",
            "fake",
            "--results-dir",
            str(tmp_path),
            "--store",
        ],
    )
    assert code == 0
    result_files = list(tmp_path.glob("eval-fake-*.json"))
    assert result_files
    async with session_scope(settings) as session:
        rows = list((await session.execute(select(models.EvaluationRun))).scalars())
        assert len(rows) == 1
        row = rows[0]
        assert row.workspace_id == seeded["workspace_id"]
        assert row.dataset_version == "v1"
        assert row.model_provider == "fake"
        assert row.metrics["static_only"]["precision"] == 1.0
        assert row.metrics["invariants"]["passed"] is True
        assert row.status == "completed"
