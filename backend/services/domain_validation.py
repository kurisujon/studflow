import logging
import re
import threading

from schemas.domain import (
    CitationSupportLevel,
    DomainSummary,
    DomainTopicDetail,
    DomainFlashcard,
    DomainQuizQuestion,
    DomainConversationAnswer,
    DomainGroundedClaim,
    ClaimProvenance,
    ConversationAnswerMode,
    ConversationGenerationPath,
    DomainTutorAnswer,
    TutorStage,
)
from services.ai_service import (
    ComprehensiveSummary,
    DocumentQuestionAnswer,
    FlashcardPayload,
    QuizQuestionPayload,
    ConversationAnswer,
    SelectionExplanation,
    SuggestedFlashcard,
    SupportingChunk,
    TutorTurnAnswer,
)


logger = logging.getLogger(__name__)

_SANITIZER_COUNTER_LOCK = threading.Lock()
_sanitizer_fired_count = 0

_CODE_SPAN_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]+`)")

_SELECTION_EXPLANATION_FALLBACK = "Explanation unavailable for the selected text."
_DOCUMENT_ANSWER_FALLBACK = "No grounded answer could be generated."


def _sanitize_prose_segment(text: str, *, strip_bare_urls: bool) -> str:
    if not text:
        return ""

    def _replace_markdown_link(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        if _DANGEROUS_URI_RE.search(label) or _PROTOCOL_RELATIVE_URL_RE.search(label):
            return ""
        if strip_bare_urls and _BARE_URL_RE.fullmatch(label):
            return ""
        return label

    cleaned = _MARKDOWN_IMAGE_RE.sub("", text)
    cleaned = _MARKDOWN_LINK_RE.sub(_replace_markdown_link, cleaned)
    cleaned = _DANGEROUS_URI_RE.sub("", cleaned)
    cleaned = _PROTOCOL_RELATIVE_URL_RE.sub("", cleaned)
    if strip_bare_urls:
        cleaned = _BARE_URL_RE.sub("", cleaned)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


def get_sanitizer_fired_count() -> int:
    """Return how many times sanitize_model_text altered non-trivial content."""
    with _SANITIZER_COUNTER_LOCK:
        return _sanitizer_fired_count


def reset_sanitizer_fired_count() -> None:
    """Reset the observable sanitizer-fired counter (for test isolation)."""
    global _sanitizer_fired_count
    with _SANITIZER_COUNTER_LOCK:
        _sanitizer_fired_count = 0


def _record_sanitizer_fired(*, strip_bare_urls: bool, raw_len: int, cleaned_len: int) -> None:
    global _sanitizer_fired_count
    with _SANITIZER_COUNTER_LOCK:
        _sanitizer_fired_count += 1
        total = _sanitizer_fired_count
    logger.warning(
        "output_sanitizer_fired total=%d strip_bare_urls=%s raw_len=%d cleaned_len=%d",
        total,
        strip_bare_urls,
        raw_len,
        cleaned_len,
    )


def sanitize_model_text(text: str, *, strip_bare_urls: bool = False) -> str:
    """Strip markdown images, unwrap markdown links, block dangerous URI schemes,
    and optionally remove bare http(s)/www URLs (used on chat paths).

    Fenced and inline code spans are preserved untouched so bare URLs and `//`
    inside code snippets are not corrupted.
    """
    if not text:
        return ""

    parts = _CODE_SPAN_RE.split(text)
    if len(parts) == 1:
        cleaned = _sanitize_prose_segment(parts[0], strip_bare_urls=strip_bare_urls).strip()
    else:
        sanitized_parts: list[str] = []
        for index, part in enumerate(parts):
            if index % 2 == 1:
                sanitized_parts.append(part)
            else:
                sanitized_parts.append(
                    _sanitize_prose_segment(part, strip_bare_urls=strip_bare_urls)
                )
        joined = "".join(sanitized_parts)
        cleaned = re.sub(r"\n{3,}", "\n\n", joined).strip()

    if cleaned != text.strip():
        _record_sanitizer_fired(
            strip_bare_urls=strip_bare_urls,
            raw_len=len(text),
            cleaned_len=len(cleaned),
        )
    return cleaned


def validate_summary(raw: ComprehensiveSummary) -> DomainSummary:
    """Validates and sanitizes a raw ComprehensiveSummary from the LLM."""
    return DomainSummary(
        overall_overview=sanitize_model_text(raw.overall_overview),
        detailed_sections=[
            DomainTopicDetail(
                topic_title=sanitize_model_text(topic.topic_title),
                key_points=[sanitize_model_text(point) for point in topic.key_points],
                important_terms_and_definitions=[
                    sanitize_model_text(term)
                    for term in topic.important_terms_and_definitions
                ],
            )
            for topic in raw.detailed_sections
        ],
    )


def validate_flashcards(raw_flashcards: list[FlashcardPayload]) -> list[DomainFlashcard]:
    """Validates, sanitizes, and filters a list of raw FlashcardPayloads."""
    valid_cards = []
    for raw in raw_flashcards:
        try:
            valid_cards.append(
                DomainFlashcard(
                    front=sanitize_model_text(raw.front),
                    back=sanitize_model_text(raw.back),
                )
            )
        except ValueError:
            # Drop invalid flashcards
            continue
    return valid_cards


def validate_quiz(raw_quiz: list[QuizQuestionPayload]) -> list[DomainQuizQuestion]:
    """Validates, sanitizes, and filters a list of raw QuizQuestionPayloads."""
    valid_questions = []
    for raw in raw_quiz:
        try:
            valid_questions.append(
                DomainQuizQuestion(
                    question=sanitize_model_text(raw.question),
                    options=[sanitize_model_text(opt) for opt in raw.options],
                    correct_answer_index=raw.correct_answer_index,
                    explanation=sanitize_model_text(raw.explanation),
                )
            )
        except ValueError:
            # Drop invalid questions
            continue
    return valid_questions


def validate_selection_explanation(raw: SelectionExplanation) -> SelectionExplanation:
    """Sanitize structured selection/note explanation outputs without raising."""
    selected_text = sanitize_model_text(raw.selected_text)
    simplified = (
        sanitize_model_text(raw.simplified_explanation)
        or _SELECTION_EXPLANATION_FALLBACK
    )
    beginner = sanitize_model_text(raw.beginner_explanation) or simplified
    return SelectionExplanation(
        selected_text=selected_text,
        simplified_explanation=simplified,
        beginner_explanation=beginner,
        example=sanitize_model_text(raw.example),
        related_terms=[
            cleaned
            for term in raw.related_terms
            if (cleaned := sanitize_model_text(term))
        ],
        suggested_flashcard=SuggestedFlashcard(
            front=sanitize_model_text(raw.suggested_flashcard.front)
            or selected_text
            or "Key concept",
            back=sanitize_model_text(raw.suggested_flashcard.back) or simplified,
        ),
    )


def validate_document_question_answer(raw: DocumentQuestionAnswer) -> DocumentQuestionAnswer:
    """Sanitize structured Ask-AI document Q&A outputs without raising."""
    answer_text = sanitize_model_text(raw.answer) or _DOCUMENT_ANSWER_FALLBACK
    return DocumentQuestionAnswer(
        answer=answer_text,
        key_points=[
            cleaned
            for point in raw.key_points
            if (cleaned := sanitize_model_text(point))
        ],
        related_terms=[
            cleaned
            for term in raw.related_terms
            if (cleaned := sanitize_model_text(term))
        ],
        suggested_flashcard=SuggestedFlashcard(
            front=sanitize_model_text(raw.suggested_flashcard.front) or "Key concept",
            back=sanitize_model_text(raw.suggested_flashcard.back) or answer_text,
        ),
        supporting_chunks=[
            SupportingChunk(
                chunk_index=chunk.chunk_index,
                excerpt=sanitize_model_text(chunk.excerpt),
                relevance_reason=sanitize_model_text(chunk.relevance_reason),
            )
            for chunk in raw.supporting_chunks
        ],
    )


from typing import Set

_SOURCE_UNIT_LABEL = (
    r"(?:\d+|[IVXLCDM]+|[A-Z]|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
)

_SOURCE_BOUND_GENERAL_CLAIM_PATTERNS = (
    re.compile(r"\b(?:the|this|that|our|your|my|uploaded|selected|highlighted|provided)\s+(?:document|paper|file|upload|material|source|report|article|chapter|passage|text|table|figure|chart|study)\b", re.IGNORECASE),
    re.compile(r"\b(?:selected|highlighted|provided)\s+values?\b", re.IGNORECASE),
    re.compile(r"\b(?:document|paper|file|upload|material|source|report|article|chapter|passage|table|figure|chart)\s+(?:reports?|reported|shows?|showed|states?|stated|lists?|listed|uses?|used|calculates?|calculated|defines?|defined|labels?|labeled)\b", re.IGNORECASE),
    re.compile(r"\b(?:reported|shown|stated|listed|calculated|defined|labeled)\s+(?:in|by|from)\s+(?:the|this|that|your|uploaded|selected|highlighted)?\s*(?:document|material|source|passage|table|figure|chart)\b", re.IGNORECASE),
    re.compile(r"\b(?:your|uploaded|selected|highlighted)\s+(?:reported\s+)?(?:mean|value|values|method|methodology|label|labels|result|results|q)\b", re.IGNORECASE),
    re.compile(r"\b(?:the|this|that)\s+reported\s+(?:mean|value|values|method|methodology|label|labels|result|results|q)\b", re.IGNORECASE),
    re.compile(r"\b(?:mean|value|values|method|methodology|label|labels|result|results|q)\s+(?:in|from)\s+(?:the|this|that|your|uploaded|selected|highlighted)\s+(?:document|material|source|passage|table|figure|chart)\b", re.IGNORECASE),
    re.compile(r"\b(?:a|the|this|that|our)\s+study\s+(?:reports?|reported|shows?|showed|states?|stated|found|finds)\b", re.IGNORECASE),
    re.compile(r"\bit\s+(?:reports?|reported|shows?|showed|states?|stated|found|finds)\b", re.IGNORECASE),
    re.compile(r"\bour\s+analysis\s+(?:reports?|reported|shows?|showed|states?|stated|found|finds)\b", re.IGNORECASE),
    re.compile(r"\b(?:participants?|respondents?|subjects?|authors?|researchers?)\s+(?:averaged|had|were|found|reported|showed)\b", re.IGNORECASE),
    re.compile(r"\b(?:the\s+)?recorded\s+(?:average|mean|value|result|results)\b", re.IGNORECASE),
    re.compile(r"\b(?:in\s+)?(?:this|the|our)\s+(?:dataset|data|study|analysis|experiment|survey)\b", re.IGNORECASE),
    re.compile(r"\bin\s+(?:this|the|our)\s+sample\b", re.IGNORECASE),
    re.compile(r"\b(?:the|these|those|our)\s+(?:results?|data|dataset|authors?|researchers?|participants?)\b", re.IGNORECASE),
    re.compile(r"\b(?:sample|dataset|data|results?)\s+(?:had|has|were|was|shows?|showed|indicates?|indicated|yielded)\b", re.IGNORECASE),
    re.compile(r"\bgroup\s+[A-Za-z0-9_-]+\s+(?:had|has|reported|showed)\b", re.IGNORECASE),
    re.compile(rf"\b(?:report|article|chapter|section|page)\s+{_SOURCE_UNIT_LABEL}\b", re.IGNORECASE),
    re.compile(r"\b(?:the\s+)?(?:methodology|method)\s+(?:used|employed|included|was)\b", re.IGNORECASE),
    re.compile(r"\b(?:the\s+)?findings?\s+(?:indicate|indicated|show|showed|suggest|suggested|reveal|revealed)\b", re.IGNORECASE),
    re.compile(r"\b(?:the\s+)?intervention\s+(?:reduced|increased|improved|worsened|caused|resulted)\b", re.IGNORECASE),
    re.compile(r"\b(?:there|it)\s+(?:was|were)\b", re.IGNORECASE),
    re.compile(r"\b(?:sample mean|q\d+)\s+(?:was|were|equaled)\b", re.IGNORECASE),
    re.compile(r"\b(?:sample mean|q\d+)\s+is\s+(?=[-+]?\d)", re.IGNORECASE),
    re.compile(r"\b(?:mean|average|median|standard deviation|variance)\s+(?:was|were|equaled)\b", re.IGNORECASE),
    re.compile(r"\b(?:people|participants?|respondents?|subjects?)\s+(?:took part|were included|participated)\b", re.IGNORECASE),
)

_SOURCE_SPECIFIC_QUESTION_PATTERNS = (
    re.compile(r"\baccording to\s+(?:this|the|my)\s+(?:uploaded\s+)?(?:document|material|source|upload|paper)\b", re.IGNORECASE),
    re.compile(r"\bbased on\s+(?:this|the|my)\s+(?:uploaded\s+)?(?:document|material|source|upload|paper)\b", re.IGNORECASE),
    re.compile(r"\b(?:in|from|does)\s+(?:this|the|my)\s+(?:uploaded\s+)?(?:document|material|source|paper)\b", re.IGNORECASE),
    re.compile(r"\b(?:the|this|that|my|your|uploaded|selected|highlighted)\s+(?:document|paper|report|article|chapter|passage|table|figure|chart)\b", re.IGNORECASE),
    re.compile(r"\b(?:this|that|my|your|uploaded|selected|highlighted)\s+(?:material|source)\b", re.IGNORECASE),
    re.compile(r"\bdescriptives?\s+table\b", re.IGNORECASE),
    re.compile(r"\b(?:mean|value|values|method|label|labels|q)\s+(?:in|from)\s+(?:the|this|that|my|your)\s+(?:table|document|paper|figure|chart|passage)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+(?:was|were)\s+(?:the\s+)?(?:average|sample mean|sample size|reported mean|reported value|recorded mean|methodology|method|result|results|q\d*)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+(?:methodology|method)\s+was\s+used\b", re.IGNORECASE),
    re.compile(r"\b(?:who\s+were|how many)\s+(?:the\s+)?(?:participants|respondents|subjects)(?:\s+were\s+there)?\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+did\s+(?:the\s+)?(?:authors?|researchers?|study|paper|report|article|chapter|results?|dataset|data)\s+(?:find|report|show|conclude)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+does\s+(?:the\s+)?(?:dataset|data|results?|paper|report|article|chapter|study|table|figure|chart)\s+(?:say|show|report|indicate|mean)\b", re.IGNORECASE),
    re.compile(r"\bhow\s+was\s+.+\s+(?:calculated|computed|measured|derived|determined|selected|recruited)\b", re.IGNORECASE),
    re.compile(r"\bhow\s+did\s+(?:the\s+)?(?:study|paper|authors?|researchers?)\s+(?:calculate|compute|measure|derive|determine|select|recruit)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+(?:exact\s+)?[A-Za-z0-9_-]+\s+value\s+was\s+reported\b", re.IGNORECASE),
    re.compile(r"^(?:describe|summarize|characterize)\s+(?:the|this)\s+(?:sample|participants?|respondents?|subjects?|method|methodology|results?)\b", re.IGNORECASE),
    re.compile(r"^(?:explain|describe|summarize|characterize)\s+(?:how\s+)?(?:the\s+)?(?:report|article|chapter|methodology|methods?|findings?|results?|sample|participants?|respondents?|subjects?|intervention|dataset|data|analysis|procedure)\b", re.IGNORECASE),
    re.compile(r"\b(?:participants?|respondents?|subjects?)\s+were\s+(?:selected|included|excluded|recruited)\b", re.IGNORECASE),
    re.compile(rf"\b(?:report|article|chapter|section|page)\s+{_SOURCE_UNIT_LABEL}\b", re.IGNORECASE),
)

_MODEL_CITATION_MARKER = re.compile(
    r"(?:\[\s*(?:[ew]_)?\d+(?:\s*,\s*(?:[ew]_)?\d+)*\s*\]|"
    r"\[(?=[^\]\n]{0,50}\d)(?=[^\]\n]{0,50}(?:source|citation|evidence|reference|ref|[ew]_))[^\]\n]+\]|"
    r"\((?=[^)\n]{0,50}\d)(?=[^)\n]{0,50}(?:source|citation|evidence|reference|ref|[ew]_))[^)\n]+\)|"
    r"【[^】\n]*\d+[^】\n]*】)",
    re.IGNORECASE,
)
_URL_BODY = r"(?:\([^()\s<>]*\)|[^\s<>()\]])+(?<![.,;:!?])"
_MARKDOWN_IMAGE_RE = re.compile(
    r"!\[[^\]\n]*\]\((?:\([^()\n]*\)|[^()\n])+\)",
)
_MARKDOWN_LINK_RE = re.compile(
    r"\[([^\]\n]+)\]\(\s*(?:https?://|www\.|//|(?:javascript|vbscript|data)\s*:)(?:\([^()\n]*\)|[^()\n])*\)",
    re.IGNORECASE,
)
_DANGEROUS_URI_RE = re.compile(
    r"\b(?:(?:javascript|vbscript)\s*:\s*(?:\([^()\s<>]*\)|[^\s<>()\]])+(?<![.,;:!?])|"
    r"data\s*:(?:[a-z0-9.+-]+/[a-z0-9.+_-]+|[,;])[^\s)\]]*(?<![.,;:!?]))",
    re.IGNORECASE,
)
_PROTOCOL_RELATIVE_URL_RE = re.compile(
    rf"(?:(?<=^)|(?<=[\s(\[\"']))//(?:[A-Za-z0-9-]+\.)+[A-Za-z]{{2,}}(?:[/?#]{_URL_BODY})?",
    re.IGNORECASE,
)
_BARE_URL_RE = re.compile(
    rf"(?:https?://{_URL_BODY}|(?<!\w)www\.[A-Za-z0-9.-]+\.[A-Za-z]{{2,}}(?:[/?#]{_URL_BODY}|[^\s<>()\]])*(?<![.,;:!?]))",
    re.IGNORECASE,
)
_EMPTY_PARENS_RE = re.compile(r"\(\s*(?:see\s*|source\s*:?\s*|link\s*:?\s*)?\)", re.IGNORECASE)
_CURRENT_SOURCE_ATTRIBUTION = re.compile(
    r"\b(?:uploaded|selected|highlighted|provided)\b|"
    r"\b(?:the|this|that|our|your|my)\s+(?:document|paper|file|upload|source|passage|table|figure|chart|study|report|article|chapter|section|page)\b",
    re.IGNORECASE,
)
_ILLUSTRATIVE_PREFIX = re.compile(
    r"^(?:(?:for example|imagine|suppose|consider|as an illustration)\b|for\s+\d)",
    re.IGNORECASE,
)


def _claim_refers_to_source_content(claim_text: str) -> bool:
    return any(
        pattern.search(claim_text)
        for pattern in _SOURCE_BOUND_GENERAL_CLAIM_PATTERNS
    )


def question_requires_document_evidence(question: str) -> bool:
    """Identify questions whose answer depends on the selected document."""
    return any(pattern.search(question) for pattern in _SOURCE_SPECIFIC_QUESTION_PATTERNS)


def _strip_model_citation_markers(claim_text: str) -> str:
    """Keep visible citation markers under deterministic renderer control."""
    cleaned = _MODEL_CITATION_MARKER.sub("", claim_text)
    return re.sub(r"\s+([.,;:!?])", r"\1", cleaned).strip()


def _strip_model_urls_and_links(claim_text: str) -> str:
    """Strip any URL or markdown link written by the model so links come solely from tool metadata."""
    return sanitize_model_text(claim_text, strip_bare_urls=True)

def _validated_hybrid_followups(
    raw: ConversationAnswer,
    available_ids: Set[str],
) -> list[str]:
    """Return only follow-ups whose declared answer path is deterministically viable."""
    validated: list[str] = []
    for candidate in raw.followup_candidates:
        # An evidence ID proves existence, not that a proposed document question is
        # answerable. Until question/evidence support has its own validator, fail closed.
        if candidate.answer_path == "document":
            continue
        evidence_ids = list(dict.fromkeys(
            evidence_id.strip()
            for evidence_id in candidate.cited_evidence_ids
            if evidence_id.strip()
        ))
        invalid_ids = [evidence_id for evidence_id in evidence_ids if evidence_id not in available_ids]
        if invalid_ids:
            raise ValueError(f"Invalid Evidence ID reference: {invalid_ids[0]}")
        question = sanitize_model_text(candidate.question, strip_bare_urls=True)[:160]
        if candidate.answer_path == "general" and (
            evidence_ids
            or _claim_refers_to_source_content(question)
            or question_requires_document_evidence(question)
        ):
            continue
        if question and question not in validated:
            validated.append(question)
    return validated[:4]


def validate_conversation_answer(
    raw: ConversationAnswer,
    available_ids: Set[str],
    *,
    generation_path: ConversationGenerationPath = ConversationGenerationPath.STRICT_DOCUMENT,
) -> DomainConversationAnswer:
    """Constrain a model proposal to the deterministic caller-selected path."""

    valid_claims = []
    has_citations = False

    for raw_claim in raw.claims:
        cleaned_claim_text = sanitize_model_text(
            _strip_model_citation_markers(raw_claim.claim_text),
            strip_bare_urls=True,
        )
        try:
            domain_claim = DomainGroundedClaim(
                claim_text=cleaned_claim_text,
                cited_evidence_ids=raw_claim.cited_evidence_ids,
                provenance=raw_claim.provenance,
            )
        except ValueError:
            # Skip claims that fail structural validation (e.g. empty strings)
            continue

        if generation_path == ConversationGenerationPath.STRICT_DOCUMENT:
            for eid in domain_claim.cited_evidence_ids:
                if not eid.startswith("e_"):
                    raise ValueError(f"Cross-provenance Evidence ID reference: {eid}")
        elif generation_path == ConversationGenerationPath.WEB:
            for eid in domain_claim.cited_evidence_ids:
                if not eid.startswith("w_"):
                    raise ValueError(f"Cross-provenance Evidence ID reference: {eid}")

        # Basic B1/B2 check: were these IDs even supplied?
        for eid in domain_claim.cited_evidence_ids:
            if eid not in available_ids:
                raise ValueError(f"Invalid Evidence ID reference: {eid}")

        if domain_claim.cited_evidence_ids:
            has_citations = True

        valid_claims.append(domain_claim)

    answer_mode = ConversationAnswerMode(raw.answer_mode)
    clarification_question = (
        sanitize_model_text(raw.clarification_question, strip_bare_urls=True) or None
        if raw.clarification_question is not None
        else None
    )

    if generation_path == ConversationGenerationPath.STRICT_DOCUMENT:
        if (
            answer_mode == ConversationAnswerMode.DOCUMENT
            and not raw.evidence_sufficient
            and not has_citations
        ):
            # Backward-compatible normalization for an older structured refusal.
            answer_mode = ConversationAnswerMode.INSUFFICIENT
            valid_claims = []
        if answer_mode == ConversationAnswerMode.INSUFFICIENT:
            if raw.evidence_sufficient or clarification_question:
                raise ValueError("Insufficient document answers cannot be complete or ask a clarification.")
            return DomainConversationAnswer(
                claims=[],
                evidence_sufficient=False,
                suggested_followups=[],
                answer_mode=answer_mode,
                generation_path=generation_path,
            )
        if answer_mode != ConversationAnswerMode.DOCUMENT or not raw.evidence_sufficient:
            raise ValueError("Strict document generation requires document answer mode.")
        if clarification_question:
            raise ValueError("Strict document answers cannot include a clarification question.")
        if not valid_claims or any(
            claim.provenance != ClaimProvenance.DOCUMENT
            for claim in valid_claims
        ):
            raise ValueError("Strict document generation permits only document claims.")
        if any(not claim.cited_evidence_ids for claim in valid_claims):
            raise ValueError("Document claims require at least one source reference.")
        # Preserve the legacy strict-validator contract. The conversation
        # orchestrator clears these untyped suggestions before persistence.
        suggested_followups = [
            cleaned
            for item in raw.suggested_followups
            if (cleaned := sanitize_model_text(item, strip_bare_urls=True)[:160])
        ]
    elif generation_path == ConversationGenerationPath.WEB:
        if (
            answer_mode == ConversationAnswerMode.WEB
            and not raw.evidence_sufficient
            and not has_citations
        ):
            answer_mode = ConversationAnswerMode.INSUFFICIENT
            valid_claims = []
        if answer_mode == ConversationAnswerMode.INSUFFICIENT:
            if raw.evidence_sufficient or clarification_question:
                raise ValueError("Insufficient web answers cannot be complete or ask a clarification.")
            return DomainConversationAnswer(
                claims=[],
                evidence_sufficient=False,
                suggested_followups=[],
                answer_mode=answer_mode,
                generation_path=generation_path,
            )
        if answer_mode != ConversationAnswerMode.WEB or not raw.evidence_sufficient:
            raise ValueError("Web generation requires web answer mode.")
        if clarification_question:
            raise ValueError("Web answers cannot include a clarification question.")
        if not valid_claims or any(
            claim.provenance != ClaimProvenance.WEB
            for claim in valid_claims
        ):
            raise ValueError("Web generation permits only web claims.")
        if any(not claim.cited_evidence_ids for claim in valid_claims):
            raise ValueError("Web claims require at least one web source reference.")
        suggested_followups = _validated_hybrid_followups(raw, available_ids)
    elif generation_path == ConversationGenerationPath.TEACHING:
        if answer_mode != ConversationAnswerMode.GENERAL or not raw.evidence_sufficient:
            raise ValueError("Teaching generation requires a complete general answer.")
        if clarification_question or not valid_claims:
            raise ValueError("Teaching generation requires claims and no clarification question.")
        for index, claim in enumerate(valid_claims):
            if claim.provenance not in {ClaimProvenance.GENERAL, ClaimProvenance.ILLUSTRATIVE}:
                raise ValueError("Teaching generation permits only general or illustrative claims.")
            if claim.cited_evidence_ids:
                raise ValueError("Teaching claims cannot cite document evidence.")
            if claim.provenance == ClaimProvenance.ILLUSTRATIVE:
                if _CURRENT_SOURCE_ATTRIBUTION.search(claim.claim_text):
                    raise ValueError("Illustrative claims cannot attribute facts to a source.")
                if not _ILLUSTRATIVE_PREFIX.search(claim.claim_text):
                    claim = claim.model_copy(
                        update={"claim_text": f"For example, {claim.claim_text}"}
                    )
                    valid_claims[index] = claim
            elif _claim_refers_to_source_content(claim.claim_text):
                raise ValueError("Teaching claims cannot assert source-specific content.")
        suggested_followups = _validated_hybrid_followups(raw, set())
    elif generation_path == ConversationGenerationPath.CLARIFICATION:
        if (
            answer_mode == ConversationAnswerMode.DOCUMENT
            and not raw.evidence_sufficient
            and not has_citations
        ):
            # Accept the legacy structured refusal shape, but discard its
            # ungrounded explanatory claim before persistence.
            answer_mode = ConversationAnswerMode.INSUFFICIENT
            valid_claims = []
        if answer_mode not in {
            ConversationAnswerMode.CLARIFICATION,
            ConversationAnswerMode.INSUFFICIENT,
        }:
            raise ValueError("Clarification generation permits only clarification or insufficient mode.")
        if raw.evidence_sufficient or valid_claims or has_citations:
            raise ValueError("Clarification generation cannot include claims or citations.")
        if answer_mode == ConversationAnswerMode.CLARIFICATION and not clarification_question:
            raise ValueError("Clarification mode requires a targeted question.")
        if answer_mode == ConversationAnswerMode.INSUFFICIENT and clarification_question:
            raise ValueError("Insufficient mode cannot include a clarification question.")
        return DomainConversationAnswer(
            claims=[],
            evidence_sufficient=False,
            suggested_followups=[],
            answer_mode=answer_mode,
            clarification_question=clarification_question,
            generation_path=generation_path,
        )
    else:
        raise ValueError("Composite answers must be assembled from independently validated paths.")

    return DomainConversationAnswer(
        claims=valid_claims,
        evidence_sufficient=raw.evidence_sufficient,
        suggested_followups=suggested_followups,
        answer_mode=answer_mode,
        clarification_question=clarification_question,
        generation_path=generation_path,
    )


_VALID_TUTOR_ASSESSMENTS = {"correct", "partial", "incorrect"}


def validate_tutor_answer(
    raw: TutorTurnAnswer,
    available_ids: Set[str],
    *,
    stage: TutorStage,
    hint_level: int,
    active_target_concept: str | None = None,
) -> DomainTutorAnswer:
    """Validate and sanitize a Socratic tutor turn under STRICT_DOCUMENT invariants."""
    if stage == "check":
        if raw.assessment not in _VALID_TUTOR_ASSESSMENTS:
            raise ValueError(
                "Tutor check stage requires assessment to be 'correct', 'partial', or 'incorrect'."
            )
        assessment = raw.assessment
    else:
        assessment = None

    cleaned_target_concept = sanitize_model_text(
        _strip_model_citation_markers(raw.target_concept),
        strip_bare_urls=True,
    )[:255]
    if not cleaned_target_concept and stage != "probe" and active_target_concept:
        cleaned_target_concept = sanitize_model_text(
            _strip_model_citation_markers(active_target_concept),
            strip_bare_urls=True,
        )[:255]
    if not cleaned_target_concept:
        raise ValueError("Tutor answer requires a non-empty target_concept.")

    if stage == "reveal" or (stage == "check" and assessment == "correct"):
        cleaned_guiding_question = None
    elif raw.guiding_question is not None:
        cleaned_guiding_question = (
            sanitize_model_text(
                _strip_model_citation_markers(raw.guiding_question),
                strip_bare_urls=True,
            )[:500]
            or None
        )
    else:
        cleaned_guiding_question = None

    valid_claims: list[DomainGroundedClaim] = []
    for raw_claim in raw.claims:
        cleaned_claim_text = sanitize_model_text(
            _strip_model_citation_markers(raw_claim.claim_text),
            strip_bare_urls=True,
        )
        try:
            domain_claim = DomainGroundedClaim(
                claim_text=cleaned_claim_text,
                cited_evidence_ids=raw_claim.cited_evidence_ids,
                provenance=raw_claim.provenance,
            )
        except ValueError:
            continue

        for eid in domain_claim.cited_evidence_ids:
            if not eid.startswith("e_"):
                raise ValueError(f"Cross-provenance Evidence ID reference: {eid}")
            if eid not in available_ids:
                raise ValueError(f"Invalid Evidence ID reference: {eid}")

        valid_claims.append(domain_claim)

    if not raw.evidence_sufficient:
        return DomainTutorAnswer(
            claims=[],
            evidence_sufficient=False,
            stage=stage,
            hint_level=hint_level,
            assessment=assessment,
            guiding_question=cleaned_guiding_question,
            target_concept=cleaned_target_concept,
            suggested_followups=[],
        )

    if not valid_claims or any(
        claim.provenance != ClaimProvenance.DOCUMENT
        for claim in valid_claims
    ):
        raise ValueError("Tutor generation permits only document claims.")
    if any(not claim.cited_evidence_ids for claim in valid_claims):
        raise ValueError("Tutor document claims require at least one source reference.")

    suggested_followups: list[str] = []
    for item in raw.suggested_followups:
        cleaned_followup = sanitize_model_text(
            _strip_model_citation_markers(item),
            strip_bare_urls=True,
        )[:160]
        if cleaned_followup and cleaned_followup not in suggested_followups:
            suggested_followups.append(cleaned_followup)
        if len(suggested_followups) == 4:
            break

    return DomainTutorAnswer(
        claims=valid_claims,
        evidence_sufficient=True,
        stage=stage,
        hint_level=hint_level,
        assessment=assessment,
        guiding_question=cleaned_guiding_question,
        target_concept=cleaned_target_concept,
        suggested_followups=suggested_followups,
    )

from schemas.domain import (
    CitationSupportLevel,
    SemanticallyValidatedAnswer,
    SemanticallyValidatedClaim,
    ValidatedCitation,
)
from services.ai_service import RawCitationEvaluation

def apply_semantic_validation(
    structurally_valid: DomainConversationAnswer,
    evaluations: list[RawCitationEvaluation]
) -> SemanticallyValidatedAnswer:
    # Map eval results for quick lookup: (claim_text, evidence_id) -> RawCitationEvaluation
    eval_map = {
        (ev.claim_text, ev.evidence_id): ev
        for ev in evaluations
    }

    semantically_valid_claims = []

    for claim in structurally_valid.claims:
        valid_citations = []
        for eid in claim.cited_evidence_ids:
            evaluation = eval_map.get((claim.claim_text, eid))
            support_level_str = evaluation.support_level if evaluation is not None else "UNSUPPORTED"
            try:
                support_level = CitationSupportLevel(support_level_str)
            except ValueError:
                support_level = CitationSupportLevel.UNSUPPORTED

            supporting_quote: str | None = None
            if (
                support_level == CitationSupportLevel.SUPPORTED
                and evaluation is not None
                and isinstance(evaluation.supporting_quote, str)
            ):
                stripped_quote = evaluation.supporting_quote.strip()
                supporting_quote = stripped_quote or None

            valid_citations.append(
                ValidatedCitation(
                    evidence_id=eid,
                    support_level=support_level,
                    supporting_quote=supporting_quote,
                )
            )

        semantically_valid_claims.append(
            SemanticallyValidatedClaim(
                claim_text=claim.claim_text,
                citations=valid_citations,
                provenance=claim.provenance,
            )
        )

    return SemanticallyValidatedAnswer(
        claims=semantically_valid_claims,
        evidence_sufficient=structurally_valid.evidence_sufficient,
        suggested_followups=structurally_valid.suggested_followups,
        answer_mode=structurally_valid.answer_mode,
        clarification_question=structurally_valid.clarification_question,
        generation_path=structurally_valid.generation_path,
    )

from schemas.ai_chat import ChatAnswerStatus
from schemas.domain import CitationSupportLevel

def filter_unsupported_claims(
    answer: SemanticallyValidatedAnswer,
) -> tuple[SemanticallyValidatedAnswer, ChatAnswerStatus]:
    if answer.generation_path == ConversationGenerationPath.CLARIFICATION and answer.answer_mode == ConversationAnswerMode.CLARIFICATION:
        return answer.model_copy(update={"suggested_followups": []}), ChatAnswerStatus.PARTIALLY_ANSWERED
    if answer.answer_mode == ConversationAnswerMode.INSUFFICIENT:
        return answer.model_copy(update={"suggested_followups": []}), ChatAnswerStatus.INSUFFICIENT_EVIDENCE

    original_count = len(answer.claims)
    if original_count == 0:
        return answer, ChatAnswerStatus.INSUFFICIENT_EVIDENCE

    kept_claims = []
    for claim in answer.claims:
        if answer.generation_path == ConversationGenerationPath.TEACHING and claim.provenance in {
            ClaimProvenance.GENERAL,
            ClaimProvenance.ILLUSTRATIVE,
        }:
            kept_claims.append(claim)
            continue
        valid_citations = [
            c for c in claim.citations
            if c.support_level == CitationSupportLevel.SUPPORTED
        ]

        if valid_citations:
            kept_claims.append(
                SemanticallyValidatedClaim(
                    claim_text=claim.claim_text,
                    citations=valid_citations,
                    provenance=claim.provenance,
                )
            )

    filtered_answer = SemanticallyValidatedAnswer(
        claims=kept_claims,
        evidence_sufficient=answer.evidence_sufficient,
        suggested_followups=answer.suggested_followups,
        answer_mode=answer.answer_mode,
        clarification_question=answer.clarification_question,
        generation_path=answer.generation_path,
    )

    if len(kept_claims) == 0:
        status = ChatAnswerStatus.INSUFFICIENT_EVIDENCE
    elif len(kept_claims) < original_count:
        status = ChatAnswerStatus.PARTIALLY_ANSWERED
    else:
        status = ChatAnswerStatus.ANSWERED

    if status != ChatAnswerStatus.ANSWERED:
        filtered_answer = filtered_answer.model_copy(update={"suggested_followups": []})

    return filtered_answer, status
