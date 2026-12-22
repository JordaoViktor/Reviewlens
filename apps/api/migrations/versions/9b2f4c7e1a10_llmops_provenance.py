"""llmops provenance fields on agent runs

Revision ID: 9b2f4c7e1a10
Revises: 665a4898622a
Create Date: 2026-12-22 18:30:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "9b2f4c7e1a10"
down_revision: str | Sequence[str] | None = "665a4898622a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("prompt_hash", sa.String(length=64), nullable=False, server_default=""),
    )
    op.add_column(
        "agent_runs",
        sa.Column("input_token_estimate", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "agent_runs",
        sa.Column("output_token_estimate", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "agent_runs",
        sa.Column("schema_failure_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "agent_runs",
        sa.Column("validation_error_count", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("agent_runs", "validation_error_count")
    op.drop_column("agent_runs", "schema_failure_count")
    op.drop_column("agent_runs", "output_token_estimate")
    op.drop_column("agent_runs", "input_token_estimate")
    op.drop_column("agent_runs", "prompt_hash")
