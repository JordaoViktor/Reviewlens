from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import contextmanager
from typing import Any

from prometheus_client import Counter, Gauge, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from reviewlens.config import Settings

logger = logging.getLogger(__name__)

HTTP_REQUESTS = Counter(
    "reviewlens_http_requests_total",
    "HTTP requests",
    ["method", "route", "status_class"],
)
HTTP_LATENCY = Histogram(
    "reviewlens_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
WEBHOOK_EVENTS = Counter(
    "reviewlens_webhook_events_total", "Webhook ingress outcomes", ["event", "outcome"]
)
OUTBOX_LAG = Histogram(
    "reviewlens_outbox_lag_seconds",
    "Outbox event lag from creation to dispatch",
    buckets=(0.05, 0.25, 1, 5, 15, 60, 300),
)
QUEUE_AGE = Histogram(
    "reviewlens_job_queue_age_seconds",
    "Job wait time before execution",
    buckets=(0.05, 0.25, 1, 5, 15, 60, 300),
)
ACTIVE_JOBS = Gauge("reviewlens_active_jobs", "Currently running jobs")
STAGE_DURATION = Histogram(
    "reviewlens_stage_duration_seconds",
    "Review stage duration",
    ["stage"],
    buckets=(0.05, 0.25, 1, 5, 15, 60, 300, 600),
)
LEASE_RECOVERY = Counter(
    "reviewlens_lease_recoveries_total", "Expired job leases recovered", ["queue"]
)
SCANNER_RUNS = Counter(
    "reviewlens_scanner_runs_total", "Scanner outcomes", ["adapter", "outcome"]
)
LLM_CALLS = Counter(
    "reviewlens_llm_calls_total", "LLM outcomes", ["provider", "outcome"]
)
FINDINGS_CREATED = Counter(
    "reviewlens_findings_total", "Findings persisted", ["severity", "source_kind"]
)
PUBLICATION_ATTEMPTS = Counter(
    "reviewlens_publication_attempts_total", "Publication attempts", ["outcome"]
)
GATE_OUTCOMES = Counter(
    "reviewlens_gate_outcomes_total", "Quality gate outcomes", ["state"]
)
PURGE_RUNS = Counter("reviewlens_purge_total", "Retention purge outcomes", ["outcome"])
ARTIFACT_FILES = Gauge("reviewlens_artifacts_total", "Retained ephemeral artifacts")
QUEUE_DEPTH = Gauge("reviewlens_queue_depth_jobs", "Queued jobs by queue", ["queue"])
QUEUE_OLDEST_AGE = Gauge(
    "reviewlens_queue_oldest_age_seconds", "Age of the oldest queued job by queue", ["queue"]
)
WORKER_JOBS = Counter(
    "reviewlens_worker_jobs_total", "Worker job outcomes", ["queue", "outcome"]
)
JOB_RETRIES = Counter("reviewlens_job_retries_total", "Job retries scheduled", ["queue"])
OUTBOX_RETRIES = Counter(
    "reviewlens_outbox_retries_total", "Outbox dispatch failures and retries", ["outcome"]
)
DB_LATENCY = Histogram(
    "reviewlens_db_query_duration_seconds",
    "Database statement latency by bounded operation",
    ["operation"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
LLM_LATENCY = Histogram(
    "reviewlens_llm_request_duration_seconds",
    "LLM provider call latency",
    ["provider", "outcome"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1, 5, 15, 30, 60, 120, 300),
)
REVIEW_OUTCOMES = Counter(
    "reviewlens_review_outcomes_total", "Review run terminal outcomes", ["status"]
)
LLM_TOKENS = Counter(
    "reviewlens_llm_tokens_total",
    "Estimated LLM tokens by provider and direction",
    ["provider", "direction"],
)
LLM_SCHEMA_FAILURES = Counter(
    "reviewlens_llm_schema_failures_total",
    "LLM provider responses failing schema validation",
    ["provider", "agent"],
)
ML_ADVISORY_PREDICTIONS = Counter(
    "reviewlens_ml_advisory_predictions_total",
    "Advisory ML triage outcomes by status/label",
    ["status", "label"],
)
ML_ADVISORY_SCORE = Histogram(
    "reviewlens_ml_advisory_score",
    "Advisory ML triage score distribution",
    ["model_version"],
    buckets=(0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95),
)
AI_VALIDATION_ERRORS = Counter(
    "reviewlens_ai_validation_errors_total",
    "AI candidates rejected by deterministic validation",
    ["agent"],
)
SCANNER_DURATION = Histogram(
    "reviewlens_scanner_duration_seconds",
    "Scanner adapter duration",
    ["adapter", "outcome"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 5, 15, 30, 60, 120),
)


def metrics_payload() -> bytes:
    return generate_latest()


def start_worker_metrics(port: int) -> None:
    """Expose the worker/dispatcher Prometheus registry on an internal port."""
    if port <= 0:
        return
    try:
        from prometheus_client import start_http_server

        start_http_server(port)
    except OSError:
        logger.warning("worker_metrics_port_unavailable", extra={"status": "degraded"})


def _observability_log(
    stage: str, elapsed_ms: float, status: str, **extra: Any
) -> None:
    logger.info(
        "stage completed",
        extra={"stage": stage, "duration_ms": round(elapsed_ms, 2), "status": status, **extra},
    )


def route_template(request: Request) -> str:
    route = request.scope.get("route")
    route_path = getattr(route, "path", None) or "unmatched"
    # Low-cardinality route templates only; never raw IDs or queries.
    if route_path.startswith("/api/v1/reviews/{") or route_path.startswith(
        "/api/v1/findings/{"
    ):
        route_path = route_path.split("/{")[0] + "/{id}" + route_path.rsplit("}", 1)[1]
    return route_path


class ObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        parent_context = trace_context_from_headers(dict(request.headers))
        with traced_span(
            "http.request",
            {"http.method": request.method},
            parent_context=parent_context,
        ) as span:
            try:
                response = await call_next(request)
            except Exception:
                if span is not None:
                    span.set_attribute("http.response.status_code", 500)
                raise
            elapsed = time.perf_counter() - started
            route_path = route_template(request)
            if span is not None:
                span.update_name(f"{request.method} {route_path}")
                span.set_attribute("http.route", route_path)
                span.set_attribute("http.response.status_code", response.status_code)
            status_class = f"{response.status_code // 100}xx"
            HTTP_REQUESTS.labels(request.method, route_path, status_class).inc()
            HTTP_LATENCY.labels(request.method, route_path).observe(elapsed)
            return response


class CommaSeparatedRouteMiddleware:
    """Kept for future extensibility; no-op placeholder is intentionally absent."""


@contextmanager
def traced_span(
    name: str,
    attributes: dict[str, Any] | None = None,
    *,
    parent_context: Any = None,
) -> Any:
    tracer = _get_tracer()
    if tracer is None:
        yield None
        return
    safe_attributes: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        if isinstance(value, (str, bool, int, float)):
            safe_attributes[str(key)[:64]] = value[:512] if isinstance(value, str) else value
    with tracer.start_as_current_span(
        name, context=parent_context, attributes=safe_attributes
    ) as span:
        yield span


def trace_context_from_headers(headers: Mapping[str, Any] | None) -> Any:
    if not headers:
        return None
    try:
        from opentelemetry.propagate import extract

        carrier: dict[str, str] = {}
        for key, value in headers.items():
            lowered = str(key).lower()
            if lowered in {"traceparent", "tracestate", "baggage"}:
                text = str(value)
                if text and len(text) <= 1024:
                    carrier[lowered] = text
        if not carrier:
            return None
        return extract(carrier)
    except Exception:
        return None


def trace_context_from_payload(payload: Mapping[str, Any] | None) -> Any:
    if not isinstance(payload, Mapping):
        return None
    carrier = {
        key: payload[key]
        for key in ("traceparent", "tracestate")
        if isinstance(payload.get(key), str) and payload.get(key)
    }
    return trace_context_from_headers(carrier)


def trace_headers() -> dict[str, str]:
    """Return bounded W3C trace headers for the current span, if one is recording."""
    try:
        from opentelemetry import trace
        from opentelemetry.propagate import inject

        span = trace.get_current_span()
        context = span.get_span_context() if span is not None else None
        if context is None or not context.is_valid:
            return {}
        carrier: dict[str, str] = {}
        inject(carrier)
        return {
            str(key): str(value)[:1024]
            for key, value in carrier.items()
            if str(key).lower() in {"traceparent", "tracestate", "baggage"}
            and isinstance(value, str)
            and value
        }
    except Exception:
        return {}


def with_trace_context(payload: dict[str, Any]) -> dict[str, Any]:
    headers = trace_headers()
    if not headers:
        return dict(payload)
    return {**payload, **headers}


def current_trace_ids() -> tuple[str | None, str | None]:
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        context = span.get_span_context() if span is not None else None
        if context is None or not context.is_valid:
            return None, None
        return f"{context.trace_id:032x}", f"{context.span_id:016x}"
    except Exception:
        return None, None


def instrument_engine(engine: Any) -> None:
    """Attach bounded SQL latency metrics to a SQLAlchemy engine (no statement text labels)."""
    sync_engine = getattr(engine, "sync_engine", engine)
    if getattr(sync_engine, "_reviewlens_instrumented", False):
        return
    try:
        from sqlalchemy import event
    except Exception:
        return

    def _before(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any) -> None:
        del cursor, parameters, context, executemany
        stack = conn.info.setdefault("_rl_query_starts", [])
        if isinstance(stack, list):
            stack.append(time.perf_counter())
        if isinstance(statement, str):
            conn.info["_rl_statement"] = statement

    def _after(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any) -> None:
        del cursor, parameters, context, executemany
        stack = conn.info.get("_rl_query_starts")
        started = stack.pop() if isinstance(stack, list) and stack else None
        if started is None:
            return
        operation = "other"
        if isinstance(statement, str):
            token = statement.lstrip().split(" ", 1)[0].strip('"').lower()
            if token in {"select", "insert", "update", "delete", "with", "create", "alter", "drop"}:
                operation = token
        DB_LATENCY.labels(operation).observe(max(0.0, time.perf_counter() - started))

    try:
        event.listen(sync_engine, "before_cursor_execute", _before)
        event.listen(sync_engine, "after_cursor_execute", _after)
        sync_engine._reviewlens_instrumented = True
    except Exception:
        return


_tracer: Any = None
_tracer_provider: Any = None
_tracing_configured = False


def shutdown_telemetry() -> None:
    global _tracer_provider
    provider = _tracer_provider
    if provider is None:
        return
    _tracer_provider = None
    try:
        provider.force_flush(timeout_millis=2000)
    except Exception:
        pass
    try:
        provider.shutdown()
    except Exception:
        pass


def setup_telemetry(settings: Settings) -> None:
    global _tracer, _tracer_provider, _tracing_configured
    if _tracing_configured:
        return
    _tracing_configured = True
    if not settings.otel_exporter_otlp_endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": settings.otel_service_name})
        import atexit

        provider = TracerProvider(resource=resource)
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/")
        if not endpoint.endswith("/v1/traces"):
            endpoint = endpoint + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)
        _tracer_provider = provider
        _tracer = trace.get_tracer("reviewlens")
        atexit.register(shutdown_telemetry)
    except Exception as exc:  # pragma: no cover - optional dependency path
        logger.warning("OpenTelemetry setup failed: %s", type(exc).__name__)


def _get_tracer() -> Any:
    return _tracer
