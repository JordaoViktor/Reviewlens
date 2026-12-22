from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from reviewlens.agents.candidates import ProviderHealth
from reviewlens.agents.graph import run_ai_review
from reviewlens.agents.prompts import (
    GRAPH_VERSION,
    PROMPT_VERSION,
    get_prompt_spec,
    prompt_digest,
    system_prompt,
)
from reviewlens.agents.providers import FakeProvider, ProviderOutput, ReviewRequest
from reviewlens.config import Settings
from reviewlens.evaluation.runner import evaluate_dataset
from reviewlens.review.diffgen import generate_unified_diff
from reviewlens.review.diffparse import parse_unified_diff
from reviewlens.review.snapshot import build_snapshot


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "demo_mode": True,
        "database_url": "postgresql+psycopg://localhost:5432/reviewlens_test",
        "scanner_scratch_dir": str(tmp_path / "scratch"),
        "artifact_dir": str(tmp_path / "artifacts"),
        "llm_provider": "fake",
        "llm_prompt_version": "v1",
    }
    values.update(overrides)
    return Settings(**values)


def _review_inputs(tmp_path: Path) -> tuple[Any, Any]:
    files = {
        "app/worker.py": (
            "import requests\n\n\ndef fetch_all(urls):\n"
            "    results = []\n    for url in urls:\n"
            "        results.append(requests.get(url, timeout=5))\n    return results\n"
        ),
        "tests/test_worker.py": "def test_ok():\n    assert True\n",
    }
    snapshot = build_snapshot(files)
    parsed = parse_unified_diff(generate_unified_diff({}, files))
    return snapshot, parsed.files


def test_prompt_bundles_are_versioned_with_distinct_hashes() -> None:
    assert PROMPT_VERSION == "2026-01-v1"
    v1 = get_prompt_spec("v1")
    v2 = get_prompt_spec("v2")
    assert v1.version == "2026-01-v1"
    assert v2.version == "2026-12-v2"
    assert prompt_digest("v1") != prompt_digest("v2")
    assert len(prompt_digest("v2")) == 64
    assert "UNTRUSTED DATA" in system_prompt("security", "v2")
    assert "triaje" not in system_prompt("quality", "v2").lower()
    assert "never a human triage decision" in system_prompt("quality", "v2")
    assert get_prompt_spec("2026-12-v2").key == "v2"


@pytest.mark.asyncio
async def test_graph_records_prompt_graph_token_and_advisory_provenance(tmp_path: Path) -> None:
    settings = _settings(tmp_path, llm_prompt_version="v2")
    snapshot, diffs = _review_inputs(tmp_path)
    result = await run_ai_review(
        snapshot=snapshot,
        diffs=diffs,
        static_findings=[],
        settings=settings,
        provider=FakeProvider(),
    )
    coverage = result.coverage
    assert coverage["prompt_key"] == "v2"
    assert coverage["prompt_version"] == "2026-12-v2"
    assert coverage["prompt_hash"] == prompt_digest("v2")
    assert coverage["graph_version"] == GRAPH_VERSION
    assert coverage["triage_mode"] == "human_only"
    assert coverage["ai_suggestions_advisory"] is True
    assert coverage["input_token_estimate"] > 0
    assert coverage["output_token_estimate"] > 0
    assert len(result.agents) == 4
    for agent in result.agents:
        assert agent.prompt_version == "2026-12-v2"
        assert agent.prompt_hash == prompt_digest("v2")
        assert agent.input_token_estimate > 0
        assert agent.validation_error_count == 0


class _SchemaFailProvider:
    provider_name = "schema-fail-test"

    def model_name(self) -> str:
        return "schema-fail-model"

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, provider=self.provider_name, model=self.model_name())

    async def review(self, request: ReviewRequest) -> ProviderOutput:
        del request
        return ProviderOutput(
            status="failed",
            error_code="invalid_json",
            schema_valid=False,
            input_token_estimate=5,
        )

    async def summarize(self, findings: list[dict[str, Any]]) -> str | None:
        del findings
        return None


class _TimeoutProvider(_SchemaFailProvider):
    provider_name = "timeout-test"

    async def review(self, request: ReviewRequest) -> ProviderOutput:
        del request
        return ProviderOutput(status="timeout", error_code="timeout", schema_valid=True)


@pytest.mark.asyncio
async def test_graph_counts_schema_failures_and_timeouts(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    snapshot, diffs = _review_inputs(tmp_path)
    schema_fail = await run_ai_review(
        snapshot=snapshot,
        diffs=diffs,
        static_findings=[],
        settings=settings,
        provider=_SchemaFailProvider(),
    )
    assert schema_fail.coverage["schema_failure_count"] == 4
    assert schema_fail.coverage["status"] == "completed"
    assert schema_fail.partial is True
    assert any("ai_" in reason for reason in schema_fail.partial_reasons)
    timeout = await run_ai_review(
        snapshot=snapshot,
        diffs=diffs,
        static_findings=[],
        settings=settings,
        provider=_TimeoutProvider(),
    )
    assert all(agent.status == "timeout" for agent in timeout.agents)
    assert timeout.coverage["schema_failure_count"] == 0


@pytest.mark.asyncio
async def test_evaluation_v2_reports_prompt_split_locale_go_and_failure_modes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = await evaluate_dataset(
        settings,
        dataset_version="v2",
        provider_name="fake",
        prompt_version="v2",
        max_cases=3,
    )
    assert report["prompt"]["key"] == "v2"
    assert report["prompt"]["hash"] == prompt_digest("v2")
    assert report["graph_version"] == GRAPH_VERSION
    assert report["triage_policy"]["mode"] == "human_only"
    assert "dev" in report["static_only"]["per_split"]
    assert "heldout" in report["static_only"]["per_split"]
    assert "en" in report["static_only"]["per_locale"]
    assert report["static_only"]["summary"]["estimated_cost_usd"] == 0.0
    assert "scanner_unavailable" in report["static_only"]["failure_modes"]
    ai = report["static_plus_ai"]
    assert ai["summary"]["input_token_estimate"] > 0
    assert ai["summary"]["schema_failure_rate"] is not None
    case_ids = {case["id"] for case in ai["cases"]}
    assert "go_security_bad" in case_ids or "go_rename_delete" in case_ids
    for case in ai["cases"]:
        assert "locale" in case
        assert "tags" in case
        assert "ai_latency_ms" in case
    assert report["invariants"]["passed"] is True


def test_prompt_canary_selection_is_deterministic_and_rollback_safe(tmp_path: Path) -> None:
    from reviewlens.agents.prompts import select_prompt_version

    canary = _settings(
        tmp_path,
        llm_prompt_version="v1",
        llm_prompt_canary_version="v2",
        llm_prompt_canary_percent=50,
    )
    picks = {f"run-{index}": select_prompt_version(canary, f"run-{index}") for index in range(40)}
    assert set(picks.values()) == {"v1", "v2"}
    assert picks == {f"run-{index}": select_prompt_version(canary, f"run-{index}") for index in range(40)}
    off = _settings(tmp_path, llm_prompt_version="v1", llm_prompt_canary_version="v2", llm_prompt_canary_percent=0)
    assert select_prompt_version(off, "run-1") == "v1"
    full = _settings(tmp_path, llm_prompt_version="v1", llm_prompt_canary_version="v2", llm_prompt_canary_percent=100)
    assert select_prompt_version(full, "run-1") == "v2"


def test_evals_root_resolution_is_robust() -> None:
    from reviewlens.evaluation.runner import resolve_evals_root

    root = resolve_evals_root()
    assert (root / "fixtures" / "v2" / "cases" / "go_security_bad").is_dir()
    assert (root / "labels" / "v2" / "go_security_bad.json").is_file()
