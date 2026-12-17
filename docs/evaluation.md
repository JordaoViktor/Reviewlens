# Evaluation

The versioned synthetic dataset lives in `evals/fixtures/v1/cases` (inputs only) with labels in
`evals/labels/v1` (loaded only after candidates are produced). Fixtures cover Python and
TypeScript/JavaScript, known issues and safe variants, context-dependent false positives,
renames/deletions, a long file, and prompt injection.

## Commands

```bash
make eval-fake     # deterministic static-only vs static+fake-AI on all 12 cases
make eval-local    # optional Ollama comparison; --cases N limits slow local runs
make eval-report   # latest summary
```

Reports are written to `evals/results/` and may be stored in `evaluation_runs` for the dashboard.
`eval-fake` exits non-zero if invariants fail (secret leak, invalid anchor, unvalidated evidence).

## Matching

Candidates match ground truth by exact path, category and overlapping line range, with optional exact
rule ID. Matching is deterministic and greedy; unmatched candidates are false positives, unmatched
labels are false negatives. Per-language, per-category and per-severity metrics are reported.

## Measured results

Deterministic fake provider (all 12 cases, committed report digest `f9a6fc602b6a`):

| Configuration | TP | FP | FN | Precision | Recall | F1 | Anchor rate | Valid evidence |
|---|---|---|---|---|---|---|---|---|
| Static only | 13 | 0 | 5 | 1.00 | 0.7222 | 0.8387 | 1.00 | 1.00 |
| Static + fake AI | 18 | 0 | 0 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

`comparison: recall_delta=0.2778, precision_delta=0.0, false_positives_delta=0`. The fake provider is a
deterministic heuristic used for CI and regression testing; it is not a real LLM and its numbers must
not be presented as model quality.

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
