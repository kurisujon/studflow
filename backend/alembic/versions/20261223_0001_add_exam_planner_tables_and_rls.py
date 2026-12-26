"""add exam planner tables and rls

Revision ID: 20261223_0001
Revises: 20261210_0001
Create Date: 2026-12-23 14:48:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261223_0001"
down_revision = "20261210_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "study_sets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("clerk_user_id", sa.String(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "length(trim(title)) >= 1",
            name="ck_study_sets_title_nonempty",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_study_sets"),
    )
    op.create_index(
        "ix_study_sets_clerk_user_id",
        "study_sets",
        ["clerk_user_id"],
    )
    op.execute("ALTER TABLE study_sets ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE study_sets FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_policy ON study_sets
        FOR ALL
        USING (clerk_user_id = current_setting('app.current_user_id', true))
        WITH CHECK (clerk_user_id = current_setting('app.current_user_id', true));
        """
    )

    op.create_table(
        "study_set_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("study_set_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.ForeignKeyConstraint(
            ["study_set_id"],
            ["study_sets.id"],
            name="fk_study_set_documents_study_set_id_study_sets",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_study_set_documents_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_study_set_documents"),
        sa.UniqueConstraint(
            "study_set_id",
            "document_id",
            name="uq_study_set_documents_set_doc",
        ),
    )
    op.create_index(
        "ix_study_set_documents_study_set_id",
        "study_set_documents",
        ["study_set_id"],
    )
    op.create_index(
        "ix_study_set_documents_document_id",
        "study_set_documents",
        ["document_id"],
    )
    op.execute("ALTER TABLE study_set_documents ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE study_set_documents FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_policy ON study_set_documents
        FOR ALL
        USING (
            EXISTS (
                SELECT 1 FROM study_sets
                WHERE study_sets.id = study_set_documents.study_set_id
                AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
            )
            AND EXISTS (
                SELECT 1 FROM documents
                WHERE documents.id = study_set_documents.document_id
                AND documents.clerk_user_id = current_setting('app.current_user_id', true)
            )
        )
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM study_sets
                WHERE study_sets.id = study_set_documents.study_set_id
                AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
            )
            AND EXISTS (
                SELECT 1 FROM documents
                WHERE documents.id = study_set_documents.document_id
                AND documents.clerk_user_id = current_setting('app.current_user_id', true)
            )
        );
        """
    )

    op.create_table(
        "exam_goals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("clerk_user_id", sa.String(), nullable=False),
        sa.Column("study_set_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("exam_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "target_readiness",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.85"),
        ),
        sa.Column("daily_study_minutes", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "length(trim(title)) >= 1",
            name="ck_exam_goals_title_nonempty",
        ),
        sa.CheckConstraint(
            "target_readiness >= 0.50 AND target_readiness <= 0.99",
            name="ck_exam_goals_target_readiness",
        ),
        sa.CheckConstraint(
            "daily_study_minutes IS NULL OR "
            "(daily_study_minutes >= 5 AND daily_study_minutes <= 480)",
            name="ck_exam_goals_daily_study_minutes",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'completed', 'archived')",
            name="ck_exam_goals_status",
        ),
        sa.ForeignKeyConstraint(
            ["study_set_id"],
            ["study_sets.id"],
            name="fk_exam_goals_study_set_id_study_sets",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_exam_goals"),
    )
    op.create_index(
        "ix_exam_goals_clerk_user_id",
        "exam_goals",
        ["clerk_user_id"],
    )
    op.create_index(
        "ix_exam_goals_study_set_id",
        "exam_goals",
        ["study_set_id"],
    )
    op.create_index(
        "ix_exam_goals_user_status_date",
        "exam_goals",
        ["clerk_user_id", "status", "exam_date"],
    )
    op.execute("ALTER TABLE exam_goals ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE exam_goals FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_policy ON exam_goals
        FOR ALL
        USING (clerk_user_id = current_setting('app.current_user_id', true))
        WITH CHECK (
            clerk_user_id = current_setting('app.current_user_id', true)
            AND EXISTS (
                SELECT 1 FROM study_sets
                WHERE study_sets.id = exam_goals.study_set_id
                AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
            )
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation_policy ON exam_goals;")
    op.execute("ALTER TABLE exam_goals DISABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE exam_goals NO FORCE ROW LEVEL SECURITY;")
    op.drop_index("ix_exam_goals_user_status_date", table_name="exam_goals")
    op.drop_index("ix_exam_goals_study_set_id", table_name="exam_goals")
    op.drop_index("ix_exam_goals_clerk_user_id", table_name="exam_goals")
    op.drop_table("exam_goals")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_policy ON study_set_documents;")
    op.execute("ALTER TABLE study_set_documents DISABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE study_set_documents NO FORCE ROW LEVEL SECURITY;")
    op.drop_index("ix_study_set_documents_document_id", table_name="study_set_documents")
    op.drop_index("ix_study_set_documents_study_set_id", table_name="study_set_documents")
    op.drop_table("study_set_documents")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_policy ON study_sets;")
    op.execute("ALTER TABLE study_sets DISABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE study_sets NO FORCE ROW LEVEL SECURITY;")
    op.drop_index("ix_study_sets_clerk_user_id", table_name="study_sets")
    op.drop_table("study_sets")
