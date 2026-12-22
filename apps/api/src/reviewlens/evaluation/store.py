from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.infrastructure import models


def _stored_metrics_block(block: Any) -> Any:
    if not isinstance(block, dict) or block.get("skipped"):
        return block
    summary = block.get("summary")
    if isinstance(summary, dict):
        return {**summary, **block}
    return block


async def store_evaluation(
    session: AsyncSession,
    report: dict[str, Any],
    *,
    workspace_id: uuid.UUID | None,
) -> models.EvaluationRun:
    entity = models.EvaluationRun(
        workspace_id=workspace_id,
        dataset_version=str(report["dataset_version"]),
        fixture_set_digest=str(report["fixture_set_digest"]),
        model_provider=str(report["model"]["provider"]),
        model_name=str(report["model"]["name"]),
        config={
            "provider_available": report["model"]["available"],
            "health_detail": report["model"]["health_detail"],
            "prompt": report.get("prompt"),
            "graph_version": report.get("graph_version"),
            "triage_policy": report.get("triage_policy"),
            "comparison": report.get("comparison"),
            "limitations": report["limitations"],
            "heldout_cases": report.get("heldout_cases", 0),
            "dev_cases": report.get("dev_cases", 0),
        },
        metrics={
            "static_only": _stored_metrics_block(report["static_only"]),
            "static_plus_ai": _stored_metrics_block(report.get("static_plus_ai")),
            "comparison": report.get("comparison"),
            "invariants": report["invariants"],
        },
        status="completed" if report["invariants"]["passed"] else "failed",
    )
    session.add(entity)
    await session.flush()
    return entity
