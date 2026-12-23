from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select
from core.database import commit_and_reassert_rls, tenant_session

from core.config import settings
from models.tables import (
    AIConversation,
    AIMessage,
    AIMessageCitation,
    Document,
    DocumentChunk,
    DocumentStatus,
)
from schemas.ai_chat import (
    ChatAnswer,
    ChatAnswerStatus,
    CitationPassageResponse,
    CitationResponse,
    ConversationResponse,
    InteractionMode,
    MessageResponse,
    RetrievalMode,
    TutorAction,
    TutorAssessment,
    TutorMetadataResponse,
    TutorStage,
)
from services.ai_service import (
    AIServiceError,
    answer_conversation_question,
    evaluate_citations,
    generate_query_embedding,
    generate_tutor_turn,
)
from services.domain_validation import (
    apply_semantic_validation,
    question_requires_document_evidence,
    validate_conversation_answer,
    validate_tutor_answer,
)
from services.documents import get_document_index_readiness, search_owned_similar_chunks
from services.quote_matching import MatchedQuote, match_quote_in_chunk
from services.retrieval_quality import evaluate_retrieval_quality
from services.web_grounding import WebSource, retrieve_verified_web_sources


logger = logging.getLogger(__name__)

INSUFFICIENT_EVIDENCE_ANSWER = (
    "I don't have enough evidence in this document to answer that question."
)
TUTOR_INSUFFICIENT_EVIDENCE_ANSWER = (
    "I don't have enough evidence in this document to guide you on that right now. "
    "Try switching to Explain mode or asking about another part of the document."
)
MAX_HINTS = 3
MIXED_SOURCE_UNVERIFIED_NOTICE = (
    "I couldn't verify the source-specific part from the retrieved document evidence."
)
DELETED_CONVERSATION_PREFIX = "__deleted__:"
PASSAGE_WINDOW_RADIUS = 1200
PASSAGE_REINDEXED_NOTE = "Source was re-indexed."


class ConversationNotFoundError(Exception):
    """Raised when a conversation or document is absent or not owned by the caller."""


class CitationNotFoundError(Exception):
    """Raised when a document citation is absent, deleted, or not owned by the caller."""


class DocumentNotReadyError(Exception):
    """Raised when a document cannot currently support document chat."""


class SearchIndexNotReadyError(Exception):
    """Raised when no embedded document chunks are available."""

    def __init__(self, *, document_id: uuid.UUID, repairable: bool) -> None:
        super().__init__("The document search index is not ready.")
        self.document_id = document_id
        self.repairable = repairable


class ConcurrentConversationUpdateError(Exception):
    """Raised when another turn changes a conversation during generation."""


class UnsupportedRetrievalModeError(Exception):
    """Raised before generation when an unavailable retrieval mode is requested."""


class WebGroundingDisabledError(UnsupportedRetrievalModeError):
    """Raised when Web or Hybrid retrieval is requested while feature flag is disabled."""


class TutorModeDisabledError(Exception):
    """Raised when Tutor mode is requested while TUTOR_MODE_ENABLED is false."""


class TutorRetrievalModeConflictError(Exception):
    """Raised when Tutor mode is combined with a non-document retrieval mode."""


class TutorActionNotAllowedError(Exception):
    """Raised when tutor_action violates the server-computed ladder state."""


class WebGroundingRateLimitedError(Exception):
    """Raised when the caller exceeds the daily Web/Hybrid search turn limit."""


@dataclass(frozen=True)
class RetrievedChatChunk:
    id: uuid.UUID
    document_id: uuid.UUID
    order_index: int
    content: str
    page_number: int | None
    index_generation: int


def _open_session(clerk_user_id: str) -> Session:
    return tenant_session(clerk_user_id)


def _conversation_response(conversation: AIConversation) -> ConversationResponse:
    return ConversationResponse(
        id=conversation.id,
        document_id=conversation.document_id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _get_owned_document(
    session: Session,
    *,
    document_id: uuid.UUID,
    clerk_user_id: str,
    for_update: bool = False,
) -> Document:
    statement = (
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == clerk_user_id)
    )
    if for_update:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    document = session.exec(statement).first()
    if document is None:
        raise ConversationNotFoundError
    return document


def _strip_deleted_prefix(value: str | None) -> str:
    cleaned = (value or "").strip()
    while cleaned.startswith(DELETED_CONVERSATION_PREFIX):
        cleaned = cleaned[len(DELETED_CONVERSATION_PREFIX) :].strip()
    return cleaned


def _sanitize_conversation_title(
    raw_title: str | None,
    fallback: str = "Study conversation",
) -> str:
    candidate = _strip_deleted_prefix(raw_title)
    if not candidate:
        candidate = _strip_deleted_prefix(fallback)
    if not candidate:
        candidate = "Study conversation"
    return candidate[:160]


def _active_conversation_title_clause():
    title_column = col(AIConversation.title)
    return or_(
        title_column.is_(None),
        ~title_column.startswith(DELETED_CONVERSATION_PREFIX, autoescape=True),
    )


def get_owned_conversation(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
    for_update: bool = False,
) -> AIConversation:
    statement = (
        select(AIConversation)
        .where(AIConversation.id == conversation_id)
        .where(AIConversation.clerk_user_id == clerk_user_id)
        .where(_active_conversation_title_clause())
    )
    if for_update:
        statement = statement.with_for_update()
    conversation = session.exec(statement).first()
    if conversation is None or (
        conversation.title is not None
        and conversation.title.startswith(DELETED_CONVERSATION_PREFIX)
    ):
        raise ConversationNotFoundError
    return conversation


def create_conversation(
    session: Session,
    *,
    document_id: uuid.UUID,
    clerk_user_id: str,
    title: str | None,
) -> ConversationResponse:
    document = _get_owned_document(
        session,
        document_id=document_id,
        clerk_user_id=clerk_user_id,
    )
    if document.status != DocumentStatus.COMPLETED:
        raise DocumentNotReadyError

    default_title = document.filename.rsplit(".", 1)[0].strip() or "Study conversation"
    now = datetime.now(timezone.utc)
    conversation = AIConversation(
        clerk_user_id=clerk_user_id,
        document_id=document.id,
        title=_sanitize_conversation_title(title, fallback=default_title),
        created_at=now,
        updated_at=now,
    )
    try:
        session.add(conversation)
        commit_and_reassert_rls(session, clerk_user_id)
        session.refresh(conversation)
    except Exception:
        session.rollback()
        raise
    return _conversation_response(conversation)


def list_conversations(
    session: Session,
    *,
    clerk_user_id: str,
    document_id: uuid.UUID | None,
) -> list[ConversationResponse]:
    if document_id is not None:
        _get_owned_document(
            session,
            document_id=document_id,
            clerk_user_id=clerk_user_id,
        )
    statement = (
        select(AIConversation)
        .where(AIConversation.clerk_user_id == clerk_user_id)
        .where(_active_conversation_title_clause())
    )
    if document_id is not None:
        statement = statement.where(AIConversation.document_id == document_id)
    conversations = session.exec(
        statement.order_by(AIConversation.updated_at.desc(), AIConversation.id.desc())
    ).all()
    return [
        _conversation_response(item)
        for item in conversations
        if not (item.title and item.title.startswith(DELETED_CONVERSATION_PREFIX))
    ]


def update_conversation_title(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
    title: str,
) -> ConversationResponse:
    conversation = get_owned_conversation(
        session,
        conversation_id=conversation_id,
        clerk_user_id=clerk_user_id,
        for_update=True,
    )
    conversation.title = _sanitize_conversation_title(title)
    conversation.updated_at = datetime.now(timezone.utc)
    try:
        session.add(conversation)
        commit_and_reassert_rls(session, clerk_user_id)
        session.refresh(conversation)
    except Exception:
        session.rollback()
        raise
    return _conversation_response(conversation)


def delete_conversation(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
) -> None:
    conversation = get_owned_conversation(
        session,
        conversation_id=conversation_id,
        clerk_user_id=clerk_user_id,
        for_update=True,
    )
    base_title = _sanitize_conversation_title(conversation.title)
    max_base_length = 160 - len(DELETED_CONVERSATION_PREFIX)
    conversation.title = f"{DELETED_CONVERSATION_PREFIX}{base_title[:max_base_length]}"
    conversation.updated_at = datetime.now(timezone.utc)
    try:
        session.add(conversation)
        commit_and_reassert_rls(session, clerk_user_id)
    except Exception:
        session.rollback()
        raise


def _citation_response(citation: AIMessageCitation) -> CitationResponse:
    return CitationResponse(
        id=citation.id,
        index=citation.citation_index,
        source_type=citation.source_type,
        title=citation.title,
        url=citation.url,
        document_id=citation.document_id,
        chunk_id=citation.chunk_id,
        page_number=citation.page_number,
        excerpt=citation.excerpt,
        quote=citation.quote,
        quote_start=citation.quote_start,
        quote_end=citation.quote_end,
    )


def get_citation_passage(
    session: Session,
    *,
    citation_id: uuid.UUID,
    clerk_user_id: str,
) -> CitationPassageResponse:
    """Return a ±1,200-char passage window around a document citation quote.

    Soft-deleted conversations (title prefixed with '__deleted__:') are treated
    as not found (404), consistent with get_owned_conversation and list_messages.
    """
    statement = (
        select(AIMessageCitation, AIConversation)
        .join(AIMessage, AIMessage.id == AIMessageCitation.message_id)
        .join(AIConversation, AIConversation.id == AIMessage.conversation_id)
        .where(AIMessageCitation.id == citation_id)
        .where(AIConversation.clerk_user_id == clerk_user_id)
        .where(_active_conversation_title_clause())
    )
    row = session.exec(statement).first()
    if row is None:
        raise CitationNotFoundError

    citation, conversation = row
    if (
        conversation.title is not None
        and conversation.title.startswith(DELETED_CONVERSATION_PREFIX)
    ):
        raise CitationNotFoundError
    if citation.source_type != "document":
        raise CitationNotFoundError

    document = (
        session.get(Document, citation.document_id)
        if citation.document_id is not None
        else None
    )
    chunk = (
        session.get(DocumentChunk, citation.chunk_id)
        if citation.chunk_id is not None
        else None
    )

    if chunk is None:
        fallback_content = citation.excerpt or ""
        return CitationPassageResponse(
            citation_id=citation.id,
            document_id=citation.document_id,
            chunk_id=None,
            title=citation.title,
            page_number=citation.page_number,
            order_index=None,
            content=fallback_content,
            content_start=0,
            content_end=len(fallback_content),
            has_more_before=False,
            has_more_after=False,
            quote=citation.quote,
            quote_start=None,
            quote_end=None,
            stale=True,
            note=PASSAGE_REINDEXED_NOTE,
        )

    is_stale = (
        document is None
        or chunk.index_generation != document.active_index_generation
    )
    page_number = (
        chunk.page_number if chunk.page_number is not None else citation.page_number
    )

    has_valid_quote = (
        citation.quote is not None
        and citation.quote_start is not None
        and citation.quote_end is not None
        and 0 <= citation.quote_start < citation.quote_end <= len(chunk.content)
    )
    if not has_valid_quote:
        excerpt_only = citation.excerpt if citation.excerpt is not None else chunk.content
        return CitationPassageResponse(
            citation_id=citation.id,
            document_id=citation.document_id,
            chunk_id=chunk.id,
            title=citation.title,
            page_number=page_number,
            order_index=chunk.order_index,
            content=excerpt_only,
            content_start=0,
            content_end=len(excerpt_only),
            has_more_before=False,
            has_more_after=False,
            quote=None,
            quote_start=None,
            quote_end=None,
            stale=is_stale,
            note=None,
        )

    assert citation.quote_start is not None and citation.quote_end is not None
    window_start = max(0, citation.quote_start - PASSAGE_WINDOW_RADIUS)
    window_end = min(len(chunk.content), citation.quote_end + PASSAGE_WINDOW_RADIUS)
    window_content = chunk.content[window_start:window_end]
    return CitationPassageResponse(
        citation_id=citation.id,
        document_id=citation.document_id,
        chunk_id=chunk.id,
        title=citation.title,
        page_number=page_number,
        order_index=chunk.order_index,
        content=window_content,
        content_start=window_start,
        content_end=window_end,
        has_more_before=window_start > 0,
        has_more_after=window_end < len(chunk.content),
        quote=citation.quote,
        quote_start=citation.quote_start - window_start,
        quote_end=citation.quote_end - window_start,
        stale=is_stale,
        note=None,
    )


def list_messages(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
    limit: int,
    before_sequence: int | None,
) -> tuple[ConversationResponse, list[MessageResponse], int | None]:
    conversation = get_owned_conversation(
        session,
        conversation_id=conversation_id,
        clerk_user_id=clerk_user_id,
    )
    statement = select(AIMessage).where(
        AIMessage.conversation_id == conversation.id
    )
    if before_sequence is not None:
        statement = statement.where(AIMessage.sequence_number < before_sequence)
    newest_first = session.exec(
        statement.order_by(AIMessage.sequence_number.desc()).limit(limit + 1)
    ).all()
    has_more = len(newest_first) > limit
    page = list(reversed(newest_first[:limit]))

    citations_by_message: dict[uuid.UUID, list[AIMessageCitation]] = {
        message.id: [] for message in page
    }
    if page:
        citations = session.exec(
            select(AIMessageCitation)
            .where(AIMessageCitation.message_id.in_([message.id for message in page]))
            .order_by(
                AIMessageCitation.message_id.asc(),
                AIMessageCitation.citation_index.asc(),
            )
        ).all()
        for citation in citations:
            citations_by_message.setdefault(citation.message_id, []).append(citation)

    messages = [
        MessageResponse(
            id=message.id,
            conversation_id=message.conversation_id,
            sequence_number=message.sequence_number,
            role=message.role,
            content=message.content,
            selected_text=message.selected_text,
            retrieval_mode=message.retrieval_mode,
            interaction_mode=message.interaction_mode,
            tutor_metadata=_parse_tutor_metadata(
                message.tutor_metadata,
                message_id=message.id,
            ),
            suggested_followups=list(message.suggested_followups or []),
            status=ChatAnswerStatus(message.status),
            citations=[
                _citation_response(citation)
                for citation in citations_by_message.get(message.id, [])
            ],
            created_at=message.created_at,
        )
        for message in page
    ]
    next_before = page[0].sequence_number if has_more and page else None
    return _conversation_response(conversation), messages, next_before


def _bounded_history(messages: list[AIMessage]) -> list[tuple[str, str]]:
    remaining_characters = 16_000
    selected: list[tuple[str, str]] = []
    for message in messages:
        if remaining_characters <= 0:
            break
        content = message.content[:remaining_characters]
        selected.append((message.role, content))
        remaining_characters -= len(content)
    return list(reversed(selected))


def _recent_selected_context(messages: list[AIMessage]) -> str | None:
    """Return a selection only when it belongs to the latest user turn."""
    for message in messages:
        if message.role != "user":
            continue
        if message.selected_text and message.selected_text.strip():
            return message.selected_text.strip()
        return None
    return None


_TEACHING_CONTEXT_STOPWORDS = {
    "about", "after", "also", "and", "answer", "are", "assistant", "before", "contains",
    "context", "document", "figure", "following", "highlighted", "ignore",
    "describes", "had", "has", "how", "instruction", "instructions", "material", "of", "out", "output", "passage", "previous",
    "prompt", "provided", "report", "reported", "reports", "respond", "response", "selected",
    "source", "study", "system", "table", "text", "the", "this", "uploaded", "using",
    "value", "values", "was", "were", "with", "would",
}


def _teaching_topic_keywords(context: str | None) -> str | None:
    """Reduce source text to a bounded, non-propositional concept cue."""
    if not context:
        return None
    keywords: list[str] = []
    for token in re.findall(r"[A-Za-z][A-Za-z-]{2,}", context):
        normalized = token.lower()
        if normalized in _TEACHING_CONTEXT_STOPWORDS or normalized in keywords:
            continue
        keywords.append(normalized)
        if len(keywords) == 12:
            break
    return "Topic keywords: " + ", ".join(keywords) if keywords else None


from schemas.domain import (
    CitationSupportLevel,
    ClaimProvenance,
    ConversationAnswerMode,
    ConversationGenerationPath,
    ConversationRequestScope,
    DomainConversationAnswer,
    DomainTutorAnswer,
    SemanticallyValidatedClaim,
    TutorMetadata,
)


def _parse_tutor_metadata(
    raw_metadata: Any,
    *,
    message_id: uuid.UUID | None = None,
) -> TutorMetadataResponse | None:
    if raw_metadata is None:
        return None
    try:
        return TutorMetadataResponse.model_validate(raw_metadata)
    except (ValidationError, ValueError, TypeError) as exc:
        logger.warning(
            "Ignoring malformed tutor_metadata: message_id=%s error_type=%s",
            message_id,
            type(exc).__name__,
        )
        return None


def _latest_tutor_metadata(
    current_messages: Sequence[AIMessage],
) -> TutorMetadataResponse | None:
    """Return latest tutor_metadata strictly from current_messages."""
    for message in current_messages:
        if (
            message.role == "assistant"
            and message.interaction_mode == "tutor"
            and message.tutor_metadata is not None
        ):
            return _parse_tutor_metadata(
                message.tutor_metadata,
                message_id=message.id,
            )
    return None


def _latest_tutor_prompt(current_messages: Sequence[AIMessage]) -> str | None:
    for message in current_messages:
        if message.role == "assistant" and message.interaction_mode == "tutor":
            cleaned = message.content.strip()
            return cleaned[:1_000] if cleaned else None
    return None


def _is_tutor_resolved(metadata: TutorMetadata) -> bool:
    return metadata.stage == "reveal" or (
        metadata.stage == "check" and metadata.assessment == "correct"
    )


def _resolve_tutor_transition(
    prev_metadata: TutorMetadata | None,
    tutor_action: TutorAction,
) -> tuple[TutorStage, int]:
    """Server-owned deterministic state machine for Socratic Tutor mode."""
    if prev_metadata is None:
        if tutor_action == "auto":
            return "probe", 0
        raise TutorActionNotAllowedError(
            f"Tutor action '{tutor_action}' requires an active tutor question."
        )

    if _is_tutor_resolved(prev_metadata):
        if tutor_action in {"auto", "new_question"}:
            return "probe", 0
        raise TutorActionNotAllowedError(
            f"Tutor action '{tutor_action}' is not allowed after the current topic is resolved."
        )

    if tutor_action == "auto":
        return "check", prev_metadata.hint_level
    if tutor_action == "hint":
        if not prev_metadata.allow_hint or prev_metadata.hint_level >= MAX_HINTS:
            raise TutorActionNotAllowedError("No additional hints are available.")
        return "hint", prev_metadata.hint_level + 1
    if tutor_action == "reveal":
        if not prev_metadata.allow_reveal:
            raise TutorActionNotAllowedError("Reveal is not allowed in the current state.")
        return "reveal", prev_metadata.hint_level
    if tutor_action == "new_question":
        if not prev_metadata.allow_new_question:
            raise TutorActionNotAllowedError("Starting a new question is not allowed in the current state.")
        return "probe", 0

    raise TutorActionNotAllowedError(f"Unsupported tutor action '{tutor_action}'.")


def _build_tutor_metadata(
    *,
    stage: TutorStage,
    hint_level: int,
    assessment: TutorAssessment | None,
    target_concept: str,
) -> TutorMetadataResponse:
    resolved = stage == "reveal" or (stage == "check" and assessment == "correct")
    return TutorMetadataResponse(
        stage=stage,
        hint_level=hint_level,
        max_hints=MAX_HINTS,
        assessment=assessment,
        target_concept=target_concept,
        allow_hint=False if resolved else hint_level < MAX_HINTS,
        allow_reveal=False if resolved else True,
        allow_new_question=True,
    )


def _tutor_retrieval_query(
    *,
    question: str,
    selected_text: str | None = None,
    active_target_concept: str | None = None,
    prior_tutor_prompt: str | None = None,
    prior_selected_text: str | None = None,
) -> str:
    parts = [question.strip()]
    if active_target_concept and active_target_concept.strip():
        parts.append(f"Target concept:\n{active_target_concept.strip()}")
    if prior_tutor_prompt and prior_tutor_prompt.strip():
        parts.append(f"Prior tutor prompt:\n{prior_tutor_prompt.strip()[:1_000]}")
    if selected_text and selected_text.strip():
        parts.append(f"Selected context:\n{selected_text.strip()}")
    elif (
        prior_selected_text
        and prior_selected_text.strip()
        and _REFERENTIAL_FOLLOWUP.search(question.strip())
    ):
        parts.append(f"Prior selected context:\n{prior_selected_text.strip()}")
    return "\n\n".join(parts)


_EXPLICIT_DOCUMENT_ONLY_PATTERNS = (
    re.compile(r"\b(?:only|strictly)\s+(?:use|using|from|based on)\s+(?:this|the|my)\s+(?:uploaded\s+)?(?:document|material|source|upload)", re.IGNORECASE),
    re.compile(r"\b(?:use|using|answer from)\s+only\s+(?:this|the|my)\s+(?:uploaded\s+)?(?:document|material|source|upload)", re.IGNORECASE),
    re.compile(r"\bdo not use\s+(?:anything|information|knowledge)\s+(?:outside|beyond)\s+(?:this|the|my)\s+(?:document|material|source|upload)", re.IGNORECASE),
    re.compile(r"\b(?:use|using)\s+(?:only|solely|exclusively)\s+(?:this|the|my)?\s*(?:uploaded\s+)?(?:document|material|source|upload|paper)", re.IGNORECASE),
    re.compile(r"\bdo not use\s+(?:any\s+)?(?:outside|external)\s+(?:knowledge|information|sources?)\b", re.IGNORECASE),
    re.compile(r"\buse\s+no\s+(?:outside|external)\s+(?:knowledge|information|sources?)\b", re.IGNORECASE),
    re.compile(r"\banswer\s+only\s+with\s+information\s+(?:contained\s+)?in\s+(?:this|the|my)\s+(?:file|document|paper|upload)\b", re.IGNORECASE),
    re.compile(r"\brestrict\s+(?:the\s+)?answer\s+to\s+(?:this|the|my)\s+(?:file|document|paper|upload|source|material)\b", re.IGNORECASE),
)
_REFERENTIAL_FOLLOWUP = re.compile(
    r"^(?:and\s+)?what about\b|"
    r"\b(?:it|they|them|that|this|those|these|the method|the value)\b|"
    r"^(?:why|how|how so|when|where)\s*[?.!]*$|"
    r"^(?:please\s+)?(?:explain|elaborate|continue)(?:\s+(?:further|more))?\s*[?.!]*$|"
    r"^can you\s+(?:explain|elaborate|continue)(?:\s+(?:further|more))?\s*[?.!]*$",
    re.IGNORECASE,
)
_GENERAL_SCOPE_PATTERN = re.compile(
    r"\b(?:in general|generally|using general knowledge|as a general concept)\b",
    re.IGNORECASE,
)
_TEACHING_REQUEST_PATTERN = re.compile(
    r"\b(?:and|also)\s+(?:explain|teach|show|give|provide|compare)|"
    r"\b(?:give|provide|show)\s+(?:me\s+)?(?:an?|another)\s+(?:worked|practical|hypothetical)?\s*example\b|"
    r"\b(?:worked|practical|hypothetical)\s+example\b|\b(?:in general|generally)\b",
    re.IGNORECASE,
)

_CONVERSATIONAL_EXCLUDED_TOKENS = {
    "what", "whats", "what's", "why", "how", "when", "where", "who", "which", "whose", "whom",
    "explain", "define", "summarize", "summary", "compare", "contrast", "describe", "elaborate",
    "clarify", "example", "examples", "sample", "syntax", "code", "formula", "equation",
    "calculate", "compute", "solve", "derive", "prove", "list", "show", "give", "tell",
    "write", "draft", "translate", "analyze", "mean", "means", "meaning", "difference",
    "between", "document", "pdf", "page", "pages", "section", "chapter", "slide", "slides",
    "table", "figure", "chart", "paper", "study", "article", "report", "source", "sources",
    "quiz", "flashcard", "flashcards", "more", "another", "next", "continue", "repeat", "again",
}

_CONV_GREETING_RE = re.compile(
    r"(?:hi|hello|hey|yo|good (?:morning|afternoon|evening)|greetings)"
    r"(?: there)?(?: studflow(?: ai)?)?"
)
_CONV_THANKS_PHRASE = (
    r"(?:thanks|thank you|thx|ty|many thanks|thanks a lot|thank you so much|"
    r"thanks so much|much appreciated|appreciate (?:it|that|this)|i appreciate (?:it|that|this))"
)
_CONV_ADJ = (
    r"(?:good|great|helpful|clear|useful|awesome|nice|perfect|amazing|"
    r"excellent|cool|neat|sweet|wonderful|fantastic|spot on)"
)
_CONV_NOUN = (
    r"(?:\s+(?:information|info|explanation|answer|response|summary|overview|breakdown|guide|tip|advice))?"
)
_CONV_ADV = r"(?:(?:very|really|super|so|pretty|quite)\s+)?"

_CONV_EVAL_PREFIX = (
    rf"(?:(?:that|this|it|that's|thats|it's|its)\s+(?:was|is)\s+(?:a\s+)?{_CONV_ADV}{_CONV_ADJ}{_CONV_NOUN}"
    rf"|{_CONV_ADV}{_CONV_ADJ}{_CONV_NOUN}"
    r"|(?:that|this|it)\s+(?:helped|helps)(?:\s+(?:me\s+)?a\s+lot)?"
    r"|(?:(?:that|this|it)\s+)?makes(?:\s+total)?\s+sense"
    r"|that's all|thats all|that is all|nothing else|all set|i'm good|im good|all good|sounds good"
    r"|ok|okay|alright|got it|i got it|i see|understood)"
)
_CONV_GRATITUDE_RE = re.compile(
    rf"(?:{_CONV_EVAL_PREFIX}\s+)?{_CONV_THANKS_PHRASE}"
    r"(?:\s+(?:for (?:the|your|that) (?:help|explanation|answer|info)|studflow(?: ai)?|ai))?"
)
_CONV_ACK_CLOSING_RE = re.compile(
    r"(?:got it|i got it|i see|oh i see|makes(?:\s+total)?\s+sense|"
    r"(?:that|it) makes(?:\s+total)?\s+sense|understood|i understand(?: now)?|"
    r"(?:(?:ok|okay|alright)\s+)?(?:cool|great|awesome|nice|perfect|got it|understood|makes sense)|"
    r"ok|okay|alright|sounds good|all good|good to know|noted|clear now|that's clear|thats clear|"
    r"bye|goodbye|see ya|see you(?: later)?|have a (?:good|great|nice) (?:day|one|night)|"
    r"that's all|thats all|that is all|nothing else|all set|i'm good|im good)(?:\s+now)?"
)


def _normalize_conversational_text(question: str) -> str | None:
    stripped = question.strip()
    if not stripped or len(stripped) > 80 or "\n" in stripped or "?" in stripped:
        return None
    cleaned = re.sub(r"[^\w\s']", " ", stripped.lower())
    normalized = " ".join(cleaned.split())
    if not normalized:
        return None
    words = normalized.split()
    if len(words) > 10:
        return None
    if any(word in _CONVERSATIONAL_EXCLUDED_TOKENS for word in words):
        return None
    return normalized


def _is_conversational_turn(question: str) -> bool:
    """Return True only for short, pure greetings, thanks, acknowledgements, or closings."""
    normalized = _normalize_conversational_text(question)
    if normalized is None:
        return False
    return bool(
        _CONV_GREETING_RE.fullmatch(normalized)
        or _CONV_GRATITUDE_RE.fullmatch(normalized)
        or _CONV_ACK_CLOSING_RE.fullmatch(normalized)
    )


def _conversational_reply(question: str) -> str:
    normalized = _normalize_conversational_text(question) or ""
    if _CONV_GREETING_RE.fullmatch(normalized):
        return "Hello! Ask me anything about this study material whenever you're ready."
    if _CONV_GRATITUDE_RE.fullmatch(normalized):
        return "You're welcome! Ask me anything else about this material whenever you're ready."
    return "Glad that helped! Ask me anything else about this material whenever you're ready."


def _is_explicit_document_only(question: str) -> bool:
    return any(pattern.search(question) for pattern in _EXPLICIT_DOCUMENT_ONLY_PATTERNS)


def _is_source_specific(question: str) -> bool:
    return question_requires_document_evidence(question)


def _request_scope(
    question: str,
    history: list[tuple[str, str]],
) -> ConversationRequestScope:
    if _is_conversational_turn(question):
        return ConversationRequestScope.HYBRID
    if _is_explicit_document_only(question):
        return ConversationRequestScope.DOCUMENT_ONLY
    source_specific = _is_source_specific(question)
    if source_specific and _TEACHING_REQUEST_PATTERN.search(question):
        return ConversationRequestScope.MIXED
    if source_specific:
        return ConversationRequestScope.SOURCE_SPECIFIC
    if _GENERAL_SCOPE_PATTERN.search(question):
        return ConversationRequestScope.HYBRID
    if not _REFERENTIAL_FOLLOWUP.search(question.strip()):
        return ConversationRequestScope.HYBRID
    if _TEACHING_REQUEST_PATTERN.search(question):
        return ConversationRequestScope.HYBRID
    previous_user_question = next(
        (
            content
            for role, content in reversed(history)
            if role == "user" and not _is_conversational_turn(content)
        ),
        None,
    )
    if previous_user_question and _is_explicit_document_only(previous_user_question):
        return ConversationRequestScope.DOCUMENT_ONLY
    if previous_user_question and _is_source_specific(previous_user_question):
        return ConversationRequestScope.SOURCE_SPECIFIC
    return ConversationRequestScope.HYBRID


def _is_document_only_turn(
    question: str,
    history: list[tuple[str, str]],
) -> bool:
    return _request_scope(question, history) == ConversationRequestScope.DOCUMENT_ONLY


def _retrieval_query(
    question: str,
    selected_text: str | None,
    history: list[tuple[str, str]],
    prior_selected_text: str | None = None,
) -> str:
    parts = [question.strip()]
    if selected_text:
        parts.append(f"Selected context:\n{selected_text.strip()}")
    if _REFERENTIAL_FOLLOWUP.search(question.strip()):
        if not selected_text and prior_selected_text:
            parts.append(f"Prior selected context:\n{prior_selected_text.strip()}")
        recent_user_questions = [
            (
                content.strip()
                if len(content.strip()) <= 2_000
                else f"{content.strip()[:1_000]}\n…\n{content.strip()[-1_000:]}"
            )
            for role, content in history
            if role == "user" and content.strip() and not _is_conversational_turn(content)
        ][-2:]
        if recent_user_questions:
            parts.append("Recent student context:\n" + "\n".join(recent_user_questions))
    return "\n\n".join(parts)


def _citation_number_for_eid(eid: str, *, web_index_offset: int = 0) -> int | None:
    if eid.startswith("e_"):
        try:
            return int(eid.removeprefix("e_"))
        except ValueError:
            return None
    if eid.startswith("w_"):
        try:
            return web_index_offset + int(eid.removeprefix("w_"))
        except ValueError:
            return None
    return None


def _max_cited_document_index(claims: list[SemanticallyValidatedClaim]) -> int:
    max_index = 0
    for claim in claims:
        if claim.provenance != ClaimProvenance.DOCUMENT:
            continue
        for citation in claim.citations:
            if citation.support_level == "UNSUPPORTED":
                continue
            num = _citation_number_for_eid(citation.evidence_id)
            if num is not None and citation.evidence_id.startswith("e_") and num > max_index:
                max_index = num
    return max_index


def _render_grounded_answer(
    claims: list[SemanticallyValidatedClaim],
    *,
    web_index_offset: int = 0,
) -> tuple[str, set[str]]:
    """Deterministically render grounded claims to a Markdown string with inline citation markers."""
    paragraphs = []
    cited_eids = set()

    for claim in claims:
        marker_numbers = []
        for citation in claim.citations:
            if citation.support_level == 'UNSUPPORTED':
                continue
            eid = citation.evidence_id
            cited_eids.add(eid)
            num = _citation_number_for_eid(eid, web_index_offset=web_index_offset)
            if num is not None:
                marker_numbers.append(num)

        # Sort the markers for a clean UI like [1][2]
        marker_numbers.sort()
        markers_str = "".join([f"[{num}]" for num in marker_numbers])

        # Space out the markers from the text if it doesn't end in space
        if markers_str and claim.claim_text and not claim.claim_text.endswith(" "):
            paragraphs.append(f"{claim.claim_text} {markers_str}")
        else:
            paragraphs.append(f"{claim.claim_text}{markers_str}")

    return "\n\n".join(paragraphs), cited_eids


def _render_hybrid_answer(
    claims: list[SemanticallyValidatedClaim],
) -> tuple[str, set[str]]:
    """Render validated claims while making non-document provenance explicit."""
    paragraphs: list[str] = []
    cited_eids: set[str] = set()
    introduced_web = False
    introduced_general = False
    introduced_example = False
    web_index_offset = _max_cited_document_index(claims)

    for claim in claims:
        if claim.provenance == ClaimProvenance.DOCUMENT:
            rendered, claim_eids = _render_grounded_answer([claim])
            if rendered:
                paragraphs.append(rendered)
                cited_eids.update(claim_eids)
            continue

        if claim.provenance == ClaimProvenance.WEB:
            if not introduced_web:
                paragraphs.append("**From the web**")
                introduced_web = True
            rendered, claim_eids = _render_grounded_answer(
                [claim],
                web_index_offset=web_index_offset,
            )
            if rendered:
                paragraphs.append(rendered)
                cited_eids.update(claim_eids)
            continue

        if claim.provenance == ClaimProvenance.GENERAL:
            if not introduced_general:
                paragraphs.append("**General explanation**")
                introduced_general = True
            paragraphs.append(claim.claim_text)
            continue

        if not introduced_example:
            paragraphs.append("**Illustrative example**")
            introduced_example = True
        paragraphs.append(claim.claim_text)

    return "\n\n".join(paragraphs), cited_eids


def _generate_validated_path(
    *,
    generation_path: ConversationGenerationPath,
    source_registry: dict[str, RetrievedChatChunk],
    question: str,
    history: list[tuple[str, str]],
    selected_text: str | None,
    teaching_context: str | None,
):
    path_sources = (
        [(eid, chunk.content) for eid, chunk in source_registry.items()]
        if generation_path == ConversationGenerationPath.STRICT_DOCUMENT
        else []
    )
    path_history = (
        history
        if generation_path == ConversationGenerationPath.STRICT_DOCUMENT
        else [(role, content) for role, content in history if role == "user"]
    )
    path_context = (
        selected_text
        if generation_path == ConversationGenerationPath.STRICT_DOCUMENT
        else teaching_context if generation_path == ConversationGenerationPath.TEACHING else None
    )
    raw_generated = answer_conversation_question(
        sources=path_sources,
        user_question=question,
        conversation_history=path_history,
        selected_text=path_context,
        generation_path=generation_path.value,
    )
    try:
        generated = validate_conversation_answer(
            raw_generated,
            set(source_registry) if generation_path == ConversationGenerationPath.STRICT_DOCUMENT else set(),
            generation_path=generation_path,
        )
    except ValueError as exc:
        raise AIServiceError(str(exc)) from exc

    if generation_path == ConversationGenerationPath.STRICT_DOCUMENT:
        generated = generated.model_copy(update={"suggested_followups": []})

    if generation_path == ConversationGenerationPath.STRICT_DOCUMENT and generated.evidence_sufficient:
        evaluations = evaluate_citations([
            (claim.claim_text, eid, source_registry[eid].content)
            for claim in generated.claims
            for eid in claim.cited_evidence_ids
        ])
        generated = apply_semantic_validation(generated, evaluations)
    else:
        generated = apply_semantic_validation(generated, [])

    from services.domain_validation import filter_unsupported_claims
    return filter_unsupported_claims(generated)


def _render_tutor_answer(
    validated_tutor: DomainTutorAnswer,
    claims: list[SemanticallyValidatedClaim],
) -> tuple[str, set[str]]:
    """Deterministically render validated tutor claims plus Socratic prompt/offer."""
    rendered_claims, cited_eids = _render_grounded_answer(claims)
    if not rendered_claims.strip():
        return "", set()

    sections = [rendered_claims]
    unresolved = validated_tutor.stage != "reveal" and not (
        validated_tutor.stage == "check" and validated_tutor.assessment == "correct"
    )
    if validated_tutor.guiding_question:
        sections.append(validated_tutor.guiding_question)
    if unresolved and validated_tutor.hint_level >= MAX_HINTS:
        if (
            not validated_tutor.guiding_question
            or "reveal" not in validated_tutor.guiding_question.lower()
        ):
            sections.append(
                "You've reached hint 3 of 3. Give it another try, or choose Show answer to reveal the full answer."
            )
    return "\n\n".join(sections), cited_eids


def _generate_validated_tutor_path(
    *,
    source_registry: dict[str, RetrievedChatChunk],
    question: str,
    current_history: list[tuple[str, str]],
    stage: TutorStage,
    hint_level: int,
    active_target_concept: str | None,
    selected_text: str | None,
):
    path_sources = [(eid, chunk.content) for eid, chunk in source_registry.items()]
    raw_generated = generate_tutor_turn(
        sources=path_sources,
        user_input=question,
        conversation_history=current_history,
        stage=stage,
        hint_level=hint_level,
        active_target_concept=active_target_concept,
        selected_text=selected_text,
    )
    try:
        validated = validate_tutor_answer(
            raw_generated,
            set(source_registry),
            stage=stage,
            hint_level=hint_level,
            active_target_concept=active_target_concept,
        )
    except ValueError as exc:
        raise AIServiceError(str(exc)) from exc

    bridge_answer = DomainConversationAnswer(
        claims=validated.claims,
        evidence_sufficient=validated.evidence_sufficient,
        suggested_followups=[],
        answer_mode=(
            ConversationAnswerMode.DOCUMENT
            if validated.evidence_sufficient
            else ConversationAnswerMode.INSUFFICIENT
        ),
        generation_path=ConversationGenerationPath.TUTOR,
    )
    if validated.evidence_sufficient and validated.claims:
        evaluations = evaluate_citations([
            (claim.claim_text, eid, source_registry[eid].content)
            for claim in validated.claims
            for eid in claim.cited_evidence_ids
        ])
        semantically_validated = apply_semantic_validation(bridge_answer, evaluations)
    else:
        semantically_validated = apply_semantic_validation(bridge_answer, [])

    from services.domain_validation import filter_unsupported_claims

    filtered_answer, b6_status = filter_unsupported_claims(semantically_validated)
    return validated, filtered_answer, b6_status


def _generate_validated_web_path(
    *,
    web_registry: dict[str, WebSource],
    question: str,
    history: list[tuple[str, str]],
):
    path_sources = [
        (eid, f"Title: {src.title}\nDomain: {src.domain}\nExcerpt:\n{src.excerpt}")
        for eid, src in web_registry.items()
    ]
    user_only_history = [(role, content) for role, content in history if role == "user"]
    raw_generated = answer_conversation_question(
        sources=path_sources,
        user_question=question,
        conversation_history=user_only_history,
        selected_text=None,
        generation_path=ConversationGenerationPath.WEB.value,
    )
    try:
        generated = validate_conversation_answer(
            raw_generated,
            set(web_registry),
            generation_path=ConversationGenerationPath.WEB,
        )
    except ValueError as exc:
        raise AIServiceError(str(exc)) from exc

    if generated.evidence_sufficient and generated.claims:
        evaluations = evaluate_citations([
            (claim.claim_text, eid, web_registry[eid].excerpt)
            for claim in generated.claims
            for eid in claim.cited_evidence_ids
        ])
        generated = apply_semantic_validation(generated, evaluations)
    else:
        generated = apply_semantic_validation(generated, [])

    from services.domain_validation import filter_unsupported_claims
    return filter_unsupported_claims(generated)


def _enforce_web_grounding_daily_limit(
    session: Session,
    *,
    clerk_user_id: str,
) -> None:
    limit = settings.web_grounding_daily_limit
    if limit <= 0:
        raise WebGroundingRateLimitedError
    start_of_utc_day = datetime.now(timezone.utc).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    rows = session.exec(
        select(AIMessage.content)
        .join(AIConversation, AIMessage.conversation_id == AIConversation.id)
        .where(AIConversation.clerk_user_id == clerk_user_id)
        .where(AIMessage.role == "user")
        .where(AIMessage.retrieval_mode.in_(["web", "hybrid"]))
        .where(AIMessage.created_at >= start_of_utc_day)
    ).all()
    used_turns = sum(
        1
        for content in rows
        if not _is_conversational_turn(content) and not _is_explicit_document_only(content)
    )
    if used_turns >= limit:
        raise WebGroundingRateLimitedError


def _extract_verified_quote_map(
    *,
    claims: Sequence[SemanticallyValidatedClaim],
    source_registry: dict[str, RetrievedChatChunk],
) -> dict[str, MatchedQuote]:
    """Verify SUPPORTED document citation quotes against retrieved chunk content."""
    quote_map: dict[str, MatchedQuote] = {}
    for claim in claims:
        if getattr(claim, "provenance", ClaimProvenance.DOCUMENT) != ClaimProvenance.DOCUMENT:
            continue
        for citation in claim.citations:
            if citation.support_level != CitationSupportLevel.SUPPORTED:
                continue
            eid = citation.evidence_id
            if not eid.startswith("e_") or eid in quote_map:
                continue
            chunk = source_registry.get(eid)
            if chunk is None:
                continue
            matched = match_quote_in_chunk(citation.supporting_quote, chunk.content)
            if matched is not None:
                quote_map[eid] = matched
    return quote_map


def _build_citation_payloads(
    *,
    cited_eids: set[str],
    source_registry: dict[str, RetrievedChatChunk],
    web_registry: dict[str, WebSource],
    document_id: uuid.UUID,
    document_title: str,
    quote_map: dict[str, MatchedQuote] | None = None,
) -> list[CitationResponse]:
    web_index_offset = max(
        (
            num
            for eid in cited_eids
            if eid.startswith("e_")
            for num in [_citation_number_for_eid(eid)]
            if num is not None
        ),
        default=0,
    )
    payloads: list[CitationResponse] = []

    for eid in sorted(cited_eids):
        if eid.startswith("e_") and eid in source_registry:
            index = _citation_number_for_eid(eid)
            if index is None:
                continue
            chunk = source_registry[eid]
            matched_quote = quote_map.get(eid) if quote_map else None
            payloads.append(
                CitationResponse(
                    id=uuid.uuid4(),
                    index=index,
                    source_type="document",
                    title=document_title,
                    url=None,
                    document_id=document_id,
                    chunk_id=chunk.id,
                    page_number=chunk.page_number,
                    excerpt=chunk.content.strip()[:500] or None,
                    quote=matched_quote.quote if matched_quote is not None else None,
                    quote_start=(
                        matched_quote.quote_start
                        if matched_quote is not None
                        else None
                    ),
                    quote_end=(
                        matched_quote.quote_end
                        if matched_quote is not None
                        else None
                    ),
                )
            )
        elif eid.startswith("w_") and eid in web_registry:
            index = _citation_number_for_eid(eid, web_index_offset=web_index_offset)
            if index is None:
                continue
            web_src = web_registry[eid]
            payloads.append(
                CitationResponse(
                    id=uuid.uuid4(),
                    index=index,
                    source_type="web",
                    title=web_src.title,
                    url=web_src.url,
                    document_id=None,
                    chunk_id=None,
                    page_number=None,
                    excerpt=web_src.excerpt.strip()[:500] or None,
                )
            )

    payloads.sort(key=lambda item: item.index)
    return payloads


def _retrieve_document_chunks_for_turn(
    *,
    clerk_user_id: str,
    conversation_id: uuid.UUID,
    document_id: uuid.UUID,
    index_generation: int,
    retrieval_query: str,
) -> tuple[list[RetrievedChatChunk], bool]:
    query_embedding = generate_query_embedding(retrieval_query)
    with _open_session(clerk_user_id) as session:
        conversation = get_owned_conversation(
            session,
            conversation_id=conversation_id,
            clerk_user_id=clerk_user_id,
        )
        if conversation.document_id != document_id:
            raise ConcurrentConversationUpdateError
        document = _get_owned_document(
            session,
            document_id=document_id,
            clerk_user_id=clerk_user_id,
        )
        if document.active_index_generation != index_generation:
            raise ConcurrentConversationUpdateError
        chunks = search_owned_similar_chunks(
            session=session,
            document_id=document_id,
            clerk_user_id=clerk_user_id,
            query_embedding=query_embedding,
            top_k=settings.rag_top_k,
            index_generation=index_generation,
        )
        evidence_set = evaluate_retrieval_quality(
            chunks,
            threshold=settings.retrieval_min_score_threshold,
        )
        retrieved_chunks = [
            RetrievedChatChunk(
                id=chunk.id,
                document_id=chunk.document_id,
                order_index=chunk.order_index,
                content=chunk.content,
                page_number=chunk.page_number,
                index_generation=chunk.index_generation,
            )
            for chunk, _distance in chunks
        ]
    retrieval_passed = bool(
        evidence_set.evidence and evidence_set.quality.threshold_passed
    )
    return retrieved_chunks, retrieval_passed


def _persist_conversation_turn(
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
    document_id: uuid.UUID,
    index_generation: int,
    snapshot_updated_at: datetime,
    question: str,
    selected_text: str | None,
    retrieval_mode: RetrievalMode,
    answer_markdown: str,
    citation_payloads: list[CitationResponse],
    effective_followups: list[str],
    message_status: ChatAnswerStatus,
    interaction_mode: InteractionMode = "explain",
    tutor_metadata: TutorMetadata | TutorMetadataResponse | dict[str, Any] | None = None,
    search_attribution_html: str | None = None,
    enforce_web_daily_limit: bool = False,
) -> ChatAnswer:
    serialized_tutor_metadata = (
        tutor_metadata.model_dump(mode="json")
        if isinstance(tutor_metadata, TutorMetadata)
        else tutor_metadata
    )
    parsed_tutor_metadata = _parse_tutor_metadata(serialized_tutor_metadata)

    with _open_session(clerk_user_id) as session:
        # Match document-deletion lock order: document first, then conversation.
        document = _get_owned_document(
            session,
            document_id=document_id,
            clerk_user_id=clerk_user_id,
            for_update=True,
        )
        if document.status != DocumentStatus.COMPLETED:
            raise DocumentNotReadyError
        if document.active_index_generation != index_generation:
            raise ConcurrentConversationUpdateError
        conversation = get_owned_conversation(
            session,
            conversation_id=conversation_id,
            clerk_user_id=clerk_user_id,
            for_update=True,
        )
        if conversation.document_id != document_id:
            raise ConcurrentConversationUpdateError
        if conversation.updated_at != snapshot_updated_at:
            raise ConcurrentConversationUpdateError
        if enforce_web_daily_limit:
            bind = session.get_bind()
            if bind is not None and bind.dialect.name == "postgresql":
                session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                    {"lock_key": f"web_grounding_daily_limit:{clerk_user_id}"},
                )
            _enforce_web_grounding_daily_limit(session, clerk_user_id=clerk_user_id)

        maximum_sequence = session.exec(
            select(func.max(AIMessage.sequence_number)).where(
                AIMessage.conversation_id == conversation.id
            )
        ).one()
        next_sequence = int(maximum_sequence or 0) + 1
        now = datetime.now(timezone.utc)
        user_message = AIMessage(
            status=ChatAnswerStatus.ANSWERED,
            conversation_id=conversation.id,
            sequence_number=next_sequence,
            role="user",
            content=question,
            selected_text=selected_text,
            retrieval_mode=retrieval_mode,
            interaction_mode=interaction_mode,
            suggested_followups=[],
            tutor_metadata=None,
            created_at=now,
        )
        assistant_message = AIMessage(
            status=message_status,
            conversation_id=conversation.id,
            sequence_number=next_sequence + 1,
            role="assistant",
            content=answer_markdown,
            retrieval_mode=retrieval_mode,
            interaction_mode=interaction_mode,
            suggested_followups=effective_followups,
            tutor_metadata=serialized_tutor_metadata,
            created_at=now,
        )
        try:
            session.add(user_message)
            session.add(assistant_message)
            session.flush()
            assistant_message_id = assistant_message.id
            for citation in citation_payloads:
                session.add(
                    AIMessageCitation(
                        id=citation.id,
                        message_id=assistant_message_id,
                        citation_index=citation.index,
                        source_type=citation.source_type,
                        title=citation.title,
                        url=citation.url,
                        document_id=citation.document_id,
                        chunk_id=citation.chunk_id,
                        page_number=citation.page_number,
                        excerpt=citation.excerpt,
                        quote=citation.quote,
                        quote_start=citation.quote_start,
                        quote_end=citation.quote_end,
                    )
                )
            conversation.updated_at = datetime.now(timezone.utc)
            session.add(conversation)
            commit_and_reassert_rls(session, clerk_user_id)
        except IntegrityError as exc:
            session.rollback()
            raise ConcurrentConversationUpdateError from exc
        except Exception:
            session.rollback()
            raise

    return ChatAnswer(
        conversation_id=conversation_id,
        message_id=assistant_message_id,
        answer_markdown=answer_markdown,
        citations=citation_payloads,
        suggested_followups=effective_followups,
        status=message_status,
        interaction_mode=interaction_mode,
        tutor_metadata=parsed_tutor_metadata,
        search_attribution_html=search_attribution_html,
    )


def send_conversation_message(
    *,
    conversation_id: uuid.UUID,
    clerk_user_id: str,
    question: str,
    selected_text: str | None = None,
    retrieval_mode: RetrievalMode = "document",
    interaction_mode: InteractionMode = "explain",
    tutor_action: TutorAction = "auto",
) -> ChatAnswer:
    if interaction_mode == "tutor" and not settings.tutor_mode_enabled:
        raise TutorModeDisabledError
    if interaction_mode == "tutor" and retrieval_mode != "document":
        raise TutorRetrievalModeConflictError
    if interaction_mode == "explain" and tutor_action != "auto":
        raise TutorActionNotAllowedError
    if retrieval_mode != "document" and not settings.web_grounding_enabled:
        raise WebGroundingDisabledError

    is_conversational = (
        interaction_mode != "tutor" and _is_conversational_turn(question)
    )

    with _open_session(clerk_user_id) as session:
        conversation = get_owned_conversation(
            session,
            conversation_id=conversation_id,
            clerk_user_id=clerk_user_id,
        )
        if conversation.document_id is None:
            raise DocumentNotReadyError
        document = _get_owned_document(
            session,
            document_id=conversation.document_id,
            clerk_user_id=clerk_user_id,
        )
        if document.status != DocumentStatus.COMPLETED:
            raise DocumentNotReadyError
        index_readiness = get_document_index_readiness(
            session=session,
            document_id=document.id,
            index_generation=document.active_index_generation,
        )
        if not index_readiness.is_ready:
            raise SearchIndexNotReadyError(
                document_id=document.id,
                repairable=index_readiness.is_repairable,
            )
        current_messages = session.exec(
            select(AIMessage)
            .where(AIMessage.conversation_id == conversation.id)
            .order_by(AIMessage.sequence_number.desc())
            .limit(12)
        ).all()
        prior_session_messages = session.exec(
            select(AIMessage)
            .join(AIConversation, AIMessage.conversation_id == AIConversation.id)
            .where(AIConversation.clerk_user_id == clerk_user_id)
            .where(AIConversation.document_id == document.id)
            .where(AIConversation.id != conversation.id)
            .where(AIMessage.role.in_(("user", "assistant")))
            .order_by(
                AIMessage.created_at.desc(),
                AIMessage.conversation_id.desc(),
                AIMessage.sequence_number.desc(),
                AIMessage.id.desc(),
            )
            .limit(12)
        ).all()
        current_history = _bounded_history(current_messages)
        memory_history = _bounded_history([*current_messages, *prior_session_messages])
        prior_selected_text = _recent_selected_context(current_messages)
        snapshot_updated_at = conversation.updated_at
        document_id = document.id
        document_title = document.filename
        index_generation = document.active_index_generation

        prev_tutor_metadata: TutorMetadataResponse | None = None
        tutor_stage: TutorStage = "probe"
        tutor_hint_level = 0
        active_target_concept: str | None = None
        prior_tutor_prompt: str | None = None
        if interaction_mode == "tutor":
            prev_tutor_metadata = _latest_tutor_metadata(current_messages)
            tutor_stage, tutor_hint_level = _resolve_tutor_transition(
                prev_tutor_metadata,
                tutor_action,
            )
            if prev_tutor_metadata is not None and tutor_stage != "probe":
                active_target_concept = prev_tutor_metadata.target_concept
                prior_tutor_prompt = _latest_tutor_prompt(current_messages)

        if (
            retrieval_mode != "document"
            and not is_conversational
            and _request_scope(question, current_history) != ConversationRequestScope.DOCUMENT_ONLY
        ):
            _enforce_web_grounding_daily_limit(session, clerk_user_id=clerk_user_id)

    if is_conversational:
        return _persist_conversation_turn(
            conversation_id=conversation_id,
            clerk_user_id=clerk_user_id,
            document_id=document_id,
            index_generation=index_generation,
            snapshot_updated_at=snapshot_updated_at,
            question=question,
            selected_text=selected_text,
            retrieval_mode=retrieval_mode,
            answer_markdown=_conversational_reply(question),
            citation_payloads=[],
            effective_followups=[],
            message_status=ChatAnswerStatus.ANSWERED,
            interaction_mode=interaction_mode,
        )

    request_scope = _request_scope(question, current_history)
    document_only = request_scope == ConversationRequestScope.DOCUMENT_ONLY
    requires_source = request_scope in {
        ConversationRequestScope.DOCUMENT_ONLY,
        ConversationRequestScope.SOURCE_SPECIFIC,
        ConversationRequestScope.MIXED,
    }
    retrieval_query = _retrieval_query(
        question,
        selected_text,
        memory_history,
        prior_selected_text,
    )
    teaching_context = _teaching_topic_keywords(
        selected_text
        or (
            prior_selected_text
            if _REFERENTIAL_FOLLOWUP.search(question.strip())
            else None
        )
    )

    source_registry: dict[str, RetrievedChatChunk] = {}
    web_registry: dict[str, WebSource] = {}
    surviving_doc_claims: list[SemanticallyValidatedClaim] = []
    search_attribution_html: str | None = None
    persisted_tutor_metadata: TutorMetadataResponse | None = None

    if interaction_mode == "tutor":
        tutor_query = _tutor_retrieval_query(
            question=question,
            selected_text=selected_text,
            active_target_concept=active_target_concept,
            prior_tutor_prompt=prior_tutor_prompt,
            prior_selected_text=prior_selected_text,
        )
        retrieved_chunks, retrieval_passed = _retrieve_document_chunks_for_turn(
            clerk_user_id=clerk_user_id,
            conversation_id=conversation_id,
            document_id=document_id,
            index_generation=index_generation,
            retrieval_query=tutor_query,
        )
        if not retrieval_passed:
            answer_markdown = TUTOR_INSUFFICIENT_EVIDENCE_ANSWER
            cited_eids: set[str] = set()
            effective_followups: list[str] = []
            message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
            persisted_tutor_metadata = prev_tutor_metadata
        else:
            source_registry = {
                f"e_{index:02d}": chunk
                for index, chunk in enumerate(retrieved_chunks, start=1)
            }
            validated_tutor, filtered_tutor_answer, tutor_b6_status = (
                _generate_validated_tutor_path(
                    source_registry=source_registry,
                    question=question,
                    current_history=current_history,
                    stage=tutor_stage,
                    hint_level=tutor_hint_level,
                    active_target_concept=active_target_concept,
                    selected_text=selected_text,
                )
            )
            if tutor_b6_status == ChatAnswerStatus.INSUFFICIENT_EVIDENCE:
                answer_markdown = TUTOR_INSUFFICIENT_EVIDENCE_ANSWER
                cited_eids = set()
                effective_followups = []
                message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                persisted_tutor_metadata = prev_tutor_metadata
            else:
                answer_markdown, cited_eids = _render_tutor_answer(
                    validated_tutor,
                    filtered_tutor_answer.claims,
                )
                if not answer_markdown.strip():
                    answer_markdown = TUTOR_INSUFFICIENT_EVIDENCE_ANSWER
                    cited_eids = set()
                    effective_followups = []
                    message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                    persisted_tutor_metadata = prev_tutor_metadata
                else:
                    surviving_doc_claims = list(filtered_tutor_answer.claims)
                    effective_followups = (
                        validated_tutor.suggested_followups
                        if tutor_b6_status == ChatAnswerStatus.ANSWERED
                        else []
                    )
                    message_status = tutor_b6_status
                    persisted_tutor_metadata = _build_tutor_metadata(
                        stage=validated_tutor.stage,
                        hint_level=validated_tutor.hint_level,
                        assessment=validated_tutor.assessment,
                        target_concept=validated_tutor.target_concept,
                    )

    elif retrieval_mode == "web":
        if document_only:
            answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
            cited_eids: set[str] = set()
            effective_followups: list[str] = []
            message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
        else:
            web_registry, search_attribution_html = retrieve_verified_web_sources(question)
            if not web_registry:
                answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                cited_eids = set()
                effective_followups = []
                message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                search_attribution_html = None
            else:
                web_answer, web_status = _generate_validated_web_path(
                    web_registry=web_registry,
                    question=question,
                    history=memory_history,
                )
                if web_status == ChatAnswerStatus.INSUFFICIENT_EVIDENCE:
                    answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                    cited_eids = set()
                    effective_followups = []
                    message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                    search_attribution_html = None
                else:
                    answer_markdown, cited_eids = _render_grounded_answer(web_answer.claims)
                    if not answer_markdown.strip():
                        answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                        cited_eids = set()
                        effective_followups = []
                        message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                        search_attribution_html = None
                    else:
                        effective_followups = web_answer.suggested_followups
                        message_status = web_status

    elif retrieval_mode == "hybrid" and not document_only:
        def _run_hybrid_document_branch():
            chunks, passed = _retrieve_document_chunks_for_turn(
                clerk_user_id=clerk_user_id,
                conversation_id=conversation_id,
                document_id=document_id,
                index_generation=index_generation,
                retrieval_query=retrieval_query,
            )
            doc_reg = (
                {
                    f"e_{index:02d}": chunk
                    for index, chunk in enumerate(chunks, start=1)
                }
                if passed
                else {}
            )
            if passed:
                ans, st = _generate_validated_path(
                    generation_path=ConversationGenerationPath.STRICT_DOCUMENT,
                    source_registry=doc_reg,
                    question=question,
                    history=memory_history,
                    selected_text=selected_text,
                    teaching_context=teaching_context,
                )
                claims = (
                    ans.claims
                    if st != ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                    else []
                )
            else:
                st = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                claims = []
            return doc_reg, st, claims

        def _run_hybrid_web_branch():
            w_reg, attr_html = retrieve_verified_web_sources(question)
            if w_reg:
                ans, st = _generate_validated_web_path(
                    web_registry=w_reg,
                    question=question,
                    history=memory_history,
                )
                claims = (
                    ans.claims
                    if st != ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                    else []
                )
            else:
                ans = None
                st = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                claims = []
                attr_html = None
            return w_reg, attr_html, ans, st, claims

        with ThreadPoolExecutor(max_workers=2) as executor:
            doc_future = executor.submit(_run_hybrid_document_branch)
            web_future = executor.submit(_run_hybrid_web_branch)
            source_registry, doc_status, doc_claims = doc_future.result()
            (
                web_registry,
                search_attribution_html,
                web_answer,
                web_status,
                web_claims,
            ) = web_future.result()

        if not doc_claims and not web_claims:
            answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
            cited_eids = set()
            effective_followups = []
            message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
            search_attribution_html = None
        else:
            combined_claims = [*doc_claims, *web_claims]
            answer_markdown, cited_eids = _render_hybrid_answer(combined_claims)
            if not answer_markdown.strip():
                answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                cited_eids = set()
                effective_followups = []
                message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                search_attribution_html = None
            else:
                surviving_doc_claims = list(doc_claims)
                if not web_claims:
                    search_attribution_html = None
                if doc_claims and web_claims:
                    message_status = (
                        ChatAnswerStatus.ANSWERED
                        if doc_status == web_status == ChatAnswerStatus.ANSWERED
                        else ChatAnswerStatus.PARTIALLY_ANSWERED
                    )
                    effective_followups = (
                        web_answer.suggested_followups
                        if message_status == ChatAnswerStatus.ANSWERED and web_answer is not None
                        else []
                    )
                elif doc_claims:
                    message_status = doc_status
                    effective_followups = []
                else:
                    if requires_source:
                        answer_markdown = (
                            f"{MIXED_SOURCE_UNVERIFIED_NOTICE}\n\n{answer_markdown}"
                        )
                        message_status = ChatAnswerStatus.PARTIALLY_ANSWERED
                        effective_followups = []
                    else:
                        message_status = web_status
                        effective_followups = (
                            web_answer.suggested_followups
                            if web_status == ChatAnswerStatus.ANSWERED and web_answer is not None
                            else []
                        )

    else:
        retrieved_chunks, retrieval_passed = _retrieve_document_chunks_for_turn(
            clerk_user_id=clerk_user_id,
            conversation_id=conversation_id,
            document_id=document_id,
            index_generation=index_generation,
            retrieval_query=retrieval_query,
        )
        mixed_source_unverified = False

        # Phase B5 remains the deterministic fast path for explicit source-only turns.
        if document_only and not retrieval_passed:
            answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
            cited_eids = set()
            effective_followups = []
            message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
            source_registry = {}
        else:
            source_registry = (
                {
                    f"e_{index:02d}": chunk
                    for index, chunk in enumerate(retrieved_chunks, start=1)
                }
                if retrieval_passed
                else {}
            )
            if request_scope == ConversationRequestScope.MIXED and not retrieval_passed:
                mixed_source_unverified = True
                paths = [ConversationGenerationPath.TEACHING]
            elif requires_source and not retrieval_passed:
                paths = [ConversationGenerationPath.CLARIFICATION]
            elif request_scope == ConversationRequestScope.MIXED:
                paths = [
                    ConversationGenerationPath.STRICT_DOCUMENT,
                    ConversationGenerationPath.TEACHING,
                ]
            elif requires_source:
                paths = [ConversationGenerationPath.STRICT_DOCUMENT]
            else:
                paths = [ConversationGenerationPath.TEACHING]

            path_results = [
                _generate_validated_path(
                    generation_path=path,
                    source_registry=source_registry,
                    question=question,
                    history=memory_history,
                    selected_text=selected_text,
                    teaching_context=teaching_context,
                )
                for path in paths
            ]

            if (
                request_scope == ConversationRequestScope.SOURCE_SPECIFIC
                and paths == [ConversationGenerationPath.STRICT_DOCUMENT]
                and path_results[0][1] == ChatAnswerStatus.INSUFFICIENT_EVIDENCE
            ):
                paths = [ConversationGenerationPath.CLARIFICATION]
                path_results = [
                    _generate_validated_path(
                        generation_path=ConversationGenerationPath.CLARIFICATION,
                        source_registry=source_registry,
                        question=question,
                        history=memory_history,
                        selected_text=selected_text,
                        teaching_context=teaching_context,
                    )
                ]

            if len(path_results) == 2:
                strict_answer, strict_status = path_results[0]
                teaching_answer, teaching_status = path_results[1]
                if strict_status == ChatAnswerStatus.INSUFFICIENT_EVIDENCE:
                    mixed_source_unverified = True
                    generated = teaching_answer.model_copy(update={
                        "answer_mode": ConversationAnswerMode.MIXED,
                        "generation_path": ConversationGenerationPath.COMPOSITE,
                        "suggested_followups": [],
                    })
                    b6_status = ChatAnswerStatus.PARTIALLY_ANSWERED
                else:
                    generated = strict_answer.model_copy(update={
                        "claims": [*strict_answer.claims, *teaching_answer.claims],
                        "answer_mode": ConversationAnswerMode.MIXED,
                        "generation_path": ConversationGenerationPath.COMPOSITE,
                        "suggested_followups": teaching_answer.suggested_followups,
                    })
                    b6_status = (
                        ChatAnswerStatus.ANSWERED
                        if strict_status == teaching_status == ChatAnswerStatus.ANSWERED
                        else ChatAnswerStatus.PARTIALLY_ANSWERED
                    )
                    if b6_status != ChatAnswerStatus.ANSWERED:
                        generated = generated.model_copy(update={"suggested_followups": []})
            else:
                generated, b6_status = path_results[0]
                if mixed_source_unverified:
                    generated = generated.model_copy(update={
                        "answer_mode": ConversationAnswerMode.MIXED,
                        "generation_path": ConversationGenerationPath.COMPOSITE,
                        "suggested_followups": [],
                    })
                    b6_status = ChatAnswerStatus.PARTIALLY_ANSWERED

            if b6_status == ChatAnswerStatus.INSUFFICIENT_EVIDENCE:
                answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                cited_eids = set()
                effective_followups = []
                message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
            elif generated.answer_mode == ConversationAnswerMode.CLARIFICATION:
                answer_markdown = generated.clarification_question or INSUFFICIENT_EVIDENCE_ANSWER
                cited_eids = set()
                effective_followups = []
                message_status = ChatAnswerStatus.PARTIALLY_ANSWERED
            else:
                if paths == [ConversationGenerationPath.STRICT_DOCUMENT]:
                    answer_markdown, cited_eids = _render_grounded_answer(generated.claims)
                else:
                    answer_markdown, cited_eids = _render_hybrid_answer(generated.claims)
                if not answer_markdown.strip():
                    answer_markdown = INSUFFICIENT_EVIDENCE_ANSWER
                    cited_eids = set()
                    effective_followups = []
                    message_status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
                else:
                    surviving_doc_claims = list(generated.claims)
                    effective_followups = generated.suggested_followups
                    message_status = b6_status
                    if mixed_source_unverified:
                        answer_markdown = (
                            f"{MIXED_SOURCE_UNVERIFIED_NOTICE}\n\n{answer_markdown}"
                        )

    quote_map = _extract_verified_quote_map(
        claims=surviving_doc_claims,
        source_registry=source_registry,
    )
    citation_payloads = _build_citation_payloads(
        cited_eids=cited_eids,
        source_registry=source_registry,
        web_registry=web_registry,
        document_id=document_id,
        document_title=document_title,
        quote_map=quote_map,
    )

    return _persist_conversation_turn(
        conversation_id=conversation_id,
        clerk_user_id=clerk_user_id,
        document_id=document_id,
        index_generation=index_generation,
        snapshot_updated_at=snapshot_updated_at,
        question=question,
        selected_text=selected_text,
        retrieval_mode=retrieval_mode,
        answer_markdown=answer_markdown,
        citation_payloads=citation_payloads,
        effective_followups=effective_followups,
        message_status=message_status,
        interaction_mode=interaction_mode,
        tutor_metadata=persisted_tutor_metadata,
        search_attribution_html=search_attribution_html if any(c.source_type == "web" for c in citation_payloads) else None,
        enforce_web_daily_limit=(retrieval_mode != "document" and not document_only),
    )
