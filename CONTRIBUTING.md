# Contributing

## Setup

```bash
make bootstrap
createdb reviewlens
make migrate && make seed
```

## Standards

- Typed Python (mypy strict), async I/O at the API boundary, explicit transaction boundaries, UTC.
- Strict TypeScript, accessible components, safe plain-text rendering (no `dangerouslySetInnerHTML`).
- Small, testable services; structured logs; no arbitrary exception swallowing; no hidden mutable
  global state.
- Never execute reviewed repository code, never install PR dependencies, never commit secrets.
- Use ADRs for decisions about queue semantics, scanner isolation, model trust, GitHub authorization
  and gate strategy.

## Before opening a PR

```bash
make lint
make typecheck
make test-all
make test-e2e        # when UI or end-to-end behavior changed
make eval-fake       # when scanners, agents or the gate changed
make check-contracts # when the API contract changed
```

Keep changes focused, include tests for new boundaries, and update docs/ADRs when behavior or limits
change. CI runs on `pull_request` (never `pull_request_target`); do not add live deployment keys or
GitHub App secrets to CI.
