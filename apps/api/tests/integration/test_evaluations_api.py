from __future__ import annotations

import httpx
import pytest

from reviewlens.config import Settings
from tests.conftest import login, seed_demo


@pytest.mark.asyncio
async def test_evaluation_run_list_detail_and_prompt_comparison(
    api_client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed_demo(settings)
    await login(api_client)

    first = await api_client.post(
        "/api/v1/evaluations/run",
        json={"dataset_version": "v2", "prompt_version": "v1", "max_cases": 2},
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["config"]["prompt"]["key"] == "v1"
    assert first_body["config"]["graph_version"]
    assert first_body["metrics"]["static_only"]["cases"]
    assert first_body["synthetic"] is True

    second = await api_client.post(
        "/api/v1/evaluations/run",
        json={"dataset_version": "v2", "prompt_version": "v2", "max_cases": 2},
    )
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["config"]["prompt"]["key"] == "v2"
    assert second_body["config"]["prompt"]["hash"] != first_body["config"]["prompt"]["hash"]

    listed = await api_client.get("/api/v1/evaluations")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 2
    assert all("cases" not in item["metrics"]["static_only"] for item in items)

    detail = await api_client.get(f"/api/v1/evaluations/{first_body['id']}")
    assert detail.status_code == 200
    assert detail.json()["metrics"]["static_only"]["cases"]
    assert {item["config"]["prompt"]["key"] for item in items} == {"v1", "v2"}
