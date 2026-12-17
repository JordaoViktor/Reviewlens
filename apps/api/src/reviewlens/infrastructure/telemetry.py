from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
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


class ObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - started
        route = request.scope.get("route")
        route_path = getattr(route, "path", None) or "unmatched"
        # Low-cardinality route templates only; never raw IDs or queries.
        if route_path.startswith("/api/v1/reviews/{") or route_path.startswith(
            "/api/v1/findings/{"
        ):
            route_path = route_path.split("/{")[0] + "/{id}" + route_path.rsplit("}", 1)[1]
        status_class = f"{response.status_code // 100}xx"
        HTTP_REQUESTS.labels(request.method, route_path, status_class).inc()
        HTTP_LATENCY.labels(request.method, route_path).observe(elapsed)
        return response


class CommaSeparatedRouteMiddleware:
    """Kept for future extensibility; no-op placeholder is intentionally absent."""


@contextmanager
def traced_span(name: str, attributes: dict[str, Any] | None = None) -> Any:
    tracer = _get_tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name, attributes=attributes or {}) as span:
        yield span


_tracer: Any = None
_tracing_configured = False


def setup_telemetry(settings: Settings) -> None:
    global _tracer, _tracing_configured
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
        provider = TracerProvider(resource=resource)
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/")
        if not endpoint.endswith("/v1/traces"):
            endpoint = endpoint + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)
        _tracer = trace.get_tracer("reviewlens")
    except Exception as exc:  # pragma: no cover - optional dependency path
        logger.warning("OpenTelemetry setup failed: %s", type(exc).__name__)


def _get_tracer() -> Any:
    return _tracer
