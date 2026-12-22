# Phase 3 — LLMOps Runbook

## Prompt bundles and provenance

| Key | Version string | Purpose |
|---|---|---|
| `v1` | `2026-01-v1` | Preserved legacy prompt (default for backward compatibility) |
| `v2` | `2026-12-v2` | Hardened multilingual prompt: explicit untrusted-data handling, verbatim evidence/anchor rules, no fabricated evidence, advisory-only suggestions |

- `LLM_PROMPT_VERSION=v1|v2` selects the active bundle (default `v1`).
- `LLM_PROMPT_CANARY_VERSION=v1|v2` + `LLM_PROMPT_CANARY_PERCENT=0..100` provide deterministic canary
  routing by review run ID (`select_prompt_version`). Set percent to `0` or clear canary for instant
  rollback; `100` promotes the canary immediately.
- Each prompt bundle has a deterministic SHA-256 `prompt_hash` computed from version, instructions and
  agent descriptions. Graph version is pinned as `2026-12-graph-v1`.
- Stored per review: model, model digest, prompt version, prompt hash, graph version in AI coverage;
  per agent: prompt version/hash, input/output token estimates, total token estimate, schema failures,
  validation errors, elapsed ms, candidates, error code.
- AI confidence and suggestions are advisory only. Coverage records `triage_mode=human_only` and
  `ai_suggestions_advisory=true`; only deterministic gate logic and human finding actions change state.

## Instrumentation

- Prometheus: existing LLM calls/latency/timeouts by provider/outcome plus new
  `reviewlens_llm_tokens_total{provider,direction}`,
  `reviewlens_llm_schema_failures_total{provider,agent}`,
  `reviewlens_ai_validation_errors_total{agent}`. Labels are bounded; run IDs and trace IDs stay in
  traces/logs, not metric labels.
- Grafana panels 17–18 cover estimated token usage and schema/validation failures; existing panels
  cover LLM latency/timeouts.
- Logs/traces include prompt/model provenance in coverage and redacted structured logs; no raw prompt
  bodies containing repository content are emitted.

## Evaluation datasets

- `evals/fixtures/v1` / `evals/labels/v1`: original 12 synthetic cases (dev + held-out).
- `evals/fixtures/v2` / `evals/labels/v2`: 19 cases = v1 cases plus Go security/rename-delete,
  pt-BR Python/TypeScript, sanitized realistic safe/unsafe patterns, multilingual prompt injection +
  fabricated-evidence/stale-anchor trap, large-context/degraded-LLM case. Labels are loaded only after
  candidates are produced; fixtures never contain labels.
- Regenerate deterministically from repository root:
  ```bash
  python evals/runner/generate_fixtures.py
  python evals/runner/generate_v2_fixtures.py
  ```
- Reports include per-language, per-locale, per-split, per-category, per-severity metrics; precision,
  recall, F1; anchor validity, evidence validity, duplicate rate; schema failure count/rate; LLM
  timeout events; validation errors; input/output token estimates; estimated cost (0 for local/fake
  providers with explicit `cost_basis`); failure modes; latency p50/p95/mean/max; and per-case outputs.

## Commands

```bash
make eval-prompts    # fake provider, v2 suite, prompt v1 then v2 (no store)
make eval-v2         # fake provider, v2 suite, prompt v2, stored in evaluation_runs
make eval-local      # optional Ollama evaluation; skips AI cleanly when server unavailable
make eval-report     # latest report summary
```

API/UI:
- Owner can trigger synchronous fake-provider runs from `/evaluations` or
  `POST /api/v1/evaluations/run` with `{dataset_version, prompt_version, max_cases?}`.
- `GET /api/v1/evaluations` returns summary rows; `GET /api/v1/evaluations/{id}` returns full case
  outputs. UI "Inspect cases" shows per-case TP/FP/FN, locale/split, latency, AI status.
- UI compares each run with the previous run for the same dataset version (F1/recall/precision delta),
  and displays prompt key/version/hash, graph version, failure modes, per-split/locale metrics and cost.
- Ollama comparisons remain CLI-driven (`--provider ollama --store`) because local inference can be
  slow; results then appear in the same UI for comparison.

## Docker/Compose verification

The stack was rebuilt with Phase 3 and `POST /api/v1/evaluations/run` was exercised against the running
API: 19 v2 cases stored, prompt hash/graph/triage/token/cost/failure-mode shown, list/detail endpoints
behaved as designed, and a review request persisted the new AgentRun provenance fields. The API image
now copies `evals/` and resolves it via `REVIEWLENS_EVALS_DIR`/ancestor candidates so in-container
evaluation works without host path assumptions.

## Measured local results (2026-12-22)

Dataset v2 (19 cases, digest `521f836c3047`, prompt v1 vs v2, fake provider):

| Prompt | Config | TP | FP | FN | Precision | Recall | F1 | Anchor/evidence |
|---|---|---|---|---|---|---|---|---|
| v1 (`2026-01-v1`, hash `f793a87a1879…`) | Static | 19 | 0 | 8 | 1.0 | 0.7037 | 0.8261 | 1.0/1.0 |
| v1 | Static + fake AI | 24 | 0 | 3 | 1.0 | 0.8889 | 0.9412 | 1.0/1.0 |
| v2 (`2026-12-v2`, hash `733046b5b8a4…`) | Static | 19 | 0 | 8 | 1.0 | 0.7037 | 0.8261 | 1.0/1.0 |
| v2 | Static + fake AI | 24 | 0 | 3 | 1.0 | 0.8889 | 0.9412 | 1.0/1.0 |

- Prompt v1/v2 produce identical fake metrics by design: the fake provider is deterministic heuristic
  code and does not consume prompt text. Real prompt quality comparison requires local Ollama; the
  `ollama` run was verified to skip gracefully (`unreachable`) because no local Ollama server was
  running. No remote/paid LLM calls were made.
- Go fixture labels include Semgrep-only rules; Semgrep is unavailable in the local environment, so
  those findings are reported as missed/unavailable rather than false passes (failure mode
  `scanner_unavailable`).
- Prompt injection/fabricated-evidence/stale-anchor cases and existing security tests confirm candidates
  with fabricated paths, out-of-range lines, missing evidence or injected instructions are rejected;
  invariants passed for every run.

## Limitations

- Synthetic small dataset, authored labels, fake provider not a real LLM, heuristic testing/performance
  warnings, no calibrated confidence, and cost is 0/local only. Token estimates are heuristic.
- Local Ollama prompt comparison still requires starting Ollama and pulling a model (not done here to
  avoid unrequested downloads/paid calls).
