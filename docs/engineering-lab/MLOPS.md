# Phase 4 — MLOps Runbook (advisory pre-review triage)

## Scope and safety

- Model goal: `needs_extra_review` advisory hint from deterministic pre-review features (diff size,
  languages, test/config changes, static finding counts, scanner coverage/failures). It predicts
  whether a human reviewer should spend extra attention.
- **Advisory only**: the model never approves, merges, rewrites code or changes the deterministic gate.
  Coverage records `ml_advisory.advisory=true`; the gate/finding/triage flow is unchanged.
- No paid tracking or model APIs. MLflow runs locally over a sqlite tracking store; training artifacts
  and the registry live under `model-artifacts/` (git-ignored). No cloud MLflow, no remote training.
- No automatic retraining, promotion or rollback. Training only registers a candidate; promotion and
  rollback are explicit CLI actions.

## Dataset

- Version `needs-review-v1`, feature schema `needs-review-features-v1`, label rubric
  `needs-review-label-v1`.
- Source: the v2 synthetic review fixtures (19 cases, dev + held-out) plus authored labels. Fixtures
  never contain labels; labels are loaded only to build the offline dataset.
- Label: `needs_extra_review=true` when any authored label is critical/high, or at least 3 labels are
  medium/high/critical. This is a curated rubric proxy, not a production human outcome.
- Features are extracted deterministically from the parsed diff, static findings and scanner statuses.
  No label field, file path, repository content, snippet or AI output is used as a feature.
- Split discipline: grouped by case (`group=case_id`); dev cases train, held-out cases test; group
  overlap is asserted to be empty; labels are kept out of the feature vector.
- Committed dataset: `mlops/datasets/needs-review-v1.json` (digest `6334de1beb9f30c5…`). Regeneration:
  `make ml-dataset` (may change the digest if local scanner availability/versions change; training and
  the worker use the schema, not the digest).

## Training, tracking and registry

```bash
uv sync --all-groups --extra mlops   # scikit-learn + mlflow (local only)
make ml-dataset                      # build/refresh the committed dataset
make ml-train                        # StandardScaler+LogisticRegression vs DummyClassifier
make ml-status                       # registry: active/candidate/runs/history
make ml-promote ML_MODEL_VERSION=... # manual promotion after evaluation
make ml-rollback                     # manual rollback to the previous promoted model
make ml-drift                        # explainable mean-shift report vs active model
```

- Training logs a local MLflow run (params: dataset digest/version, feature schema, seed, model family,
  class weight; metrics: test accuracy/precision/recall/F1/ROC-AUC plus dummy baselines; artifacts:
  model JSON and full report JSON).
- Registry `model-artifacts/registry.json` stores every candidate with status, metrics, dataset digest,
  MLflow run id and artifact paths. `active` stays empty until an explicit promotion. Promotion writes
  `model-artifacts/active.json`; rollback restores the previous promoted model.
- Registered candidates require passing invariants (binary labels, disjoint groups, schema match,
  non-empty splits, finite values); rejected runs cannot be promoted.

## Advisory inference in the worker

- After deterministic scanning, the worker computes the same bounded features and calls
  `predict_needs_extra_review` with `ML_MODEL_PATH` (stdlib-only sigmoid over stored coefficients; no
  sklearn, no MLflow, no network at inference).
- If the model is missing/invalid, status is `unavailable` and the review proceeds normally. If
  disabled, status is `disabled`. The result is stored in `review_runs.coverage.ml_advisory` and
  exported as `reviewlens_ml_advisory_predictions_total{status,label}` and
  `reviewlens_ml_advisory_score{model_version}`; Grafana panel 19 covers it.
- `ML_MODEL_PATH` defaults to `model-artifacts/active.json` (in Compose `/app/model-artifacts/...`). The
  Compose image does not ship a model or the mlops extra; mount a promoted model read-only to enable it.

## Measured local result (2026-12-22)

Dataset `needs-review-v1` (19 cases, 12 dev / 7 held-out, 7 positives / 12 negatives, digest
`6334de1beb9f30c5`), seed 42, local MLflow sqlite:

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC |
|---|---|---|---|---|---|
| DummyClassifier (most frequent) | 0.5714 | 0.0 | 0.0 | 0.0 | — |
| LogisticRegression(class_weight=balanced) | 0.7143 | 0.6667 | 0.6667 | 0.6667 | 0.9167 |

Improvement over dummy F1: `+0.6667`. Confusion matrix (test): `[[3,1],[1,2]]`. Invariants passed
(labels binary, group split disjoint, schema match, finite values). Promotion/promotion/rollback and
mean-shift drift detection were exercised with seed-7 candidate; drift on a shifted copy flagged 3+
features. These numbers are from a tiny curated dataset and are not production quality claims.

## Monitoring and degradation

- `make ml-drift` compares current dataset feature means against the active model training means using
  an explainable rule: `abs(mean_shift) > max(0.5, 0.25 * abs(reference_mean))`. Output lists drifted
  features, the active model version and its evaluation metrics. It is advisory and never retrains.
- Rollback criteria (documented, manual): rollback when a promoted candidate degrades measured
  held-out F1/recall below the previous model or when drift/coverage indicates feature shift. Use
  `make ml-rollback`; no automatic action.

## Limitations

- Small curated dataset, proxy label, simple linear model and heuristic features.
- Feature counts depend on local scanner availability/versions (e.g. Semgrep unavailable locally); the
  committed digest reflects this environment.
- Model scores are not calibrated probabilities or production SLAs.
