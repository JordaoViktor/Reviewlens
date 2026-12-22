from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from reviewlens.infrastructure import telemetry
from reviewlens.infrastructure.logging_conf import JsonLogFormatter, configure_logging
from reviewlens.infrastructure.telemetry import (
    current_trace_ids,
    trace_context_from_payload,
    trace_headers,
    traced_span,
    with_trace_context,
)


def test_trace_context_propagation_and_payload_roundtrip() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    previous = telemetry._tracer
    telemetry._tracer = provider.get_tracer("reviewlens-test")
    try:
        with traced_span("root.operation", {"run_id": "run-1"}) as root:
            assert root is not None
            headers = trace_headers()
            assert "traceparent" in headers
            payload = with_trace_context({"run_id": "run-1", "queue": "review"})
            assert payload["traceparent"] == headers["traceparent"]
            parent_ctx = trace_context_from_payload(payload)
            with traced_span("child.operation", {"queue": "review"}, parent_context=parent_ctx) as child:
                assert child is not None
                trace_id, span_id = current_trace_ids()
                assert trace_id and span_id
                assert trace_id == f"{root.get_span_context().trace_id:032x}"
        spans = exporter.get_finished_spans()
        assert {span.name for span in spans} == {"root.operation", "child.operation"}
        root_span = next(span for span in spans if span.name == "root.operation")
        child_span = next(span for span in spans if span.name == "child.operation")
        assert child_span.context.trace_id == root_span.context.trace_id
        assert child_span.parent is not None
        assert child_span.parent.span_id == root_span.context.span_id
        assert root_span.attributes["run_id"] == "run-1"
    finally:
        telemetry._tracer = previous


def test_without_tracer_returns_empty_trace_headers() -> None:
    previous = telemetry._tracer
    telemetry._tracer = None
    try:
        assert trace_headers() == {}
        assert with_trace_context({"run_id": "r"}) == {"run_id": "r"}
        assert trace_context_from_payload({"traceparent": "not-a-valid-context"}) is not None
    finally:
        telemetry._tracer = previous


def test_json_logger_redacts_secrets_and_writes_rotatable_style_file(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "api.log"
    configure_logging("INFO", file_path=str(log_file))
    try:
        logger = logging.getLogger("reviewlens.test")
        token = "ghp_" + "a" * 36
        logger.info("failed with %s", token, extra={"stage": "test", "status": "failed"})
        content = log_file.read_text(encoding="utf-8")
        assert token not in content
        payload = json.loads(content.strip().splitlines()[-1])
        assert payload["message"] == "failed with [REDACTED]"
        assert payload["stage"] == "test"
        assert payload["status"] == "failed"
    finally:
        configure_logging("INFO")

    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="x",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="api_key=supersecret",
        args=(),
        exc_info=None,
    )
    rendered = json.loads(formatter.format(record))
    assert rendered["message"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_queue_metrics_refresh_uses_bounded_gauges() -> None:
    from prometheus_client import generate_latest

    from reviewlens.config import Settings
    from reviewlens.infrastructure.db import Database
    from reviewlens.jobs.queue import update_queue_metrics
    from tests.conftest import TEST_DATABASE_URL

    settings = Settings(app_env="test", database_url=TEST_DATABASE_URL)
    db = Database(settings)
    try:
        async with db.session_factory() as session:
            await update_queue_metrics(session)
    finally:
        await db.dispose()
    text = generate_latest().decode()
    assert "reviewlens_queue_depth_jobs" in text
    assert "reviewlens_queue_oldest_age_seconds" in text
