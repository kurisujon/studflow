from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ValidationError, Field, model_validator
from sqlmodel import Session, select
from sqlalchemy import text

from core.database import engine, get_session, commit_and_reassert_rls
from core.auth import get_current_user, CurrentUser
from core.config import settings
from models.tables import (
    AIHistory,
    Document,
    DocumentChunk,
    DocumentStatus,
    Flashcard,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    Summary,
    StudyAnnotation,
)
from schemas.ai_history import (
    AIHistoryListResponse,
    AIHistoryMode,
    AIHistoryResponse,
    AIHistorySource,
    CreateAIHistoryRequest,
)
from schemas.domain import DomainSummary
from services.ai_service import (
    AIServiceError,
    answer_document_question,
    explain_selection,
    generate_query_embedding,
)
from services.documents import (
    claim_document_reindex,
    claim_failed_document_for_retry,
    create_flashcard,
    delete_terminal_document,
    release_document_reindex_claim,
    search_similar_chunks,
    update_document_status,
)
from services.domain_validation import (
    validate_document_question_answer,
    validate_selection_explanation,
)
from services.storage import (
    StorageServiceError,
    delete_file_from_storage,
    validate_document_storage_path,
)
from services.study_service import get_effective_scheduler, load_user_preferences
from tasks.document_processing import process_document_task, reindex_document_task
from core.task_provenance import build_task_headers

router = APIRouter()
logger = logging.getLogger(__name__)


class DocumentListItem(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    created_at: datetime
    updated_at: datetime
    page_count: int | None
    summary_ready: bool
    flashcard_count: int
    quiz_ready: bool


SUMMARY_LIBRARY_OVERVIEW_MAX_LENGTH = 600
SUMMARY_LIBRARY_TOPIC_MAX_LENGTH = 120
SUMMARY_LIBRARY_KEY_TAKEAWAY_MAX_LENGTH = 240
SUMMARY_LIBRARY_TERM_MAX_LENGTH = 180
SUMMARY_LIBRARY_TOPIC_LIMIT = 4
SUMMARY_LIBRARY_KEY_TAKEAWAY_LIMIT = 5
SUMMARY_LIBRARY_TERM_LIMIT = 6


class SummaryLibraryItem(BaseModel):
    document_id: uuid.UUID
    filename: str
    document_created_at: datetime
    summary_created_at: datetime
    page_count: int | None
    overview: str = Field(min_length=1, max_length=SUMMARY_LIBRARY_OVERVIEW_MAX_LENGTH)
    topics: list[str] = Field(max_length=SUMMARY_LIBRARY_TOPIC_LIMIT)
    key_takeaways: list[str] = Field(max_length=SUMMARY_LIBRARY_KEY_TAKEAWAY_LIMIT)
    important_terms: list[str] = Field(max_length=SUMMARY_LIBRARY_TERM_LIMIT)
    topic_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_preview_bounds(self) -> "SummaryLibraryItem":
        field_bounds = (
            (self.topics, SUMMARY_LIBRARY_TOPIC_MAX_LENGTH, "topics"),
            (
                self.key_takeaways,
                SUMMARY_LIBRARY_KEY_TAKEAWAY_MAX_LENGTH,
                "key_takeaways",
            ),
            (self.important_terms, SUMMARY_LIBRARY_TERM_MAX_LENGTH, "important_terms"),
        )
        for values, maximum, field_name in field_bounds:
            if any(not value.strip() or len(value) > maximum for value in values):
                raise ValueError(f"{field_name} contains an invalid preview value.")
        return self


class DocumentStatusResponse(BaseModel):
    document_id: uuid.UUID
    status: str
    processing_stage: str
    page_count: int | None = None
    summary_ready: bool
    flashcard_count: int
    quiz_ready: bool
    active_index_generation: int
    reindex_in_progress: bool


class RetryDocumentResponse(BaseModel):
    document_id: uuid.UUID
    status: str


class ReindexDocumentResponse(BaseModel):
    document_id: uuid.UUID
    task_id: str
    active_index_generation: int
    pending_index_generation: int


class FlashcardResponse(BaseModel):
    id: uuid.UUID
    front: str
    back: str
    order_index: int
    next_review_date: datetime
    interval: int
    repetition: int
    easiness_factor: float
    scheduler_used: Literal["sm2", "fsrs"] = "sm2"
    fsrs_state: Literal["new", "learning", "review", "relearning"] = "new"
    fsrs_stability: float | None = None
    fsrs_difficulty: float | None = None
    fsrs_lapses: int = 0


class ReviewFlashcardRequest(BaseModel):
    rating: Literal["again", "hard", "good", "easy"]
    review_duration_ms: int | None = Field(default=None, ge=0, le=3_600_000)


def to_flashcard_response(
    flashcard: Flashcard,
    *,
    scheduler_used: Literal["sm2", "fsrs"] = "sm2",
) -> FlashcardResponse:
    fsrs_state = (
        cast(Literal["new", "learning", "review", "relearning"], flashcard.fsrs_state)
        if flashcard.fsrs_state in {"new", "learning", "review", "relearning"}
        else "new"
    )
    return FlashcardResponse(
        id=flashcard.id,
        front=flashcard.front,
        back=flashcard.back,
        order_index=flashcard.order_index,
        next_review_date=flashcard.next_review_date,
        interval=flashcard.interval,
        repetition=flashcard.repetition,
        easiness_factor=flashcard.easiness_factor,
        scheduler_used=scheduler_used,
        fsrs_state=fsrs_state,
        fsrs_stability=flashcard.fsrs_stability,
        fsrs_difficulty=flashcard.fsrs_difficulty,
        fsrs_lapses=flashcard.fsrs_lapses,
    )


class QuizQuestionResponse(BaseModel):
    id: uuid.UUID
    question: str
    options: list[str]
    correct_answer_index: int
    explanation: str
    order_index: int


class QuizAttemptResponse(BaseModel):
    id: uuid.UUID
    documentId: str
    score: int
    totalQuestions: int
    incorrectQuestionIds: list[str]
    createdAt: datetime


class StudyDocumentResponse(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    created_at: datetime
    summary: str | None
    summary_data: dict | None
    flashcards: list[FlashcardResponse]
    quiz: list[QuizQuestionResponse]


class CreateFlashcardRequest(BaseModel):
    front: str = Field(min_length=1)
    back: str = Field(min_length=1)

    @model_validator(mode="after")
    def normalize_flashcard_fields(self) -> "CreateFlashcardRequest":
        self.front = self.front.strip()
        self.back = self.back.strip()
        if not self.front:
            raise ValueError("front is required.")
        if not self.back:
            raise ValueError("back is required.")
        return self


class CreateQuizAttemptRequest(BaseModel):
    score: int = Field(ge=0)
    totalQuestions: int = Field(gt=0)
    incorrectQuestionIds: list[uuid.UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_quiz_attempt(self) -> "CreateQuizAttemptRequest":
        if self.score > self.totalQuestions:
            raise ValueError("score cannot be greater than totalQuestions.")
        return self


class DocumentChunkResponse(BaseModel):
    id: uuid.UUID
    order_index: int
    content: str
    page_number: int | None = Field(default=None, ge=1)


class ExplainSelectionRequest(BaseModel):
    highlighted_text: str
    question: str | None = None
    documentId: uuid.UUID | None = None
    noteContent: str | None = None
    source: AIHistorySource = "selection"
    mode: AIHistoryMode = "ask-ai"


class DocumentQuestionRequest(BaseModel):
    question: str = Field(min_length=1)
    mode: AIHistoryMode = "ask-ai"

    @model_validator(mode="after")
    def normalize_question(self) -> "DocumentQuestionRequest":
        self.question = self.question.strip()
        if not self.question:
            raise ValueError("A document question is required.")
        return self


class ExplainSelectionResponse(BaseModel):
    historyId: uuid.UUID | None = None
    selectedText: str
    simplifiedExplanation: str
    beginnerExplanation: str
    example: str
    relatedTerms: list[str]
    suggestedFlashcard: dict
    keyPoints: list[str] = Field(default_factory=list)
    sourceChunks: list[dict] = Field(default_factory=list)


class AnnotationResponse(BaseModel):
    id: uuid.UUID
    documentId: str
    blockId: str
    selectedText: str
    startOffset: int
    endOffset: int
    type: Literal["highlight", "underline", "note"]
    color: str | None = None
    underlineColor: str | None = None
    noteContent: str | None = None
    deletedAt: datetime | None = None
    createdAt: datetime
    updatedAt: datetime


class CreateAnnotationRequest(BaseModel):
    blockId: str = Field(min_length=1)
    selectedText: str
    startOffset: int = Field(ge=0)
    endOffset: int = Field(ge=0)
    type: Literal["highlight", "underline", "note"]
    color: Literal["blue", "yellow", "green", "pink", "purple"] | None = None
    underlineColor: Literal["blue", "yellow", "green", "pink", "purple", "neutral"] | None = None
    noteContent: str | None = None

    @model_validator(mode="after")
    def validate_annotation_payload(self) -> "CreateAnnotationRequest":
        if self.type in {"highlight", "underline"} and self.startOffset >= self.endOffset:
            raise ValueError("Annotation endOffset must be greater than startOffset.")
        if self.type == "highlight" and not self.color:
            raise ValueError("Highlight annotations require a color.")
        if self.type == "underline" and not self.underlineColor:
            raise ValueError("Underline annotations require an underlineColor.")
        if self.type == "note" and not (self.noteContent or "").strip():
            raise ValueError("Note annotations require noteContent.")
        return self


class UpdateAnnotationRequest(BaseModel):
    color: Literal["blue", "yellow", "green", "pink", "purple"] | None = None
    underlineColor: Literal["blue", "yellow", "green", "pink", "purple", "neutral"] | None = None
    noteContent: str | None = None


def _get_owned_document(
    session: Session,
    document_id: uuid.UUID,
    current_user: CurrentUser,
) -> Document:
    document = session.exec(
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    return document


def _get_owned_annotation(
    session: Session,
    annotation_id: uuid.UUID,
    current_user: CurrentUser,
) -> StudyAnnotation:
    annotation = session.exec(
        select(StudyAnnotation).where(StudyAnnotation.id == annotation_id)
    ).first()

    if annotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Annotation not found.",
        )

    document = session.exec(
        select(Document)
        .where(Document.id == annotation.document_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Annotation not found.",
        )

    return annotation


def _get_owned_ai_history(
    session: Session,
    history_id: uuid.UUID,
    current_user: CurrentUser,
) -> AIHistory:
    history = session.exec(
        select(AIHistory)
        .join(Document, Document.id == AIHistory.document_id)
        .where(AIHistory.id == history_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if history is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI history item not found.",
        )

    return history


def _to_annotation_response(annotation: StudyAnnotation) -> AnnotationResponse:
    annotation_type = cast(Literal["highlight", "underline", "note"], annotation.type)

    return AnnotationResponse(
        id=annotation.id,
        documentId=str(annotation.document_id),
        blockId=annotation.block_id,
        selectedText=annotation.selected_text,
        startOffset=annotation.start_offset,
        endOffset=annotation.end_offset,
        type=annotation_type,
        color=annotation.color,
        underlineColor=annotation.underline_color,
        noteContent=annotation.note_content,
        deletedAt=annotation.deleted_at,
        createdAt=annotation.created_at,
        updatedAt=annotation.updated_at,
    )


def _to_ai_history_response(history: AIHistory) -> AIHistoryResponse:
    source = cast(AIHistorySource, history.source)
    mode = cast(AIHistoryMode, history.mode)

    return AIHistoryResponse(
        id=history.id,
        documentId=str(history.document_id),
        source=source,
        sourceText=history.source_text or None,
        noteContent=history.note_content,
        question=history.question or None,
        mode=mode,
        answer=history.answer,
        createdAt=history.created_at,
        updatedAt=history.updated_at,
    )


def _to_quiz_attempt_response(attempt: QuizAttempt) -> QuizAttemptResponse:
    incorrect_question_ids: list[str] = []

    try:
        incorrect_question_ids = [
            str(question_id)
            for question_id in json.loads(attempt.incorrect_question_ids)
        ]
    except Exception:
        incorrect_question_ids = []

    return QuizAttemptResponse(
        id=attempt.id,
        documentId=str(attempt.document_id),
        score=attempt.score,
        totalQuestions=attempt.total_questions,
        incorrectQuestionIds=incorrect_question_ids,
        createdAt=attempt.created_at,
    )


def _raise_ai_http_error(exc: AIServiceError) -> None:
    cause = exc.__cause__
    status_code = getattr(cause, "status_code", None) or getattr(cause, "code", None)

    if status_code in {429, 503, 504}:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI is temporarily unavailable due to high demand. Please try again in a moment.",
        ) from exc

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="AI could not generate a response right now. Please try again.",
    ) from exc


def _infer_processing_stage(document: Document, summary: Summary | None, flashcard_count: int, quiz: Quiz | None) -> str:
    if document.status == DocumentStatus.PENDING:
        return "QUEUED"
    if document.status == DocumentStatus.FAILED:
        return "FAILED"
    if document.status == DocumentStatus.COMPLETED:
        return "COMPLETED"
    phase_stages = {
        DocumentStatus.EXTRACTING: "EXTRACTING_TEXT",
        DocumentStatus.CHUNKING: "CHUNKING_DOCUMENT",
        DocumentStatus.EMBEDDING: "EMBEDDING_DOCUMENT",
        DocumentStatus.ANALYZING: "ANALYZING_DOCUMENT",
        DocumentStatus.GENERATING: "GENERATING_STUDY_SET",
        DocumentStatus.VALIDATING: "VALIDATING_STUDY_SET",
    }
    if document.status in phase_stages:
        return phase_stages[document.status]
    if summary is None:
        return "EXTRACTING_TEXT"
    if flashcard_count == 0:
        return "GENERATING_FLASHCARDS"
    if quiz is None:
        return "GENERATING_QUIZ"
    return "FINALIZING"


def _parse_summary_payload(content: str | None) -> DomainSummary | None:
    if not content:
        return None
    try:
        return DomainSummary.model_validate_json(content)
    except ValidationError:
        return None


def _format_summary_text(summary: DomainSummary | None) -> str | None:
    if summary is None:
        return None

    sections = [summary.overall_overview]
    for section in summary.detailed_sections:
        sections.append(section.topic_title)
        sections.extend(f"- {point}" for point in section.key_points)
        if section.important_terms_and_definitions:
            sections.append("Important terms:")
            sections.extend(
                f"- {term}" for term in section.important_terms_and_definitions
            )

    return "\n".join(sections)


def _truncate_summary_preview(value: str, maximum: int) -> str:
    normalized = " ".join(value.split())
    if len(normalized) <= maximum:
        return normalized
    return normalized[: maximum - 1].rstrip() + "…"


def _build_summary_library_item(
    document: Document,
    stored_summary: Summary,
) -> SummaryLibraryItem | None:
    summary = _parse_summary_payload(stored_summary.content)
    if summary is None:
        return None

    overview = _truncate_summary_preview(
        summary.overall_overview,
        SUMMARY_LIBRARY_OVERVIEW_MAX_LENGTH,
    )
    if not overview:
        return None

    topics = [
        _truncate_summary_preview(section.topic_title, SUMMARY_LIBRARY_TOPIC_MAX_LENGTH)
        for section in summary.detailed_sections[:SUMMARY_LIBRARY_TOPIC_LIMIT]
        if section.topic_title.strip()
    ]
    key_takeaways = [
        _truncate_summary_preview(point, SUMMARY_LIBRARY_KEY_TAKEAWAY_MAX_LENGTH)
        for section in summary.detailed_sections
        for point in section.key_points
        if point.strip()
    ][:SUMMARY_LIBRARY_KEY_TAKEAWAY_LIMIT]
    important_terms = [
        _truncate_summary_preview(term, SUMMARY_LIBRARY_TERM_MAX_LENGTH)
        for section in summary.detailed_sections
        for term in section.important_terms_and_definitions
        if term.strip()
    ][:SUMMARY_LIBRARY_TERM_LIMIT]

    return SummaryLibraryItem(
        document_id=document.id,
        filename=document.filename,
        document_created_at=document.created_at,
        summary_created_at=stored_summary.created_at,
        page_count=document.page_count,
        overview=overview,
        topics=topics,
        key_takeaways=key_takeaways,
        important_terms=important_terms,
        topic_count=len(summary.detailed_sections),
    )


@router.get("/documents", response_model=list[DocumentListItem])
def list_documents(current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> list[DocumentListItem]:
    documents = session.exec(
        select(Document)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
        .order_by(Document.created_at.desc())
    ).all()

    items: list[DocumentListItem] = []

    for document in documents:
        summary = session.exec(
            select(Summary).where(Summary.document_id == document.id)
        ).first()
        flashcard_count = len(
            session.exec(
                select(Flashcard).where(Flashcard.document_id == document.id)
            ).all()
        )
        quiz = session.exec(
            select(Quiz).where(Quiz.document_id == document.id)
        ).first()

        items.append(
            DocumentListItem(
                id=document.id,
                filename=document.filename,
                status=document.status.value,
                created_at=document.created_at,
                updated_at=document.updated_at,
                page_count=document.page_count,
                summary_ready=summary is not None,
                flashcard_count=flashcard_count,
                quiz_ready=quiz is not None,
            )
        )

    return items


@router.get("/summaries", response_model=list[SummaryLibraryItem])
def list_summaries(
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> list[SummaryLibraryItem]:
    rows = session.exec(
        select(Document, Summary)
        .join(Summary, Summary.document_id == Document.id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
        .where(Document.status == DocumentStatus.COMPLETED)
        .order_by(Summary.created_at.desc(), Document.id.asc())
    ).all()

    items: list[SummaryLibraryItem] = []
    for document, stored_summary in rows:
        item = _build_summary_library_item(document, stored_summary)
        if item is None:
            logger.warning(
                "Omitting invalid summary library item summary_id=%s document_id=%s",
                stored_summary.id,
                document.id,
            )
            continue
        items.append(item)
    return items


@router.get("/documents/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(document_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> DocumentStatusResponse:
    document = session.exec(
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    summary = session.exec(
        select(Summary).where(Summary.document_id == document_id)
    ).first()
    flashcards = session.exec(
        select(Flashcard).where(Flashcard.document_id == document_id)
    ).all()
    quiz = session.exec(
        select(Quiz).where(Quiz.document_id == document_id)
    ).first()

    return DocumentStatusResponse(
        document_id=document.id,
        status=document.status.value,
        processing_stage=_infer_processing_stage(
            document,
            summary,
            len(flashcards),
            quiz,
        ),
        page_count=document.page_count,
        summary_ready=summary is not None,
        flashcard_count=len(flashcards),
        quiz_ready=quiz is not None,
        active_index_generation=document.active_index_generation,
        reindex_in_progress=document.pending_index_generation is not None,
    )


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_document(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> Response:
    document = _get_owned_document(session, document_id, current_user)
    if document.status not in {DocumentStatus.COMPLETED, DocumentStatus.FAILED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only completed or failed documents can be deleted.",
        )

    try:
        storage_path = validate_document_storage_path(
            document.file_url,
            str(document.id),
        )
    except StorageServiceError as exc:
        logger.error(
            "Refusing deletion for document '%s' because its storage path is invalid.",
            document.id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document could not be deleted safely.",
        ) from exc

    try:
        storage_path = delete_terminal_document(
            session=session,
            document_id=document.id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document processing changed before deletion could begin.",
        ) from exc
    except Exception as exc:
        logger.exception("Database deletion failed for document '%s'.", document.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document could not be deleted.",
        ) from exc

    try:
        delete_file_from_storage(storage_path)
    except StorageServiceError:
        logger.warning(
            "Storage cleanup failed after deleting document '%s'.",
            document_id,
        )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/documents/{document_id}/retry",
    response_model=RetryDocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_document_processing(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> RetryDocumentResponse:
    document = _get_owned_document(session, document_id, current_user)

    if document.status != DocumentStatus.FAILED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only failed documents can be retried.",
        )

    if not claim_failed_document_for_retry(
        session=session,
        document_id=document.id,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document processing has already been retried.",
        )

    try:
        task_arguments = (str(document.id),)
        process_document_task.apply_async(
            args=task_arguments,
            headers=build_task_headers(
                "process_document",
                current_user.clerk_user_id,
                task_arguments,
            ),
        )
    except Exception as exc:
        logger.exception(
            "Retry queue failure for document '%s' and user '%s'.",
            document.id,
            current_user.clerk_user_id,
        )
        update_document_status(
            session=session,
            document=document,
            status=DocumentStatus.FAILED,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Retry could not be queued. Please try again.",
        ) from exc

    return RetryDocumentResponse(
        document_id=document.id,
        status=DocumentStatus.PENDING.value,
    )


@router.post(
    "/documents/{document_id}/reindex",
    response_model=ReindexDocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def reindex_document(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> ReindexDocumentResponse:
    document = _get_owned_document(session, document_id, current_user)
    if not settings.document_reindex_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Document reindexing is not enabled.",
        )
    if document.status != DocumentStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only completed documents can be reindexed.",
        )
    if not document.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only PDF documents can be reindexed.",
        )

    try:
        active_generation, pending_generation, lease_token = claim_document_reindex(
            session=session,
            document_id=document.id,
            lease_seconds=settings.document_reindex_lease_seconds,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        task_arguments = (
            str(document.id),
            pending_generation,
            str(lease_token),
        )
        queued_task = reindex_document_task.apply_async(
            args=task_arguments,
            headers=build_task_headers(
                "reindex_document",
                current_user.clerk_user_id,
                task_arguments,
            ),
        )
    except Exception as exc:
        logger.exception(
            "Reindex queue failure for document '%s' and user '%s'.",
            document.id,
            current_user.clerk_user_id,
        )
        release_document_reindex_claim(
            session=session,
            document_id=document.id,
            index_generation=pending_generation,
            lease_token=lease_token,
            clean_staged=True,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document reindexing could not be queued. Please try again.",
        ) from exc

    return ReindexDocumentResponse(
        document_id=document.id,
        task_id=str(queued_task.id),
        active_index_generation=active_generation,
        pending_index_generation=pending_generation,
    )


@router.get("/documents/{document_id}/study", response_model=StudyDocumentResponse)
def get_study_document(document_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> StudyDocumentResponse:
    document = _get_owned_document(session, document_id, current_user)
    if document.status != DocumentStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document study materials are not ready.",
        )

    summary = session.exec(
        select(Summary).where(Summary.document_id == document_id)
    ).first()
    flashcards = session.exec(
        select(Flashcard)
        .where(Flashcard.document_id == document_id)
        .order_by(Flashcard.order_index.asc())
    ).all()
    quiz = session.exec(
        select(Quiz).where(Quiz.document_id == document_id)
    ).first()
    quiz_questions: list[QuizQuestion] = []

    if quiz is not None:
        quiz_questions = session.exec(
            select(QuizQuestion)
            .where(QuizQuestion.quiz_id == quiz.id)
            .order_by(QuizQuestion.order_index.asc())
        ).all()

    summary_payload = _parse_summary_payload(summary.content if summary else None)
    prefs = load_user_preferences(session, current_user.clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)

    return StudyDocumentResponse(
        id=document.id,
        filename=document.filename,
        status=document.status.value,
        created_at=document.created_at,
        summary=_format_summary_text(summary_payload),
        summary_data=summary_payload.model_dump() if summary_payload else None,
        flashcards=[
            to_flashcard_response(flashcard, scheduler_used=effective_scheduler)
            for flashcard in flashcards
        ],
        quiz=[
            QuizQuestionResponse(
                id=question.id,
                question=question.question,
                options=json.loads(question.options),
                correct_answer_index=question.correct_answer_index,
                explanation=question.explanation,
                order_index=question.order_index,
            )
            for question in quiz_questions
        ],
    )


@router.post("/documents/{document_id}/flashcards", response_model=FlashcardResponse, status_code=status.HTTP_201_CREATED)
def create_document_flashcard(
    document_id: uuid.UUID,
    payload: CreateFlashcardRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> FlashcardResponse:
    _get_owned_document(session, document_id, current_user)
    flashcard = create_flashcard(
        session=session,
        document_id=document_id,
        front=payload.front,
        back=payload.back,
    )
    prefs = load_user_preferences(session, current_user.clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)
    return to_flashcard_response(flashcard, scheduler_used=effective_scheduler)


@router.get("/documents/{document_id}/quiz-attempts", response_model=list[QuizAttemptResponse])
def get_quiz_attempts(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> list[QuizAttemptResponse]:
    _get_owned_document(session, document_id, current_user)
    attempts = session.exec(
        select(QuizAttempt)
        .where(QuizAttempt.document_id == document_id)
        .order_by(QuizAttempt.created_at.desc())
    ).all()
    return [_to_quiz_attempt_response(attempt) for attempt in attempts]


@router.post("/documents/{document_id}/quiz-attempts", response_model=QuizAttemptResponse, status_code=status.HTTP_201_CREATED)
def create_quiz_attempt(
    document_id: uuid.UUID,
    payload: CreateQuizAttemptRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> QuizAttemptResponse:
    _get_owned_document(session, document_id, current_user)
    quiz = session.exec(
        select(Quiz).where(Quiz.document_id == document_id)
    ).first()

    if quiz is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quiz not found.",
        )

    valid_question_ids = {
        question.id
        for question in session.exec(
            select(QuizQuestion).where(QuizQuestion.quiz_id == quiz.id)
        ).all()
    }

    if any(question_id not in valid_question_ids for question_id in payload.incorrectQuestionIds):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quiz attempt contains invalid question IDs.",
        )

    attempt = QuizAttempt(
        document_id=document_id,
        score=payload.score,
        total_questions=payload.totalQuestions,
        incorrect_question_ids=json.dumps(
            [str(question_id) for question_id in payload.incorrectQuestionIds]
        ),
    )
    session.add(attempt)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(attempt)
    return _to_quiz_attempt_response(attempt)


@router.get("/documents/{document_id}/chunks", response_model=list[DocumentChunkResponse])
def get_document_chunks(document_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> list[DocumentChunkResponse]:
    document = session.exec(
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    chunks = session.exec(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .where(DocumentChunk.index_generation == document.active_index_generation)
        .order_by(DocumentChunk.order_index.asc())
    ).all()

    return [
        DocumentChunkResponse(
            id=chunk.id,
            order_index=chunk.order_index,
            content=chunk.content,
            page_number=chunk.page_number,
        )
        for chunk in chunks
    ]


@router.post("/ai/explain-selection", response_model=ExplainSelectionResponse)
def explain_study_selection(payload: ExplainSelectionRequest, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> ExplainSelectionResponse:
    highlighted_text = payload.highlighted_text.strip()
    note_content = (payload.noteContent or "").strip()

    if not highlighted_text and not note_content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Study text or note content is required.",
        )

    if payload.documentId is not None:
        _get_owned_document(session, payload.documentId, current_user)

    try:
        explanation = validate_selection_explanation(
            explain_selection(
                highlighted_text=highlighted_text,
                note_content=note_content,
                source=payload.source,
                user_question=(payload.question or "").strip(),
            )
        )
    except AIServiceError as exc:
        _raise_ai_http_error(exc)

    return ExplainSelectionResponse(
        historyId=None,
        selectedText=explanation.selected_text,
        simplifiedExplanation=explanation.simplified_explanation,
        beginnerExplanation=explanation.beginner_explanation,
        example=explanation.example,
        relatedTerms=explanation.related_terms,
        suggestedFlashcard=explanation.suggested_flashcard.model_dump(),
        keyPoints=[],
        sourceChunks=[],
    )


@router.post("/documents/{document_id}/ask-ai", response_model=ExplainSelectionResponse)
def ask_ai_about_document(
    document_id: uuid.UUID,
    payload: DocumentQuestionRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> ExplainSelectionResponse:
    _get_owned_document(session, document_id, current_user)
    try:
        query_embedding = generate_query_embedding(payload.question)
        chunks = search_similar_chunks(
            session=session,
            document_id=document_id,
            query_embedding=query_embedding,
            top_k=settings.rag_top_k,
        )
    except AIServiceError as exc:
        _raise_ai_http_error(exc)

    if not chunks:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The document search index is still being prepared. Please try again shortly.",
        )

    try:
        answer = validate_document_question_answer(
            answer_document_question(
                chunks=[(chunk.order_index, chunk.content) for chunk in chunks],
                user_question=payload.question,
            )
        )
    except AIServiceError as exc:
        _raise_ai_http_error(exc)

    return ExplainSelectionResponse(
        historyId=None,
        selectedText="",
        simplifiedExplanation=answer.answer,
        beginnerExplanation=answer.answer,
        example="",
        relatedTerms=answer.related_terms,
        suggestedFlashcard=answer.suggested_flashcard.model_dump(),
        keyPoints=answer.key_points,
        sourceChunks=[
            {
                "chunkIndex": chunk.chunk_index,
                "excerpt": chunk.excerpt,
                "relevanceReason": chunk.relevance_reason,
            }
            for chunk in answer.supporting_chunks
        ],
    )


class RelatedVideoResponse(BaseModel):
    id: uuid.UUID
    title: str
    channelTitle: str
    videoId: str
    url: str
    thumbnailUrl: str
    description: str
    relevanceReason: str
    publishedAt: str

class RelatedVideosListResponse(BaseModel):
    videos: list[RelatedVideoResponse]


@router.get("/documents/{document_id}/related-videos", response_model=RelatedVideosListResponse)
def get_related_videos(document_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> RelatedVideosListResponse:
    from models.tables import RelatedVideo
    document = session.exec(
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
    ).first()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    videos = session.exec(
        select(RelatedVideo)
        .where(RelatedVideo.document_id == document_id)
        .order_by(RelatedVideo.created_at.asc())
    ).all()

    return RelatedVideosListResponse(
        videos=[
            RelatedVideoResponse(
                id=v.id,
                title=v.title,
                channelTitle=v.channel_title,
                videoId=v.video_id,
                url=v.url,
                thumbnailUrl=v.thumbnail_url,
                description=v.description,
                relevanceReason=v.relevance_reason,
                publishedAt=v.published_at,
            )
            for v in videos
        ]
    )


@router.get("/documents/{document_id}/annotations", response_model=list[AnnotationResponse])
def get_annotations(
    document_id: uuid.UUID,
    include_deleted: bool = Query(default=False),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> list[AnnotationResponse]:
    _get_owned_document(session, document_id, current_user)

    statement = select(StudyAnnotation).where(StudyAnnotation.document_id == document_id)
    if not include_deleted:
        statement = statement.where(StudyAnnotation.deleted_at.is_(None))  # type: ignore[attr-defined]

    annotations = session.exec(statement.order_by(StudyAnnotation.created_at.asc())).all()

    return [_to_annotation_response(annotation) for annotation in annotations]


@router.get("/documents/{document_id}/notes", response_model=list[AnnotationResponse])
def get_notes(
    document_id: uuid.UUID,
    include_deleted: bool = Query(default=False),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> list[AnnotationResponse]:
    _get_owned_document(session, document_id, current_user)

    statement = (
        select(StudyAnnotation)
        .where(StudyAnnotation.document_id == document_id)
        .where(StudyAnnotation.type == "note")
    )
    if not include_deleted:
        statement = statement.where(StudyAnnotation.deleted_at.is_(None))  # type: ignore[attr-defined]

    notes = session.exec(statement.order_by(StudyAnnotation.updated_at.desc())).all()
    return [_to_annotation_response(note) for note in notes]


@router.post("/documents/{document_id}/annotations", response_model=AnnotationResponse)
def create_annotation(document_id: uuid.UUID, payload: CreateAnnotationRequest, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> AnnotationResponse:
    _get_owned_document(session, document_id, current_user)

    now = datetime.now(timezone.utc)

    if payload.type in {"highlight", "underline"}:
        overlapping_statement = (
            select(StudyAnnotation)
            .where(StudyAnnotation.document_id == document_id)
            .where(StudyAnnotation.block_id == payload.blockId)
            .where(StudyAnnotation.type == payload.type)
            .where(StudyAnnotation.deleted_at.is_(None))  # type: ignore[attr-defined]
            .where(StudyAnnotation.start_offset < payload.endOffset)
            .where(StudyAnnotation.end_offset > payload.startOffset)
        )
        overlapping_annotations = session.exec(overlapping_statement).all()
        exact_annotation = next(
            (
                annotation
                for annotation in overlapping_annotations
                if annotation.start_offset == payload.startOffset
                and annotation.end_offset == payload.endOffset
            ),
            None,
        )

        if exact_annotation and len(overlapping_annotations) == 1:
            exact_annotation.selected_text = payload.selectedText
            if payload.type == "highlight":
                exact_annotation.color = payload.color
            if payload.type == "underline":
                exact_annotation.underline_color = payload.underlineColor
            exact_annotation.updated_at = now
            session.add(exact_annotation)
            commit_and_reassert_rls(session, current_user.clerk_user_id)
            session.refresh(exact_annotation)
            return _to_annotation_response(exact_annotation)

        for overlapping_annotation in overlapping_annotations:
            session.delete(overlapping_annotation)

    annotation = StudyAnnotation(
        document_id=document_id,
        block_id=payload.blockId,
        selected_text=payload.selectedText,
        start_offset=payload.startOffset,
        end_offset=payload.endOffset,
        type=payload.type,
        color=payload.color,
        underline_color=payload.underlineColor,
        note_content=payload.noteContent.strip() if payload.noteContent else None,
        created_at=now,
        updated_at=now,
    )
    session.add(annotation)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(annotation)

    return _to_annotation_response(annotation)


@router.post("/documents/{document_id}/notes", response_model=AnnotationResponse)
def create_note(document_id: uuid.UUID, payload: CreateAnnotationRequest, current_user: CurrentUser = Depends(get_current_user)) -> AnnotationResponse:
    if payload.type != "note":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only note annotations can be created through this endpoint.",
        )
    return create_annotation(document_id, payload, current_user)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationResponse)
def update_annotation(annotation_id: uuid.UUID, payload: UpdateAnnotationRequest, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> AnnotationResponse:
    annotation = _get_owned_annotation(session, annotation_id, current_user)

    if payload.color is not None:
        annotation.color = payload.color
    if payload.underlineColor is not None:
        annotation.underline_color = payload.underlineColor
    if payload.noteContent is not None:
        annotation.note_content = payload.noteContent.strip()

    annotation.updated_at = datetime.now(timezone.utc)
    session.add(annotation)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(annotation)

    return _to_annotation_response(annotation)


@router.patch("/notes/{note_id}", response_model=AnnotationResponse)
def update_note(note_id: uuid.UUID, payload: UpdateAnnotationRequest, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> AnnotationResponse:
    note = _get_owned_annotation(session, note_id, current_user)
    if note.type != "note":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found.",
        )
    if payload.noteContent is not None:
        note.note_content = payload.noteContent.strip()
    note.updated_at = datetime.now(timezone.utc)
    session.add(note)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(note)
    return _to_annotation_response(note)


@router.delete(
    "/notes/{note_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def soft_delete_note(note_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> Response:
    note = _get_owned_annotation(session, note_id, current_user)
    if note.type != "note":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found.",
        )
    now = datetime.now(timezone.utc)
    note.deleted_at = now
    note.updated_at = now
    session.add(note)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/notes/{note_id}/restore", response_model=AnnotationResponse)
def restore_note(note_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> AnnotationResponse:
    note = _get_owned_annotation(session, note_id, current_user)
    if note.type != "note":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found.",
        )
    note.deleted_at = None
    note.updated_at = datetime.now(timezone.utc)
    session.add(note)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(note)
    return _to_annotation_response(note)


@router.delete(
    "/notes/{note_id}/force",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def force_delete_note(note_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> Response:
    note = _get_owned_annotation(session, note_id, current_user)
    if note.type != "note":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found.",
        )
    session.delete(note)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/documents/{document_id}/ai-history", response_model=AIHistoryListResponse)
def get_ai_history(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> AIHistoryListResponse:
    _get_owned_document(session, document_id, current_user)
    history_items = session.exec(
        select(AIHistory)
        .where(AIHistory.document_id == document_id)
        .order_by(AIHistory.updated_at.desc(), AIHistory.created_at.desc())
    ).all()
    return AIHistoryListResponse(
        history=[_to_ai_history_response(history) for history in history_items]
    )


@router.post("/documents/{document_id}/ai-history", response_model=AIHistoryResponse)
def create_ai_history(
    document_id: uuid.UUID,
    payload: CreateAIHistoryRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> AIHistoryResponse:
    document = _get_owned_document(session, document_id, current_user)
    now = datetime.now(timezone.utc)
    history = AIHistory(
        document_id=document.id,
        source=payload.source,
        source_text=payload.sourceText or "",
        note_content=payload.noteContent,
        question=payload.question or "",
        mode=payload.mode,
        answer=payload.answer,
        created_at=now,
        updated_at=now,
    )
    session.add(history)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(history)
    return _to_ai_history_response(history)


@router.delete(
    "/ai-history/{history_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_ai_history(
    history_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> Response:
    history = _get_owned_ai_history(session, history_id, current_user)
    session.delete(history)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/documents/{document_id}/ai-history",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def clear_document_ai_history(
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session)) -> Response:
    _get_owned_document(session, document_id, current_user)
    history_items = session.exec(
        select(AIHistory).where(AIHistory.document_id == document_id)
    ).all()
    for history in history_items:
        session.delete(history)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/annotations/{annotation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_annotation(annotation_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> Response:
    annotation = _get_owned_annotation(session, annotation_id, current_user)
    session.delete(annotation)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
