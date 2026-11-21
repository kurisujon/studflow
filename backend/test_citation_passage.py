from __future__ import annotations

import unittest
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from core.auth import CurrentUser, get_current_user
from core.database import get_session
from main import app
from models.tables import (
    AIConversation,
    AIMessage,
    AIMessageCitation,
    Document,
    DocumentChunk,
    DocumentStatus,
)
from schemas.ai_chat import CitationResponse
from services.ai_chat import (
    CitationNotFoundError,
    PASSAGE_REINDEXED_NOTE,
    PASSAGE_WINDOW_RADIUS,
    RetrievedChatChunk,
    _build_citation_payloads,
    _persist_conversation_turn,
    delete_conversation,
    get_citation_passage,
    list_messages,
)
from services.quote_matching import match_quote_in_chunk


class QuoteMatchingUnitTests(unittest.TestCase):
    def test_exact_match_returns_exact_offsets(self) -> None:
        chunk = "Glycolysis converts glucose into pyruvate cleanly."
        matched = match_quote_in_chunk("glucose into pyruvate", chunk)
        self.assertIsNotNone(matched)
        assert matched is not None
        self.assertEqual(matched.quote, "glucose into pyruvate")
        self.assertEqual(chunk[matched.quote_start : matched.quote_end], matched.quote)

    def test_whitespace_punctuation_and_case_tolerant_match_indexes_original_chunk(self) -> None:
        chunk = "First line\u00a0with   \u201cCURLY\u201d\n  quotes  and\tTabs."
        matched = match_quote_in_chunk('with "curly" quotes   and tabs.', chunk)
        self.assertIsNotNone(matched)
        assert matched is not None
        self.assertEqual(chunk[matched.quote_start : matched.quote_end], matched.quote)
        self.assertEqual(matched.quote, "with   \u201cCURLY\u201d\n  quotes  and\tTabs.")

    def test_missing_or_empty_quote_returns_none_without_raising(self) -> None:
        chunk = "Cellular respiration produces ATP."
        self.assertIsNone(match_quote_in_chunk(None, chunk))
        self.assertIsNone(match_quote_in_chunk("   \n\t ", chunk))
        self.assertIsNone(match_quote_in_chunk("absent phrase", chunk))
        self.assertIsNone(match_quote_in_chunk("ATP", ""))
        self.assertIsNone(match_quote_in_chunk("ATP", None))


class CitationPassageBackendTests(unittest.TestCase):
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
                DocumentChunk.__table__,
                AIConversation.__table__,
                AIMessage.__table__,
                AIMessageCitation.__table__,
            ],
        )
        self.owner = "user_a"
        self.other = "user_b"
        self.doc_id = uuid.uuid4()
        self.chunk_id = uuid.uuid4()
        self.conv_id = uuid.uuid4()

        prefix = "A" * 1500
        quote_target = "Mitochondria generate most of the cell's supply of ATP."
        suffix = "Z" * 1500
        self.long_chunk_content = f"{prefix} {quote_target} {suffix}"
        self.expected_start = len(prefix) + 1
        self.expected_end = self.expected_start + len(quote_target)

        with Session(self.engine) as session:
            doc = Document(
                id=self.doc_id,
                clerk_user_id=self.owner,
                filename="bio.pdf",
                file_url="uploads/bio.pdf",
                status=DocumentStatus.COMPLETED,
                active_index_generation=2,
            )
            session.add(doc)
            session.add(
                DocumentChunk(
                    id=self.chunk_id,
                    document_id=self.doc_id,
                    order_index=3,
                    index_generation=2,
                    page_number=7,
                    content=self.long_chunk_content,
                )
            )
            conv = AIConversation(
                id=self.conv_id,
                clerk_user_id=self.owner,
                document_id=self.doc_id,
                title="Bio Study",
            )
            session.add(conv)
            msg = AIMessage(
                conversation_id=self.conv_id,
                sequence_number=1,
                role="assistant",
                content="Cells use ATP [1].",
            )
            session.add(msg)
            session.flush()
            citation = AIMessageCitation(
                message_id=msg.id,
                citation_index=1,
                source_type="document",
                title="bio.pdf",
                document_id=self.doc_id,
                chunk_id=self.chunk_id,
                page_number=7,
                excerpt="Stored excerpt preview.",
                quote=quote_target,
                quote_start=self.expected_start,
                quote_end=self.expected_end,
            )
            session.add(citation)
            session.commit()
            session.refresh(conv)
            self.conv_updated_at = conv.updated_at
            self.citation_id = citation.id
            self.quote_target = quote_target

    def test_build_and_persist_citation_preserve_same_id(self) -> None:
        chunk_uuid = uuid.uuid4()
        payloads = _build_citation_payloads(
            cited_eids=["e_01"],
            source_registry={
                "e_01": RetrievedChatChunk(
                    id=chunk_uuid,
                    document_id=self.doc_id,
                    order_index=0,
                    content="Sample source text",
                    page_number=2,
                    index_generation=2,
                )
            },
            web_registry={},
            document_title="bio.pdf",
            document_id=self.doc_id,
        )
        self.assertEqual(len(payloads), 1)
        generated_id = payloads[0].id
        self.assertIsInstance(generated_id, uuid.UUID)

        with (
            patch("services.ai_chat._open_session", side_effect=lambda _uid: Session(self.engine)),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=lambda sess, _uid: sess.commit()),
        ):
            answer = _persist_conversation_turn(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                document_id=self.doc_id,
                index_generation=2,
                snapshot_updated_at=self.conv_updated_at,
                question="Follow-up?",
                selected_text=None,
                retrieval_mode="document",
                answer_markdown="Sample [1].",
                citation_payloads=payloads,
                effective_followups=[],
                message_status="ANSWERED",
            )
        self.assertEqual(answer.citations[0].id, generated_id)

        with Session(self.engine) as session:
            persisted = session.get(AIMessageCitation, generated_id)
            self.assertIsNotNone(persisted)
            _, messages, _ = list_messages(
                session,
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                limit=50,
                before_sequence=None,
            )
            self.assertEqual(messages[-1].citations[0].id, generated_id)

    def test_passage_window_rebased_offsets_and_route_auth(self) -> None:
        def _override_session():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = _override_session
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=self.owner,
            email="owner@example.com",
        )
        try:
            client = TestClient(app)
            resp = client.get(f"/api/ai/citations/{self.citation_id}/passage")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["citation_id"], str(self.citation_id))
            self.assertEqual(body["document_id"], str(self.doc_id))
            self.assertEqual(body["chunk_id"], str(self.chunk_id))
            self.assertEqual(body["page_number"], 7)
            self.assertEqual(body["order_index"], 3)
            self.assertFalse(body["stale"])
            self.assertTrue(body["has_more_before"])
            self.assertTrue(body["has_more_after"])
            self.assertIsNone(body["note"])
            expected_ws = self.expected_start - PASSAGE_WINDOW_RADIUS
            expected_we = self.expected_end + PASSAGE_WINDOW_RADIUS
            self.assertEqual(body["content_start"], expected_ws)
            self.assertEqual(body["content_end"], expected_we)
            qs, qe = body["quote_start"], body["quote_end"]
            self.assertEqual(body["content"][qs:qe], self.quote_target)

            # Other user receives 404
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(
                clerk_user_id=self.other,
                email="other@example.com",
            )
            other_resp = client.get(f"/api/ai/citations/{self.citation_id}/passage")
            self.assertEqual(other_resp.status_code, 404)
        finally:
            app.dependency_overrides.clear()

    def test_passage_stale_deleted_chunk_no_quote_and_soft_deleted_conversation(self) -> None:
        with Session(self.engine) as session:
            # 1) Stale chunk generation
            chunk = session.get(DocumentChunk, self.chunk_id)
            assert chunk is not None
            chunk.index_generation = 1
            session.add(chunk)
            session.commit()

            stale_passage = get_citation_passage(
                session,
                citation_id=self.citation_id,
                clerk_user_id=self.owner,
            )
            self.assertTrue(stale_passage.stale)
            self.assertIsNone(stale_passage.note)

            # 2) Legacy citation without quote -> returns excerpt only
            citation = session.get(AIMessageCitation, self.citation_id)
            assert citation is not None
            citation.quote = None
            citation.quote_start = None
            citation.quote_end = None
            session.add(citation)
            session.commit()

            no_quote_passage = get_citation_passage(
                session,
                citation_id=self.citation_id,
                clerk_user_id=self.owner,
            )
            self.assertEqual(no_quote_passage.content, "Stored excerpt preview.")
            self.assertIsNone(no_quote_passage.quote_start)
            self.assertIsNone(no_quote_passage.quote_end)
            self.assertTrue(no_quote_passage.stale)

            # 3) Deleted / unlinked chunk -> returns excerpt + re-indexed note
            citation.chunk_id = None
            session.add(citation)
            session.commit()

            reindexed_passage = get_citation_passage(
                session,
                citation_id=self.citation_id,
                clerk_user_id=self.owner,
            )
            self.assertIsNone(reindexed_passage.chunk_id)
            self.assertIsNone(reindexed_passage.order_index)
            self.assertEqual(reindexed_passage.content, "Stored excerpt preview.")
            self.assertTrue(reindexed_passage.stale)
            self.assertEqual(reindexed_passage.note, PASSAGE_REINDEXED_NOTE)

            # 4) Soft-deleted conversation -> raises CitationNotFoundError (404)
            with patch("services.ai_chat.commit_and_reassert_rls", side_effect=lambda sess, _uid: sess.commit()):
                delete_conversation(session, conversation_id=self.conv_id, clerk_user_id=self.owner)
            with self.assertRaises(CitationNotFoundError):
                get_citation_passage(
                    session,
                    citation_id=self.citation_id,
                    clerk_user_id=self.owner,
                )


if __name__ == "__main__":
    unittest.main()
