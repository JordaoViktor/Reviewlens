# Runbook: GitHub webhook errors

## Status codes

| Status | Code | Meaning | Action |
|---|---|---|---|
| 401 | `invalid_signature` | Missing/malformed/wrong HMAC | Verify `GITHUB_WEBHOOK_SECRET` and that the proxy does not alter the body |
| 409 | `delivery_conflict` | Delivery ID reused with a different body digest | Investigate the sender; delivery metadata and audit are retained |
| 403 | `installation_not_found` / `repository_not_found` | Unknown association | Complete installation/repository association; do not auto-create tenants |
| 403 | `installation_not_verified` | Suspended/deleted installation | Re-verify or reinstall |
| 415 | `unsupported_media_type` | Non-JSON content type | Fix the sender/proxy |
| 413 | `payload_too_large` | Body over `MAX_WEBHOOK_BYTES` | Raise the limit deliberately or reduce payload |
| 400 | `webhook_schema_invalid` | Missing/malformed fields | Inspect `webhook_deliveries.metadata_json` (minimal metadata only) |
| 503 | `webhook_not_configured` | Secret or GitHub integration disabled | Configure secrets; expected in the local demo |

## Checks

```sql
SELECT delivery_id, event, action, state, verified_at, metadata_json
FROM webhook_deliveries ORDER BY created_at DESC LIMIT 20;

SELECT action, metadata_json FROM audit_events
WHERE action LIKE 'webhook.%' ORDER BY created_at DESC LIMIT 20;
```

Repeated identical deliveries are acknowledged without duplicate work; repeated events with new
delivery IDs reuse the deterministic run for the same head. If out-of-order events are suspected,
compare `pull_requests.head_sha` with `review_runs.head_sha`; the worker marks mismatched active runs
as `superseded` instead of storing findings.
