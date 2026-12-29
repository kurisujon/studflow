"""Idempotent local-only Phase F QA fixture seeder for StudFlow.

HARD SAFETY GUARD: refuses to connect to any database host other than
localhost, 127.0.0.1, or ::1 so it can never mutate Supabase or production.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = REPO_ROOT / "backend"

if TYPE_CHECKING:
    from sqlmodel import Session

QA_TAG = "[QA-Phase-F]"
QA_DOC_TITLE = f"{QA_TAG} Cellular Respiration Notes"
QA_CONV_TITLE = f"{QA_TAG} Tutor & Citations"
QA_STUDY_SET_TITLE = f"{QA_TAG} Biology Midterm Set"
QA_EXAM_TITLE = f"{QA_TAG} Midterm Exam"
QA_VERBATIM_QUOTE = "Oxidative phosphorylation generates most cellular ATP in eukaryotes."
LOCALHOST_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class EmojiPassageFixture:
    content: str
    quote: str
    quote_start: int
    quote_end: int


def validate_local_database_url(database_url: str) -> str:
    """Validate that database_url strictly targets a localhost PostgreSQL instance."""
    cleaned = database_url.strip()
    if not cleaned:
        raise ValueError("DATABASE_URL is empty; pass --database-url pointing to localhost.")

    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").strip().lower()
    if not host or host not in LOCALHOST_NAMES:
        raise ValueError(
            f"Refusing non-localhost DATABASE_URL host '{host or '<missing>'}'. "
            "Only localhost, 127.0.0.1, or ::1 are allowed."
        )
    return cleaned


def build_emoji_long_passage_fixture() -> EmojiPassageFixture:
    """Build a >1,800-char passage starting with emoji/non-ASCII text and exact quote offsets."""
    emoji_prefix = "🧬 Café résumé 🚀 — "
    context_sentence = (
        "Cellular respiration oxidizes glucose through glycolysis and the citric acid cycle "
        "to supply NADH and FADH2 to the electron transport chain inside mitochondria. "
    )
    leading_text = emoji_prefix + (context_sentence * 10)
    trailing_text = (
        " Protons flow down their electrochemical gradient through ATP synthase rotary "
        "subunits to phosphorylate ADP into ATP during aerobic metabolism."
    ) * 4
    content = f"{leading_text}{QA_VERBATIM_QUOTE}{trailing_text}"
    quote_start = content.index(QA_VERBATIM_QUOTE)
    quote_end = quote_start + len(QA_VERBATIM_QUOTE)
    assert len(content) > 1800
    assert content[quote_start:quote_end] == QA_VERBATIM_QUOTE
    return EmojiPassageFixture(
        content=content,
        quote=QA_VERBATIM_QUOTE,
        quote_start=quote_start,
        quote_end=quote_end,
    )


def _ensure_backend_on_path() -> None:
    if str(BACKEND_ROOT) not in sys.path:
        sys.path.insert(0, str(BACKEND_ROOT))


def resolve_clerk_user_id(session: Session, explicit_clerk_user_id: str | None) -> str:
    """Resolve an explicit Clerk user ID or verify a unique local tenant exists."""
    if explicit_clerk_user_id is not None:
        cleaned = explicit_clerk_user_id.strip()
        if not cleaned:
            raise ValueError("--clerk-user-id cannot be blank.")
        return cleaned

    _ensure_backend_on_path()
    from sqlmodel import select
    from models.tables import Document, UserPreferences

    pref_ids = list(session.exec(select(UserPreferences.clerk_user_id)).all())
    candidates = {item.strip() for item in pref_ids if item and item.strip()}
    if not candidates:
        doc_ids = list(
            session.exec(select(Document.clerk_user_id).where(Document.clerk_user_id.is_not(None))).all()
        )
        candidates = {item.strip() for item in doc_ids if item and item.strip()}

    if len(candidates) == 1:
        return next(iter(candidates))
    if not candidates:
        raise ValueError(
            "No existing clerk_user_id found in local user_preferences or documents. "
            "Sign in once via the browser or pass --clerk-user-id."
        )
    raise ValueError(
        f"Found {len(candidates)} distinct clerk_user_id records locally; pass --clerk-user-id explicitly."
    )


def _deterministic_uuid(clerk_user_id: str, label: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"studflow-qa:{clerk_user_id}:{label}")


def build_qa_fixture_bundle(clerk_user_id: str, *, now: datetime | None = None) -> dict[str, object]:
    """Construct consistent SQLModel fixture records for Phase F QA."""
    _ensure_backend_on_path()
    from models.tables import (
        AIConversation,
        AIMessage,
        AIMessageCitation,
        Document,
        DocumentChunk,
        DocumentStatus,
        ExamGoal,
        Flashcard,
        Quiz,
        QuizQuestion,
        StudySet,
        StudySetDocument,
        Summary,
    )

    current = now or datetime.now(timezone.utc)
    passage = build_emoji_long_passage_fixture()

    doc_id = _deterministic_uuid(clerk_user_id, "document")
    chunk_id = _deterministic_uuid(clerk_user_id, "chunk-0")
    summary_id = _deterministic_uuid(clerk_user_id, "summary")
    conv_id = _deterministic_uuid(clerk_user_id, "conversation")
    quiz_id = _deterministic_uuid(clerk_user_id, "quiz")
    study_set_id = _deterministic_uuid(clerk_user_id, "study-set")
    set_doc_id = _deterministic_uuid(clerk_user_id, "study-set-doc")
    exam_goal_id = _deterministic_uuid(clerk_user_id, "exam-goal")

    summary_payload = {
        "overall_overview": "Cellular respiration extracts ATP from glucose through sequential oxidative pathways.",
        "detailed_sections": [
            {
                "topic_title": "Oxidative Phosphorylation",
                "key_points": [
                    QA_VERBATIM_QUOTE,
                    "ATP synthase couples proton flow to ADP phosphorylation.",
                ],
                "important_terms_and_definitions": [
                    "ATP synthase: Mitochondrial membrane enzyme synthesizing ATP from ADP and Pi."
                ],
            }
        ],
    }

    document = Document(
        id=doc_id,
        clerk_user_id=clerk_user_id,
        filename=QA_DOC_TITLE,
        file_url="local://qa-phase-f/cellular-respiration.pdf",
        status=DocumentStatus.COMPLETED,
        page_count=4,
        file_size_bytes=len(passage.content.encode("utf-8")),
        active_index_generation=1,
        active_index_page_cursor=0,
        created_at=current,
        updated_at=current,
    )
    chunk = DocumentChunk(
        id=chunk_id,
        document_id=doc_id,
        order_index=0,
        index_generation=1,
        page_number=2,
        content=passage.content,
        embedding=None,
        created_at=current,
    )
    summary = Summary(
        id=summary_id,
        document_id=doc_id,
        content=json.dumps(summary_payload),
        created_at=current,
    )
    conversation = AIConversation(
        id=conv_id,
        clerk_user_id=clerk_user_id,
        document_id=doc_id,
        title=QA_CONV_TITLE,
        created_at=current,
        updated_at=current,
    )

    msg_specs = [
        (1, "user", "Explain how ATP is synthesized in eukaryotes.", "explain", None),
        (
            2,
            "assistant",
            f"Oxidative phosphorylation produces most cellular ATP in eukaryotes [1].",
            "explain",
            None,
        ),
        (3, "user", "Quiz me on ATP production in mitochondria.", "tutor", None),
        (
            4,
            "assistant",
            "Which metabolic pathway generates most ATP in eukaryotic mitochondria [1]?",
            "tutor",
            {
                "stage": "probe",
                "hint_level": 0,
                "max_hints": 3,
                "assessment": None,
                "target_concept": "Oxidative phosphorylation",
                "allow_hint": True,
                "allow_reveal": True,
                "allow_new_question": True,
            },
        ),
        (5, "user", "It happens inside mitochondria.", "tutor", None),
        (
            6,
            "assistant",
            "You placed it in mitochondria correctly; now identify the specific ATP-producing stage [1].",
            "tutor",
            {
                "stage": "check",
                "hint_level": 1,
                "max_hints": 3,
                "assessment": "partial",
                "target_concept": "Oxidative phosphorylation",
                "allow_hint": True,
                "allow_reveal": True,
                "allow_new_question": True,
            },
        ),
    ]
    messages = [
        AIMessage(
            id=_deterministic_uuid(clerk_user_id, f"msg-{seq}"),
            conversation_id=conv_id,
            sequence_number=seq,
            role=role,
            content=content,
            retrieval_mode="document",
            interaction_mode=interaction_mode,
            status="ANSWERED",
            suggested_followups=[],
            tutor_metadata=tutor_meta,
            created_at=current + timedelta(seconds=seq),
        )
        for seq, role, content, interaction_mode, tutor_meta in msg_specs
    ]

    citations = [
        AIMessageCitation(
            id=_deterministic_uuid(clerk_user_id, f"citation-{seq}"),
            message_id=messages[seq - 1].id,
            citation_index=1,
            source_type="document",
            title=QA_DOC_TITLE,
            document_id=doc_id,
            chunk_id=chunk_id,
            page_number=2,
            excerpt=passage.quote,
            quote=passage.quote,
            quote_start=passage.quote_start,
            quote_end=passage.quote_end,
        )
        for seq in (2, 4, 6)
    ]

    flashcards = [
        Flashcard(
            id=_deterministic_uuid(clerk_user_id, f"flashcard-{idx}"),
            document_id=doc_id,
            front=f"{QA_TAG} Question {idx + 1}: Where does oxidative phosphorylation occur?",
            back="Across the inner mitochondrial membrane.",
            order_index=idx,
            next_review_date=current - timedelta(days=1),
            interval=1,
            repetition=1,
            easiness_factor=2.5,
            fsrs_state="review",
            fsrs_stability=4.2,
            fsrs_difficulty=5.1,
            fsrs_lapses=0,
            fsrs_last_review_at=current - timedelta(days=2),
            fsrs_next_review_date=current - timedelta(days=1),
            created_at=current,
        )
        for idx in range(3)
    ]

    quiz = Quiz(id=quiz_id, document_id=doc_id, created_at=current)
    quiz_questions = [
        QuizQuestion(
            id=_deterministic_uuid(clerk_user_id, f"quiz-q-{idx}"),
            quiz_id=quiz_id,
            question=f"{QA_TAG} Which stage produces most cellular ATP in eukaryotes ({idx + 1})?",
            options=json.dumps(
                [
                    "Oxidative phosphorylation",
                    "Fermentation",
                    "Photolysis",
                    "Transcription",
                ]
            ),
            correct_answer_index=0,
            explanation=QA_VERBATIM_QUOTE,
            order_index=idx,
            created_at=current,
        )
        for idx in range(2)
    ]

    study_set = StudySet(
        id=study_set_id,
        clerk_user_id=clerk_user_id,
        title=QA_STUDY_SET_TITLE,
        description="Automated Phase F QA study set.",
        created_at=current,
        updated_at=current,
    )
    study_set_doc = StudySetDocument(
        id=set_doc_id,
        study_set_id=study_set_id,
        document_id=doc_id,
        created_at=current,
    )
    exam_goal = ExamGoal(
        id=exam_goal_id,
        clerk_user_id=clerk_user_id,
        study_set_id=study_set_id,
        title=QA_EXAM_TITLE,
        exam_date=current + timedelta(days=14),
        target_readiness=0.85,
        daily_study_minutes=45,
        status="active",
        created_at=current,
        updated_at=current,
    )

    return {
        "document": document,
        "chunk": chunk,
        "summary": summary,
        "conversation": conversation,
        "messages": messages,
        "citations": citations,
        "flashcards": flashcards,
        "quiz": quiz,
        "quiz_questions": quiz_questions,
        "study_set": study_set,
        "study_set_doc": study_set_doc,
        "exam_goal": exam_goal,
        "passage": passage,
    }


def seed_local_qa_fixtures(
    session: Session,
    *,
    clerk_user_id: str | None = None,
    reset: bool = False,
) -> dict[str, object]:
    """Seed deterministic Phase F QA fixtures into a local PostgreSQL session."""
    _ensure_backend_on_path()
    from sqlalchemy import delete, text
    from sqlmodel import select
    from models.tables import (
        AIConversation,
        AIMessage,
        AIMessageCitation,
        Document,
        DocumentChunk,
        ExamGoal,
        Flashcard,
        Quiz,
        QuizQuestion,
        StudySet,
        StudySetDocument,
        Summary,
        UserPreferences,
    )

    resolved_uid = resolve_clerk_user_id(session, clerk_user_id)
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": resolved_uid},
        )

    prefs = session.exec(
        select(UserPreferences).where(UserPreferences.clerk_user_id == resolved_uid)
    ).first()
    if prefs is None:
        prefs = UserPreferences(
            clerk_user_id=resolved_uid,
            daily_review_goal=20,
            scheduler_algorithm="fsrs",
            desired_retention=0.90,
        )
        session.add(prefs)
    else:
        prefs.scheduler_algorithm = "fsrs"
        prefs.desired_retention = 0.90
        prefs.daily_review_goal = 20

    bundle = build_qa_fixture_bundle(resolved_uid)
    document: Document = bundle["document"]  # type: ignore[assignment]
    study_set: StudySet = bundle["study_set"]  # type: ignore[assignment]
    exam_goal: ExamGoal = bundle["exam_goal"]  # type: ignore[assignment]
    conversation: AIConversation = bundle["conversation"]  # type: ignore[assignment]
    passage: EmojiPassageFixture = bundle["passage"]  # type: ignore[assignment]

    if reset:
        msg_ids = list(
            session.exec(select(AIMessage.id).where(AIMessage.conversation_id == conversation.id)).all()
        )
        if msg_ids:
            session.exec(delete(AIMessageCitation).where(AIMessageCitation.message_id.in_(msg_ids)))
        session.exec(delete(AIMessage).where(AIMessage.conversation_id == conversation.id))
        session.exec(delete(AIConversation).where(AIConversation.id == conversation.id))
        session.exec(delete(ExamGoal).where(ExamGoal.id == exam_goal.id))
        session.exec(delete(StudySetDocument).where(StudySetDocument.study_set_id == study_set.id))
        session.exec(delete(StudySet).where(StudySet.id == study_set.id))
        quiz_obj: Quiz = bundle["quiz"]  # type: ignore[assignment]
        session.exec(delete(QuizQuestion).where(QuizQuestion.quiz_id == quiz_obj.id))
        session.exec(delete(Quiz).where(Quiz.id == quiz_obj.id))
        session.exec(delete(Flashcard).where(Flashcard.document_id == document.id))
        session.exec(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
        session.exec(delete(Summary).where(Summary.document_id == document.id))
        session.exec(delete(Document).where(Document.id == document.id))
        session.flush()
        session.expire_all()

    existing_doc = session.get(Document, document.id)
    if existing_doc is None:
        session.add(document)
        session.flush()
        session.add(bundle["summary"])  # type: ignore[arg-type]
        session.add(bundle["chunk"])  # type: ignore[arg-type]
        session.add(conversation)
        session.flush()
        for msg in bundle["messages"]:  # type: ignore[attr-defined]
            session.add(msg)
        session.flush()
        for cit in bundle["citations"]:  # type: ignore[attr-defined]
            session.add(cit)
        for card in bundle["flashcards"]:  # type: ignore[attr-defined]
            session.add(card)
        session.add(bundle["quiz"])  # type: ignore[arg-type]
        session.flush()
        for question in bundle["quiz_questions"]:  # type: ignore[attr-defined]
            session.add(question)

    existing_set = session.get(StudySet, study_set.id)
    if existing_set is None:
        session.add(study_set)
        session.flush()
        session.add(bundle["study_set_doc"])  # type: ignore[arg-type]

    if session.get(ExamGoal, exam_goal.id) is None:
        session.add(exam_goal)

    session.commit()
    return {
        "document_id": str(document.id),
        "conversation_id": str(conversation.id),
        "study_set_id": str(study_set.id),
        "exam_goal_id": str(exam_goal.id),
        "quote_start": passage.quote_start,
        "quote_end": passage.quote_end,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed deterministic [QA-Phase-F] fixtures into a localhost PostgreSQL database."
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="PostgreSQL URL (strictly restricted to localhost, 127.0.0.1, or ::1).",
    )
    parser.add_argument(
        "--clerk-user-id",
        help="Target clerk_user_id (auto-detected if exactly one local user exists).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete and recreate existing deterministic [QA-Phase-F] fixtures cleanly.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _ensure_backend_on_path()
    from sqlalchemy import create_engine
    from sqlmodel import Session

    args = parse_args(argv)
    local_url = validate_local_database_url(args.database_url)
    engine = create_engine(local_url, pool_pre_ping=True)
    with Session(engine) as session:
        summary = seed_local_qa_fixtures(
            session,
            clerk_user_id=args.clerk_user_id,
            reset=args.reset,
        )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
