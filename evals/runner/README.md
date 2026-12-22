# Evaluation harness

The evaluation runner is implemented as part of the `reviewlens` Python package
(`apps/api/src/reviewlens/evaluation/runner.py`). This directory keeps the
versioned synthetic fixtures, labels and report artifacts.

```bash
# from repository root
python evals/runner/generate_fixtures.py      # regenerate v1 fixtures/labels deterministically
python evals/runner/generate_v2_fixtures.py  # regenerate v2 (v1 + Go/pt-BR/traps/realism)
make eval-fake                               # deterministic v1 static + fake AI comparison
make eval-v2                                 # deterministic v2 suite with prompt v2
make eval-prompts                            # fake provider v2 with prompt v1 then v2
make eval-local                              # optional Ollama comparison (skips if unavailable)
make eval-report                             # print the latest report summary
```

Fixtures under `evals/fixtures/v1/` never contain labels. Labels live in
`evals/labels/v1/` and are loaded only after scanner/AI candidates are produced.
