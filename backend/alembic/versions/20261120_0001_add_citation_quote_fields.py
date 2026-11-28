"""add quote fields to ai_message_citations

Revision ID: 20261120_0001
Revises: cdadb6e6d15a
Create Date: 2026-11-20 15:48:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261120_0001"
down_revision = "cdadb6e6d15a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_message_citations", sa.Column("quote", sa.Text(), nullable=True))
    op.add_column("ai_message_citations", sa.Column("quote_start", sa.Integer(), nullable=True))
    op.add_column("ai_message_citations", sa.Column("quote_end", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_ai_message_citations_quote_fields_all_or_none",
        "ai_message_citations",
        "(quote IS NULL AND quote_start IS NULL AND quote_end IS NULL) "
        "OR (quote IS NOT NULL AND quote_start IS NOT NULL AND quote_end IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_ai_message_citations_quote_range",
        "ai_message_citations",
        "quote_start IS NULL OR (quote_start >= 0 AND quote_end > quote_start)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ai_message_citations_quote_range",
        "ai_message_citations",
        type_="check",
    )
    op.drop_constraint(
        "ck_ai_message_citations_quote_fields_all_or_none",
        "ai_message_citations",
        type_="check",
    )
    op.drop_column("ai_message_citations", "quote_end")
    op.drop_column("ai_message_citations", "quote_start")
    op.drop_column("ai_message_citations", "quote")
