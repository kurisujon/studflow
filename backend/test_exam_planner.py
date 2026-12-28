"""Offline unit and API tests for Phase F5.1b Exam Planner engine and /api/planner routes."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from core.auth import CurrentUser, get_current_user
from core.config import settings
from core.database import get_session
from main import app
from models.tables import (
    Document,
    DocumentStatus,
    ExamGoal,
    Flashcard,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    StudySet,
    StudySetDocument,
    UserPreferences,
)
from services.exam_planner import (
    compute_exam_study_plan,
    overview_sort_key,
    project_card_retention,
)
from services.fsrs import calculate_retrievability

BACKEND_DIR = Path(__file__).resolve().parent


class ExamPlannerEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
        self.owner = "user_planner_engine"
        self.set_id = uuid.uuid4()
        self.doc_a = Document(
            id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            clerk_user_id=self.owner,
            filename="alpha.pdf",
            file_url="uploads/alpha.pdf",
            status=DocumentStatus.COMPLETED,
        )
        self.doc_b = Document(
            id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            clerk_user_id=self.owner,
            filename="beta.pdf",
            file_url="uploads/beta.pdf",
            status=DocumentStatus.COMPLETED,
        )

    def _exam(self, *, days_ahead: int, target_readiness: float = 0.85, hours_offset: int = 0) -> ExamGoal:
        return ExamGoal(
            id=uuid.uuid4(),
            clerk_user_id=self.owner,
            study_set_id=self.set_id,
            title="Midterm",
            exam_date=self.now + timedelta(days=days_ahead, hours=hours_offset),
            target_readiness=target_readiness,
            status="active",
        )

    def test_pure_python_zero_llm_or_network_imports(self) -> None:
        tree = ast.parse((BACKEND_DIR / "services" / "exam_planner.py").read_text(encoding="utf-8"))
        forbidden_roots = {"httpx", "requests", "urllib", "google", "services.ai_service", "services.llm_provider"}
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        for mod in imported:
            self.assertFalse(
                any(mod == root or mod.startswith(f"{root}.") for root in forbidden_roots),
                f"Unexpected network/LLM import in exam_planner.py: {mod}",
            )

    def test_fsrs_vs_sm2_fallback_projection(self) -> None:
        exam = self._exam(days_ahead=10)
        target_dt = exam.exam_date

        fsrs_card = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q",
            back="A",
            order_index=0,
            next_review_date=self.now + timedelta(days=5),
            interval=5,
            repetition=2,
            fsrs_stability=12.0,
            fsrs_last_review_at=self.now - timedelta(days=1),
        )
        expected_fsrs = calculate_retrievability(12.0, self.now - timedelta(days=1), target_dt)
        self.assertAlmostEqual(
            project_card_retention(fsrs_card, target_dt=target_dt, days_remaining=10, fsrs_enabled=True),
            expected_fsrs,
            places=6,
        )

        # When fsrs_enabled=False, SM-2 deterministic fallback runs instead of FSRS.
        expected_sm2 = min(0.98, max(0.20, 0.55 + 0.40 * min(1.0, 5 / 10) + 0.05 * (2 / 3.0)))
        self.assertAlmostEqual(
            project_card_retention(fsrs_card, target_dt=target_dt, days_remaining=10, fsrs_enabled=False),
            expected_sm2,
            places=6,
        )

        # SM-2 repetition == 0 -> 0.0 retention
        new_card = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q2",
            back="A2",
            order_index=1,
            next_review_date=self.now,
            interval=0,
            repetition=0,
        )
        self.assertEqual(
            project_card_retention(new_card, target_dt=target_dt, days_remaining=10, fsrs_enabled=True),
            0.0,
        )

    def test_readiness_weighting_and_empty_partial_edge_cases(self) -> None:
        exam = self._exam(days_ahead=7, target_readiness=0.80)

        # 1) Empty study set -> readiness 0.0, None signals
        empty_plan = compute_exam_study_plan(
            exam_goal=exam,
            documents=[],
            flashcards=[],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertEqual(empty_plan.readiness_score, 0.0)
        self.assertIsNone(empty_plan.predicted_card_retention)
        self.assertIsNone(empty_plan.quiz_accuracy)
        self.assertEqual(empty_plan.urgency, "needs_focus")
        self.assertEqual(empty_plan.recommended_cards_today, 0)
        self.assertEqual(empty_plan.recommended_weak_questions_today, 0)

        # 2) Flashcards only (1 mastered card well past exam)
        card = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q",
            back="A",
            order_index=0,
            next_review_date=self.now + timedelta(days=14),
            interval=14,
            repetition=4,
        )
        cards_only = compute_exam_study_plan(
            exam_goal=exam,
            documents=[self.doc_a],
            flashcards=[card],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertIsNotNone(cards_only.predicted_card_retention)
        self.assertIsNone(cards_only.quiz_accuracy)
        self.assertAlmostEqual(
            cards_only.readiness_score,
            round(0.98 * 100.0, 1),
        )
        self.assertEqual(cards_only.urgency, "on_track")

        # 3) Quizzes only
        attempt = QuizAttempt(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            score=4,
            total_questions=5,
            incorrect_question_ids="[]",
            created_at=self.now - timedelta(hours=2),
        )
        quiz_only = compute_exam_study_plan(
            exam_goal=exam,
            documents=[self.doc_a],
            flashcards=[],
            quiz_attempts=[attempt],
            question_doc_map={},
            now=self.now,
        )
        self.assertIsNone(quiz_only.predicted_card_retention)
        self.assertAlmostEqual(quiz_only.quiz_accuracy, 0.8)
        self.assertEqual(quiz_only.readiness_score, 80.0)
        self.assertEqual(quiz_only.urgency, "on_track")

        # 4) Both signals -> 0.65 * retention + 0.35 * quiz_accuracy
        both = compute_exam_study_plan(
            exam_goal=exam,
            documents=[self.doc_a],
            flashcards=[card],
            quiz_attempts=[attempt],
            question_doc_map={},
            now=self.now,
        )
        expected_score = round((0.65 * 0.98 + 0.35 * 0.80) * 100.0, 1)
        self.assertEqual(both.readiness_score, expected_score)

    def test_urgency_tiers_and_deduplicated_daily_workload(self) -> None:
        # Card 1 is BOTH new and due_now -> must only count once in pending_cards!
        card_new_due = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q1",
            back="A1",
            order_index=0,
            next_review_date=self.now - timedelta(hours=1),
            interval=0,
            repetition=0,
        )
        # Card 2 is due_before_exam (day +1)
        card_before_exam = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q2",
            back="A2",
            order_index=1,
            next_review_date=self.now + timedelta(days=1),
            interval=2,
            repetition=1,
        )
        # Card 3 is already mastered after exam date -> not pending
        card_after_exam = Flashcard(
            id=uuid.uuid4(),
            document_id=self.doc_a.id,
            front="Q3",
            back="A3",
            order_index=2,
            next_review_date=self.now + timedelta(days=20),
            interval=20,
            repetition=3,
        )

        # urgent: days_remaining == 2 <= 3 and due_now_cards == 1
        urgent_plan = compute_exam_study_plan(
            exam_goal=self._exam(days_ahead=2, target_readiness=0.80),
            documents=[self.doc_a],
            flashcards=[card_new_due, card_before_exam, card_after_exam],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertEqual(urgent_plan.urgency, "urgent")
        self.assertEqual(urgent_plan.total_cards, 3)
        self.assertEqual(urgent_plan.due_now_cards, 1)
        self.assertEqual(urgent_plan.due_before_exam_cards, 1)
        self.assertEqual(urgent_plan.new_cards, 1)
        # due_now (1) + ceil((pending=2 - due_now=1) / 2) = 2
        self.assertEqual(urgent_plan.recommended_cards_today, 2)

        # exam_passed: overdue even by 1 hour
        passed_plan = compute_exam_study_plan(
            exam_goal=self._exam(days_ahead=0, hours_offset=-1),
            documents=[self.doc_a],
            flashcards=[card_after_exam],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertTrue(passed_plan.is_overdue)
        self.assertEqual(passed_plan.days_remaining, 0)
        self.assertEqual(passed_plan.urgency, "exam_passed")

        # on_track even with <=3 days remaining if readiness >= target and due_now == 0
        near_on_track = compute_exam_study_plan(
            exam_goal=self._exam(days_ahead=2, target_readiness=0.85),
            documents=[self.doc_a],
            flashcards=[card_after_exam],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertEqual(near_on_track.urgency, "on_track")

    def test_weak_question_ranking_malformed_json_and_document_priority_tiebreak(self) -> None:
        q1 = uuid.UUID("00000000-0000-0000-0000-000000000101")
        q2 = uuid.UUID("00000000-0000-0000-0000-000000000102")
        q3 = uuid.UUID("00000000-0000-0000-0000-000000000103")
        q_outside_set = uuid.UUID("00000000-0000-0000-0000-000000000999")
        question_doc_map = {q1: self.doc_a.id, q2: self.doc_a.id, q3: self.doc_b.id}

        attempts = [
            # Oldest attempt missed q1 and malformed values
            QuizAttempt(
                id=uuid.uuid4(),
                document_id=self.doc_a.id,
                score=2,
                total_questions=4,
                incorrect_question_ids=json.dumps([str(q1), "not-a-uuid", str(q_outside_set)]),
                created_at=self.now - timedelta(days=3),
            ),
            # Corrupt JSON payload ignored cleanly
            QuizAttempt(
                id=uuid.uuid4(),
                document_id=self.doc_a.id,
                score=3,
                total_questions=4,
                incorrect_question_ids="{broken-json",
                created_at=self.now - timedelta(days=2),
            ),
            # Newer attempt missed q2 and q1 again (q1 count=2 wins overall)
            QuizAttempt(
                id=uuid.uuid4(),
                document_id=self.doc_a.id,
                score=1,
                total_questions=4,
                incorrect_question_ids=json.dumps([str(q1), str(q2)]),
                created_at=self.now - timedelta(days=1),
            ),
            # Most recent attempt missed q3 (count=1, newer than q2 -> beats q2)
            QuizAttempt(
                id=uuid.uuid4(),
                document_id=self.doc_b.id,
                score=3,
                total_questions=4,
                incorrect_question_ids=json.dumps([str(q3)]),
                created_at=self.now - timedelta(hours=1),
            ),
        ]

        plan = compute_exam_study_plan(
            exam_goal=self._exam(days_ahead=5),
            documents=[self.doc_b, self.doc_a],
            flashcards=[],
            quiz_attempts=attempts,
            question_doc_map=question_doc_map,
            now=self.now,
        )
        self.assertEqual(plan.weak_question_ids, (q1, q3, q2))
        self.assertEqual(plan.weak_question_count, 3)
        # doc_a has 2 weak questions vs doc_b's 1 weak question -> doc_a ranks first
        self.assertEqual(
            [item.document_id for item in plan.documents],
            [self.doc_a.id, self.doc_b.id],
        )

        # Identical priority_score -> deterministic str(document_id) tie-breaker
        tied_plan = compute_exam_study_plan(
            exam_goal=self._exam(days_ahead=5),
            documents=[self.doc_b, self.doc_a],
            flashcards=[],
            quiz_attempts=[],
            question_doc_map={},
            now=self.now,
        )
        self.assertEqual(
            [item.document_id for item in tied_plan.documents],
            [self.doc_a.id, self.doc_b.id],
        )

    def test_overview_sort_key_orders_urgency_then_date_then_id(self) -> None:
        id_small = uuid.UUID("00000000-0000-0000-0000-000000000001")
        id_big = uuid.UUID("00000000-0000-0000-0000-000000000009")
        items = [
            ("exam_passed", self.now - timedelta(days=1), id_small),
            ("on_track", self.now + timedelta(days=2), id_small),
            ("needs_focus", self.now + timedelta(days=1), id_big),
            ("needs_focus", self.now + timedelta(days=1), id_small),
            ("urgent", self.now + timedelta(days=3), id_small),
        ]
        ordered = sorted(
            items,
            key=lambda it: overview_sort_key(urgency=it[0], exam_date=it[1], exam_id=it[2]),
        )
        self.assertEqual(
            [(it[0], it[2]) for it in ordered],
            [
                ("urgent", id_small),
                ("needs_focus", id_small),
                ("needs_focus", id_big),
                ("on_track", id_small),
                ("exam_passed", id_small),
            ],
        )


class ExamPlannerAPITests(unittest.TestCase):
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
                Quiz.__table__,
                QuizQuestion.__table__,
                QuizAttempt.__table__,
                StudySet.__table__,
                StudySetDocument.__table__,
                ExamGoal.__table__,
            ],
        )
        self.owner = "user_planner_owner"
        self.other = "user_planner_other"
        self.doc_1 = uuid.uuid4()
        self.doc_2 = uuid.uuid4()
        self.other_doc = uuid.uuid4()

        self.now = datetime.now(timezone.utc)
        self.card_due_earliest = uuid.uuid4()
        self.card_due_later = uuid.uuid4()
        self.card_future = uuid.uuid4()
        self.other_card_due = uuid.uuid4()

        self.quiz_1 = uuid.uuid4()
        self.quiz_2 = uuid.uuid4()
        self.other_quiz = uuid.uuid4()
        self.q_weak = uuid.uuid4()
        self.q_backfill = uuid.uuid4()
        self.q_other = uuid.uuid4()

        with Session(self.engine) as session:
            session.add(
                Document(
                    id=self.doc_1,
                    clerk_user_id=self.owner,
                    filename="biology.pdf",
                    file_url="uploads/bio.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.add(
                Document(
                    id=self.doc_2,
                    clerk_user_id=self.owner,
                    filename="chemistry.pdf",
                    file_url="uploads/chem.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.add(
                Document(
                    id=self.other_doc,
                    clerk_user_id=self.other,
                    filename="other.pdf",
                    file_url="uploads/other.pdf",
                    status=DocumentStatus.COMPLETED,
                )
            )
            session.add(
                Flashcard(
                    id=self.card_due_earliest,
                    document_id=self.doc_1,
                    front="Due earliest",
                    back="Ans 1",
                    order_index=1,
                    next_review_date=self.now - timedelta(hours=5),
                    interval=1,
                    repetition=1,
                )
            )
            session.add(
                Flashcard(
                    id=self.card_due_later,
                    document_id=self.doc_2,
                    front="Due later",
                    back="Ans 2",
                    order_index=0,
                    next_review_date=self.now - timedelta(minutes=10),
                    interval=1,
                    repetition=1,
                    fsrs_stability=4.0,
                    fsrs_last_review_at=self.now - timedelta(days=1),
                )
            )
            session.add(
                Flashcard(
                    id=self.card_future,
                    document_id=self.doc_1,
                    front="Future card",
                    back="Ans 3",
                    order_index=2,
                    next_review_date=self.now + timedelta(days=5),
                    interval=10,
                    repetition=3,
                )
            )
            session.add(
                Flashcard(
                    id=self.other_card_due,
                    document_id=self.other_doc,
                    front="Other user card",
                    back="Other ans",
                    order_index=0,
                    next_review_date=self.now - timedelta(days=1),
                    interval=0,
                    repetition=0,
                )
            )
            session.add(Quiz(id=self.quiz_1, document_id=self.doc_1))
            session.add(Quiz(id=self.quiz_2, document_id=self.doc_2))
            session.add(Quiz(id=self.other_quiz, document_id=self.other_doc))
            session.add(
                QuizQuestion(
                    id=self.q_backfill,
                    quiz_id=self.quiz_1,
                    question="Strong concept?",
                    options='["A","B","C","D"]',
                    correct_answer_index=0,
                    explanation="Because A.",
                    order_index=0,
                )
            )
            session.add(
                QuizQuestion(
                    id=self.q_weak,
                    quiz_id=self.quiz_2,
                    question="Weak concept?",
                    options='["W","X","Y","Z"]',
                    correct_answer_index=1,
                    explanation="Because X.",
                    order_index=0,
                )
            )
            session.add(
                QuizQuestion(
                    id=self.q_other,
                    quiz_id=self.other_quiz,
                    question="Other tenant Q?",
                    options='["1","2"]',
                    correct_answer_index=0,
                    explanation="Other.",
                    order_index=0,
                )
            )
            session.add(
                QuizAttempt(
                    document_id=self.doc_2,
                    score=1,
                    total_questions=2,
                    incorrect_question_ids=json.dumps([str(self.q_weak)]),
                    created_at=self.now - timedelta(hours=2),
                )
            )
            session.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _sqlite_commit(self, session: Session, _clerk_user_id: str) -> None:
        session.commit()

    def _set_user(self, clerk_user_id: str | None) -> None:
        def _session_dep():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = _session_dep
        if clerk_user_id is None:
            app.dependency_overrides.pop(get_current_user, None)
        else:
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(
                clerk_user_id=clerk_user_id,
                email=f"{clerk_user_id}@example.com",
            )

    def test_planner_route_module_uses_no_bare_session_commit(self) -> None:
        tree = ast.parse((BACKEND_DIR / "api" / "routes" / "planner.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "commit"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "session"
            ):
                self.fail("Bare session.commit() found in backend/api/routes/planner.py")

    def test_capabilities_auth_and_flag_off_409_fail_closed(self) -> None:
        client = TestClient(app)
        # Unauthenticated capabilities is rejected before returning any capability state
        self._set_user(None)
        self.assertIn(client.get("/api/planner/capabilities").status_code, (401, 403))

        self._set_user(self.owner)
        with patch.object(settings, "exam_planner_enabled", False):
            cap_off = client.get("/api/planner/capabilities")
            self.assertEqual(cap_off.status_code, 200)
            self.assertEqual(cap_off.json(), {"exam_planner_enabled": False})

            dummy_id = uuid.uuid4()
            gated_requests = [
                ("GET", "/api/planner/study-sets", None),
                ("POST", "/api/planner/study-sets", {"title": "Blocked Set"}),
                ("GET", f"/api/planner/study-sets/{dummy_id}", None),
                ("PUT", f"/api/planner/study-sets/{dummy_id}", {"title": "Rename"}),
                ("DELETE", f"/api/planner/study-sets/{dummy_id}", None),
                ("POST", f"/api/planner/study-sets/{dummy_id}/documents", {"document_id": str(self.doc_1)}),
                ("DELETE", f"/api/planner/study-sets/{dummy_id}/documents/{self.doc_1}", None),
                ("GET", "/api/planner/exams", None),
                ("POST", "/api/planner/exams", {"study_set_id": str(dummy_id), "title": "Blocked Exam", "exam_date": self.now.isoformat()}),
                ("GET", f"/api/planner/exams/{dummy_id}", None),
                ("PUT", f"/api/planner/exams/{dummy_id}", {"title": "Rename"}),
                ("DELETE", f"/api/planner/exams/{dummy_id}", None),
                ("GET", f"/api/planner/exams/{dummy_id}/plan", None),
                ("GET", f"/api/planner/exams/{dummy_id}/due-flashcards", None),
                ("GET", f"/api/planner/exams/{dummy_id}/weak-quiz", None),
                ("GET", "/api/planner/overview", None),
            ]
            for method, path, payload in gated_requests:
                resp = client.request(method, path, json=payload)
                self.assertEqual(resp.status_code, 409, f"Expected 409 for {method} {path}")

        with patch.object(settings, "exam_planner_enabled", True):
            cap_on = client.get("/api/planner/capabilities")
            self.assertEqual(cap_on.status_code, 200)
            self.assertEqual(cap_on.json(), {"exam_planner_enabled": True})

        with Session(self.engine) as session:
            self.assertEqual(session.exec(select(StudySet)).all(), [])
            self.assertEqual(session.exec(select(ExamGoal)).all(), [])

    def test_study_sets_exam_goals_crud_isolation_validation_and_practice(self) -> None:
        self._set_user(self.owner)
        client = TestClient(app)

        with (
            patch.object(settings, "exam_planner_enabled", True),
            patch(
                "api.routes.planner.commit_and_reassert_rls",
                side_effect=self._sqlite_commit,
            ) as mock_commit,
        ):
            # 1) Study set create deduplicates doc IDs and rejects unowned docs with 404
            bad_create = client.post(
                "/api/planner/study-sets",
                json={"title": "Invalid Set", "document_ids": [str(self.other_doc)]},
            )
            self.assertEqual(bad_create.status_code, 404)
            mock_commit.assert_not_called()

            blank_create = client.post("/api/planner/study-sets", json={"title": "   "})
            self.assertEqual(blank_create.status_code, 422)

            created_set = client.post(
                "/api/planner/study-sets",
                json={
                    "title": "  Bio + Chem  ",
                    "description": "  Core units  ",
                    "document_ids": [str(self.doc_1), str(self.doc_1)],
                },
            )
            self.assertEqual(created_set.status_code, 201)
            set_body = created_set.json()
            set_id = set_body["id"]
            self.assertEqual(set_body["title"], "Bio + Chem")
            self.assertEqual(set_body["description"], "Core units")
            self.assertEqual(set_body["document_ids"], [str(self.doc_1)])
            self.assertEqual(set_body["document_count"], 1)
            self.assertEqual(mock_commit.call_args.args[1], self.owner)

            # Attach doc_2 -> 201, duplicate -> 409, other's doc -> 404
            dup_attach = client.post(
                f"/api/planner/study-sets/{set_id}/documents",
                json={"document_id": str(self.doc_1)},
            )
            self.assertEqual(dup_attach.status_code, 409)

            unowned_attach = client.post(
                f"/api/planner/study-sets/{set_id}/documents",
                json={"document_id": str(self.other_doc)},
            )
            self.assertEqual(unowned_attach.status_code, 404)

            attached = client.post(
                f"/api/planner/study-sets/{set_id}/documents",
                json={"document_id": str(self.doc_2)},
            )
            self.assertEqual(attached.status_code, 201)
            self.assertEqual(attached.json()["document_count"], 2)

            # Update study set (clear description cleanly, reject null title with 422)
            null_title_put = client.put(
                f"/api/planner/study-sets/{set_id}",
                json={"title": None},
            )
            self.assertEqual(null_title_put.status_code, 422)

            renamed = client.put(
                f"/api/planner/study-sets/{set_id}",
                json={"title": "Sciences Final", "description": "   "},
            )
            self.assertEqual(renamed.status_code, 200)
            self.assertEqual(renamed.json()["title"], "Sciences Final")
            self.assertIsNone(renamed.json()["description"])

            # 2) Exam Goals CRUD & validation
            bad_exam = client.post(
                "/api/planner/exams",
                json={
                    "study_set_id": set_id,
                    "title": "Bad",
                    "exam_date": (self.now + timedelta(days=2)).isoformat(),
                    "target_readiness": 0.40,
                },
            )
            self.assertEqual(bad_exam.status_code, 422)

            urgent_exam_resp = client.post(
                "/api/planner/exams",
                json={
                    "study_set_id": set_id,
                    "title": "Urgent BioChem Exam",
                    "exam_date": (self.now + timedelta(days=2)).isoformat(),
                    "target_readiness": 0.90,
                    "daily_study_minutes": 45,
                },
            )
            self.assertEqual(urgent_exam_resp.status_code, 201)
            urgent_exam_id = urgent_exam_resp.json()["id"]

            # Create empty archived exam to test status_filter + overview filtering
            second_set = client.post(
                "/api/planner/study-sets",
                json={"title": "Later Set", "document_ids": []},
            )
            self.assertEqual(second_set.status_code, 201)
            second_set_id = second_set.json()["id"]

            later_exam_resp = client.post(
                "/api/planner/exams",
                json={
                    "study_set_id": second_set_id,
                    "title": "Later Exam",
                    "exam_date": (self.now + timedelta(days=10)).isoformat(),
                    "status": "archived",
                },
            )
            self.assertEqual(later_exam_resp.status_code, 201)
            later_exam_id = later_exam_resp.json()["id"]

            self.assertEqual(len(client.get("/api/planner/exams").json()), 2)
            self.assertEqual(len(client.get("/api/planner/exams?status_filter=active").json()), 1)
            self.assertEqual(len(client.get("/api/planner/exams?status_filter=archived").json()), 1)

            # Update exam: clear daily_study_minutes, reject null status
            self.assertEqual(
                client.put(f"/api/planner/exams/{urgent_exam_id}", json={"status": None}).status_code,
                422,
            )
            updated_exam = client.put(
                f"/api/planner/exams/{urgent_exam_id}",
                json={"daily_study_minutes": None, "target_readiness": 0.88},
            )
            self.assertEqual(updated_exam.status_code, 200)
            self.assertIsNone(updated_exam.json()["daily_study_minutes"])
            self.assertAlmostEqual(updated_exam.json()["target_readiness"], 0.88)

            # 3) Study set detail includes documents + linked exams
            detail = client.get(f"/api/planner/study-sets/{set_id}")
            self.assertEqual(detail.status_code, 200)
            detail_json = detail.json()
            self.assertEqual(len(detail_json["documents"]), 2)
            self.assertEqual([e["id"] for e in detail_json["exams"]], [urgent_exam_id])

            # 4) Plan, Overview, Due Flashcards, and Weak Quiz are strictly read-only
            commit_count_before_reads = mock_commit.call_count

            plan_resp = client.get(f"/api/planner/exams/{urgent_exam_id}/plan")
            self.assertEqual(plan_resp.status_code, 200)
            plan_json = plan_resp.json()
            self.assertEqual(plan_json["study_set_title"], "Sciences Final")
            self.assertEqual(plan_json["urgency"], "urgent")
            self.assertEqual(plan_json["total_cards"], 3)
            self.assertEqual(plan_json["due_now_cards"], 2)
            self.assertEqual(plan_json["weak_question_count"], 1)

            # Due flashcards: only owner's 2 due cards ordered by next_review_date ASC
            due_resp = client.get(f"/api/planner/exams/{urgent_exam_id}/due-flashcards?limit=10")
            self.assertEqual(due_resp.status_code, 200)
            due_ids = [item["id"] for item in due_resp.json()]
            self.assertEqual(due_ids, [str(self.card_due_earliest), str(self.card_due_later)])
            self.assertEqual(client.get(f"/api/planner/exams/{urgent_exam_id}/due-flashcards?limit=0").status_code, 422)

            # With user FSRS enabled -> scheduler_used reflects fsrs
            with Session(self.engine) as session:
                session.add(UserPreferences(clerk_user_id=self.owner, scheduler_algorithm="fsrs"))
                session.commit()
            with (
                patch.object(settings, "fsrs_shadow_enabled", True),
                patch.object(settings, "fsrs_enabled", True),
            ):
                fsrs_due = client.get(f"/api/planner/exams/{urgent_exam_id}/due-flashcards")
                self.assertEqual(fsrs_due.status_code, 200)
                self.assertEqual(fsrs_due.json()[0]["scheduler_used"], "fsrs")

            # Weak quiz: weak question first, backfilled deterministically from set docs only
            weak_resp = client.get(f"/api/planner/exams/{urgent_exam_id}/weak-quiz?limit=10")
            self.assertEqual(weak_resp.status_code, 200)
            weak_ids = [item["id"] for item in weak_resp.json()]
            self.assertEqual(weak_ids, [str(self.q_weak), str(self.q_backfill)])
            self.assertEqual(client.get(f"/api/planner/exams/{urgent_exam_id}/weak-quiz?limit=21").status_code, 422)

            # Reactivate second exam to verify overview urgency ordering
            client.put(f"/api/planner/exams/{later_exam_id}", json={"status": "active"})
            commit_count_before_overview = mock_commit.call_count
            overview = client.get("/api/planner/overview")
            self.assertEqual(overview.status_code, 200)
            ov_json = overview.json()
            self.assertEqual(ov_json["total_active_exams"], 2)
            self.assertEqual([e["exam"]["id"] for e in ov_json["active_exams"]], [urgent_exam_id, later_exam_id])
            self.assertEqual(mock_commit.call_count, commit_count_before_overview)
            self.assertGreaterEqual(commit_count_before_reads, 5)

            # 5) Cross-tenant 404 isolation for another user across all routes
            self._set_user(self.other)
            for method, path, payload in [
                ("GET", f"/api/planner/study-sets/{set_id}", None),
                ("PUT", f"/api/planner/study-sets/{set_id}", {"title": "Hijack"}),
                ("DELETE", f"/api/planner/study-sets/{set_id}", None),
                ("POST", f"/api/planner/study-sets/{set_id}/documents", {"document_id": str(self.other_doc)}),
                ("DELETE", f"/api/planner/study-sets/{set_id}/documents/{self.doc_1}", None),
                ("POST", "/api/planner/exams", {"study_set_id": set_id, "title": "Hijack", "exam_date": self.now.isoformat()}),
                ("GET", f"/api/planner/exams/{urgent_exam_id}", None),
                ("PUT", f"/api/planner/exams/{urgent_exam_id}", {"title": "Hijack"}),
                ("DELETE", f"/api/planner/exams/{urgent_exam_id}", None),
                ("GET", f"/api/planner/exams/{urgent_exam_id}/plan", None),
                ("GET", f"/api/planner/exams/{urgent_exam_id}/due-flashcards", None),
                ("GET", f"/api/planner/exams/{urgent_exam_id}/weak-quiz", None),
            ]:
                resp = client.request(method, path, json=payload)
                self.assertEqual(resp.status_code, 404, f"Expected 404 for cross-tenant {method} {path}")

            self.assertEqual(client.get("/api/planner/study-sets").json(), [])
            self.assertEqual(client.get("/api/planner/exams").json(), [])
            self.assertEqual(client.get("/api/planner/overview").json()["total_active_exams"], 0)

            # 6) Owner detach and delete cleanups
            self._set_user(self.owner)
            self.assertEqual(
                client.delete(f"/api/planner/study-sets/{set_id}/documents/{self.doc_2}").status_code,
                204,
            )
            self.assertEqual(
                client.delete(f"/api/planner/study-sets/{set_id}/documents/{self.doc_2}").status_code,
                404,
            )
            self.assertEqual(client.delete(f"/api/planner/exams/{later_exam_id}").status_code, 204)
            self.assertEqual(client.delete(f"/api/planner/study-sets/{set_id}").status_code, 204)
            self.assertEqual(client.get(f"/api/planner/exams/{urgent_exam_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
