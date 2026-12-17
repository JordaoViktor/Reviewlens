from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from tests.conftest import TEST_DATABASE_URL

API_DIR = Path(__file__).resolve().parents[2]


def _sync_url(url: str) -> str:
    return url


@pytest.mark.integration
def test_alembic_upgrade_from_empty_database_and_downgrade() -> None:
    db_name = f"reviewlens_mig_{uuid.uuid4().hex[:8]}"
    admin_dsn = TEST_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")
    admin_dsn = admin_dsn.rsplit("/", 1)[0] + "/postgres"
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{db_name}"')
    except psycopg.Error as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"cannot create temporary database: {exc}")
    temp_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + f"/{db_name}"
    try:
        cfg = Config(str(API_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(API_DIR / "migrations"))
        cfg.set_main_option("sqlalchemy.url", temp_url.replace("%", "%%"))
        command.upgrade(cfg, "head")
        engine = create_engine(_sync_url(temp_url))
        try:
            inspector = inspect(engine)
            tables = set(inspector.get_table_names())
            expected = {
                "users",
                "workspaces",
                "memberships",
                "sessions",
                "api_tokens",
                "installations",
                "repositories",
                "pull_requests",
                "webhook_deliveries",
                "policies",
                "review_runs",
                "outbox_events",
                "jobs",
                "scanner_runs",
                "agent_runs",
                "findings",
                "finding_actions",
                "review_publications",
                "audit_events",
                "evaluation_runs",
                "alembic_version",
            }
            assert expected <= tables
            unique_constraints = {
                c["name"]
                for c in inspector.get_unique_constraints("review_runs")
            }
            assert "uq_review_runs_idempotency_key" in unique_constraints
            run_indexes = {i["name"] for i in inspector.get_indexes("review_runs")}
            assert "ix_review_runs_repo_head_status" in run_indexes
            finding_indexes = {i["name"] for i in inspector.get_indexes("findings")}
            assert "ix_findings_run_severity" in finding_indexes
        finally:
            engine.dispose()
        command.downgrade(cfg, "base")
        engine = create_engine(_sync_url(temp_url))
        try:
            remaining = set(inspect(engine).get_table_names())
            assert remaining <= {"alembic_version"}
        finally:
            engine.dispose()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
