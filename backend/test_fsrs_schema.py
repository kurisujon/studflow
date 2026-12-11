from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, StaticPool, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine

from core.auth import CurrentUser, get_current_user
from core.config import Settings
from core.database import get_session
from main import app
from models.tables import (
    Document,
    DocumentStatus,
    Flashcard,
    FlashcardReview,
    UserPreferences,
)
from services.study_service import review_flashcard


BACKEND_DIR = Path(__file__).resolve().parent
MIGRATION_PATH = (
    BACKEND_DIR
    / "alembic"
    / "versions"
    / "20261210_0001_add_fsrs_schema_and_flashcard_reviews.py"
)


class _RecordingOp:
    def __init__(self) -> None:
        self.created_tables: dict[str, tuple[tuple[object, ...], dict[str, object]]] = {}
        self.dropped_tables: list[str] = []
        self.created_indexes: list[tuple[str, str, list[object]]] = []
        self.dropped_indexes: list[tuple[str, str | None]] = []
        self.added_columns: list[tuple[str, object]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.created_checks: list[tuple[str, str, str]] = []
        self.dropped_constraints: list[tuple[str, str, str | None]] = []
        self.executed_sql: list[str] = []

    def create_table(self, name: str, *columns: object, **kwargs: object) -> None:
        self.created_tables[name] = (columns, kwargs)

    def drop_table(self, name: str) -> None:
        self.dropped_tables.append(name)

    def create_index(
        self, name: str, table_name: str, columns: list[object], **_kwargs: object
    ) -> None:
        self.created_indexes.append((name, table_name, columns))

    def drop_index(self, name: str, table_name: str | None = None) -> None:
        self.dropped_indexes.append((name, table_name))

    def add_column(self, table_name: str, column: object) -> None:
        self.added_columns.append((table_name, column))

    def drop_column(self, table_name: str, column_name: str) -> None:
        self.dropped_columns.append((table_name, column_name))

    def create_check_constraint(
        self, name: str, table_name: str, condition: str
    ) -> None:
        self.created_checks.append((name, table_name, condition))

    def drop_constraint(
        self, name: str, table_name: str, type_: str | None = None
    ) -> None:
        self.dropped_constraints.append((name, table_name, type_))

    def execute(self, sql: object) -> None:
        self.executed_sql.append(str(sql))


class FSRSSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(
            self.engine,
            tables=[
                Document.__table__,
                UserPreferences.__table__,
                Flashcard.__table__,
                FlashcardReview.__table__,
            ],
        )
        self.owner = "user_fsrs_owner"
        self.other = "user_fsrs_other"
        self.doc_id = uuid.uuid4()
        self.card_id = uuid.uuid4()

        with Session(self.engine) as session:
            session.add(
                Document(
                    id=self.doc_id,
                    clerk_user_id=self.owner,
                    filename="neurobiology.pdf",
                    file_url="uploads/neurobiology.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.add(
                Flashcard(
                    id=self.card_id,
                    document_id=self.doc_id,
                    front="What drives depolarization?",
                    back="Influx of Na+ ions through voltage-gated channels.",
                    order_index=0,
                )
            )
            session.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _sqlite_commit(self, session: Session, _clerk_user_id: str) -> None:
        session.commit()

    def _override_deps(self, clerk_user_id: str) -> None:
        def _session_dep():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=clerk_user_id,
            email=f"{clerk_user_id}@example.com",
        )
        app.dependency_overrides[get_session] = _session_dep

    def test_settings_fsrs_flags_defaults_and_startup_validation(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.fsrs_shadow_enabled)
        self.assertFalse(default_settings.fsrs_enabled)

        with patch.dict(
            "os.environ",
            {"FSRS_SHADOW_ENABLED": "true", "FSRS_ENABLED": "false"},
            clear=False,
        ):
            shadow_only = Settings(_env_file=None)
            self.assertTrue(shadow_only.fsrs_shadow_enabled)
            self.assertFalse(shadow_only.fsrs_enabled)

        with patch.dict(
            "os.environ",
            {"FSRS_SHADOW_ENABLED": "true", "FSRS_ENABLED": "true"},
            clear=False,
        ):
            both_enabled = Settings(_env_file=None)
            self.assertTrue(both_enabled.fsrs_shadow_enabled)
            self.assertTrue(both_enabled.fsrs_enabled)

        with patch.dict(
            "os.environ",
            {"FSRS_SHADOW_ENABLED": "false", "FSRS_ENABLED": "true"},
            clear=False,
        ):
            with self.assertRaises(ValueError) as ctx:
                Settings(_env_file=None)
            self.assertIn(
                "FSRS_ENABLED requires FSRS_SHADOW_ENABLED=true.",
                str(ctx.exception),
            )

    def test_review_flashcard_calls_commit_and_reassert_rls_and_preserves_sm2(self) -> None:
        with Session(self.engine) as session:
            with patch(
                "services.study_service.commit_and_reassert_rls",
                side_effect=self._sqlite_commit,
            ) as mock_commit:
                missing = review_flashcard(
                    session=session,
                    flashcard_id=uuid.uuid4(),
                    rating="good",
                    clerk_user_id=self.owner,
                )
                self.assertIsNone(missing)
                mock_commit.assert_not_called()

                first = review_flashcard(
                    session=session,
                    flashcard_id=self.card_id,
                    rating="good",
                    clerk_user_id=self.owner,
                )
                self.assertIsNotNone(first)
                assert first is not None
                self.assertEqual(first.interval, 1)
                self.assertEqual(first.repetition, 1)
                self.assertAlmostEqual(first.easiness_factor, 2.5)
                self.assertEqual(mock_commit.call_count, 1)
                self.assertEqual(mock_commit.call_args.args[1], self.owner)

                second = review_flashcard(
                    session=session,
                    flashcard_id=self.card_id,
                    rating="easy",
                    clerk_user_id=self.owner,
                )
                self.assertIsNotNone(second)
                assert second is not None
                self.assertEqual(second.interval, 6)
                self.assertEqual(second.repetition, 2)
                self.assertAlmostEqual(second.easiness_factor, 2.6)
                self.assertEqual(mock_commit.call_count, 2)
                self.assertEqual(mock_commit.call_args.args[1], self.owner)

                third = review_flashcard(
                    session=session,
                    flashcard_id=self.card_id,
                    rating="again",
                    clerk_user_id=self.owner,
                )
                self.assertIsNotNone(third)
                assert third is not None
                self.assertEqual(third.interval, 1)
                self.assertEqual(third.repetition, 0)
                self.assertAlmostEqual(third.easiness_factor, 1.8)
                self.assertEqual(mock_commit.call_count, 3)

    def test_review_flashcard_route_passes_clerk_user_id(self) -> None:
        self._override_deps(self.owner)
        client = TestClient(app)

        with patch(
            "services.study_service.commit_and_reassert_rls",
            side_effect=self._sqlite_commit,
        ) as mock_commit:
            response = client.post(
                f"/api/study/flashcards/{self.card_id}/review",
                json={"rating": "good"},
            )
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["interval"], 1)
            self.assertEqual(payload["repetition"], 1)
            self.assertEqual(mock_commit.call_count, 1)
            self.assertEqual(mock_commit.call_args.args[1], self.owner)

        self._override_deps(self.other)
        forbidden_resp = client.post(
            f"/api/study/flashcards/{self.card_id}/review",
            json={"rating": "good"},
        )
        self.assertEqual(forbidden_resp.status_code, 404)

    def test_sqlmodel_columns_defaults_and_constraints(self) -> None:
        # UserPreferences additive columns, defaults, and untouched legacy defaults.
        prefs_table = UserPreferences.__table__
        self.assertEqual(
            {
                c.name
                for c in prefs_table.constraints
                if isinstance(c, CheckConstraint)
            },
            {
                "ck_user_preferences_scheduler_algorithm",
                "ck_user_preferences_desired_retention",
            },
        )
        self.assertIn("sm2", str(prefs_table.c.scheduler_algorithm.server_default.arg))
        self.assertIn("0.9", str(prefs_table.c.desired_retention.server_default.arg))

        # Flashcard additive columns, defaults, and timezone-aware timestamps.
        fc_table = Flashcard.__table__
        self.assertEqual(
            {c.name for c in fc_table.constraints if isinstance(c, CheckConstraint)},
            {
                "ck_flashcards_fsrs_state",
                "ck_flashcards_fsrs_stability",
                "ck_flashcards_fsrs_difficulty",
                "ck_flashcards_fsrs_lapses",
            },
        )
        self.assertIn("new", str(fc_table.c.fsrs_state.server_default.arg))
        self.assertEqual(str(fc_table.c.fsrs_lapses.server_default.arg), "0")
        self.assertTrue(fc_table.c.fsrs_last_review_at.type.timezone)
        self.assertTrue(fc_table.c.fsrs_next_review_date.type.timezone)

        # FlashcardReview columns, constraints, and composite indexes.
        fr_table = FlashcardReview.__table__
        self.assertEqual(len(fr_table.columns), 17)
        self.assertTrue(fr_table.c.reviewed_at.type.timezone)
        self.assertIsNotNone(fr_table.c.reviewed_at.server_default)
        self.assertEqual(
            {c.name for c in fr_table.constraints if isinstance(c, CheckConstraint)},
            {
                "ck_flashcard_reviews_rating",
                "ck_flashcard_reviews_scheduler_used",
                "ck_flashcard_reviews_elapsed_days",
                "ck_flashcard_reviews_scheduled_days",
                "ck_flashcard_reviews_duration_ms",
                "ck_flashcard_reviews_state_before",
                "ck_flashcard_reviews_state_after",
                "ck_flashcard_reviews_stability_after",
                "ck_flashcard_reviews_difficulty_after",
                "ck_flashcard_reviews_shadow_scheduled_days",
                "ck_flashcard_reviews_shadow_stability",
                "ck_flashcard_reviews_shadow_difficulty",
                "ck_flashcard_reviews_shadow_state",
            },
        )
        self.assertEqual(
            {idx.name for idx in fr_table.indexes},
            {
                "ix_flashcard_reviews_flashcard_reviewed_at",
                "ix_flashcard_reviews_document_reviewed_at",
            },
        )

        # SQLite raw SQL insert verifies server_defaults on user_preferences and flashcards.
        with Session(self.engine) as session:
            pref_id = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO user_preferences "
                    "(id, clerk_user_id, theme, daily_review_goal, sm2_aggressiveness, created_at, updated_at) "
                    "VALUES (:id, :uid, 'system', 20, 2.5, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"id": pref_id.hex, "uid": self.owner},
            )
            session.commit()
            loaded_pref = session.get(UserPreferences, pref_id)
            self.assertIsNotNone(loaded_pref)
            assert loaded_pref is not None
            self.assertEqual(loaded_pref.scheduler_algorithm, "sm2")
            self.assertAlmostEqual(loaded_pref.desired_retention, 0.90)
            self.assertEqual(loaded_pref.daily_review_goal, 20)
            self.assertAlmostEqual(loaded_pref.sm2_aggressiveness, 2.5)

            loaded_card = session.get(Flashcard, self.card_id)
            self.assertIsNotNone(loaded_card)
            assert loaded_card is not None
            self.assertEqual(loaded_card.fsrs_state, "new")
            self.assertEqual(loaded_card.fsrs_lapses, 0)
            self.assertIsNone(loaded_card.fsrs_stability)
            self.assertIsNone(loaded_card.fsrs_difficulty)
            self.assertIsNone(loaded_card.fsrs_last_review_at)
            self.assertIsNone(loaded_card.fsrs_next_review_date)

            # Invalid CHECK values fail at DB constraint level.
            invalid_review = FlashcardReview(
                flashcard_id=self.card_id,
                document_id=self.doc_id,
                rating="invalid",
                scheduler_used="sm2",
                elapsed_days=0.0,
                scheduled_days=1,
                state_before="new",
                state_after="learning",
            )
            session.add(invalid_review)
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            invalid_prefs = UserPreferences(
                clerk_user_id="bad_ret_user",
                desired_retention=0.50,
            )
            session.add(invalid_prefs)
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

    def test_alembic_single_head_and_migration_upgrade_downgrade_contract(self) -> None:
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        self.assertEqual(script.get_heads(), ["20261210_0001"])
        rev = script.get_revision("20261210_0001")
        self.assertEqual(rev.down_revision, "20261201_0001")

        spec = importlib.util.spec_from_file_location("mig_20261210_0001", MIGRATION_PATH)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.assertEqual(module.revision, "20261210_0001")
        self.assertEqual(module.down_revision, "20261201_0001")

        recording_op = _RecordingOp()
        with patch.object(module, "op", recording_op):
            module.upgrade()

        self.assertIn("flashcard_reviews", recording_op.created_tables)
        table_items, _ = recording_op.created_tables["flashcard_reviews"]
        col_names = [
            item.name
            for item in table_items
            if hasattr(item, "type") and hasattr(item, "name")
        ]
        self.assertEqual(
            col_names,
            [
                "id",
                "flashcard_id",
                "document_id",
                "rating",
                "scheduler_used",
                "reviewed_at",
                "elapsed_days",
                "scheduled_days",
                "review_duration_ms",
                "state_before",
                "state_after",
                "stability_after",
                "difficulty_after",
                "shadow_scheduled_days",
                "shadow_stability",
                "shadow_difficulty",
                "shadow_state",
            ],
        )
        table_checks = {
            item.name
            for item in table_items
            if item.__class__.__name__ == "CheckConstraint"
        }
        self.assertEqual(len(table_checks), 13)

        self.assertEqual(
            [(name, tbl) for name, tbl, _ in recording_op.created_indexes],
            [
                ("ix_flashcard_reviews_flashcard_reviewed_at", "flashcard_reviews"),
                ("ix_flashcard_reviews_document_reviewed_at", "flashcard_reviews"),
            ],
        )
        self.assertEqual(
            [str(col) for col in recording_op.created_indexes[0][2]],
            ["flashcard_id", "reviewed_at DESC", "id DESC"],
        )
        self.assertEqual(
            [str(col) for col in recording_op.created_indexes[1][2]],
            ["document_id", "reviewed_at DESC"],
        )

        sql_blob = "\n".join(recording_op.executed_sql)
        self.assertIn("ALTER TABLE flashcard_reviews ENABLE ROW LEVEL SECURITY;", sql_blob)
        self.assertIn("ALTER TABLE flashcard_reviews FORCE ROW LEVEL SECURITY;", sql_blob)
        self.assertIn("CREATE POLICY tenant_isolation_policy ON flashcard_reviews", sql_blob)
        self.assertIn("documents.id = flashcard_reviews.document_id", sql_blob)
        self.assertIn(
            "documents.clerk_user_id = current_setting('app.current_user_id', true)",
            sql_blob,
        )

        added_fc_cols = [
            col.name for tbl, col in recording_op.added_columns if tbl == "flashcards"
        ]
        self.assertEqual(
            added_fc_cols,
            [
                "fsrs_state",
                "fsrs_stability",
                "fsrs_difficulty",
                "fsrs_lapses",
                "fsrs_last_review_at",
                "fsrs_next_review_date",
            ],
        )
        added_pref_cols = [
            col.name
            for tbl, col in recording_op.added_columns
            if tbl == "user_preferences"
        ]
        self.assertEqual(
            added_pref_cols,
            ["scheduler_algorithm", "desired_retention"],
        )
        self.assertEqual(
            {name for name, _, _ in recording_op.created_checks},
            {
                "ck_flashcards_fsrs_state",
                "ck_flashcards_fsrs_stability",
                "ck_flashcards_fsrs_difficulty",
                "ck_flashcards_fsrs_lapses",
                "ck_user_preferences_scheduler_algorithm",
                "ck_user_preferences_desired_retention",
            },
        )

        # Verify symmetric downgrade removes everything added by upgrade.
        downgrade_op = _RecordingOp()
        with patch.object(module, "op", downgrade_op):
            module.downgrade()

        downgrade_sql = "\n".join(downgrade_op.executed_sql)
        self.assertIn(
            "DROP POLICY IF EXISTS tenant_isolation_policy ON flashcard_reviews;",
            downgrade_sql,
        )
        self.assertIn("ALTER TABLE flashcard_reviews DISABLE ROW LEVEL SECURITY;", downgrade_sql)
        self.assertIn("ALTER TABLE flashcard_reviews NO FORCE ROW LEVEL SECURITY;", downgrade_sql)
        self.assertEqual(
            downgrade_op.dropped_indexes,
            [
                ("ix_flashcard_reviews_document_reviewed_at", "flashcard_reviews"),
                ("ix_flashcard_reviews_flashcard_reviewed_at", "flashcard_reviews"),
            ],
        )
        self.assertEqual(downgrade_op.dropped_tables, ["flashcard_reviews"])
        self.assertEqual(
            {(name, tbl) for name, tbl, _ in downgrade_op.dropped_constraints},
            {(name, tbl) for name, tbl, _ in recording_op.created_checks},
        )
        self.assertEqual(
            {(tbl, col) for tbl, col in downgrade_op.dropped_columns},
            {(tbl, col.name) for tbl, col in recording_op.added_columns},
        )


if __name__ == "__main__":
    unittest.main()
