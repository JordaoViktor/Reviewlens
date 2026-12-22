from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from reviewlens.api.deps import PolicyOwnerDep, PrincipalDep, SessionDep, SettingsDep
from reviewlens.api.errors import APIError
from reviewlens.api.schemas import (
    EvaluationListResponse,
    EvaluationOut,
    EvaluationRunRequest,
)
from reviewlens.application.services import add_audit
from reviewlens.evaluation.runner import evaluate_dataset
from reviewlens.evaluation.store import store_evaluation
from reviewlens.infrastructure import models

router = APIRouter(prefix="/api/v1/evaluations", tags=["evaluations"])


def _evaluation_out(row: models.EvaluationRun, *, include_cases: bool) -> dict[str, Any]:
    metrics = dict(row.metrics or {})
    if not include_cases:
        for key in ("static_only", "static_plus_ai"):
            block = metrics.get(key)
            if isinstance(block, dict):
                metrics[key] = {k: v for k, v in block.items() if k != "cases"}
    return {
        "id": row.id,
        "dataset_version": row.dataset_version,
        "fixture_set_digest": row.fixture_set_digest,
        "model_provider": row.model_provider,
        "model_name": row.model_name,
        "config": row.config or {},
        "metrics": metrics,
        "status": row.status,
        "created_at": row.created_at,
        "synthetic": True,
    }


@router.get("", response_model=EvaluationListResponse)
async def list_evaluations(
    session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    rows = list(
        (
            await session.execute(
                select(models.EvaluationRun)
                .where(
                    (models.EvaluationRun.workspace_id == principal.workspace_id)
                    | (models.EvaluationRun.workspace_id.is_(None))
                )
                .order_by(models.EvaluationRun.created_at.desc())
                .limit(100)
            )
        ).scalars()
    )
    return {"items": [_evaluation_out(row, include_cases=False) for row in rows]}


@router.get("/{evaluation_id}", response_model=EvaluationOut)
async def get_evaluation(
    evaluation_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    row = await session.scalar(
        select(models.EvaluationRun).where(
            models.EvaluationRun.id == evaluation_id,
            (models.EvaluationRun.workspace_id == principal.workspace_id)
            | (models.EvaluationRun.workspace_id.is_(None)),
        )
    )
    if row is None:
        raise APIError(404, "not_found", "Evaluation not found.")
    return _evaluation_out(row, include_cases=True)


@router.post("/run", response_model=EvaluationOut, status_code=201)
async def run_evaluation(
    body: EvaluationRunRequest,
    session: SessionDep,
    principal: PolicyOwnerDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    try:
        report = await evaluate_dataset(
            settings,
            dataset_version=body.dataset_version,
            provider_name=body.provider,
            prompt_version=body.prompt_version,
            max_cases=body.max_cases,
        )
    except FileNotFoundError as exc:
        raise APIError(404, "dataset_not_found", "Evaluation dataset not found.") from exc
    except ValueError as exc:
        raise APIError(400, "validation_error", str(exc)[:200]) from exc
    entity = await store_evaluation(session, report, workspace_id=principal.workspace_id)
    add_audit(
        session,
        workspace_id=principal.workspace_id,
        action="evaluation.run",
        actor_id=principal.user_id,
        target_type="evaluation",
        target_id=str(entity.id),
        metadata={
            "dataset_version": body.dataset_version,
            "prompt_version": body.prompt_version,
            "provider": body.provider,
            "cases": report.get("cases_total", 0),
            "invariants_passed": bool(report.get("invariants", {}).get("passed")),
        },
    )
    await session.commit()
    return _evaluation_out(entity, include_cases=True)
