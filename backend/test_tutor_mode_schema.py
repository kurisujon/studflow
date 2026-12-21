from __future__ import annotations

import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import CheckConstraint, StaticPool, text
from sqlmodel import Session, SQLModel, create_engine, select

from core.auth import CurrentUser, get_current_user
from core.config import Settings, settings
from core.database import get_session
from main import app
from models.tables import (
    AIConversation,
    AIMessage,
    AIMessageCitation,
    Document,
    DocumentStatus,
)
from schemas.ai_chat import SendMessageRequest, TutorMetadataResponse
from schemas.domain import TutorMetadata
from services.ai_chat import (
    TutorActionNotAllowedError,
    TutorModeDisabledError,
    TutorRetrievalModeConflictError,
    _persist_conversation_turn,
    list_messages,
    send_conversation_message,
)


class TutorModeSchemaTests(unittest.TestCase):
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
                AIConversation.__table__,
                AIMessage.__table__,
                AIMessageCitation.__table__,
            ],
        )
        self.owner = "user_tutor_owner"
        self.doc_id = uuid.uuid4()
        self.conv_id = uuid.uuid4()

        with Session(self.engine) as session:
            session.add(
                Document(
                    id=self.doc_id,
                    clerk_user_id=self.owner,
                    filename="biology.pdf",
                    file_url="uploads/biology.pdf",
                    status=DocumentStatus.COMPLETED,
                    active_index_generation=1,
                )
            )
            session.add(
                AIConversation(
                    id=self.conv_id,
                    clerk_user_id=self.owner,
                    document_id=self.doc_id,
                    title="Bio Tutor",
                )
            )
            session.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _open_sqlite_session(self, _clerk_user_id: str) -> Session:
        return Session(self.engine)

    def _commit_sqlite(self, session: Session, _clerk_user_id: str) -> None:
        session.commit()

    def _override_deps(self) -> None:
        def _session_dep():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            clerk_user_id=self.owner,
            email="tutor@example.com",
        )
        app.dependency_overrides[get_session] = _session_dep

    def test_settings_tutor_mode_flag_defaults_false_and_honors_env(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.tutor_mode_enabled)

        with patch.dict("os.environ", {"TUTOR_MODE_ENABLED": "true"}, clear=False):
            enabled_settings = Settings(_env_file=None)
            self.assertTrue(enabled_settings.tutor_mode_enabled)

    def test_capabilities_endpoint_exposes_tutor_mode_enabled(self) -> None:
        self._override_deps()
        client = TestClient(app)

        with patch.object(settings, "tutor_mode_enabled", False):
            resp_off = client.get("/api/ai/capabilities")
        self.assertEqual(resp_off.status_code, 200)
        self.assertIs(resp_off.json()["tutor_mode_enabled"], False)

        with patch.object(settings, "tutor_mode_enabled", True):
            resp_on = client.get("/api/ai/capabilities")
        self.assertEqual(resp_on.status_code, 200)
        self.assertIs(resp_on.json()["tutor_mode_enabled"], True)

    def test_send_message_request_defaults_and_rejects_tutor_action_in_explain_mode(self) -> None:
        req = SendMessageRequest(question="What is ATP?")
        self.assertEqual(req.interaction_mode, "explain")
        self.assertEqual(req.tutor_action, "auto")

        for action in ("hint", "reveal", "new_question"):
            with self.assertRaises(ValidationError):
                SendMessageRequest(
                    question="What is ATP?",
                    interaction_mode="explain",
                    tutor_action=action,
                )

        tutor_req = SendMessageRequest(
            question="Give me a hint",
            interaction_mode="tutor",
            tutor_action="hint",
        )
        self.assertEqual(tutor_req.interaction_mode, "tutor")
        self.assertEqual(tutor_req.tutor_action, "hint")

        self._override_deps()
        client = TestClient(app)
        resp = client.post(
            f"/api/ai/conversations/{self.conv_id}/messages",
            json={
                "question": "What is ATP?",
                "interaction_mode": "explain",
                "tutor_action": "hint",
            },
        )
        self.assertEqual(resp.status_code, 422)

    def _message_count(self) -> int:
        with Session(self.engine) as session:
            return len(
                session.exec(
                    select(AIMessage).where(AIMessage.conversation_id == self.conv_id)
                ).all()
            )

    def test_tutor_mode_409_guards_persist_zero_rows_and_make_zero_llm_calls(self) -> None:
        self._override_deps()
        client = TestClient(app)

        with (
            patch("services.ai_chat._open_session", side_effect=self._open_sqlite_session),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=self._commit_sqlite),
            patch(
                "services.ai_chat.get_document_index_readiness",
                return_value=SimpleNamespace(is_ready=True, is_repairable=False),
            ),
            patch("services.ai_chat.generate_query_embedding") as mock_embed,
            patch("services.ai_service._generate_structured") as mock_service_llm,
            patch("services.llm_provider._generate_structured") as mock_provider_llm,
        ):
            # 1. Feature flag disabled -> HTTP 409 / TutorModeDisabledError
            with patch.object(settings, "tutor_mode_enabled", False):
                resp_off = client.post(
                    f"/api/ai/conversations/{self.conv_id}/messages",
                    json={
                        "question": "Quiz me on ATP",
                        "interaction_mode": "tutor",
                        "tutor_action": "auto",
                    },
                )
                self.assertEqual(resp_off.status_code, 409)
                with self.assertRaises(TutorModeDisabledError):
                    send_conversation_message(
                        conversation_id=self.conv_id,
                        clerk_user_id=self.owner,
                        question="Quiz me on ATP",
                        interaction_mode="tutor",
                    )

            # 2. Flag enabled + non-document retrieval -> HTTP 409 / TutorRetrievalModeConflictError
            with patch.object(settings, "tutor_mode_enabled", True):
                for bad_retrieval in ("web", "hybrid"):
                    resp_mode = client.post(
                        f"/api/ai/conversations/{self.conv_id}/messages",
                        json={
                            "question": "Quiz me on ATP",
                            "retrieval_mode": bad_retrieval,
                            "interaction_mode": "tutor",
                            "tutor_action": "auto",
                        },
                    )
                    self.assertEqual(resp_mode.status_code, 409)
                    with self.assertRaises(TutorRetrievalModeConflictError):
                        send_conversation_message(
                            conversation_id=self.conv_id,
                            clerk_user_id=self.owner,
                            question="Quiz me on ATP",
                            retrieval_mode=bad_retrieval,
                            interaction_mode="tutor",
                        )

                # 3. Flag enabled + disallowed action on initial turn -> HTTP 409 / TutorActionNotAllowedError
                resp_action = client.post(
                    f"/api/ai/conversations/{self.conv_id}/messages",
                    json={
                        "question": "Give me a hint",
                        "interaction_mode": "tutor",
                        "tutor_action": "hint",
                    },
                )
                self.assertEqual(resp_action.status_code, 409)
                with self.assertRaises(TutorActionNotAllowedError):
                    send_conversation_message(
                        conversation_id=self.conv_id,
                        clerk_user_id=self.owner,
                        question="Give me a hint",
                        interaction_mode="tutor",
                        tutor_action="hint",
                    )

        self.assertEqual(self._message_count(), 0)
        mock_embed.assert_not_called()
        mock_service_llm.assert_not_called()
        mock_provider_llm.assert_not_called()

    def test_aimessage_column_metadata_and_check_constraint(self) -> None:
        interaction_col = AIMessage.__table__.c.interaction_mode
        self.assertFalse(interaction_col.nullable)
        self.assertIsNotNone(interaction_col.server_default)
        self.assertIn("explain", str(interaction_col.server_default.arg))

        metadata_col = AIMessage.__table__.c.tutor_metadata
        self.assertTrue(metadata_col.nullable)

        constraint_names = {
            c.name
            for c in AIMessage.__table__.constraints
            if isinstance(c, CheckConstraint)
        }
        self.assertIn("ck_ai_messages_interaction_mode", constraint_names)

        # SQLite DDL also receives server_default 'explain' when omitted in raw SQL INSERT.
        with Session(self.engine) as session:
            msg_id = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO ai_messages "
                    "(id, conversation_id, sequence_number, role, content, retrieval_mode, status, suggested_followups, created_at) "
                    "VALUES (:id, :conv_id, 1, 'user', 'raw sql insert', 'document', 'ANSWERED', '[]', CURRENT_TIMESTAMP)"
                ),
                {"id": msg_id.hex, "conv_id": self.conv_id.hex},
            )
            session.commit()
            stored_mode = session.execute(
                text("SELECT interaction_mode FROM ai_messages WHERE id = :id"),
                {"id": msg_id.hex},
            ).scalar_one()
            self.assertEqual(stored_mode, "explain")

    def test_tutor_metadata_schema_validation_bounds(self) -> None:
        self.assertTrue(issubclass(TutorMetadataResponse, TutorMetadata))
        meta = TutorMetadata(
            stage="hint",
            hint_level=1,
            max_hints=3,
            assessment="partial",
            target_concept="  Oxidative phosphorylation  ",
            allow_hint=True,
            allow_reveal=True,
            allow_new_question=True,
        )
        self.assertEqual(meta.target_concept, "Oxidative phosphorylation")
        reconciled = TutorMetadataResponse.model_validate(meta.model_dump())
        self.assertEqual(reconciled.target_concept, "Oxidative phosphorylation")

        with self.assertRaises(ValidationError):
            TutorMetadata(
                stage="hint",
                hint_level=4,
                target_concept="ATP",
                allow_hint=False,
                allow_reveal=True,
                allow_new_question=True,
            )
        with self.assertRaises(ValidationError):
            TutorMetadata(
                stage="probe",
                hint_level=0,
                target_concept="   ",
                allow_hint=True,
                allow_reveal=True,
                allow_new_question=True,
            )

    def test_persistence_round_trip_for_explain_and_tutor_metadata(self) -> None:
        with Session(self.engine) as session:
            conv = session.get(AIConversation, self.conv_id)
            assert conv is not None
            snapshot_updated_at = conv.updated_at

        with (
            patch("services.ai_chat._open_session", side_effect=self._open_sqlite_session),
            patch("services.ai_chat.commit_and_reassert_rls", side_effect=self._commit_sqlite),
        ):
            explain_answer = _persist_conversation_turn(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                document_id=self.doc_id,
                index_generation=1,
                snapshot_updated_at=snapshot_updated_at,
                question="Explain ATP.",
                selected_text=None,
                retrieval_mode="document",
                answer_markdown="ATP is the primary cellular energy carrier.",
                citation_payloads=[],
                effective_followups=[],
                message_status="ANSWERED",
            )
            self.assertEqual(explain_answer.interaction_mode, "explain")
            self.assertIsNone(explain_answer.tutor_metadata)

            with Session(self.engine) as session:
                conv = session.get(AIConversation, self.conv_id)
                assert conv is not None
                snapshot_updated_at = conv.updated_at

            tutor_meta = TutorMetadataResponse(
                stage="probe",
                hint_level=0,
                max_hints=3,
                assessment=None,
                target_concept="ATP synthase",
                allow_hint=True,
                allow_reveal=True,
                allow_new_question=True,
            )
            tutor_answer = _persist_conversation_turn(
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                document_id=self.doc_id,
                index_generation=1,
                snapshot_updated_at=snapshot_updated_at,
                question="Quiz me on ATP synthase",
                selected_text=None,
                retrieval_mode="document",
                answer_markdown="What drives ATP synthase rotation?",
                citation_payloads=[],
                effective_followups=[],
                message_status="ANSWERED",
                interaction_mode="tutor",
                tutor_metadata=tutor_meta,
            )
            self.assertEqual(tutor_answer.interaction_mode, "tutor")
            self.assertEqual(tutor_answer.tutor_metadata, tutor_meta)

        with Session(self.engine) as session:
            stored_messages = session.exec(
                select(AIMessage)
                .where(AIMessage.conversation_id == self.conv_id)
                .order_by(AIMessage.sequence_number.asc())
            ).all()
            self.assertEqual(len(stored_messages), 4)
            self.assertEqual(stored_messages[0].interaction_mode, "explain")
            self.assertIsNone(stored_messages[0].tutor_metadata)
            self.assertEqual(stored_messages[1].interaction_mode, "explain")
            self.assertIsNone(stored_messages[1].tutor_metadata)
            self.assertEqual(stored_messages[2].interaction_mode, "tutor")
            self.assertIsNone(stored_messages[2].tutor_metadata)
            self.assertEqual(stored_messages[3].interaction_mode, "tutor")
            self.assertEqual(stored_messages[3].tutor_metadata, tutor_meta.model_dump(mode="json"))

            _conv, api_messages, _next_before = list_messages(
                session,
                conversation_id=self.conv_id,
                clerk_user_id=self.owner,
                limit=50,
                before_sequence=None,
            )
            self.assertEqual([m.interaction_mode for m in api_messages], ["explain", "explain", "tutor", "tutor"])
            self.assertIsNone(api_messages[0].tutor_metadata)
            self.assertIsNone(api_messages[1].tutor_metadata)
            self.assertIsNone(api_messages[2].tutor_metadata)
            self.assertEqual(api_messages[3].tutor_metadata, tutor_meta)


if __name__ == "__main__":
    unittest.main()
