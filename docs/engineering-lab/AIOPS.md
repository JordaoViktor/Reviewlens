# Phase 5 — Local AIOps incident-analysis runbook

## Scope and safety

- Additive AIOps module inside the existing ReviewLens platform (`reviewlens.aiops`) for local incident
  triage; it does not replace the review pipeline or publishing flow.
- **Advisory only**: anomalies are not incidents; hypotheses require explicit operator approval; no
  auto-remediation, commands, restarts, deletes, scaling or code changes are executed.
- Alert labels/annotations, logs and telemetry are untrusted data. They are redacted/bounded on
  ingestion and never treated as instructions. LLM prompts wrap evidence in an explicit untrusted-data
  block and only cite validated evidence; deterministic validation rejects unknown services/evidence,
  out-of-window claims, forbidden action language and unmapped schema/output.
- Read-only bounded telemetry only; missing services are recorded as missing-evidence markers, never
  fabricated. No paid tools/models or cloud services are required.

## Domain model (migration `c4e8a1f2b7d9`)

| Table | Purpose |
|---|---|
| `incidents` | Workspace-scoped incident aggregate: service, severity, status (`open`/`resolved`), dedupe key, counts/timestamps, redacted labels/annotations, `analysis_meta` |
| `incident_alerts` | One row per `(workspace, source, fingerprint)` preserving alert identifiers/timestamps/status, labels, redacted annotations, raw digest and conflict count |
| `incident_evidence` | Bounded evidence snapshot per incident (`evidence_key`, kind, source, query, status/missing reason, observed window, payload, digest) |
| `incident_hypotheses` | Schema-validated, evidence-linked hypotheses with generator/model/prompt, validation state, operator decision fields and audit trail |

## Alert ingestion and dedupe

- `POST /webhooks/alertmanager` accepts Alertmanager webhook v4 JSON. Optional
  `AIOPS_WEBHOOK_TOKEN` (sent as `X-AIOPS-Token` or bearer) is compared with constant-time HMAC；
  outside local/test an unset token is rejected. The configured workspace is `AIOPS_WORKSPACE_SLUG`
  (default `demo`).
- Validation rejects missing/empty/malformed alerts, invalid timestamps/status, duplicate fingerprints,
  missing alertname and >100 alerts with stable error `invalid_alert_payload`.
- Alert fingerprints are unique per workspace/source; repeated deliveries update the same row and
  incident (no duplicate incident). Conflicting updates to the same fingerprint are audited as
  `aiops.alert_conflict`, increment `conflict_count` and keep the latest bounded values. Firing→resolved
  transitions resolve the incident when no alert remains firing; raw status/timestamps/identifiers are
  retained.
- `infra/alertmanager/alertmanager.yml` routes alerts to the webhook; Compose provides an optional
  `alertmanager` service under the `observability` profile with Prometheus alerting configured.

## Bounded telemetry and evidence

`LocalTelemetryProvider` collects in read-only mode with strict time-window validation
(`AIOPS_WINDOW_MAX_MINUTES`, default 120; analyze requests are additionally bounded):

- **Prometheus**: fixed allowlist of PromQL queries (`service_up`, queue depth/oldest age, 5xx ratio,
  LLM p95, failed outcomes) against `/api/v1/query_range`, 60s step, max 240 points; no user-supplied
  PromQL; service values sanitized to `[A-Za-z0-9_.:-]`.
- **Queue**: bounded read-only aggregate of ReviewLens jobs from PostgreSQL (`jobs grouped by state`).
- **Logs**: optional Elasticsearch query over `reviewlens-logs*` with time range, bounded size and
  redacted messages; missing when not configured/unavailable.
- **Traces**: optional Jaeger `/api/traces` bounded by service/time/limit; missing when unavailable.
- **Deployments / optional PulseAPI**: if `AIOPS_PULSEAPI_BASE_URL` is configured, a bounded read-only
  `GET /api/v1/overview` with optional bearer token is recorded; otherwise a missing marker
  `deployment_source_not_configured`. No live PulseAPI call was required for validation.

Every evidence item carries an `evidence_id`, source, query, window, status/missing reason, payload and
digest. Missing telemetry is shown as missing in the incident view and limitations, never invented.

## Anomaly baseline and diagnostic graph

- Minute-bucket deterministic calculator with explicit thresholds/rules for known metrics and a
  median/MAD minute baseline fallback; outputs advisory anomaly records only (`rule`, threshold, value,
  bucket timestamp, evidence id) and never creates an incident.
- LangGraph diagnostic graph: `collect_evidence → detect_anomalies → generate_hypotheses →
  validate_hypotheses`. Deterministic baseline produces evidence-linked hypotheses from anomalies.
  Optional interpreter (`fake` deterministic or local Ollama) receives only the bounded evidence and
  returns strict JSON hypotheses. Timeouts/errors mark `ai_status=unavailable` and keep deterministic
  hypotheses.
- Validation requires: schema-valid draft, exact incident service, non-empty evidence IDs that exist
  and have `status=ok`, summary referencing an evidence ID, window inside the incident analysis window,
  allowed category, and no remediation/action/command language. Invalid drafts are rejected and counted.
- Deterministic risk classification: `data_missing` and `latency` hypotheses are `low` risk; queue/resource
  saturation and other categories are `medium`; availability/error-rate hypotheses are `high` when
  incident severity is high/critical (otherwise medium). AI confidence never lowers deterministic risk.
- For **low-risk** hypotheses only, the system generates a Markdown change proposal (stored on the
  hypothesis as `change_suggestion_markdown`, status `proposed_not_applied`) with incident context,
  linked evidence IDs, proposed observability/runbook/alert-threshold documentation change, validation,
  rollback notes and an explicit "not applied" notice. Medium/high-risk hypotheses get no suggestion.
  Operators can download it from `/incidents` or `GET /api/v1/aiops/incidents/{id}/hypotheses/{hid}/suggestion.md`.
  Approving a hypothesis records triage review only; it never applies the suggested change, runs commands
  or edits repository files. Migration `d1c2e3f4a5b6` adds risk/suggestion columns.
- Missing telemetry yields no fabricated diagnosis; limitations explicitly mark missing evidence.
- Analysis is persisted and audited (`aiops.incident.analyzed`).

## API and dashboard

- `POST /webhooks/alertmanager` — ingest/dedupe Alertmanager alerts.
- `GET /api/v1/aiops/incidents` — workspace-scoped list (filters `status`, `service`, `limit`).
- `GET /api/v1/aiops/incidents/{id}` — alerts, evidence, hypotheses, approval state, AI availability,
  telemetry status, limitations; `approval_required=true`, `auto_remediation=false`.
- `POST /api/v1/aiops/incidents/{id}/analyze` — bounded `{window_minutes, use_ai}` analysis.
- `POST /api/v1/aiops/incidents/{id}/hypotheses/{hypothesis_id}/decision` — operator
  `approve`/`dismiss` (reason required for dismiss); records decision fields and audit event with
  `remediation_executed=false`. Decided hypotheses cannot be changed (409).
- Dashboard: `/incidents` page showing alerts, evidence windows/missing markers, hypotheses, operator
  approve/dismiss, limitations, AI/telemetry status and analysis metadata.

## Evaluation (replay fixtures)

`evals/aiops/incidents-v1.json` contains **explicitly synthetic replay incidents** (5 scenarios: queue
backlog, 5xx error ratio, LLM latency, service availability, insufficient telemetry). Run
`make aiops-eval` (`python -m reviewlens.aiops.cli evaluate`). The evaluator compares:

1. deterministic baseline (no AI);
2. baseline + fake AI (deterministic harness);
3. baseline + deliberately unsupported adversarial interpreter (unknown service/evidence,
   out-of-window, command language) to prove validator rejection.

Measured local result (2026-12-22, `dataset_version=aiops-replay-v1`, report written to
`evals/results/latest-aiops-replay.json`):

| Configuration | Diagnostic accuracy | Evidence validity | FP/incident | Unsupported rejections | MTTA proxy | MTTR proxy |
|---|---|---|---|---|---|---|
| Deterministic baseline | 1.0 | 1.0 | 0.0 | 0 | ~2.6 ms | 696 s (replay fixture) |
| + fake AI | 1.0 | 1.0 | 0.0 | 0 | ~2.0 ms | 696 s |
| + adversarial unsupported AI | 1.0 | 1.0 | 0.0 | 5 | ~1.6 ms | 696 s |

Proxies: MTTA proxy = mean analysis elapsed time in replay; MTTR proxy = mean fixture
`resolved_at - first_alert_at` in replay data. **These are proxies on synthetic replay data, not
production MTTA/MTTR or real incident accuracy claims.** Invariants passed (all retained hypotheses
evidence-valid, unsupported claims rejected, no hypotheses for insufficient data).

## Tests

`tests/unit/test_aiops.py` and `tests/integration/test_aiops_api.py` cover malformed alerts, dedupe,
conflicting updates, injection/redaction, bounded windows/allowlisted Prometheus queries, anomaly
advisory boundaries, validator rejection of unsupported claims, missing telemetry, AI-unavailable
fallback, operator approval/audit/no-remediation, auth workspace scoping and replay evaluation
invariants. See `VERIFICATION.md` for exact counts.

## Operational notes and limitations

- Set `AIOPS_PROMETHEUS_URL=http://prometheus:9090`, `AIOPS_ELASTICSEARCH_URL=http://elasticsearch:9200`
  and `AIOPS_JAEGER_URL=http://jaeger:16686` in Compose when the observability/logs profiles are running;
  otherwise evidence is marked missing. `AIOPS_WEBHOOK_TOKEN` should be set for shared/production use.
- This is a local single-workspace-oriented AIOps copilot; no on-call paging, auto-remediation,
  incident closure automation, multi-cluster topology or production-scale incident history.
- Synthetic replay evaluation is small; AI/fake interpreter is a harness not a real LLM quality claim.
- Docker Compose/Alertmanager runtime ingestion was config-validated (`docker compose config`, YAML)
  but not re-run as a live Alertmanager→webhook test after the Phase 4/5 environment disk/build issue;
  webhook behavior is verified through real HTTP ASGI integration tests.
