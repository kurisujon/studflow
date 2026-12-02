from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


MessageRole = Literal["user", "assistant", "system"]
RetrievalMode = Literal["document", "web", "hybrid"]
InteractionMode = Literal["explain", "tutor"]
TutorAction = Literal["auto", "hint", "reveal", "new_question"]
TutorStage = Literal["probe", "check", "hint", "reveal"]
TutorAssessment = Literal["correct", "partial", "incorrect"]

class ChatAnswerStatus(str, Enum):
    ANSWERED = "ANSWERED"
    PARTIALLY_ANSWERED = "PARTIALLY_ANSWERED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    FAILED = "FAILED"

CitationSourceType = Literal["document", "web"]


class CreateConversationRequest(BaseModel):
    document_id: uuid.UUID
    title: str | None = Field(default=None, max_length=160)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None


class UpdateConversationRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("title is required.")
        return normalized


class ConversationResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID | None
    title: str | None
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    conversations: list[ConversationResponse]


class CitationResponse(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    index: int = Field(ge=1)
    source_type: CitationSourceType
    title: str
    url: str | None = None
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    page_number: int | None = Field(default=None, ge=1)
    excerpt: str | None = None
    quote: str | None = None
    quote_start: int | None = Field(default=None, ge=0)
    quote_end: int | None = Field(default=None, gt=0)


class CitationPassageResponse(BaseModel):
    citation_id: uuid.UUID
    document_id: uuid.UUID | None = None
    chunk_id: uuid.UUID | None = None
    title: str
    page_number: int | None = Field(default=None, ge=1)
    order_index: int | None = Field(default=None, ge=0)
    content: str
    content_start: int = Field(ge=0)
    content_end: int = Field(ge=0)
    has_more_before: bool = False
    has_more_after: bool = False
    quote: str | None = None
    quote_start: int | None = Field(default=None, ge=0)
    quote_end: int | None = Field(default=None, gt=0)
    stale: bool = False
    note: str | None = None


class TutorMetadataResponse(BaseModel):
    stage: TutorStage
    hint_level: int = Field(ge=0, le=3)
    max_hints: int = Field(default=3, ge=1, le=3)
    assessment: TutorAssessment | None = None
    target_concept: str = Field(min_length=1, max_length=255)
    allow_hint: bool
    allow_reveal: bool
    allow_new_question: bool

    @field_validator("target_concept")
    @classmethod
    def normalize_target_concept(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("target_concept is required.")
        return normalized


class MessageResponse(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    sequence_number: int = Field(ge=1)
    role: MessageRole
    content: str
    selected_text: str | None = None
    retrieval_mode: RetrievalMode
    interaction_mode: InteractionMode = "explain"
    tutor_metadata: TutorMetadataResponse | None = None
    status: ChatAnswerStatus
    suggested_followups: list[str]
    citations: list[CitationResponse]
    created_at: datetime


class MessageListResponse(BaseModel):
    conversation: ConversationResponse
    messages: list[MessageResponse]
    next_before_sequence: int | None = None


class SendMessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    selected_text: str | None = Field(default=None, max_length=8000)
    retrieval_mode: RetrievalMode = "document"
    interaction_mode: InteractionMode = "explain"
    tutor_action: TutorAction = "auto"

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("question is required.")
        return normalized

    @field_validator("selected_text")
    @classmethod
    def normalize_selected_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def validate_tutor_action_for_mode(self) -> "SendMessageRequest":
        if self.interaction_mode == "explain" and self.tutor_action != "auto":
            raise ValueError("tutor_action is only valid when interaction_mode is 'tutor'.")
        return self


class ChatAnswer(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    answer_markdown: str
    citations: list[CitationResponse]
    suggested_followups: list[str]
    status: ChatAnswerStatus
    interaction_mode: InteractionMode = "explain"
    tutor_metadata: TutorMetadataResponse | None = None
    search_attribution_html: str | None = Field(default=None, max_length=65536)


class AICapabilitiesResponse(BaseModel):
    web_grounding_enabled: bool
    web_grounding_daily_limit: int = Field(ge=0)
    tutor_mode_enabled: bool = False
