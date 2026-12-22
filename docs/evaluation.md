# Evaluation

The versioned synthetic datasets live in `evals/fixtures/v1/cases` and `evals/fixtures/v2/cases`
(inputs only) with labels in `evals/labels/v1` and `evals/labels/v2` (loaded only after candidates are
produced). v1 covers Python/TypeScript/JavaScript, safe variants, context false positives,
renames/deletions, a long file and prompt injection. v2 adds Go security/rename-delete, pt-BR cases,
sanitized realistic patterns, multilingual injection/fabricated-evidence traps and a large-context case.
v1 is retained as the CLI default for backward compatibility; v2 is selectable with `--dataset v2`.

## Commands

```bash
make eval-fake       # deterministic v1 regression (12 cases, prompt v1 default)
make eval-v2         # deterministic v2 suite (19 cases, prompt v2) stored
make eval-prompts    # fake provider on v2 with prompt v1 then v2 (no store)
make eval-local      # optional Ollama comparison; --cases N limits slow local runs
make eval-report     # latest summary
```

Prompt bundles are versioned (`v1` legacy `2026-01-v1`, `v2` hardened `2026-12-v2`) with SHA-256
prompt hashes and a pinned graph version. `LLM_PROMPT_VERSION` selects the active bundle;
`LLM_PROMPT_CANARY_VERSION` + `LLM_PROMPT_CANARY_PERCENT` provide deterministic canary routing and
instant rollback. AI suggestions are advisory only (`triage_mode=human_only`).

Reports are written to `evals/results/` and may be stored in `evaluation_runs`. Owner users can also
trigger fake-provider runs from `/evaluations` or `POST /api/v1/evaluations/run`, inspect per-case
outputs via `GET /api/v1/evaluations/{id}`, and compare prompt/dataset/provider runs in the UI.
`eval-fake` exits non-zero if invariants fail (secret leak, invalid anchor, unvalidated evidence).
Reports include per-split/per-locale metrics, schema failures/rate, LLM timeout events, validation
errors, token estimates, cost basis (0 local/fake), failure modes and per-case AI/prompt provenance.

## Matching

Candidates match ground truth by exact path, category and overlapping line range, with optional exact
rule ID. Matching is deterministic and greedy; unmatched candidates are false positives, unmatched
labels are false negatives. Per-language, per-category and per-severity metrics are reported.

## Measured results

Deterministic fake provider v1 (all 12 cases, report digest `f9a6fc602b6a`):

| Configuration | TP | FP | FN | Precision | Recall | F1 | Anchor rate | Valid evidence |
|---|---|---|---|---|---|---|---|---|
| Static only | 13 | 0 | 5 | 1.00 | 0.7222 | 0.8387 | 1.00 | 1.00 |
| Static + fake AI | 18 | 0 | 0 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

`comparison: recall_delta=0.2778, precision_delta=0.0, false_positives_delta=0`. The fake provider is a
deterministic heuristic used for CI and regression testing; it is not a real LLM and its numbers must
not be presented as model quality.

Deterministic fake provider v2 (19 cases, digest `521f836c3047`, prompt v1 and v2):
Static: TP=19 FP=0 FN=8 precision=1.0 recall=0.7037 F1=0.8261. Static+fake AI: TP=24 FP=0 FN=3
precision=1.0 recall=0.8889 F1=0.9412; anchor/evidence rates 1.0; invariants passed. Prompt v1/v2
fake metrics are identical because the deterministic fake provider does not read prompt text.
Ollama v2 run with no local server gracefully reported `static_plus_ai: skipped (unreachable)` and
invariants passed. See `docs/engineering-lab/LLMOPS.md` for details.

Real local model (`qwen3:4b`, bounded `--cases 2`): static and static+AI both reported
`precision=1.0 recall=1.0`, `anchor_rate=1.0`, `valid_evidence=1.0`, `invariants.passed=true`, with
`p50≈237s` per case. A full 12-case local run exceeded 20 minutes and was not completed.

## Limitations

- Small synthetic dataset; absolute precision/recall are not production estimates.
- Labels are authored for this project.
- Testing and performance agents are heuristics, not measured coverage or benchmarks.
- External scanners run only when installed; missing binaries are recorded as `unavailable`, never as
  zero findings.
- Model confidence is not a calibrated probability.
- Estimated token counts are heuristic; cost is reported as 0 for local/fake providers with explicit
  `cost_basis`; no paid model API was used.
- Semgrep is optional locally; Go Semgrep fixtures report `scanner_unavailable` instead of a false pass.
