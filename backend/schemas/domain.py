import uuid
from enum import Enum
from typing import List, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class DomainTopicDetail(BaseModel):
    topic_title: str
    key_points: List[str]
    important_terms_and_definitions: List[str]

    @field_validator("topic_title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Topic title cannot be empty")
        return cleaned[:255]

    @field_validator("key_points", "important_terms_and_definitions")
    @classmethod
    def validate_lists(cls, v: List[str]) -> List[str]:
        cleaned = [item.strip() for item in v if item.strip()]
        return cleaned


class DomainSummary(BaseModel):
    overall_overview: str
    detailed_sections: List[DomainTopicDetail]

    @field_validator("overall_overview")
    @classmethod
    def validate_overview(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Overall overview cannot be empty")
        return cleaned


class DomainFlashcard(BaseModel):
    front: str
    back: str

    @field_validator("front", "back")
    @classmethod
    def validate_content(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Flashcard content cannot be empty")
        return cleaned


class DomainQuizQuestion(BaseModel):
    question: str
    options: List[str]
    correct_answer_index: int
    explanation: str

    @field_validator("question", "explanation")
    @classmethod
    def validate_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Text fields cannot be empty")
        return cleaned

    @model_validator(mode="after")
    def validate_options_and_index(self) -> "DomainQuizQuestion":
        cleaned_options = [opt.strip() for opt in self.options if opt.strip()]
        
        # We need at least 2 options
        if len(cleaned_options) < 2:
            raise ValueError("A quiz question must have at least 2 valid options")
        
        # Options must be unique (case-insensitive)
        seen = set()
        unique_opts = []
        for opt in cleaned_options:
            lower_opt = opt.lower()
            if lower_opt not in seen:
                seen.add(lower_opt)
                unique_opts.append(opt)
        
        if len(unique_opts) < 2:
             raise ValueError("A quiz question must have at least 2 unique options")

        # If deduplication removed the correct answer index or options shrunk, adjust or raise
        if self.correct_answer_index < 0 or self.correct_answer_index >= len(self.options):
            raise ValueError(f"Correct answer index {self.correct_answer_index} is out of bounds for options.")
        
        # Keep track of what the original correct answer was
        original_correct_text = self.options[self.correct_answer_index].strip()
        
        self.options = unique_opts

        # Find the new index of the correct answer
        try:
            self.correct_answer_index = self.options.index(original_correct_text)
        except ValueError:
            # If the correct answer somehow got removed (e.g. it was empty), default to 0
            self.correct_answer_index = 0

        return self


class ConversationAnswerMode(str, Enum):
    DOCUMENT = "document"
    GENERAL = "general"
    MIXED = "mixed"
    CLARIFICATION = "clarification"
    INSUFFICIENT = "insufficient"
    WEB = "web"
    TUTOR = "tutor"


class ConversationRequestScope(str, Enum):
    HYBRID = "hybrid"
    SOURCE_SPECIFIC = "source_specific"
    DOCUMENT_ONLY = "document_only"
    MIXED = "mixed"


class ConversationGenerationPath(str, Enum):
    STRICT_DOCUMENT = "strict_document"
    TEACHING = "teaching"
    CLARIFICATION = "clarification"
    COMPOSITE = "composite"
    WEB = "web"
    TUTOR = "tutor"


class ClaimProvenance(str, Enum):
    DOCUMENT = "document"
    GENERAL = "general"
    ILLUSTRATIVE = "illustrative"
    WEB = "web"


class DomainGroundedClaim(BaseModel):
    claim_text: str
    cited_evidence_ids: List[str]
    provenance: ClaimProvenance = ClaimProvenance.DOCUMENT

    @field_validator("claim_text")
    @classmethod
    def validate_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Claim text cannot be empty")
        return cleaned

    @field_validator("cited_evidence_ids")
    @classmethod
    def validate_evidence(cls, v: List[str]) -> List[str]:
        cleaned = [eid.strip() for eid in v if eid.strip()]
        # Preserve order but remove exact duplicates
        seen = set()
        unique = []
        for eid in cleaned:
            if eid not in seen:
                seen.add(eid)
                unique.append(eid)
        return unique


class DomainConversationAnswer(BaseModel):
    claims: List[DomainGroundedClaim]
    evidence_sufficient: bool
    suggested_followups: List[str]
    answer_mode: ConversationAnswerMode = ConversationAnswerMode.DOCUMENT
    clarification_question: str | None = None
    generation_path: ConversationGenerationPath = ConversationGenerationPath.STRICT_DOCUMENT

    @field_validator("suggested_followups")
    @classmethod
    def validate_followups(cls, v: List[str]) -> List[str]:
        cleaned = [followup.strip()[:160] for followup in v if followup.strip()]
        return cleaned[:4]

    @field_validator("clarification_question")
    @classmethod
    def validate_clarification(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned[:500] or None


class CitationSupportLevel(str, Enum):
    SUPPORTED = "SUPPORTED"
    PARTIAL = "PARTIAL"
    UNSUPPORTED = "UNSUPPORTED"


class ValidatedCitation(BaseModel):
    evidence_id: str
    support_level: CitationSupportLevel
    supporting_quote: str | None = None

class SemanticallyValidatedClaim(BaseModel):
    claim_text: str
    citations: List[ValidatedCitation]
    provenance: ClaimProvenance = ClaimProvenance.DOCUMENT

class SemanticallyValidatedAnswer(BaseModel):
    claims: List[SemanticallyValidatedClaim]
    evidence_sufficient: bool
    suggested_followups: List[str]
    answer_mode: ConversationAnswerMode = ConversationAnswerMode.DOCUMENT
    clarification_question: str | None = None
    generation_path: ConversationGenerationPath = ConversationGenerationPath.STRICT_DOCUMENT

import uuid

class RetrievedEvidence(BaseModel):
    chunk_id: uuid.UUID
    content: str
    page_number: int | None
    score: float

class RetrievalQuality(BaseModel):
    top_score: float | None
    mean_top_k_score: float | None
    evidence_count: int
    threshold_passed: bool

class RetrievalEvidenceSet(BaseModel):
    evidence: list[RetrievedEvidence]
    quality: RetrievalQuality


TutorStage = Literal["probe", "check", "hint", "reveal"]
TutorAssessment = Literal["correct", "partial", "incorrect"]


class TutorMetadata(BaseModel):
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
    def validate_target_concept(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("target_concept cannot be empty")
        return cleaned


class DomainTutorAnswer(BaseModel):
    claims: List[DomainGroundedClaim]
    evidence_sufficient: bool
    stage: TutorStage
    hint_level: int = Field(ge=0, le=3)
    assessment: TutorAssessment | None = None
    guiding_question: str | None = None
    target_concept: str = Field(min_length=1, max_length=255)
    suggested_followups: List[str] = Field(default_factory=list)

    @field_validator("target_concept")
    @classmethod
    def validate_target_concept(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("target_concept cannot be empty")
        return cleaned[:255]

    @field_validator("guiding_question")
    @classmethod
    def validate_guiding_question(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned[:500] or None

    @field_validator("suggested_followups")
    @classmethod
    def validate_followups(cls, value: List[str]) -> List[str]:
        cleaned = [item.strip()[:160] for item in value if item.strip()]
        return cleaned[:4]
