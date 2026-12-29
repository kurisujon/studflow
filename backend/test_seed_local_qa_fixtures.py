from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
for extra_path in (str(REPO_ROOT / "scripts"), str(REPO_ROOT / "backend")):
    if extra_path not in sys.path:
        sys.path.insert(0, extra_path)

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, Session, select

from models.tables import AIMessage, StudySet, UserPreferences
from seed_local_qa_fixtures import (
    build_qa_fixture_bundle,
    resolve_clerk_user_id,
    seed_local_qa_fixtures,
)


class SeedLocalQaFixturesDatabaseTests(unittest.TestCase):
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
