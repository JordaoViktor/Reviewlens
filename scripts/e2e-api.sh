#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="$ROOT/apps/api"
VENV_BIN="$API_DIR/.venv/bin"

export APP_ENV=local
export DEMO_MODE=true
export DATABASE_URL="${E2E_DATABASE_URL:-postgresql+psycopg://localhost:5432/reviewlens_e2e}"
export APP_SESSION_SECRET="reviewlens-e2e-session-secret-0123456789"
export PREVIEW_SIGNING_KEY="reviewlens-e2e-preview-key-0123456789"
export EMBEDDED_WORKER=true
export LLM_PROVIDER=fake
export GITHUB_ENABLED=false
export PUBLISHING_ENABLED=false
export DEMO_ADMIN_EMAIL="demo@reviewlens.local"
export DEMO_ADMIN_PASSWORD="E2eDemoPass!12345"
export ARTIFACT_DIR="/tmp/reviewlens-e2e/artifacts"
export SCANNER_SCRATCH_DIR="/tmp/reviewlens-e2e/scratch"
export LOG_LEVEL="WARNING"

psql -d postgres -q -c "DROP DATABASE IF EXISTS reviewlens_e2e WITH (FORCE);" >/dev/null 2>&1 || true
createdb reviewlens_e2e
rm -rf /tmp/reviewlens-e2e
mkdir -p /tmp/reviewlens-e2e/artifacts /tmp/reviewlens-e2e/scratch

cd "$API_DIR"
"$VENV_BIN/alembic" upgrade head >/dev/null
"$VENV_BIN/python" -m reviewlens.cli seed >/dev/null
"$VENV_BIN/python" -m reviewlens.evaluation.cli --provider fake --results-dir /tmp/reviewlens-e2e/results --store >/dev/null

API_PORT="${E2E_API_PORT:-8000}"
exec "$VENV_BIN/uvicorn" reviewlens.api.app:app --host 127.0.0.1 --port "$API_PORT"
