"""add fsrs schema and flashcard_reviews table

Revision ID: 20261210_0001
Revises: 20261201_0001
Create Date: 2026-12-10 12:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261210_0001"
down_revision = "20261201_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "flashcard_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("flashcard_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("rating", sa.String(length=16), nullable=False),
        sa.Column("scheduler_used", sa.String(length=16), nullable=False),
        sa.Column(
            "reviewed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column("elapsed_days", sa.Float(), nullable=False),
        sa.Column("scheduled_days", sa.Integer(), nullable=False),
        sa.Column("review_duration_ms", sa.Integer(), nullable=True),
        sa.Column("state_before", sa.String(length=16), nullable=False),
        sa.Column("state_after", sa.String(length=16), nullable=False),
        sa.Column("stability_after", sa.Float(), nullable=True),
        sa.Column("difficulty_after", sa.Float(), nullable=True),
        sa.Column("shadow_scheduled_days", sa.Integer(), nullable=True),
        sa.Column("shadow_stability", sa.Float(), nullable=True),
        sa.Column("shadow_difficulty", sa.Float(), nullable=True),
        sa.Column("shadow_state", sa.String(length=16), nullable=True),
        sa.CheckConstraint(
            "rating IN ('again', 'hard', 'good', 'easy')",
            name="ck_flashcard_reviews_rating",
        ),
        sa.CheckConstraint(
            "scheduler_used IN ('sm2', 'fsrs')",
            name="ck_flashcard_reviews_scheduler_used",
        ),
        sa.CheckConstraint(
            "elapsed_days >= 0",
            name="ck_flashcard_reviews_elapsed_days",
        ),
        sa.CheckConstraint(
            "scheduled_days >= 1",
            name="ck_flashcard_reviews_scheduled_days",
        ),
        sa.CheckConstraint(
            "review_duration_ms IS NULL OR "
            "(review_duration_ms >= 0 AND review_duration_ms <= 3600000)",
            name="ck_flashcard_reviews_duration_ms",
        ),
        sa.CheckConstraint(
            "state_before IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_state_before",
        ),
        sa.CheckConstraint(
            "state_after IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_state_after",
        ),
        sa.CheckConstraint(
            "stability_after IS NULL OR stability_after > 0",
            name="ck_flashcard_reviews_stability_after",
        ),
        sa.CheckConstraint(
            "difficulty_after IS NULL OR "
            "(difficulty_after >= 1.0 AND difficulty_after <= 10.0)",
            name="ck_flashcard_reviews_difficulty_after",
        ),
        sa.CheckConstraint(
            "shadow_scheduled_days IS NULL OR shadow_scheduled_days >= 1",
            name="ck_flashcard_reviews_shadow_scheduled_days",
        ),
        sa.CheckConstraint(
            "shadow_stability IS NULL OR shadow_stability > 0",
            name="ck_flashcard_reviews_shadow_stability",
        ),
        sa.CheckConstraint(
            "shadow_difficulty IS NULL OR "
            "(shadow_difficulty >= 1.0 AND shadow_difficulty <= 10.0)",
            name="ck_flashcard_reviews_shadow_difficulty",
        ),
        sa.CheckConstraint(
            "shadow_state IS NULL OR "
            "shadow_state IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_shadow_state",
        ),
        sa.ForeignKeyConstraint(
            ["flashcard_id"],
            ["flashcards.id"],
            name="fk_flashcard_reviews_flashcard_id_flashcards",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_flashcard_reviews_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_flashcard_reviews"),
    )
    op.create_index(
        "ix_flashcard_reviews_flashcard_reviewed_at",
        "flashcard_reviews",
        ["flashcard_id", sa.text("reviewed_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_flashcard_reviews_document_reviewed_at",
        "flashcard_reviews",
        ["document_id", sa.text("reviewed_at DESC")],
    )

    op.execute("ALTER TABLE flashcard_reviews ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE flashcard_reviews FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_policy ON flashcard_reviews
        FOR ALL
        USING (EXISTS (
            SELECT 1 FROM documents
            WHERE documents.id = flashcard_reviews.document_id
            AND documents.clerk_user_id = current_setting('app.current_user_id', true)
        ));
        """
    )

    op.add_column(
        "flashcards",
        sa.Column(
            "fsrs_state",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'new'"),
        ),
    )
    op.add_column(
        "flashcards",
        sa.Column("fsrs_stability", sa.Float(), nullable=True),
    )
    op.add_column(
        "flashcards",
        sa.Column("fsrs_difficulty", sa.Float(), nullable=True),
    )
    op.add_column(
        "flashcards",
        sa.Column(
            "fsrs_lapses",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "flashcards",
        sa.Column("fsrs_last_review_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "flashcards",
        sa.Column("fsrs_next_review_date", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_flashcards_fsrs_state",
        "flashcards",
        "fsrs_state IN ('new', 'learning', 'review', 'relearning')",
    )
    op.create_check_constraint(
        "ck_flashcards_fsrs_stability",
        "flashcards",
        "fsrs_stability IS NULL OR fsrs_stability > 0",
    )
    op.create_check_constraint(
        "ck_flashcards_fsrs_difficulty",
        "flashcards",
        "fsrs_difficulty IS NULL OR (fsrs_difficulty >= 1.0 AND fsrs_difficulty <= 10.0)",
    )
    op.create_check_constraint(
        "ck_flashcards_fsrs_lapses",
        "flashcards",
        "fsrs_lapses >= 0",
    )

    op.add_column(
        "user_preferences",
        sa.Column(
            "scheduler_algorithm",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'sm2'"),
        ),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "desired_retention",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.90"),
        ),
    )
    op.create_check_constraint(
        "ck_user_preferences_scheduler_algorithm",
        "user_preferences",
        "scheduler_algorithm IN ('sm2', 'fsrs')",
    )
    op.create_check_constraint(
        "ck_user_preferences_desired_retention",
        "user_preferences",
        "desired_retention >= 0.70 AND desired_retention <= 0.97",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_user_preferences_desired_retention",
        "user_preferences",
        type_="check",
    )
    op.drop_constraint(
        "ck_user_preferences_scheduler_algorithm",
        "user_preferences",
        type_="check",
    )
    op.drop_column("user_preferences", "desired_retention")
    op.drop_column("user_preferences", "scheduler_algorithm")

    op.drop_constraint(
        "ck_flashcards_fsrs_lapses",
        "flashcards",
        type_="check",
    )
    op.drop_constraint(
        "ck_flashcards_fsrs_difficulty",
        "flashcards",
        type_="check",
    )
    op.drop_constraint(
        "ck_flashcards_fsrs_stability",
        "flashcards",
        type_="check",
    )
    op.drop_constraint(
        "ck_flashcards_fsrs_state",
        "flashcards",
        type_="check",
    )
    op.drop_column("flashcards", "fsrs_next_review_date")
    op.drop_column("flashcards", "fsrs_last_review_at")
    op.drop_column("flashcards", "fsrs_lapses")
    op.drop_column("flashcards", "fsrs_difficulty")
    op.drop_column("flashcards", "fsrs_stability")
    op.drop_column("flashcards", "fsrs_state")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_policy ON flashcard_reviews;")
    op.execute("ALTER TABLE flashcard_reviews DISABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE flashcard_reviews NO FORCE ROW LEVEL SECURITY;")
    op.drop_index(
        "ix_flashcard_reviews_document_reviewed_at",
        table_name="flashcard_reviews",
    )
    op.drop_index(
        "ix_flashcard_reviews_flashcard_reviewed_at",
        table_name="flashcard_reviews",
    )
    op.drop_table("flashcard_reviews")
