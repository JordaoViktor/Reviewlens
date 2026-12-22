from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewlens.config import Settings
from reviewlens.infrastructure import models
from reviewlens.review.redaction import redact_text

_SAFE_SERVICE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
MAX_POINTS = 240
MAX_LOG_HITS = 10
MAX_TRACE_ITEMS = 20


class TelemetryWindowError(ValueError):
    pass


def validate_window(since: datetime, until: datetime, *, max_minutes: int) -> tuple[datetime, datetime]:
    if since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    if until <= since:
        raise TelemetryWindowError("invalid_time_window")
    minutes = (until - since).total_seconds() / 60.0
    if minutes > float(max_minutes):
        raise TelemetryWindowError("time_window_exceeds_limit")
    if minutes < 1.0:
        since = until - timedelta(minutes=1)
    return since, until


def _safe_service(service: str) -> str:
    value = service.strip()
    return value if _SAFE_SERVICE.match(value) else "unknown"


def _evidence(
    *,
    key: str,
    kind: str,
    source: str,
    query: str,
    since: datetime,
    until: datetime,
    status: str,
    payload: dict[str, Any],
    missing_reason: str = "",
) -> dict[str, Any]:
    digest = hashlib.sha256(
        f"{key}|{status}|{missing_reason}|{sorted(payload.items(), key=lambda x: str(x[0]))}".encode()
    ).hexdigest()
    return {
        "evidence_id": key,
        "kind": kind,
        "source": source,
        "query": query[:500],
        "status": status,
        "missing_reason": missing_reason[:120],
        "window_start": since.isoformat(),
        "window_end": until.isoformat(),
        "payload": payload,
        "digest": digest,
    }


def _prometheus_queries(service: str) -> list[tuple[str, str, str]]:
    safe = _safe_service(service)
    return [
        ("ev-metrics-service-up", "service_up", f'max(up{{job="{safe}"}})'),
        ("ev-metrics-queue-depth", "queue_depth", "sum(reviewlens_queue_depth_jobs)"),
        ("ev-metrics-oldest-age", "queue_oldest_age", "max(reviewlens_queue_oldest_age_seconds)"),
        (
            "ev-metrics-5xx-ratio",
            "error_ratio",
            'sum(rate(reviewlens_http_requests_total{status_class="5xx"}[5m])) '
            "/ clamp_min(sum(rate(reviewlens_http_requests_total[5m])), 1)",
        ),
        (
            "ev-metrics-llm-p95",
            "llm_p95",
            "histogram_quantile(0.95, sum by (le) (rate(reviewlens_llm_request_duration_seconds_bucket[5m])))",
        ),
        (
            "ev-metrics-failed-outcomes",
            "failed_outcomes",
            'sum(rate(reviewlens_review_outcomes_total{status="failed"}[5m]))',
        ),
    ]


class TelemetryProvider(Protocol):
    async def collect(
        self, incident: dict[str, Any], since: datetime, until: datetime
    ) -> list[dict[str, Any]]: ...


class ReplayTelemetryProvider:
    """Deterministic fixture/replay provider for evaluation and tests; no network or fabricated live data."""

    def __init__(self, evidence: Sequence[dict[str, Any]]) -> None:
        self.evidence = list(evidence)

    async def collect(
        self, incident: dict[str, Any], since: datetime, until: datetime
    ) -> list[dict[str, Any]]:
        del incident
        results: list[dict[str, Any]] = []
        for item in self.evidence:
            copy = dict(item)
            copy.setdefault("window_start", since.isoformat())
            copy.setdefault("window_end", until.isoformat())
            copy.setdefault("source", "replay")
            copy.setdefault("query", "")
            copy.setdefault("missing_reason", "")
            copy.setdefault("payload", {})
            copy.setdefault(
                "digest",
                hashlib.sha256(repr(sorted(copy.get("payload", {}).items())).encode()).hexdigest(),
            )
            results.append(copy)
        return results


class LocalTelemetryProvider:
    """Read-only bounded queries against local observability services."""

    def __init__(
        self,
        settings: Settings,
        session: AsyncSession | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.session = session
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=float(self.settings.aiops_query_timeout_seconds),
            transport=self.transport,
            follow_redirects=False,
        )

    async def collect(
        self, incident: dict[str, Any], since: datetime, until: datetime
    ) -> list[dict[str, Any]]:
        since, until = validate_window(
            since, until, max_minutes=self.settings.aiops_window_max_minutes
        )
        service = str(incident.get("service", "unknown"))
        evidence: list[dict[str, Any]] = []
        evidence.extend(await self._collect_prometheus(service, since, until))
        evidence.append(await self._collect_queue(service, since, until))
        evidence.append(await self._collect_logs(service, since, until))
        evidence.append(await self._collect_traces(service, since, until))
        evidence.append(await self._collect_deployments(service, since, until))
        return evidence

    async def _collect_prometheus(
        self, service: str, since: datetime, until: datetime
    ) -> list[dict[str, Any]]:
        queries = _prometheus_queries(service)
        base_url = self.settings.aiops_prometheus_url.strip().rstrip("/")
        if not base_url:
            return [
                _evidence(
                    key=key,
                    kind="metrics",
                    source="prometheus",
                    query=query,
                    since=since,
                    until=until,
                    status="missing",
                    missing_reason="prometheus_not_configured",
                    payload={"metric": metric},
                )
                for key, metric, query in queries
            ]
        results: list[dict[str, Any]] = []
        async with self._client() as client:
            for key, metric, query in queries:
                try:
                    response = await client.get(
                        f"{base_url}/api/v1/query_range",
                        params={
                            "query": query,
                            "start": str(since.timestamp()),
                            "end": str(until.timestamp()),
                            "step": "60",
                        },
                    )
                    response.raise_for_status()
                    body = response.json()
                    series = body.get("data", {}).get("result", []) if isinstance(body, dict) else []
                    values = series[0].get("values", []) if series else []
                    points = [
                        [float(item[0]), float(item[1])]
                        for item in values[:MAX_POINTS]
                        if isinstance(item, list) and len(item) == 2
                    ]
                    if points:
                        results.append(
                            _evidence(
                                key=key,
                                kind="metrics",
                                source="prometheus",
                                query=query,
                                since=since,
                                until=until,
                                status="ok",
                                payload={"metric": metric, "points": points, "series": len(series)},
                            )
                        )
                    else:
                        results.append(
                            _evidence(
                                key=key,
                                kind="metrics",
                                source="prometheus",
                                query=query,
                                since=since,
                                until=until,
                                status="missing",
                                missing_reason="no_data",
                                payload={"metric": metric, "points": []},
                            )
                        )
                except Exception as exc:
                    results.append(
                        _evidence(
                            key=key,
                            kind="metrics",
                            source="prometheus",
                            query=query,
                            since=since,
                            until=until,
                            status="missing",
                            missing_reason=f"prometheus_unavailable:{type(exc).__name__}"[:120],
                            payload={"metric": metric},
                        )
                    )
        return results

    async def _collect_queue(
        self, service: str, since: datetime, until: datetime
    ) -> dict[str, Any]:
        del service
        key = "ev-queue-status"
        if self.session is None:
            return _evidence(
                key=key,
                kind="queue",
                source="reviewlens-db",
                query="jobs grouped by state",
                since=since,
                until=until,
                status="missing",
                missing_reason="database_unavailable",
                payload={},
            )
        try:
            rows = (
                await self.session.execute(
                    select(
                        models.Job.state,
                        func.count(models.Job.id),
                        func.min(models.Job.available_at),
                    ).group_by(models.Job.state)
                )
            ).all()
            now = datetime.now(UTC)
            counts = {str(state): int(count) for state, count, _oldest in rows}
            oldest = 0.0
            for state, _count, oldest_at in rows:
                if str(state) == "queued" and oldest_at is not None:
                    oldest = max(0.0, (now - oldest_at).total_seconds())
            points = [[now.timestamp(), float(counts.get("queued", 0))]]
            return _evidence(
                key=key,
                kind="queue",
                source="reviewlens-db",
                query="jobs grouped by state",
                since=since,
                until=until,
                status="ok",
                payload={
                    "metric": "queue_depth",
                    "counts": counts,
                    "oldest_queued_seconds": round(oldest, 2),
                    "points": points,
                },
            )
        except Exception as exc:
            return _evidence(
                key=key,
                kind="queue",
                source="reviewlens-db",
                query="jobs grouped by state",
                since=since,
                until=until,
                status="missing",
                missing_reason=f"queue_query_failed:{type(exc).__name__}"[:120],
                payload={},
            )

    async def _collect_logs(
        self, service: str, since: datetime, until: datetime
    ) -> dict[str, Any]:
        key = "ev-logs"
        base_url = self.settings.aiops_elasticsearch_url.strip().rstrip("/")
        if not base_url:
            return _evidence(
                key=key,
                kind="logs",
                source="elasticsearch",
                query="reviewlens-logs* bounded window",
                since=since,
                until=until,
                status="missing",
                missing_reason="elasticsearch_not_configured",
                payload={},
            )
        body = {
            "size": MAX_LOG_HITS,
            "sort": [{"@timestamp": {"order": "desc"}}],
            "query": {
                "bool": {
                    "filter": [
                        {"range": {"@timestamp": {"gte": since.isoformat(), "lte": until.isoformat()}}}
                    ],
                    "must": [{"match_phrase": {"Body": _safe_service(service)}}],
                }
            },
        }
        try:
            async with self._client() as client:
                response = await client.post(
                    f"{base_url}/reviewlens-logs*/_search", json=body
                )
                response.raise_for_status()
                data = response.json()
            hits = data.get("hits", {}).get("hits", []) if isinstance(data, dict) else []
            samples = [
                {
                    "timestamp": str(hit.get("_source", {}).get("@timestamp", ""))[:64],
                    "message": redact_text(str(hit.get("_source", {}).get("Body", "")))[:300],
                }
                for hit in hits[:MAX_LOG_HITS]
                if isinstance(hit, dict)
            ]
            if not samples:
                return _evidence(
                    key=key,
                    kind="logs",
                    source="elasticsearch",
                    query="reviewlens-logs* bounded window",
                    since=since,
                    until=until,
                    status="missing",
                    missing_reason="no_data",
                    payload={"samples": []},
                )
            raw_total = data.get("hits", {}).get("total")
            total = (
                int(raw_total.get("value", len(samples)))
                if isinstance(raw_total, dict)
                else len(samples)
            )
            return _evidence(
                key=key,
                kind="logs",
                source="elasticsearch",
                query="reviewlens-logs* bounded window",
                since=since,
                until=until,
                status="ok",
                payload={"samples": samples, "total": total},
            )
        except Exception as exc:
            return _evidence(
                key=key,
                kind="logs",
                source="elasticsearch",
                query="reviewlens-logs* bounded window",
                since=since,
                until=until,
                status="missing",
                missing_reason=f"elasticsearch_unavailable:{type(exc).__name__}"[:120],
                payload={},
            )

    async def _collect_traces(
        self, service: str, since: datetime, until: datetime
    ) -> dict[str, Any]:
        key = "ev-traces"
        base_url = self.settings.aiops_jaeger_url.strip().rstrip("/")
        if not base_url:
            return _evidence(
                key=key,
                kind="traces",
                source="jaeger",
                query="bounded service traces",
                since=since,
                until=until,
                status="missing",
                missing_reason="jaeger_not_configured",
                payload={},
            )
        try:
            async with self._client() as client:
                response = await client.get(
                    f"{base_url}/api/traces",
                    params={
                        "service": _safe_service(service),
                        "start": str(int(since.timestamp() * 1_000_000)),
                        "end": str(int(until.timestamp() * 1_000_000)),
                        "limit": str(MAX_TRACE_ITEMS),
                    },
                )
                response.raise_for_status()
                data = response.json()
            traces = data.get("data", []) if isinstance(data, dict) else []
            operations: list[str] = []
            for trace in traces[:MAX_TRACE_ITEMS]:
                for span in trace.get("spans", [])[:20]:
                    name = str(span.get("operationName", ""))[:120]
                    if name and name not in operations:
                        operations.append(name)
            if not traces:
                return _evidence(
                    key=key,
                    kind="traces",
                    source="jaeger",
                    query="bounded service traces",
                    since=since,
                    until=until,
                    status="missing",
                    missing_reason="no_data",
                    payload={"trace_count": 0},
                )
            return _evidence(
                key=key,
                kind="traces",
                source="jaeger",
                query="bounded service traces",
                since=since,
                until=until,
                status="ok",
                payload={"trace_count": len(traces), "operations": operations[:20]},
            )
        except Exception as exc:
            return _evidence(
                key=key,
                kind="traces",
                source="jaeger",
                query="bounded service traces",
                since=since,
                until=until,
                status="missing",
                missing_reason=f"jaeger_unavailable:{type(exc).__name__}"[:120],
                payload={},
            )

    async def _collect_deployments(
        self, service: str, since: datetime, until: datetime
    ) -> dict[str, Any]:
        key = "ev-deployments"
        base_url = self.settings.aiops_pulseapi_base_url.strip().rstrip("/")
        if not base_url:
            return _evidence(
                key=key,
                kind="deployments",
                source="pulseapi-optional",
                query="optional local PulseAPI overview",
                since=since,
                until=until,
                status="missing",
                missing_reason="deployment_source_not_configured",
                payload={},
            )
        headers: dict[str, str] = {}
        if self.settings.aiops_pulseapi_token:
            headers["Authorization"] = f"Bearer {self.settings.aiops_pulseapi_token}"
        try:
            async with self._client() as client:
                response = await client.get(f"{base_url}/api/v1/overview", headers=headers)
                response.raise_for_status()
                data = response.json()
            summary = {
                key_name: redact_text(str(value))[:200]
                for key_name, value in list(data.items())[:15]
                if isinstance(value, (str, int, float, bool))
            } if isinstance(data, dict) else {}
            return _evidence(
                key=key,
                kind="deployments",
                source="pulseapi-optional",
                query="GET /api/v1/overview bounded",
                since=since,
                until=until,
                status="ok" if summary else "missing",
                missing_reason="" if summary else "pulseapi_no_data",
                payload={
                    "service": _safe_service(service),
                    "overview": summary,
                    "points": [[until.timestamp(), 1.0]] if summary else [],
                    "metric": "pulseapi_overview_available",
                },
            )
        except Exception as exc:
            return _evidence(
                key=key,
                kind="deployments",
                source="pulseapi-optional",
                query="GET /api/v1/overview bounded",
                since=since,
                until=until,
                status="missing",
                missing_reason=f"pulseapi_unavailable:{type(exc).__name__}"[:120],
                payload={},
            )
