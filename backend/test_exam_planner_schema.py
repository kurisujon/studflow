from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, Index, StaticPool, UniqueConstraint, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine

from core.config import Settings
from models.tables import (
    Document,
    DocumentStatus,
    ExamGoal,
    StudySet,
    StudySetDocument,
)


BACKEND_DIR = Path(__file__).resolve().parent
MIGRATION_PATH = (
    BACKEND_DIR
    / "alembic"
    / "versions"
    / "20261223_0001_add_exam_planner_tables_and_rls.py"
)


class _RecordingOp:
    def __init__(self) -> None:
        self.created_tables: dict[str, tuple[tuple[object, ...], dict[str, object]]] = {}
        self.dropped_tables: list[str] = []
        self.created_indexes: list[tuple[str, str, list[object]]] = []
        self.dropped_indexes: list[tuple[str, str | None]] = []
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

    def execute(self, sql: object) -> None:
        self.executed_sql.append(str(sql))


class ExamPlannerSchemaTests(unittest.TestCase):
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
                StudySet.__table__,
                StudySetDocument.__table__,
                ExamGoal.__table__,
            ],
        )
        self.owner = "user_f5_owner"
        self.doc_id = uuid.uuid4()
        self.doc_id_2 = uuid.uuid4()
        with Session(self.engine) as session:
            session.add(
                Document(
                    id=self.doc_id,
                    clerk_user_id=self.owner,
                    filename="anatomy.pdf",
                    file_url="uploads/anatomy.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.add(
                Document(
                    id=self.doc_id_2,
                    clerk_user_id=self.owner,
                    filename="physiology.pdf",
                    file_url="uploads/physiology.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.commit()

    def test_settings_exam_planner_flag_default_and_env_override(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.exam_planner_enabled)

        with patch.dict(
            "os.environ",
            {"EXAM_PLANNER_ENABLED": "true"},
            clear=False,
        ):
            enabled_settings = Settings(_env_file=None)
            self.assertTrue(enabled_settings.exam_planner_enabled)

    def test_orm_tables_constraints_defaults_and_unique_contract(self) -> None:
        study_sets_tbl = StudySet.__table__
        links_tbl = StudySetDocument.__table__
        goals_tbl = ExamGoal.__table__

        self.assertEqual(
            {c.name for c in study_sets_tbl.constraints if isinstance(c, CheckConstraint)},
            {"ck_study_sets_title_nonempty"},
        )
        self.assertIn(
            "uq_study_set_documents_set_doc",
            {c.name for c in links_tbl.constraints if isinstance(c, UniqueConstraint)},
        )
        self.assertEqual(
            {c.name for c in goals_tbl.constraints if isinstance(c, CheckConstraint)},
            {
                "ck_exam_goals_title_nonempty",
                "ck_exam_goals_target_readiness",
                "ck_exam_goals_daily_study_minutes",
                "ck_exam_goals_status",
            },
        )
        self.assertIn(
            "ix_exam_goals_user_status_date",
            {idx.name for idx in goals_tbl.indexes if isinstance(idx, Index)},
        )

        # Raw SQL insert verifies server_defaults on study_sets and exam_goals.
        set_id = uuid.uuid4()
        goal_id = uuid.uuid4()
        exam_dt = datetime(2027, 6, 1, 9, 0, tzinfo=timezone.utc)
        with Session(self.engine) as session:
            session.execute(
                text(
                    "INSERT INTO study_sets (id, clerk_user_id, title) "
                    "VALUES (:id, :uid, 'Midterm Set')"
                ),
                {"id": set_id.hex, "uid": self.owner},
            )
            session.execute(
                text(
                    "INSERT INTO exam_goals (id, clerk_user_id, study_set_id, title, exam_date) "
                    "VALUES (:id, :uid, :set_id, 'Midterm Exam', :exam_date)"
                ),
                {
                    "id": goal_id.hex,
                    "uid": self.owner,
                    "set_id": set_id.hex,
                    "exam_date": exam_dt,
                },
            )
            session.commit()

            loaded_set = session.get(StudySet, set_id)
            loaded_goal = session.get(ExamGoal, goal_id)
            self.assertIsNotNone(loaded_set)
            self.assertIsNotNone(loaded_goal)
            assert loaded_set is not None and loaded_goal is not None
            self.assertIsNotNone(loaded_set.created_at)
            self.assertIsNotNone(loaded_set.updated_at)
            self.assertAlmostEqual(loaded_goal.target_readiness, 0.85)
            self.assertIsNone(loaded_goal.daily_study_minutes)
            self.assertEqual(loaded_goal.status, "active")

            # Valid StudySetDocument link succeeds, duplicate raises IntegrityError.
            session.add(StudySetDocument(study_set_id=set_id, document_id=self.doc_id))
            session.commit()

            session.add(StudySetDocument(study_set_id=set_id, document_id=self.doc_id))
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            # Blank StudySet title fails CHECK.
            session.add(StudySet(clerk_user_id=self.owner, title="   "))
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            # Blank ExamGoal title fails CHECK.
            session.add(
                ExamGoal(
                    clerk_user_id=self.owner,
                    study_set_id=set_id,
                    title="   ",
                    exam_date=exam_dt,
                )
            )
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            # target_readiness out of [0.50, 0.99] fails CHECK.
            for bad_readiness in (0.49, 1.00):
                session.add(
                    ExamGoal(
                        clerk_user_id=self.owner,
                        study_set_id=set_id,
                        title="Bad Readiness",
                        exam_date=exam_dt,
                        target_readiness=bad_readiness,
                    )
                )
                with self.assertRaises(IntegrityError):
                    session.commit()
                session.rollback()

            # daily_study_minutes out of [5, 480] fails CHECK (None & boundary succeed).
            for bad_minutes in (4, 481):
                session.add(
                    ExamGoal(
                        clerk_user_id=self.owner,
                        study_set_id=set_id,
                        title="Bad Minutes",
                        exam_date=exam_dt,
                        daily_study_minutes=bad_minutes,
                    )
                )
                with self.assertRaises(IntegrityError):
                    session.commit()
                session.rollback()

            # Invalid status fails CHECK.
            session.add(
                ExamGoal(
                    clerk_user_id=self.owner,
                    study_set_id=set_id,
                    title="Bad Status",
                    exam_date=exam_dt,
                    status="paused",
                )
            )
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            # Boundary valid row succeeds.
            valid_goal = ExamGoal(
                clerk_user_id=self.owner,
                study_set_id=set_id,
                title="Valid Boundary",
                exam_date=exam_dt,
                target_readiness=0.99,
                daily_study_minutes=480,
                status="completed",
            )
            session.add(valid_goal)
            session.commit()

    def test_alembic_single_head_and_migration_upgrade_downgrade_contract(self) -> None:
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        self.assertEqual(len(script.get_heads()), 1)
        self.assertIn("20261223_0001", {r.revision for r in script.walk_revisions()})
        rev = script.get_revision("20261223_0001")
        self.assertEqual(rev.down_revision, "20261210_0001")

        spec = importlib.util.spec_from_file_location("mig_20261223_0001", MIGRATION_PATH)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.assertEqual(module.revision, "20261223_0001")
        self.assertEqual(module.down_revision, "20261210_0001")

        recording_op = _RecordingOp()
        with patch.object(module, "op", recording_op):
            module.upgrade()

        self.assertEqual(
            list(recording_op.created_tables.keys()),
            ["study_sets", "study_set_documents", "exam_goals"],
        )

        # Verify columns & constraints across all 3 created tables.
        def _col_names(tbl: str) -> list[str]:
            items, _ = recording_op.created_tables[tbl]
            return [
                item.name
                for item in items
                if hasattr(item, "type") and hasattr(item, "name")
            ]

        def _constraint_names(tbl: str) -> set[str]:
            items, _ = recording_op.created_tables[tbl]
            return {
                item.name
                for item in items
                if item.__class__.__name__ in {"CheckConstraint", "UniqueConstraint"}
            }

        self.assertEqual(
            _col_names("study_sets"),
            ["id", "clerk_user_id", "title", "description", "created_at", "updated_at"],
        )
        self.assertEqual(
            _col_names("study_set_documents"),
            ["id", "study_set_id", "document_id", "created_at"],
        )
        self.assertEqual(
            _col_names("exam_goals"),
            [
                "id",
                "clerk_user_id",
                "study_set_id",
                "title",
                "exam_date",
                "target_readiness",
                "daily_study_minutes",
                "status",
                "created_at",
                "updated_at",
            ],
        )
        self.assertEqual(_constraint_names("study_sets"), {"ck_study_sets_title_nonempty"})
        self.assertEqual(_constraint_names("study_set_documents"), {"uq_study_set_documents_set_doc"})
        self.assertEqual(
            _constraint_names("exam_goals"),
            {
                "ck_exam_goals_title_nonempty",
                "ck_exam_goals_target_readiness",
                "ck_exam_goals_daily_study_minutes",
                "ck_exam_goals_status",
            },
        )

        self.assertEqual(
            [(name, tbl) for name, tbl, _ in recording_op.created_indexes],
            [
                ("ix_study_sets_clerk_user_id", "study_sets"),
                ("ix_study_set_documents_study_set_id", "study_set_documents"),
                ("ix_study_set_documents_document_id", "study_set_documents"),
                ("ix_exam_goals_clerk_user_id", "exam_goals"),
                ("ix_exam_goals_study_set_id", "exam_goals"),
                ("ix_exam_goals_user_status_date", "exam_goals"),
            ],
        )

        sql_blob = "\n".join(recording_op.executed_sql)
        for tbl in ("study_sets", "study_set_documents", "exam_goals"):
            self.assertIn(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;", sql_blob)
            self.assertIn(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;", sql_blob)
            self.assertIn(f"CREATE POLICY tenant_isolation_policy ON {tbl}", sql_blob)
        self.assertIn("WHERE study_sets.id = study_set_documents.study_set_id", sql_blob)
        self.assertIn("WHERE documents.id = study_set_documents.document_id", sql_blob)
        self.assertIn("WHERE study_sets.id = exam_goals.study_set_id", sql_blob)

        # Verify symmetric reverse-FK downgrade drops everything cleanly.
        downgrade_op = _RecordingOp()
        with patch.object(module, "op", downgrade_op):
            module.downgrade()

        downgrade_sql = "\n".join(downgrade_op.executed_sql)
        for tbl in ("exam_goals", "study_set_documents", "study_sets"):
            self.assertIn(f"DROP POLICY IF EXISTS tenant_isolation_policy ON {tbl};", downgrade_sql)
            self.assertIn(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;", downgrade_sql)
            self.assertIn(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;", downgrade_sql)

        self.assertEqual(
            downgrade_op.dropped_tables,
            ["exam_goals", "study_set_documents", "study_sets"],
        )
        self.assertEqual(
            downgrade_op.dropped_indexes,
            [
                ("ix_exam_goals_user_status_date", "exam_goals"),
                ("ix_exam_goals_study_set_id", "exam_goals"),
                ("ix_exam_goals_clerk_user_id", "exam_goals"),
                ("ix_study_set_documents_document_id", "study_set_documents"),
                ("ix_study_set_documents_study_set_id", "study_set_documents"),
                ("ix_study_sets_clerk_user_id", "study_sets"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
