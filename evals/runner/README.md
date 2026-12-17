# Evaluation harness

The evaluation runner is implemented as part of the `reviewlens` Python package
(`apps/api/src/reviewlens/evaluation/runner.py`). This directory keeps the
versioned synthetic fixtures, labels and report artifacts.

```bash
# from repository root
python evals/runner/generate_fixtures.py   # regenerate v1 fixtures/labels deterministically
make eval-fake                             # deterministic static + fake AI comparison
make eval-local                            # optional Ollama comparison (skips if unavailable)
make eval-report                           # print the latest report summary
```

Fixtures under `evals/fixtures/v1/` never contain labels. Labels live in
`evals/labels/v1/` and are loaded only after scanner/AI candidates are produced.
