# Third-party notices

ReviewLens original code is MIT licensed (see `LICENSE`). The following categories of third-party
components retain their own licenses and terms. Review the current license of each pinned version before
distribution or production use.

## Python runtime and tooling

- FastAPI, Starlette, Uvicorn, Pydantic, SQLAlchemy, Alembic, Psycopg, Celery, Redis client
- HTTPX, PyJWT, cryptography, argon2-cffi, Prometheus client, OpenTelemetry
- LangGraph/LangChain core, the official MCP Python SDK, Tree-sitter and Tree-sitter language packs
- Static analysis: Ruff, Bandit, Semgrep CE (optional, AGPL/commercial terms apply to Semgrep), Gitleaks
- Testing/quality: Pytest, pytest-asyncio, mypy

## JavaScript/TypeScript

- Next.js, React, TanStack Query, Zod, Recharts, Monaco Editor, Lucide icons, Tailwind CSS, ESLint

## Models and data

- Ollama and any downloaded model weights (for example `qwen3:4b`) are governed by their own model
  licenses. ReviewLens does not distribute model weights.
- The synthetic evaluation fixtures and labels are original to this project.

## Rules and containers

- `apps/scanner/rules` and `apps/scanner/configs` are project-owned trusted rules/configs.
- Container base images and pinned tool versions follow their upstream licenses. Pin image digests for
  production and re-review licenses before enabling publishing.
