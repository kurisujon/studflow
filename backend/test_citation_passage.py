from __future__ import annotations

import unittest
import uuid
from types import SimpleNamespace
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
from schemas.ai_chat import ChatAnswerStatus, CitationResponse
from schemas.domain import (
    CitationSupportLevel,
    ClaimProvenance,
    DomainConversationAnswer,
    DomainGroundedClaim,
    SemanticallyValidatedAnswer,
    SemanticallyValidatedClaim,
    ValidatedCitation,
)
from services.ai_chat import (
    CitationNotFoundError,
    PASSAGE_REINDEXED_NOTE,
    PASSAGE_WINDOW_RADIUS,
    RetrievedChatChunk,
    _build_citation_payloads,
    _extract_verified_quote_map,
    _persist_conversation_turn,
    delete_conversation,
    get_citation_passage,
    list_messages,
    send_conversation_message,
)
from services.ai_service import (
    ConversationAnswer,
    RawCitationEvaluation,
    RawGroundedClaim,
    TutorTurnAnswer,
)
from services.domain_validation import apply_semantic_validation
from services.quote_matching import MatchedQuote, match_quote_in_chunk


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

    def test_send_conversation_message_strict_document_persists_verified_quote_offsets(self) -> None:
        doc_answer = ConversationAnswer(
            claims=[
                RawGroundedClaim(
                    claim_text="Mitochondria generate most cellular ATP.",
                    cited_evidence_ids=["e_01"],
                    provenance="document",
                )
            ],
            evidence_sufficient=True,
            suggested_followups=[],
            answer_mode="document",
        )
        evals = [
            RawCitationEvaluation(
                claim_text="Mitochondria generate most cellular ATP.",
                evidence_id="e_01",
                support_level="SUPPORTED",
                reasoning="Direct quote in chunk.",
                supporting_quote=self.quote_target,
            )
        ]
        retrieved = [
            RetrievedChatChunk(
                id=self.chunk_id,
                document_id=self.doc_id,
                order_index=0,
                content=self.long_chunk_content,
                page_number=7,
                index_generation=2,
            )
        ]
        with (
            patch("services.ai_chat._open_session", side_effect=lambda _uid: Session(self.engine)),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=lambda sess, _uid: sess.commit()),
            patch("services.ai_chat.get_document_index_readiness", return_value=SimpleNamespace(is_ready=True, is_repairable=False)),
            patch("services.ai_chat._retrieve_document_chunks_for_turn", return_value=(retrieved, True)),
            patch("services.ai_chat.answer_conversation_question", return_value=doc_answer),
            patch("services.ai_chat.evaluate_citations", return_value=evals),
        ):
            answer = send_conversation_message(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                question="What generates most cellular ATP in this document?",
                retrieval_mode="document",
                interaction_mode="explain",
            )

        self.assertEqual(len(answer.citations), 1)
        cit = answer.citations[0]
        self.assertEqual(cit.source_type, "document")
        self.assertEqual(cit.quote, self.quote_target)
        self.assertEqual(cit.quote_start, self.expected_start)
        self.assertEqual(cit.quote_end, self.expected_end)

        with Session(self.engine) as session:
            passage = get_citation_passage(
                session,
                citation_id=cit.id,
                clerk_user_id=self.owner,
            )
            self.assertEqual(passage.content[passage.quote_start:passage.quote_end], self.quote_target)

    def test_send_conversation_message_hybrid_populates_doc_quote_and_leaves_web_none(self) -> None:
        doc_answer = ConversationAnswer(
            claims=[
                RawGroundedClaim(
                    claim_text="Mitochondria generate most cellular ATP.",
                    cited_evidence_ids=["e_01"],
                    provenance="document",
                )
            ],
            evidence_sufficient=True,
            suggested_followups=[],
            answer_mode="document",
        )
        evals = [
            RawCitationEvaluation(
                claim_text="Mitochondria generate most cellular ATP.",
                evidence_id="e_01",
                support_level="SUPPORTED",
                reasoning="Direct quote in chunk.",
                supporting_quote=self.quote_target,
            )
        ]
        retrieved = [
            RetrievedChatChunk(
                id=self.chunk_id,
                document_id=self.doc_id,
                order_index=0,
                content=self.long_chunk_content,
                page_number=7,
                index_generation=2,
            )
        ]
        web_registry = {
            "w_01": SimpleNamespace(
                title="Biology Reference",
                url="https://example.org/atp",
                excerpt="ATP powers cellular work.",
            )
        }
        web_claims = [
            SemanticallyValidatedClaim(
                claim_text="ATP powers cellular work.",
                citations=[
                    ValidatedCitation(
                        evidence_id="w_01",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="ATP powers cellular work.",
                    )
                ],
                provenance=ClaimProvenance.WEB,
            )
        ]
        web_answer = SemanticallyValidatedAnswer(
            claims=web_claims,
            evidence_sufficient=True,
            suggested_followups=[],
        )
        with (
            patch.object(send_conversation_message.__globals__["settings"], "web_grounding_enabled", True),
            patch("services.ai_chat._open_session", side_effect=lambda _uid: Session(self.engine)),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=lambda sess, _uid: sess.commit()),
            patch("services.ai_chat.get_document_index_readiness", return_value=SimpleNamespace(is_ready=True, is_repairable=False)),
            patch("services.ai_chat._retrieve_document_chunks_for_turn", return_value=(retrieved, True)),
            patch("services.ai_chat.answer_conversation_question", return_value=doc_answer),
            patch("services.ai_chat.evaluate_citations", return_value=evals),
            patch("services.ai_chat.retrieve_verified_web_sources", return_value=(web_registry, "<p>Google</p>")),
            patch(
                "services.ai_chat._generate_validated_web_path",
                return_value=(web_answer, ChatAnswerStatus.ANSWERED),
            ),
        ):
            answer = send_conversation_message(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                question="Compare what the document says about ATP with broader biology.",
                retrieval_mode="hybrid",
                interaction_mode="explain",
            )

        self.assertEqual(len(answer.citations), 2)
        doc_cit = next(c for c in answer.citations if c.source_type == "document")
        web_cit = next(c for c in answer.citations if c.source_type == "web")
        self.assertEqual(doc_cit.quote, self.quote_target)
        self.assertEqual(doc_cit.quote_start, self.expected_start)
        self.assertEqual(doc_cit.quote_end, self.expected_end)
        self.assertIsNone(web_cit.quote)
        self.assertIsNone(web_cit.quote_start)
        self.assertIsNone(web_cit.quote_end)

    def test_send_conversation_message_tutor_populates_doc_quote(self) -> None:
        tutor_answer = TutorTurnAnswer(
            claims=[
                RawGroundedClaim(
                    claim_text="Consider what organelle supplies most ATP in the text.",
                    cited_evidence_ids=["e_01"],
                    provenance="document",
                )
            ],
            evidence_sufficient=True,
            assessment=None,
            guiding_question="Which organelle produces ATP here?",
            target_concept="Cellular ATP generation",
            suggested_followups=[],
        )
        evals = [
            RawCitationEvaluation(
                claim_text="Consider what organelle supplies most ATP in the text.",
                evidence_id="e_01",
                support_level="SUPPORTED",
                reasoning="Direct quote in chunk.",
                supporting_quote=self.quote_target,
            )
        ]
        retrieved = [
            RetrievedChatChunk(
                id=self.chunk_id,
                document_id=self.doc_id,
                order_index=0,
                content=self.long_chunk_content,
                page_number=7,
                index_generation=2,
            )
        ]
        with (
            patch.object(send_conversation_message.__globals__["settings"], "tutor_mode_enabled", True),
            patch("services.ai_chat._open_session", side_effect=lambda _uid: Session(self.engine)),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=lambda sess, _uid: sess.commit()),
            patch("services.ai_chat.get_document_index_readiness", return_value=SimpleNamespace(is_ready=True, is_repairable=False)),
            patch("services.ai_chat._retrieve_document_chunks_for_turn", return_value=(retrieved, True)),
            patch("services.ai_chat.generate_tutor_turn", return_value=tutor_answer),
            patch("services.ai_chat.evaluate_citations", return_value=evals),
        ):
            answer = send_conversation_message(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                question="Help me understand cellular energy in the document.",
                retrieval_mode="document",
                interaction_mode="tutor",
            )

        self.assertEqual(len(answer.citations), 1)
        cit = answer.citations[0]
        self.assertEqual(cit.quote, self.quote_target)
        self.assertEqual(cit.quote_start, self.expected_start)
        self.assertEqual(cit.quote_end, self.expected_end)


class SupportingQuoteValidationUnitTests(unittest.TestCase):
    def test_raw_citation_evaluation_defaults_supporting_quote_to_none(self) -> None:
        ev = RawCitationEvaluation(
            claim_text="Claim.",
            evidence_id="e_01",
            support_level="SUPPORTED",
            reasoning="Matches.",
        )
        self.assertIsNone(ev.supporting_quote)

    def test_apply_semantic_validation_propagates_quote_only_for_supported(self) -> None:
        structurally_valid = DomainConversationAnswer(
            claims=[
                DomainGroundedClaim(
                    claim_text="Claim A",
                    cited_evidence_ids=["e_01", "e_02"],
                ),
                DomainGroundedClaim(
                    claim_text="Claim B",
                    cited_evidence_ids=["e_03", "e_04"],
                ),
            ],
            evidence_sufficient=True,
            suggested_followups=[],
        )
        evaluations = [
            RawCitationEvaluation(
                claim_text="Claim A",
                evidence_id="e_01",
                support_level="SUPPORTED",
                reasoning="Supported.",
                supporting_quote="  exact quote  ",
            ),
            RawCitationEvaluation(
                claim_text="Claim A",
                evidence_id="e_02",
                support_level="SUPPORTED",
                reasoning="Supported but blank quote.",
                supporting_quote="   \n\t ",
            ),
            RawCitationEvaluation(
                claim_text="Claim B",
                evidence_id="e_03",
                support_level="PARTIAL",
                reasoning="Partial.",
                supporting_quote="should be cleared on partial",
            ),
            RawCitationEvaluation(
                claim_text="Claim B",
                evidence_id="e_04",
                support_level="UNSUPPORTED",
                reasoning="Unsupported.",
                supporting_quote="should be cleared on unsupported",
            ),
        ]

        result = apply_semantic_validation(structurally_valid, evaluations)
        by_eid = {
            cit.evidence_id: cit
            for claim in result.claims
            for cit in claim.citations
        }
        self.assertEqual(by_eid["e_01"].supporting_quote, "exact quote")
        self.assertIsNone(by_eid["e_02"].supporting_quote)
        self.assertIsNone(by_eid["e_03"].supporting_quote)
        self.assertIsNone(by_eid["e_04"].supporting_quote)

    def test_extract_verified_quote_map_and_payload_wiring(self) -> None:
        doc_id = uuid.uuid4()
        emoji_chunk_content = "🧬 Prefix note:\nSee   “ATP SYNTHESIS”\tin mitochondria."
        source_registry = {
            "e_01": RetrievedChatChunk(
                id=uuid.uuid4(),
                document_id=doc_id,
                order_index=0,
                content=emoji_chunk_content,
                page_number=1,
                index_generation=1,
            ),
            "e_02": RetrievedChatChunk(
                id=uuid.uuid4(),
                document_id=doc_id,
                order_index=1,
                content="First verified quote wins over later verified quotes.",
                page_number=2,
                index_generation=1,
            ),
            "e_03": RetrievedChatChunk(
                id=uuid.uuid4(),
                document_id=doc_id,
                order_index=2,
                content="Unmatched chunk content remains omitted.",
                page_number=3,
                index_generation=1,
            ),
        }
        web_registry = {
            "w_01": SimpleNamespace(
                title="Web Result",
                url="https://example.org",
                excerpt="Web excerpt.",
            )
        }
        claims = [
            # Non-SUPPORTED must be skipped
            SemanticallyValidatedClaim(
                claim_text="Partial claim",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_01",
                        support_level=CitationSupportLevel.PARTIAL,
                        supporting_quote="Prefix note",
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            # Tolerant match after emoji prefix on e_01
            SemanticallyValidatedClaim(
                claim_text="Supported emoji-prefixed claim",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_01",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote='See "atp synthesis" in mitochondria.',
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            # Unmatched quote on e_02 should NOT block later valid claim on e_02
            SemanticallyValidatedClaim(
                claim_text="First claim on e_02 with hallucinated quote",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_02",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="hallucinated phrase",
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            SemanticallyValidatedClaim(
                claim_text="Second claim on e_02 with valid quote",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_02",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="First verified quote wins",
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            SemanticallyValidatedClaim(
                claim_text="Third claim on e_02 should not overwrite",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_02",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="later verified quotes",
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            # Fail-closed unmatched e_03
            SemanticallyValidatedClaim(
                claim_text="Unmatched e_03",
                citations=[
                    ValidatedCitation(
                        evidence_id="e_03",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="totally absent words",
                    )
                ],
                provenance=ClaimProvenance.DOCUMENT,
            ),
            # Web claim + w_01 ignored
            SemanticallyValidatedClaim(
                claim_text="Web claim",
                citations=[
                    ValidatedCitation(
                        evidence_id="w_01",
                        support_level=CitationSupportLevel.SUPPORTED,
                        supporting_quote="Web excerpt.",
                    )
                ],
                provenance=ClaimProvenance.WEB,
            ),
        ]

        quote_map = _extract_verified_quote_map(claims=claims, source_registry=source_registry)
        self.assertIn("e_01", quote_map)
        self.assertEqual(
            emoji_chunk_content[quote_map["e_01"].quote_start : quote_map["e_01"].quote_end],
            quote_map["e_01"].quote,
        )
        self.assertEqual(quote_map["e_01"].quote, "See   “ATP SYNTHESIS”\tin mitochondria.")
        self.assertIn("e_02", quote_map)
        self.assertEqual(quote_map["e_02"].quote, "First verified quote wins")
        self.assertNotIn("e_03", quote_map)
        self.assertNotIn("w_01", quote_map)

        payloads = _build_citation_payloads(
            cited_eids={"e_01", "e_02", "e_03", "w_01"},
            source_registry=source_registry,
            web_registry=web_registry,
            document_id=doc_id,
            document_title="bio.pdf",
            quote_map=quote_map,
        )
        by_type_and_quote = {p.index: p for p in payloads}
        self.assertEqual(by_type_and_quote[1].quote, quote_map["e_01"].quote)
        self.assertEqual(by_type_and_quote[1].quote_start, quote_map["e_01"].quote_start)
        self.assertEqual(by_type_and_quote[1].quote_end, quote_map["e_01"].quote_end)
        self.assertEqual(by_type_and_quote[2].quote, "First verified quote wins")
        self.assertIsNone(by_type_and_quote[3].quote)
        self.assertIsNone(by_type_and_quote[3].quote_start)
        self.assertIsNone(by_type_and_quote[3].quote_end)
        self.assertEqual(by_type_and_quote[4].source_type, "web")
        self.assertIsNone(by_type_and_quote[4].quote)
        self.assertIsNone(by_type_and_quote[4].quote_start)
        self.assertIsNone(by_type_and_quote[4].quote_end)


if __name__ == "__main__":
    unittest.main()
