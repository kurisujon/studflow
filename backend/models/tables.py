import enum
import uuid
from datetime import datetime, timezone
from collections.abc import Sequence
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    Enum as SAEnum,
    Float,
    Index,
    UniqueConstraint,
    bindparam,
    func,
    text,
)
from sqlalchemy.types import UserDefinedType
from sqlmodel import Field, Relationship, SQLModel


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class DocumentStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"  # Retained for documents created before Phase 4.
    EXTRACTING = "EXTRACTING"
    CHUNKING = "CHUNKING"
    EMBEDDING = "EMBEDDING"
    ANALYZING = "ANALYZING"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Vector(UserDefinedType):
    """Minimal PostgreSQL pgvector type with cosine-distance support.

    Keeping this local avoids adding another ORM dependency while preserving typed
    bindings and preventing malformed embeddings from reaching PostgreSQL.
    """

    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_kwargs: object) -> str:
        return f"vector({self.dimensions})"

    @property
    def python_type(self) -> type[list[float]]:
        return list

    def bind_processor(self, dialect: object):
        def process(value: Sequence[float] | None) -> str | None:
            if value is None:
                return None

            values = [float(item) for item in value]
            if len(values) != self.dimensions:
                raise ValueError(
                    f"Expected a {self.dimensions}-dimension embedding, got {len(values)}."
                )

            return "[" + ",".join(format(item, ".10g") for item in values) + "]"

        return process

    def result_processor(self, dialect: object, coltype: object):
        def process(value: object) -> list[float] | None:
            if value is None:
                return None
            if isinstance(value, (list, tuple)):
                return [float(item) for item in value]

            raw_value = str(value).strip().strip("[]")
            return [float(item) for item in raw_value.split(",") if item]

        return process

    class comparator_factory(UserDefinedType.Comparator):
        def cosine_distance(self, value: Sequence[float]):
            return self.expr.op("<=>", return_type=Float())(
                bindparam(None, value, type_=self.type),
            )


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    email: str = Field(unique=True, index=True, max_length=255, nullable=False)
    hashed_password: str = Field(nullable=False)
    is_active: bool = Field(default=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    documents: list["Document"] = Relationship(back_populates="user")


# ---------------------------------------------------------------------------
# User Preferences
# ---------------------------------------------------------------------------

class UserPreferences(SQLModel, table=True):
    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "scheduler_algorithm IN ('sm2', 'fsrs')",
            name="ck_user_preferences_scheduler_algorithm",
        ),
        CheckConstraint(
            "desired_retention >= 0.70 AND desired_retention <= 0.97",
            name="ck_user_preferences_desired_retention",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    clerk_user_id: str = Field(unique=True, index=True, nullable=False)
    theme: str = Field(default="system")
    daily_review_goal: int = Field(default=20)
    # 2.5 is standard SM-2. Lower = harder (cards appear sooner).
    sm2_aggressiveness: float = Field(default=2.5) 
    scheduler_algorithm: str = Field(
        default="sm2",
        max_length=16,
        nullable=False,
        sa_column_kwargs={"server_default": text("'sm2'")},
    )
    desired_retention: float = Field(
        default=0.90,
        nullable=False,
        sa_column_kwargs={"server_default": text("0.90")},
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


class Document(SQLModel, table=True):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "active_index_page_cursor >= 0",
            name="ck_documents_active_index_page_cursor_nonnegative",
        ),
        CheckConstraint(
            "pending_index_generation IS NULL OR "
            "pending_index_generation > active_index_generation",
            name="ck_documents_pending_index_generation_newer",
        ),
        CheckConstraint(
            "(pending_index_generation IS NULL AND "
            "pending_index_started_at IS NULL AND "
            "pending_index_heartbeat_at IS NULL AND "
            "pending_index_lease_token IS NULL AND "
            "pending_index_page_cursor IS NULL) OR "
            "(pending_index_generation IS NOT NULL AND "
            "pending_index_started_at IS NOT NULL AND "
            "pending_index_heartbeat_at IS NOT NULL AND "
            "pending_index_lease_token IS NOT NULL AND "
            "pending_index_page_cursor IS NOT NULL AND "
            "pending_index_page_cursor >= 0)",
            name="ck_documents_pending_index_lease_consistent",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        nullable=True,
        index=True,
    )
    clerk_user_id: Optional[str] = Field(default=None, index=True)
    filename: str = Field(max_length=255, nullable=False)
    file_url: str = Field(max_length=1024, nullable=False)
    status: DocumentStatus = Field(
        default=DocumentStatus.PENDING,
        sa_column=Column(SAEnum(DocumentStatus), nullable=False),
    )
    page_count: Optional[int] = Field(default=None)
    file_size_bytes: Optional[int] = Field(default=None)
    active_index_generation: int = Field(default=1, ge=1, nullable=False)
    active_index_page_cursor: int = Field(default=0, ge=0, nullable=False)
    pending_index_generation: Optional[int] = Field(default=None, ge=1, nullable=True)
    pending_index_started_at: Optional[datetime] = Field(default=None, nullable=True)
    pending_index_heartbeat_at: Optional[datetime] = Field(default=None, nullable=True)
    pending_index_lease_token: Optional[uuid.UUID] = Field(default=None, nullable=True)
    pending_index_page_cursor: Optional[int] = Field(default=None, ge=0, nullable=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    user: Optional[User] = Relationship(back_populates="documents")
    summary: Optional["Summary"] = Relationship(back_populates="document")
    chunks: list["DocumentChunk"] = Relationship(back_populates="document")
    flashcards: list["Flashcard"] = Relationship(back_populates="document")
    flashcard_reviews: list["FlashcardReview"] = Relationship(
        back_populates="document",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    quiz: Optional["Quiz"] = Relationship(back_populates="document")
    quiz_attempts: list["QuizAttempt"] = Relationship(back_populates="document")
    related_videos: list["RelatedVideo"] = Relationship(back_populates="document")
    annotations: list["StudyAnnotation"] = Relationship(back_populates="document")
    ai_history_items: list["AIHistory"] = Relationship(back_populates="document")
    ai_conversations: list["AIConversation"] = Relationship(back_populates="document")
    study_set_links: list["StudySetDocument"] = Relationship(
        back_populates="document",
        sa_relationship_kwargs={"passive_deletes": True},
    )


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


class Summary(SQLModel, table=True):
    __tablename__ = "summaries"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", unique=True, nullable=False, index=True
    )
    content: str = Field(nullable=False)  # Plain text summary from Gemini
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="summary")


# ---------------------------------------------------------------------------
# Flashcard
# ---------------------------------------------------------------------------


class Flashcard(SQLModel, table=True):
    __tablename__ = "flashcards"
    __table_args__ = (
        CheckConstraint(
            "fsrs_state IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcards_fsrs_state",
        ),
        CheckConstraint(
            "fsrs_stability IS NULL OR fsrs_stability > 0",
            name="ck_flashcards_fsrs_stability",
        ),
        CheckConstraint(
            "fsrs_difficulty IS NULL OR (fsrs_difficulty >= 1.0 AND fsrs_difficulty <= 10.0)",
            name="ck_flashcards_fsrs_difficulty",
        ),
        CheckConstraint(
            "fsrs_lapses >= 0",
            name="ck_flashcards_fsrs_lapses",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    front: str = Field(nullable=False)  # Question / concept
    back: str = Field(nullable=False)   # Answer / explanation
    order_index: int = Field(default=0, nullable=False)
    
    # Spaced Repetition System (SRS) fields
    next_review_date: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    interval: int = Field(default=0, nullable=False)  # Days until next review
    repetition: int = Field(default=0, nullable=False) # Number of consecutive successful reviews
    easiness_factor: float = Field(default=2.5, nullable=False) # SM-2 easiness factor multiplier

    # FSRS-6 shadow / active scheduling fields
    fsrs_state: str = Field(
        default="new",
        max_length=16,
        nullable=False,
        sa_column_kwargs={"server_default": text("'new'")},
    )
    fsrs_stability: Optional[float] = Field(default=None, nullable=True)
    fsrs_difficulty: Optional[float] = Field(default=None, nullable=True)
    fsrs_lapses: int = Field(
        default=0,
        nullable=False,
        sa_column_kwargs={"server_default": text("0")},
    )
    fsrs_last_review_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    fsrs_next_review_date: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="flashcards")
    reviews: list["FlashcardReview"] = Relationship(
        back_populates="flashcard",
        sa_relationship_kwargs={"passive_deletes": True},
    )


# ---------------------------------------------------------------------------
# FlashcardReview
# ---------------------------------------------------------------------------


class FlashcardReview(SQLModel, table=True):
    __tablename__ = "flashcard_reviews"
    __table_args__ = (
        CheckConstraint(
            "rating IN ('again', 'hard', 'good', 'easy')",
            name="ck_flashcard_reviews_rating",
        ),
        CheckConstraint(
            "scheduler_used IN ('sm2', 'fsrs')",
            name="ck_flashcard_reviews_scheduler_used",
        ),
        CheckConstraint(
            "elapsed_days >= 0",
            name="ck_flashcard_reviews_elapsed_days",
        ),
        CheckConstraint(
            "scheduled_days >= 1",
            name="ck_flashcard_reviews_scheduled_days",
        ),
        CheckConstraint(
            "review_duration_ms IS NULL OR "
            "(review_duration_ms >= 0 AND review_duration_ms <= 3600000)",
            name="ck_flashcard_reviews_duration_ms",
        ),
        CheckConstraint(
            "state_before IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_state_before",
        ),
        CheckConstraint(
            "state_after IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_state_after",
        ),
        CheckConstraint(
            "stability_after IS NULL OR stability_after > 0",
            name="ck_flashcard_reviews_stability_after",
        ),
        CheckConstraint(
            "difficulty_after IS NULL OR "
            "(difficulty_after >= 1.0 AND difficulty_after <= 10.0)",
            name="ck_flashcard_reviews_difficulty_after",
        ),
        CheckConstraint(
            "shadow_scheduled_days IS NULL OR shadow_scheduled_days >= 1",
            name="ck_flashcard_reviews_shadow_scheduled_days",
        ),
        CheckConstraint(
            "shadow_stability IS NULL OR shadow_stability > 0",
            name="ck_flashcard_reviews_shadow_stability",
        ),
        CheckConstraint(
            "shadow_difficulty IS NULL OR "
            "(shadow_difficulty >= 1.0 AND shadow_difficulty <= 10.0)",
            name="ck_flashcard_reviews_shadow_difficulty",
        ),
        CheckConstraint(
            "shadow_state IS NULL OR "
            "shadow_state IN ('new', 'learning', 'review', 'relearning')",
            name="ck_flashcard_reviews_shadow_state",
        ),
        Index(
            "ix_flashcard_reviews_flashcard_reviewed_at",
            "flashcard_id",
            text("reviewed_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_flashcard_reviews_document_reviewed_at",
            "document_id",
            text("reviewed_at DESC"),
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        nullable=False,
    )
    flashcard_id: uuid.UUID = Field(
        foreign_key="flashcards.id",
        ondelete="CASCADE",
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id",
        ondelete="CASCADE",
        nullable=False,
    )
    rating: str = Field(max_length=16, nullable=False)
    scheduler_used: str = Field(max_length=16, nullable=False)
    reviewed_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )
    elapsed_days: float = Field(nullable=False)
    scheduled_days: int = Field(nullable=False)
    review_duration_ms: Optional[int] = Field(default=None, nullable=True)
    state_before: str = Field(max_length=16, nullable=False)
    state_after: str = Field(max_length=16, nullable=False)
    stability_after: Optional[float] = Field(default=None, nullable=True)
    difficulty_after: Optional[float] = Field(default=None, nullable=True)
    shadow_scheduled_days: Optional[int] = Field(default=None, nullable=True)
    shadow_stability: Optional[float] = Field(default=None, nullable=True)
    shadow_difficulty: Optional[float] = Field(default=None, nullable=True)
    shadow_state: Optional[str] = Field(default=None, max_length=16, nullable=True)

    flashcard: Optional[Flashcard] = Relationship(back_populates="reviews")
    document: Optional[Document] = Relationship(back_populates="flashcard_reviews")


# ---------------------------------------------------------------------------
# DocumentChunk
# ---------------------------------------------------------------------------


class DocumentChunk(SQLModel, table=True):
    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint(
            "index_generation > 0",
            name="ck_document_chunks_positive_generation",
        ),
        CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="ck_document_chunks_positive_page",
        ),
        UniqueConstraint(
            "document_id",
            "index_generation",
            "order_index",
            name="uq_document_chunks_document_generation_order",
        ),
        Index(
            "ix_document_chunks_document_generation",
            "document_id",
            "index_generation",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    order_index: int = Field(default=0, nullable=False)
    index_generation: int = Field(default=1, ge=1, nullable=False)
    page_number: Optional[int] = Field(default=None, ge=1, nullable=True)
    content: str = Field(nullable=False)
    embedding: list[float] | None = Field(
        default=None,
        sa_column=Column(Vector(768), nullable=True),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="chunks")


# ---------------------------------------------------------------------------
# Quiz
# ---------------------------------------------------------------------------


class Quiz(SQLModel, table=True):
    __tablename__ = "quizzes"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", unique=True, nullable=False, index=True
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="quiz")
    questions: list["QuizQuestion"] = Relationship(back_populates="quiz")


# ---------------------------------------------------------------------------
# QuizQuestion
# ---------------------------------------------------------------------------


class QuizQuestion(SQLModel, table=True):
    __tablename__ = "quiz_questions"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    quiz_id: uuid.UUID = Field(foreign_key="quizzes.id", nullable=False, index=True)
    question: str = Field(nullable=False)
    # Stored as JSON array string: ["Option A", "Option B", "Option C", "Option D"]
    options: str = Field(nullable=False)
    correct_answer_index: int = Field(nullable=False)  # 0-based index
    explanation: str = Field(nullable=False)
    order_index: int = Field(default=0, nullable=False)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    quiz: Optional[Quiz] = Relationship(back_populates="questions")


# ---------------------------------------------------------------------------
# QuizAttempt
# ---------------------------------------------------------------------------


class QuizAttempt(SQLModel, table=True):
    __tablename__ = "quiz_attempts"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    score: int = Field(nullable=False)
    total_questions: int = Field(nullable=False)
    incorrect_question_ids: str = Field(nullable=False, default="[]")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    document: Optional[Document] = Relationship(back_populates="quiz_attempts")


# ---------------------------------------------------------------------------
# RelatedVideo
# ---------------------------------------------------------------------------


class RelatedVideo(SQLModel, table=True):
    __tablename__ = "related_videos"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    title: str = Field(nullable=False)
    channel_title: str = Field(nullable=False)
    video_id: str = Field(nullable=False)
    url: str = Field(nullable=False)
    thumbnail_url: str = Field(nullable=False)
    description: str = Field(nullable=False)
    relevance_reason: str = Field(nullable=False)
    published_at: str = Field(default="", nullable=False)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="related_videos")


# ---------------------------------------------------------------------------
# StudyAnnotation
# ---------------------------------------------------------------------------


class StudyAnnotation(SQLModel, table=True):
    __tablename__ = "study_annotations"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    block_id: str = Field(nullable=False)
    selected_text: str = Field(nullable=False)
    start_offset: int = Field(nullable=False)
    end_offset: int = Field(nullable=False)
    type: str = Field(nullable=False)  # highlight, underline, note
    color: Optional[str] = Field(default=None)
    underline_color: Optional[str] = Field(default=None)
    note_content: Optional[str] = Field(default=None)
    deleted_at: Optional[datetime] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="annotations")


# ---------------------------------------------------------------------------
# AIHistory
# ---------------------------------------------------------------------------


class AIHistory(SQLModel, table=True):
    __tablename__ = "ai_history"

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id", nullable=False, index=True
    )
    source: str = Field(nullable=False)  # selection, highlight, underline, note, general
    source_text: str = Field(default="", nullable=False)
    note_content: Optional[str] = Field(default=None)
    question: str = Field(nullable=False)
    mode: str = Field(nullable=False)
    answer: str = Field(nullable=False)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    # Relationships
    document: Optional[Document] = Relationship(back_populates="ai_history_items")


# ---------------------------------------------------------------------------
# Persistent AI conversations
# ---------------------------------------------------------------------------


class AIConversation(SQLModel, table=True):
    __tablename__ = "ai_conversations"
    __table_args__ = (
        Index("ix_ai_conversations_owner_updated", "clerk_user_id", "updated_at"),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    clerk_user_id: str = Field(max_length=255, nullable=False, index=True)
    document_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="documents.id",
        ondelete="CASCADE",
        nullable=True,
        index=True,
    )
    title: Optional[str] = Field(default=None, max_length=160, nullable=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    document: Optional[Document] = Relationship(back_populates="ai_conversations")
    messages: list["AIMessage"] = Relationship(
        back_populates="conversation",
        sa_relationship_kwargs={"passive_deletes": True},
    )


class AIMessage(SQLModel, table=True):
    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user', 'assistant', 'system')",
            name="ck_ai_messages_role",
        ),
        CheckConstraint(
            "retrieval_mode IN ('document', 'web', 'hybrid')",
            name="ck_ai_messages_retrieval_mode",
        ),
        CheckConstraint(
            "interaction_mode IN ('explain', 'tutor')",
            name="ck_ai_messages_interaction_mode",
        ),
        CheckConstraint(
            "status IN ('ANSWERED', 'PARTIALLY_ANSWERED', 'INSUFFICIENT_EVIDENCE', 'OUT_OF_SCOPE', 'FAILED')",
            name="ck_ai_messages_status",
        ),
        UniqueConstraint(
            "conversation_id",
            "sequence_number",
            name="uq_ai_messages_conversation_sequence",
        ),
        Index(
            "ix_ai_messages_conversation_created_id",
            "conversation_id",
            "created_at",
            "id",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    conversation_id: uuid.UUID = Field(
        foreign_key="ai_conversations.id",
        ondelete="CASCADE",
        nullable=False,
        index=True,
    )
    sequence_number: int = Field(ge=1, nullable=False)
    role: str = Field(max_length=16, nullable=False)
    content: str = Field(nullable=False)
    selected_text: Optional[str] = Field(default=None, nullable=True)
    retrieval_mode: str = Field(default="document", max_length=16, nullable=False)
    interaction_mode: str = Field(
        default="explain",
        max_length=16,
        nullable=False,
        sa_column_kwargs={"server_default": text("'explain'")},
    )
    status: str = Field(default="ANSWERED", max_length=32, nullable=False)
    suggested_followups: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    tutor_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True), nullable=False))

    conversation: Optional[AIConversation] = Relationship(back_populates="messages")
    citations: list["AIMessageCitation"] = Relationship(
        back_populates="message",
        sa_relationship_kwargs={"passive_deletes": True},
    )


class AIMessageCitation(SQLModel, table=True):
    __tablename__ = "ai_message_citations"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('document', 'web')",
            name="ck_ai_message_citations_source_type",
        ),
        CheckConstraint(
            "citation_index > 0",
            name="ck_ai_message_citations_positive_index",
        ),
        CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="ck_ai_message_citations_positive_page",
        ),
        CheckConstraint(
            "(quote IS NULL AND quote_start IS NULL AND quote_end IS NULL) "
            "OR (quote IS NOT NULL AND quote_start IS NOT NULL AND quote_end IS NOT NULL)",
            name="ck_ai_message_citations_quote_fields_all_or_none",
        ),
        CheckConstraint(
            "quote_start IS NULL OR (quote_start >= 0 AND quote_end > quote_start)",
            name="ck_ai_message_citations_quote_range",
        ),
        UniqueConstraint(
            "message_id",
            "citation_index",
            name="uq_ai_message_citations_message_index",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        nullable=False,
    )
    message_id: uuid.UUID = Field(
        foreign_key="ai_messages.id",
        ondelete="CASCADE",
        nullable=False,
        index=True,
    )
    citation_index: int = Field(ge=1, nullable=False)
    source_type: str = Field(max_length=16, nullable=False)
    title: str = Field(max_length=255, nullable=False)
    url: Optional[str] = Field(default=None, max_length=2048, nullable=True)
    document_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="documents.id",
        ondelete="SET NULL",
        nullable=True,
        index=True,
    )
    chunk_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="document_chunks.id",
        ondelete="SET NULL",
        nullable=True,
        index=True,
    )
    page_number: Optional[int] = Field(default=None, ge=1, nullable=True)
    excerpt: Optional[str] = Field(default=None, nullable=True)
    quote: Optional[str] = Field(default=None, nullable=True)
    quote_start: Optional[int] = Field(default=None, ge=0, nullable=True)
    quote_end: Optional[int] = Field(default=None, gt=0, nullable=True)

    message: Optional[AIMessage] = Relationship(back_populates="citations")


# ---------------------------------------------------------------------------
# StudySet / StudySetDocument / ExamGoal (Phase F5 Exam Planner)
# ---------------------------------------------------------------------------


class StudySet(SQLModel, table=True):
    __tablename__ = "study_sets"
    __table_args__ = (
        CheckConstraint(
            "length(trim(title)) >= 1",
            name="ck_study_sets_title_nonempty",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        nullable=False,
    )
    clerk_user_id: str = Field(index=True, nullable=False)
    title: str = Field(max_length=160, nullable=False)
    description: Optional[str] = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )

    documents: list["StudySetDocument"] = Relationship(
        back_populates="study_set",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    exam_goals: list["ExamGoal"] = Relationship(
        back_populates="study_set",
        sa_relationship_kwargs={"passive_deletes": True},
    )


class StudySetDocument(SQLModel, table=True):
    __tablename__ = "study_set_documents"
    __table_args__ = (
        UniqueConstraint(
            "study_set_id",
            "document_id",
            name="uq_study_set_documents_set_doc",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        nullable=False,
    )
    study_set_id: uuid.UUID = Field(
        foreign_key="study_sets.id",
        ondelete="CASCADE",
        nullable=False,
        index=True,
    )
    document_id: uuid.UUID = Field(
        foreign_key="documents.id",
        ondelete="CASCADE",
        nullable=False,
        index=True,
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )

    study_set: Optional[StudySet] = Relationship(back_populates="documents")
    document: Optional[Document] = Relationship(back_populates="study_set_links")


class ExamGoal(SQLModel, table=True):
    __tablename__ = "exam_goals"
    __table_args__ = (
        CheckConstraint(
            "length(trim(title)) >= 1",
            name="ck_exam_goals_title_nonempty",
        ),
        CheckConstraint(
            "target_readiness >= 0.50 AND target_readiness <= 0.99",
            name="ck_exam_goals_target_readiness",
        ),
        CheckConstraint(
            "daily_study_minutes IS NULL OR "
            "(daily_study_minutes >= 5 AND daily_study_minutes <= 480)",
            name="ck_exam_goals_daily_study_minutes",
        ),
        CheckConstraint(
            "status IN ('active', 'completed', 'archived')",
            name="ck_exam_goals_status",
        ),
        Index(
            "ix_exam_goals_user_status_date",
            "clerk_user_id",
            "status",
            "exam_date",
        ),
    )

    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        nullable=False,
    )
    clerk_user_id: str = Field(index=True, nullable=False)
    study_set_id: uuid.UUID = Field(
        foreign_key="study_sets.id",
        ondelete="CASCADE",
        nullable=False,
        index=True,
    )
    title: str = Field(max_length=160, nullable=False)
    exam_date: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    target_readiness: float = Field(
        default=0.85,
        nullable=False,
        sa_column_kwargs={"server_default": text("0.85")},
    )
    daily_study_minutes: Optional[int] = Field(default=None, nullable=True)
    status: str = Field(
        default="active",
        max_length=16,
        nullable=False,
        sa_column_kwargs={"server_default": text("'active'")},
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )

    study_set: Optional[StudySet] = Relationship(back_populates="exam_goals")
