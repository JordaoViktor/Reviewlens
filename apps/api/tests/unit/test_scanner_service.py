from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from reviewlens.config import Settings
from reviewlens.review.diffgen import generate_unified_diff
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.gate import default_policy
from reviewlens.review.snapshot import build_snapshot
from reviewlens.scanners.service import create_scanner_app


@pytest.mark.asyncio
async def test_scanner_service_enforces_token_and_returns_validated_findings(
    tmp_path: Path,
) -> None:
    settings = Settings(
        app_env="test",
        demo_mode=True,
        database_url="postgresql+psycopg://localhost:5432/reviewlens_test",
        scanner_scratch_dir=str(tmp_path / "scratch"),
        artifact_dir=str(tmp_path / "artifacts"),
        scanner_service_token="scanner-internal-token-0123456789",
        scanner_timeout_seconds=20,
    )
    app = create_scanner_app(settings)
    content = "def run(x):\n    return eval(x)\n"
    diff = generate_unified_diff({}, {"app.py": content})
    snapshot = build_snapshot({"app.py": content})
    diffs = parse_unified_diff(diff).files
    artifact = snapshot.to_artifact(diffs, [])
    payload = {
        "workspace_id": "ws-1",
        "run_id": "run-service-test",
        "artifact": artifact,
        "policy": default_policy(),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scanner"
    ) as client:
        assert (await client.get("/healthz")).status_code == 200
        denied = await client.post("/v1/scan", json=payload)
        assert denied.status_code == 401
        allowed = await client.post(
            "/v1/scan",
            json=payload,
            headers={"X-Scanner-Token": "scanner-internal-token-0123456789"},
        )
        assert allowed.status_code == 200, allowed.text
        body = allowed.json()
        assert body["outcomes"]
        assert any(
            finding["rule_id"] == "python.dangerous-eval" for finding in body["findings"]
        )
        assert body["coverage"]["files_changed_scannable"] == 1
        invalid = await client.post(
            "/v1/scan",
            json={**payload, "unexpected": True},
            headers={"X-Scanner-Token": "scanner-internal-token-0123456789"},
        )
        assert invalid.status_code == 422
