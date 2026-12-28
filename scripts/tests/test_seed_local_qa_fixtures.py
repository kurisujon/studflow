from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
for extra_path in (str(REPO_ROOT / "scripts"), str(REPO_ROOT / "backend")):
    if extra_path not in sys.path:
        sys.path.insert(0, extra_path)

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, Session, select

from models.tables import AIMessage, StudySet, UserPreferences
from seed_local_qa_fixtures import (
    QA_VERBATIM_QUOTE,
    build_emoji_long_passage_fixture,
    build_qa_fixture_bundle,
    resolve_clerk_user_id,
    seed_local_qa_fixtures,
    validate_local_database_url,
)


class SeedLocalQaFixturesTests(unittest.TestCase):
    def test_validate_local_database_url_accepts_only_localhost(self) -> None:
        for valid_url in (
            "postgresql+psycopg://postgres:pass@localhost:55432/studflow_qa",
            "postgresql+psycopg://postgres:pass@127.0.0.1:55432/studflow_qa",
            "postgresql+psycopg://postgres:pass@[::1]:55432/studflow_qa",
        ):
            self.assertEqual(validate_local_database_url(valid_url), valid_url)

        for rejected_url in (
            "",
            "   ",
            "postgresql+psycopg://user:pass@aws-1-ap-northeast-1.pooler.supabase.com:6543/postgres",
            "postgresql+psycopg://user:pass@db.example.com:5432/postgres",
            "postgresql+psycopg://user:pass@8.8.8.8:5432/postgres",
            "postgresql+psycopg:///studflow_qa",
        ):
            with self.subTest(rejected_url=rejected_url):
                with self.assertRaises(ValueError):
                    validate_local_database_url(rejected_url)

    def test_emoji_long_passage_fixture_computes_exact_code_point_offsets(self) -> None:
        fixture = build_emoji_long_passage_fixture()
        self.assertGreater(len(fixture.content), 1800)
        self.assertTrue(fixture.content.startswith("🧬 Café résumé 🚀 — "))
        self.assertGreater(fixture.quote_start, 20)
        self.assertEqual(
            fixture.content[fixture.quote_start : fixture.quote_end],
            QA_VERBATIM_QUOTE,
        )

    def test_bundle_builder_and_clerk_user_resolution_and_idempotent_seeding(self) -> None:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(engine)

        with Session(engine) as session:
            with self.assertRaises(ValueError):
                resolve_clerk_user_id(session, None)
            with self.assertRaises(ValueError):
                resolve_clerk_user_id(session, "   ")

            session.add(UserPreferences(clerk_user_id="user_only"))
            session.commit()
            self.assertEqual(resolve_clerk_user_id(session, None), "user_only")

            first = seed_local_qa_fixtures(session, reset=False)
            second = seed_local_qa_fixtures(session, reset=True)
            self.assertEqual(first["document_id"], second["document_id"])
            self.assertEqual(first["quote_start"], second["quote_start"])

            bundle = build_qa_fixture_bundle("user_only")
            summary_obj = json.loads(bundle["summary"].content)  # type: ignore[union-attr]
            self.assertIn("overall_overview", summary_obj)
            self.assertEqual(len(bundle["messages"]), 6)  # type: ignore[arg-type]

            db_sets = list(session.exec(select(StudySet)).all())
            db_msgs = list(session.exec(select(AIMessage)).all())
            self.assertEqual(len(db_sets), 1)
            self.assertEqual(len(db_msgs), 6)

            session.add(UserPreferences(clerk_user_id="user_second"))
            session.commit()
            with self.assertRaises(ValueError):
                resolve_clerk_user_id(session, None)
            self.assertEqual(resolve_clerk_user_id(session, "user_second"), "user_second")


if __name__ == "__main__":
    unittest.main()
