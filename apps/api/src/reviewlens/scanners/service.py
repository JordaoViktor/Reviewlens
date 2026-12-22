from __future__ import annotations

import hmac
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from reviewlens import __version__
from reviewlens.config import Settings, get_settings
from reviewlens.infrastructure.logging_conf import configure_logging
from reviewlens.infrastructure.telemetry import (
    setup_telemetry,
    trace_context_from_headers,
    traced_span,
)
from reviewlens.review.snapshot import Snapshot
from reviewlens.scanners.runner import run_scanners


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=128)
    artifact: dict[str, Any]
    policy: dict[str, Any]


def create_scanner_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or get_settings()
    if active_settings.app_env != "test":
        configure_logging(active_settings.log_level, file_path=active_settings.log_file_path)
    setup_telemetry(active_settings)
    app = FastAPI(title="ReviewLens Scanner", version=__version__, docs_url=None, redoc_url=None)
    app.state.settings = active_settings

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.post("/v1/scan")
    async def scan(
        body: ScanRequest,
        request: Request,
        x_scanner_token: str | None = Header(default=None),
    ) -> Any:
        runtime_settings: Settings = request.app.state.settings
        expected = runtime_settings.scanner_service_token
        if expected and (
            x_scanner_token is None or not hmac.compare_digest(x_scanner_token, expected)
        ):
            return JSONResponse(
                status_code=401,
                content={"error": {"code": "unauthorized", "message": "Invalid scanner token."}},
            )
        snapshot, diffs, _diagnostics = Snapshot.from_artifact(body.artifact)
        parent_context = trace_context_from_headers(dict(request.headers))
        with traced_span(
            "scanner.remote_scan",
            {"run_id": body.run_id, "workspace_id": body.workspace_id},
            parent_context=parent_context,
        ):
            result = await run_scanners(
                snapshot=snapshot,
                diffs=diffs,
                policy=body.policy,
                settings=runtime_settings,
                workspace_id=body.workspace_id,
                run_id=body.run_id,
            )
        return {
            "outcomes": [asdict(outcome) for outcome in result.outcomes],
            "findings": [finding.to_dict() for finding in result.findings],
            "rejected_count": result.rejected_count,
            "coverage": result.coverage,
        }

    return app


app = create_scanner_app()
