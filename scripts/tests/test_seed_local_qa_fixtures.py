from __future__ import annotations

from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from seed_local_qa_fixtures import (
    QA_VERBATIM_QUOTE,
    build_emoji_long_passage_fixture,
    parse_args,
    validate_local_database_url,
)


class SeedLocalQaFixturesStdlibTests(unittest.TestCase):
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

    def test_parse_args_defaults_and_flags(self) -> None:
        default_args = parse_args([])
        self.assertFalse(default_args.reset)
        self.assertIsNone(default_args.clerk_user_id)

        parsed = parse_args(
            [
                "--database-url",
                "postgresql+psycopg://postgres:pass@127.0.0.1:55432/studflow_qa",
                "--clerk-user-id",
                "user_test_123",
                "--reset",
            ]
        )
        self.assertEqual(
            parsed.database_url,
            "postgresql+psycopg://postgres:pass@127.0.0.1:55432/studflow_qa",
        )
        self.assertEqual(parsed.clerk_user_id, "user_test_123")
        self.assertTrue(parsed.reset)


if __name__ == "__main__":
    unittest.main()
