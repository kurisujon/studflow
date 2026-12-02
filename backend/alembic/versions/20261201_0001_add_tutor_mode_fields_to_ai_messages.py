"""add tutor mode fields to ai_messages

Revision ID: 20261201_0001
Revises: 20261120_0001
Create Date: 2026-12-01 12:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261201_0001"
down_revision = "20261120_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_messages",
        sa.Column(
            "interaction_mode",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'explain'"),
        ),
    )
    op.add_column(
        "ai_messages",
        sa.Column("tutor_metadata", sa.JSON(), nullable=True),
    )
    op.create_check_constraint(
        "ck_ai_messages_interaction_mode",
        "ai_messages",
        "interaction_mode IN ('explain', 'tutor')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ai_messages_interaction_mode",
        "ai_messages",
        type_="check",
    )
    op.drop_column("ai_messages", "tutor_metadata")
    op.drop_column("ai_messages", "interaction_mode")
