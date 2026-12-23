from __future__ import annotations

from datetime import datetime, timezone
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from core.auth import CurrentUser, get_current_user
from core.database import engine, tenant_session
from main import app
from services.ai_chat import delete_conversation
from core.task_provenance import HEADER_TENANT, build_task_headers
from models.tables import (
    AIConversation,
    AIMessage,
    AIMessageCitation,
    Document,
    DocumentChunk,
    DocumentStatus,
    ExamGoal,
    Flashcard,
    FlashcardReview,
    StudySet,
    StudySetDocument,
)
from tasks.document_processing import process_document_task


RUNTIME_TABLES = (
    "documents", "user_preferences", "ai_conversations", "summaries",
    "flashcards", "document_chunks", "quizzes", "quiz_attempts",
    "related_videos", "study_annotations", "ai_history", "ai_messages",
    "quiz_questions", "ai_message_citations", "flashcard_reviews",
    "study_sets", "study_set_documents", "exam_goals",
)


def test_runtime_role_catalog_is_least_privilege() -> None:
    with tenant_session("catalog_probe") as session:
        role = session.execute(
            text(
                "SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreatedb, "
                "rolcreaterole, rolreplication FROM pg_roles "
                "WHERE rolname = current_user"
            )
        ).one()
        assert tuple(role) == (True, False, False, False, False, False)
        assert session.execute(
            text(
                "SELECT count(*) FROM pg_auth_members "
                "WHERE member = (SELECT oid FROM pg_roles WHERE rolname = current_user)"
            )
        ).scalar_one() == 0
        assert session.execute(
            text("SELECT has_schema_privilege(current_user, 'public', 'USAGE')")
        ).scalar_one()
        assert not session.execute(
            text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
        ).scalar_one()
        for table_name in RUNTIME_TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert session.execute(
                    text(
                        "SELECT has_table_privilege(current_user, :table_name, :privilege)"
                    ),
                    {"table_name": f"public.{table_name}", "privilege": privilege},
                ).scalar_one()
            for privilege in ("TRUNCATE", "REFERENCES", "TRIGGER"):
                assert not session.execute(
                    text(
                        "SELECT has_table_privilege(current_user, :table_name, :privilege)"
                    ),
                    {"table_name": f"public.{table_name}", "privilege": privilege},
                ).scalar_one()
        for denied_table in ("public.users", "public.alembic_version"):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert not session.execute(
                    text(
                        "SELECT has_table_privilege(current_user, :table_name, :privilege)"
                    ),
                    {"table_name": denied_table, "privilege": privilege},
                ).scalar_one()
        assert session.execute(
            text(
                "SELECT count(*) FROM pg_class s JOIN pg_namespace n ON n.oid=s.relnamespace "
                "WHERE s.relkind='S' AND n.nspname='public' AND EXISTS ("
                "SELECT 1 FROM pg_depend d JOIN pg_class t ON t.oid=d.refobjid "
                "WHERE d.objid=s.oid AND t.relname=ANY(:tables))"
            ),
            {"tables": list(RUNTIME_TABLES)},
        ).scalar_one() == 0

        policy_contract = session.execute(
            text(
                "SELECT count(DISTINCT c.relname) FILTER (WHERE c.relrowsecurity AND c.relforcerowsecurity), "
                "count(p.policyname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "LEFT JOIN pg_policies p ON p.schemaname=n.nspname AND p.tablename=c.relname "
                "WHERE n.nspname='public' AND c.relname=ANY(:tables)"
            ),
            {"tables": list(RUNTIME_TABLES)},
        ).one()
        assert tuple(policy_contract) == (len(RUNTIME_TABLES), len(RUNTIME_TABLES))


def _document(document_id: uuid.UUID, owner: str, filename: str) -> Document:
    return Document(
        id=document_id,
        clerk_user_id=owner,
        filename=filename,
        file_url=f"uploads/{filename}",
        status=DocumentStatus.COMPLETED,
    )


def test_rls_enforces_owner_reads_and_cross_tenant_writes() -> None:
    owner = f"user_a_{uuid.uuid4()}"
    other = f"user_b_{uuid.uuid4()}"
    owner_document_id, other_document_id = uuid.uuid4(), uuid.uuid4()
    chunk_id, conversation_id, message_id, citation_id = (uuid.uuid4() for _ in range(4))

    with tenant_session(owner) as session:
        session.add(_document(owner_document_id, owner, "owner.pdf"))
        session.commit()
    with tenant_session(other) as session:
        session.add(_document(other_document_id, other, "other.pdf"))
        session.add(DocumentChunk(id=chunk_id, document_id=other_document_id, content="private", page_number=1, order_index=0))
        session.add(AIConversation(id=conversation_id, clerk_user_id=other, document_id=other_document_id, title="Private"))
        session.add(AIMessage(id=message_id, conversation_id=conversation_id, role="user", content="private", sequence_number=1))
        session.add(AIMessageCitation(id=citation_id, message_id=message_id, chunk_id=chunk_id, citation_index=1, source_type="document", title="Private", excerpt="private"))
        session.commit()

    with tenant_session(owner) as session:
        assert session.get(Document, owner_document_id) is not None
        assert session.get(Document, other_document_id) is None
        assert session.get(DocumentChunk, chunk_id) is None
        assert session.get(AIMessageCitation, citation_id) is None
        assert session.exec(update(Document).where(Document.id == other_document_id).values(filename="tampered.pdf")).rowcount == 0
        assert session.exec(delete(Document).where(Document.id == other_document_id)).rowcount == 0
        session.rollback()
        session.add(_document(uuid.uuid4(), other, "forged-owner.pdf"))
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()
        session.add(DocumentChunk(document_id=other_document_id, content="forged child", order_index=1))
        with pytest.raises(DBAPIError):
            session.commit()

    with Session(engine) as identityless:
        assert identityless.get(Document, owner_document_id) is None
        assert identityless.get(Document, other_document_id) is None


def test_background_task_provenance_cannot_select_another_tenant() -> None:
    owner = f"user_owner_{uuid.uuid4()}"
    attacker = f"user_attacker_{uuid.uuid4()}"
    document_id = uuid.uuid4()
    arguments = (str(document_id),)
    with tenant_session(owner) as session:
        session.add(_document(document_id, owner, "task.pdf"))
        session.commit()

    def database_probe(raw_document_id: str, tenant_id: str) -> dict[str, str]:
        with tenant_session(tenant_id) as session:
            document = session.get(Document, uuid.UUID(raw_document_id))
            if document is None:
                raise ValueError("Document was not found.")
            return {"document_id": raw_document_id, "owner": document.clerk_user_id or ""}

    valid_headers = build_task_headers("process_document", owner, arguments)
    with patch("tasks.document_processing._run_pipeline", side_effect=database_probe):
        result = process_document_task.apply(args=arguments, headers=valid_headers, throw=True)
    assert result.result["owner"] == owner

    forged_headers = dict(valid_headers)
    forged_headers[HEADER_TENANT] = attacker
    with patch("tasks.document_processing._run_pipeline", side_effect=database_probe) as pipeline:
        result = process_document_task.apply(args=arguments, headers=forged_headers, throw=False)
    assert result.failed()
    pipeline.assert_not_called()


def test_citation_quote_constraints_and_passage_rls_returns_404_for_other_user() -> None:
    user_a = f"user_a_{uuid.uuid4()}"
    user_b = f"user_b_{uuid.uuid4()}"
    doc_id, chunk_id, conv_id, msg_id, citation_id = (uuid.uuid4() for _ in range(5))
    quote_text = "Cellular respiration converts glucose into ATP."
    chunk_text = f"Intro context. {quote_text} Closing context."
    quote_start = chunk_text.index(quote_text)
    quote_end = quote_start + len(quote_text)

    with tenant_session(user_a) as session:
        session.add(_document(doc_id, user_a, "respiration.pdf"))
        session.add(
            DocumentChunk(
                id=chunk_id,
                document_id=doc_id,
                content=chunk_text,
                page_number=4,
                order_index=0,
            )
        )
        session.add(
            AIConversation(
                id=conv_id,
                clerk_user_id=user_a,
                document_id=doc_id,
                title="Respiration",
            )
        )
        session.add(
            AIMessage(
                id=msg_id,
                conversation_id=conv_id,
                role="assistant",
                content="ATP is produced [1].",
                sequence_number=1,
            )
        )
        session.flush()
        session.add(
            AIMessageCitation(
                id=citation_id,
                message_id=msg_id,
                document_id=doc_id,
                chunk_id=chunk_id,
                citation_index=1,
                source_type="document",
                title="respiration.pdf",
                page_number=4,
                excerpt=chunk_text,
                quote=quote_text,
                quote_start=quote_start,
                quote_end=quote_end,
            )
        )
        session.commit()

        # Partial quote fields violate both-or-neither constraint
        session.add(
            AIMessageCitation(
                message_id=msg_id,
                document_id=doc_id,
                chunk_id=chunk_id,
                citation_index=2,
                source_type="document",
                title="respiration.pdf",
                quote="partial",
                quote_start=None,
                quote_end=None,
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

        # Inverted quote range violates range constraint
        session.add(
            AIMessageCitation(
                message_id=msg_id,
                document_id=doc_id,
                chunk_id=chunk_id,
                citation_index=3,
                source_type="document",
                title="respiration.pdf",
                quote="bad range",
                quote_start=10,
                quote_end=5,
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

    client = TestClient(app)
    try:
        # User A receives 200 with passage + matching quote slice
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=user_a,
            email="usera@example.com",
        )
        resp_a = client.get(f"/api/ai/citations/{citation_id}/passage")
        assert resp_a.status_code == 200
        body = resp_a.json()
        assert body["citation_id"] == str(citation_id)
        assert body["stale"] is False
        assert body["content"][body["quote_start"] : body["quote_end"]] == quote_text

        # User B receives 404 under Postgres RLS
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=user_b,
            email="userb@example.com",
        )
        resp_b = client.get(f"/api/ai/citations/{citation_id}/passage")
        assert resp_b.status_code == 404

        # Soft-deleting conversation also returns 404 for User A
        with tenant_session(user_a) as session:
            delete_conversation(session, conversation_id=conv_id, clerk_user_id=user_a)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=user_a,
            email="usera@example.com",
        )
        resp_deleted = client.get(f"/api/ai/citations/{citation_id}/passage")
        assert resp_deleted.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_ai_messages_tutor_mode_defaults_check_and_rls() -> None:
    user_a = f"user_a_{uuid.uuid4()}"
    user_b = f"user_b_{uuid.uuid4()}"
    doc_id, conv_id, default_msg_id, tutor_msg_id, invalid_msg_id = (
        uuid.uuid4() for _ in range(5)
    )
    tutor_payload = {
        "stage": "probe",
        "hint_level": 0,
        "max_hints": 3,
        "assessment": None,
        "target_concept": "Glycolysis ATP yield",
        "allow_hint": True,
        "allow_reveal": True,
        "allow_new_question": True,
    }

    with tenant_session(user_a) as session:
        session.add(_document(doc_id, user_a, "glycolysis.pdf"))
        session.add(
            AIConversation(
                id=conv_id,
                clerk_user_id=user_a,
                document_id=doc_id,
                title="Glycolysis",
            )
        )
        session.commit()

        # Omitting interaction_mode in SQL must populate DB server_default 'explain' and NULL tutor_metadata.
        session.execute(
            text(
                "INSERT INTO ai_messages "
                "(id, conversation_id, sequence_number, role, content, retrieval_mode, status, suggested_followups, created_at) "
                "VALUES (:id, :conversation_id, 1, 'user', 'What is glycolysis?', 'document', 'ANSWERED', '[]'::json, :created_at)"
            ),
            {
                "id": default_msg_id,
                "conversation_id": conv_id,
                "created_at": datetime.now(timezone.utc),
            },
        )
        session.commit()

        default_row = session.execute(
            text(
                "SELECT interaction_mode, tutor_metadata "
                "FROM ai_messages WHERE id = :id"
            ),
            {"id": default_msg_id},
        ).one()
        assert default_row[0] == "explain"
        assert default_row[1] is None

        # Valid 'tutor' row with tutor_metadata JSON round-trips intact under user_a.
        session.add(
            AIMessage(
                id=tutor_msg_id,
                conversation_id=conv_id,
                sequence_number=2,
                role="assistant",
                content="How many net ATP molecules are produced?",
                retrieval_mode="document",
                interaction_mode="tutor",
                status="ANSWERED",
                suggested_followups=[],
                tutor_metadata=tutor_payload,
            )
        )
        session.commit()
        session.expire_all()

        loaded_tutor = session.get(AIMessage, tutor_msg_id)
        assert loaded_tutor is not None
        assert loaded_tutor.interaction_mode == "tutor"
        assert loaded_tutor.tutor_metadata == tutor_payload

        # Invalid interaction_mode violates ck_ai_messages_interaction_mode.
        session.add(
            AIMessage(
                id=invalid_msg_id,
                conversation_id=conv_id,
                sequence_number=3,
                role="assistant",
                content="Bad mode",
                retrieval_mode="document",
                interaction_mode="invalid",
                status="ANSWERED",
                suggested_followups=[],
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

    # Cross-tenant isolation: user_b cannot read, mutate, or insert into user_a's tutor message/conversation.
    with tenant_session(user_b) as session:
        assert session.get(AIMessage, tutor_msg_id) is None
        assert (
            session.exec(
                update(AIMessage)
                .where(AIMessage.id == tutor_msg_id)
                .values(tutor_metadata={"stage": "reveal"})
            ).rowcount
            == 0
        )
        session.rollback()
        session.add(
            AIMessage(
                conversation_id=conv_id,
                sequence_number=4,
                role="user",
                content="forged tutor message",
                interaction_mode="tutor",
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()


def test_flashcard_reviews_rls_owner_crud_and_cross_tenant_isolation() -> None:
    owner = f"user_a_{uuid.uuid4()}"
    other = f"user_b_{uuid.uuid4()}"
    owner_doc_id = uuid.uuid4()
    owner_card_id = uuid.uuid4()
    owner_review_id = uuid.uuid4()
    other_doc_id = uuid.uuid4()
    other_card_id = uuid.uuid4()

    with tenant_session(owner) as session:
        session.add(_document(owner_doc_id, owner, "flashcards-a.pdf"))
        session.add(
            Flashcard(
                id=owner_card_id,
                document_id=owner_doc_id,
                front="What is ATP?",
                back="Adenosine triphosphate.",
                order_index=0,
            )
        )
        session.commit()

        # Owner INSERT + SELECT on flashcard_reviews succeeds under 1-hop RLS.
        session.add(
            FlashcardReview(
                id=owner_review_id,
                flashcard_id=owner_card_id,
                document_id=owner_doc_id,
                rating="good",
                scheduler_used="sm2",
                elapsed_days=0.0,
                scheduled_days=1,
                review_duration_ms=1250,
                state_before="new",
                state_after="learning",
                shadow_scheduled_days=1,
                shadow_stability=2.3065,
                shadow_difficulty=2.1181,
                shadow_state="learning",
            )
        )
        session.commit()
        session.expire_all()

        loaded = session.get(FlashcardReview, owner_review_id)
        assert loaded is not None
        assert loaded.flashcard_id == owner_card_id
        assert loaded.document_id == owner_doc_id
        assert loaded.rating == "good"
        assert loaded.scheduler_used == "sm2"

        # Owner UPDATE and DELETE succeed under app_role CRUD grants + RLS.
        assert (
            session.exec(
                update(FlashcardReview)
                .where(FlashcardReview.id == owner_review_id)
                .values(review_duration_ms=1500)
            ).rowcount
            == 1
        )
        session.commit()
        session.expire_all()
        updated = session.get(FlashcardReview, owner_review_id)
        assert updated is not None
        assert updated.review_duration_ms == 1500

        assert (
            session.exec(
                delete(FlashcardReview).where(FlashcardReview.id == owner_review_id)
            ).rowcount
            == 1
        )
        session.commit()
        assert session.get(FlashcardReview, owner_review_id) is None

        # Re-insert a live row so cross-tenant assertions target an existing record.
        session.add(
            FlashcardReview(
                id=owner_review_id,
                flashcard_id=owner_card_id,
                document_id=owner_doc_id,
                rating="easy",
                scheduler_used="fsrs",
                elapsed_days=1.0,
                scheduled_days=6,
                state_before="learning",
                state_after="review",
                stability_after=4.5,
                difficulty_after=3.2,
            )
        )
        session.commit()

    with tenant_session(other) as session:
        session.add(_document(other_doc_id, other, "flashcards-b.pdf"))
        session.add(
            Flashcard(
                id=other_card_id,
                document_id=other_doc_id,
                front="Other card",
                back="Other answer",
                order_index=0,
            )
        )
        session.commit()

        # Cross-tenant SELECT, UPDATE, DELETE all see zero rows for owner's review.
        assert session.get(FlashcardReview, owner_review_id) is None
        assert (
            session.exec(
                update(FlashcardReview)
                .where(FlashcardReview.id == owner_review_id)
                .values(rating="again")
            ).rowcount
            == 0
        )
        assert (
            session.exec(
                delete(FlashcardReview).where(FlashcardReview.id == owner_review_id)
            ).rowcount
            == 0
        )
        session.rollback()

        # Cross-tenant INSERT targeting owner's document_id is rejected by RLS WITH CHECK.
        session.add(
            FlashcardReview(
                flashcard_id=other_card_id,
                document_id=owner_doc_id,
                rating="good",
                scheduler_used="sm2",
                elapsed_days=0.0,
                scheduled_days=1,
                state_before="new",
                state_after="learning",
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

    with Session(engine) as identityless:
        assert identityless.get(FlashcardReview, owner_review_id) is None


def test_exam_planner_rls_dual_ownership_and_cascades() -> None:
    owner = f"user_a_{uuid.uuid4()}"
    other = f"user_b_{uuid.uuid4()}"
    owner_doc1_id = uuid.uuid4()
    owner_doc2_id = uuid.uuid4()
    other_doc_id = uuid.uuid4()
    owner_set_id = uuid.uuid4()
    other_set_id = uuid.uuid4()
    owner_link1_id = uuid.uuid4()
    owner_link2_id = uuid.uuid4()
    owner_exam_id = uuid.uuid4()
    future_exam_date = datetime(2027, 5, 15, 9, 0, tzinfo=timezone.utc)

    with tenant_session(owner) as session:
        session.add(_document(owner_doc1_id, owner, "exam-notes-1.pdf"))
        session.add(_document(owner_doc2_id, owner, "exam-notes-2.pdf"))
        session.add(
            StudySet(
                id=owner_set_id,
                clerk_user_id=owner,
                title="Biology Midterm",
                description="Chapters 1-4",
            )
        )
        session.commit()

        loaded_set = session.get(StudySet, owner_set_id)
        assert loaded_set is not None
        assert loaded_set.title == "Biology Midterm"

        assert (
            session.exec(
                update(StudySet)
                .where(StudySet.id == owner_set_id)
                .values(title="Biology Final")
            ).rowcount
            == 1
        )
        session.commit()
        session.expire_all()
        updated_set = session.get(StudySet, owner_set_id)
        assert updated_set is not None
        assert updated_set.title == "Biology Final"

        session.add(
            StudySetDocument(
                id=owner_link1_id,
                study_set_id=owner_set_id,
                document_id=owner_doc1_id,
            )
        )
        session.add(
            StudySetDocument(
                id=owner_link2_id,
                study_set_id=owner_set_id,
                document_id=owner_doc2_id,
            )
        )
        session.add(
            ExamGoal(
                id=owner_exam_id,
                clerk_user_id=owner,
                study_set_id=owner_set_id,
                title="Final Exam",
                exam_date=future_exam_date,
                target_readiness=0.90,
                daily_study_minutes=45,
                status="active",
            )
        )
        session.commit()

        assert session.get(StudySetDocument, owner_link1_id) is not None
        assert session.get(ExamGoal, owner_exam_id) is not None

    with tenant_session(other) as session:
        session.add(_document(other_doc_id, other, "other-notes.pdf"))
        session.add(
            StudySet(
                id=other_set_id,
                clerk_user_id=other,
                title="Other User Set",
            )
        )
        session.commit()

        # Cross-tenant SELECT, UPDATE, DELETE see zero rows across all 3 tables.
        assert session.get(StudySet, owner_set_id) is None
        assert session.get(StudySetDocument, owner_link1_id) is None
        assert session.get(ExamGoal, owner_exam_id) is None
        assert (
            session.exec(
                update(StudySet)
                .where(StudySet.id == owner_set_id)
                .values(title="Hijacked")
            ).rowcount
            == 0
        )
        assert (
            session.exec(
                update(ExamGoal)
                .where(ExamGoal.id == owner_exam_id)
                .values(status="archived")
            ).rowcount
            == 0
        )
        assert (
            session.exec(
                delete(StudySet).where(StudySet.id == owner_set_id)
            ).rowcount
            == 0
        )
        assert (
            session.exec(
                delete(StudySetDocument).where(StudySetDocument.id == owner_link1_id)
            ).rowcount
            == 0
        )
        assert (
            session.exec(
                delete(ExamGoal).where(ExamGoal.id == owner_exam_id)
            ).rowcount
            == 0
        )
        session.rollback()

        # Cross-tenant INSERT on study_sets rejected by RLS WITH CHECK.
        session.add(
            StudySet(
                clerk_user_id=owner,
                title="Spoofed Set",
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

        # Dual-ownership WITH CHECK rejects attaching other's document to owner's set.
        session.add(
            StudySetDocument(
                study_set_id=owner_set_id,
                document_id=other_doc_id,
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

        # Dual-ownership WITH CHECK rejects inserting exam_goals targeting owner's set.
        session.add(
            ExamGoal(
                clerk_user_id=other,
                study_set_id=owner_set_id,
                title="Hijacked Goal",
                exam_date=future_exam_date,
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

    # Dual-ownership WITH CHECK also rejects owner attaching other's document to owner's set.
    with tenant_session(owner) as session:
        session.add(
            StudySetDocument(
                study_set_id=owner_set_id,
                document_id=other_doc_id,
            )
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()

        # Deleting owner_doc1 cascades owner_link1 only; study_set, owner_link2, exam_goal remain.
        assert (
            session.exec(
                delete(Document).where(Document.id == owner_doc1_id)
            ).rowcount
            == 1
        )
        session.commit()
        session.expire_all()
        assert session.get(StudySetDocument, owner_link1_id) is None
        assert session.get(StudySetDocument, owner_link2_id) is not None
        assert session.get(StudySet, owner_set_id) is not None
        assert session.get(ExamGoal, owner_exam_id) is not None

        # Deleting owner_set cascades remaining link2 and exam_goal under FORCE ROW LEVEL SECURITY.
        assert (
            session.exec(
                delete(StudySet).where(StudySet.id == owner_set_id)
            ).rowcount
            == 1
        )
        session.commit()
        session.expire_all()
        assert session.get(StudySet, owner_set_id) is None
        assert session.get(StudySetDocument, owner_link2_id) is None
        assert session.get(ExamGoal, owner_exam_id) is None

    with Session(engine) as identityless:
        assert identityless.get(StudySet, owner_set_id) is None
        assert identityless.get(StudySetDocument, owner_link1_id) is None
        assert identityless.get(ExamGoal, owner_exam_id) is None
