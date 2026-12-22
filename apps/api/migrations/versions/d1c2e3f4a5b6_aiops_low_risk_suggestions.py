"""aiops low-risk markdown change suggestions

Revision ID: d1c2e3f4a5b6
Revises: c4e8a1f2b7d9
Create Date: 2026-12-22 22:15:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "d1c2e3f4a5b6"
down_revision: str | Sequence[str] | None = "c4e8a1f2b7d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "incident_hypotheses",
        sa.Column("risk_level", sa.String(length=20), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "incident_hypotheses",
        sa.Column("change_suggestion_markdown", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "incident_hypotheses",
        sa.Column("suggestion_status", sa.String(length=30), nullable=False, server_default="not_generated"),
    )


def downgrade() -> None:
    op.drop_column("incident_hypotheses", "suggestion_status")
    op.drop_column("incident_hypotheses", "change_suggestion_markdown")
    op.drop_column("incident_hypotheses", "risk_level")
