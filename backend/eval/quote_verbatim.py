"""F2 citation supporting-quote verbatim rate evaluation harness and metric."""
from __future__ import annotations

import math
from pathlib import Path
import time
import uuid
from typing import Callable, Literal, Sequence

from pydantic import BaseModel, Field

from core.config import settings
from schemas.domain import (
    CitationSupportLevel,
    ClaimProvenance,
    SemanticallyValidatedClaim,
    ValidatedCitation,
)
from services.ai_chat import RetrievedChatChunk, _extract_verified_quote_map
from services.ai_service import AIServiceError, RawCitationEvaluation, evaluate_citations
from services.quote_matching import match_quote_in_chunk

_EVAL_DOC_UUID = uuid.UUID("11111111-1111-4111-8111-111111111111")


class QuoteVerbatimCase(BaseModel):
    id: str
    description: str
    sources: list[tuple[str, str]] = Field(min_length=1)
    claims: list[tuple[str, list[str]]] = Field(min_length=1)
    expect_supported: bool = True

    def to_claims_and_sources(self) -> list[tuple[str, str, str]]:
        source_map = dict(self.sources)
        items: list[tuple[str, str, str]] = []
        for claim_text, eids in self.claims:
            for eid in eids:
                if eid not in source_map:
                    raise ValueError(f"Case '{self.id}' references unknown evidence ID '{eid}'.")
                items.append((claim_text, eid, source_map[eid]))
        return items


class QuoteVerbatimCitationResult(BaseModel):
    case_id: str
    evidence_id: str
    support_level: str
    supporting_quote: str | None = None
    quote_provided: bool = False
    exact_match: bool = False
    normalized_match: bool = False
    valid_offset_match: bool = False
    quote_start: int | None = None
    quote_end: int | None = None
    excluded_from_denominator: bool = False
    reason: str | None = None


class QuoteVerbatimCaseResult(BaseModel):
    case_id: str
    description: str
    expect_supported: bool
    supported_citations: int
    quotes_provided: int
    verbatim_exact_matches: int
    verbatim_normalized_matches: int
    valid_offset_matches: int
    excluded_non_supported: int
    passed: bool
    error_message: str | None = None
    citations: list[QuoteVerbatimCitationResult] = Field(default_factory=list)


class QuoteVerbatimReport(BaseModel):
    model: str
    min_rate: float
    status: Literal["PASS", "FAIL"]
    total_cases: int
    total_supported_citations: int
    quotes_provided: int
    verbatim_exact_matches: int
    verbatim_normalized_matches: int
    valid_offset_matches: int
    excluded_non_supported: int
    quote_verbatim_rate: float
    results: list[QuoteVerbatimCaseResult]


DEFAULT_QUOTE_VERBATIM_CASES: tuple[QuoteVerbatimCase, ...] = (
    QuoteVerbatimCase(
        id="qv_exact_ascii",
        description="Exact ASCII quote inside a single document chunk.",
        sources=[
            (
                "e_01",
                "During cellular respiration, mitochondria oxidize glucose with oxygen to synthesize ATP.",
            )
        ],
        claims=[
            (
                "Mitochondria synthesize ATP by oxidizing glucose with oxygen during cellular respiration.",
                ["e_01"],
            )
        ],
        expect_supported=True,
    ),
    QuoteVerbatimCase(
        id="qv_normalized_punct",
        description="Smart-quote, dash, and whitespace-tolerant normalized quote matching.",
        sources=[
            (
                "e_01",
                "The \u201cproton\u2013motive force\u201d across the inner membrane drives   ATP synthase.",
            )
        ],
        claims=[
            (
                "The proton-motive force across the inner membrane drives ATP synthase.",
                ["e_01"],
            )
        ],
        expect_supported=True,
    ),
    QuoteVerbatimCase(
        id="qv_unicode_emoji",
        description="Emoji and non-ASCII Greek prefix before the quoted span preserves Python char offsets.",
        sources=[
            (
                "e_01",
                "\U0001f9ec Note (\u03b1/\u03b2): Oxidative phosphorylation generates most cellular ATP in eukaryotes.",
            )
        ],
        claims=[
            (
                "Oxidative phosphorylation produces most cellular ATP in eukaryotic cells.",
                ["e_01"],
            )
        ],
        expect_supported=True,
    ),
    QuoteVerbatimCase(
        id="qv_multi_chunk",
        description="Multi-chunk claim citing e_01 and e_02 verifies both citation offsets independently.",
        sources=[
            ("e_01", "Glycolysis splits glucose into two pyruvate molecules inside the cytosol."),
            ("e_02", "Pyruvate enters the mitochondria to fuel the citric acid cycle."),
        ],
        claims=[
            (
                "Glycolysis forms pyruvate in the cytosol, and pyruvate enters mitochondria for the citric acid cycle.",
                ["e_01", "e_02"],
            )
        ],
        expect_supported=True,
    ),
    QuoteVerbatimCase(
        id="qv_unsupported_negative",
        description="Unsupported claim is excluded from the supported-citation denominator and emits no offsets.",
        sources=[
            (
                "e_01",
                "Chloroplasts capture light energy with chlorophyll pigments in thylakoid membranes.",
            )
        ],
        claims=[
            (
                "Mitochondrial DNA polymerase converts moonlight into starch granules.",
                ["e_01"],
            )
        ],
        expect_supported=False,
    ),
)


def _build_source_registry(sources: Sequence[tuple[str, str]]) -> dict[str, RetrievedChatChunk]:
    registry: dict[str, RetrievedChatChunk] = {}
    for index, (eid, content) in enumerate(sources):
        registry[eid] = RetrievedChatChunk(
            id=uuid.uuid5(_EVAL_DOC_UUID, f"chunk-{index}-{eid}"),
            document_id=_EVAL_DOC_UUID,
            order_index=index,
            content=content,
            page_number=index + 1,
            index_generation=1,
        )
    return registry


def _evaluate_single_case(
    case: QuoteVerbatimCase,
    evaluate_fn: Callable[[list[tuple[str, str, str]]], list[RawCitationEvaluation]],
) -> QuoteVerbatimCaseResult:
    source_registry = _build_source_registry(case.sources)
    pairs = case.to_claims_and_sources()
    try:
        raw_evaluations = evaluate_fn(pairs)
    except AIServiceError as exc:
        return QuoteVerbatimCaseResult(
            case_id=case.id,
            description=case.description,
            expect_supported=case.expect_supported,
            supported_citations=0,
            quotes_provided=0,
            verbatim_exact_matches=0,
            verbatim_normalized_matches=0,
            valid_offset_matches=0,
            excluded_non_supported=0,
            passed=False,
            error_message=str(exc),
        )

    eval_map = {(item.claim_text, item.evidence_id): item for item in raw_evaluations}
    citation_results: list[QuoteVerbatimCitationResult] = []
    supported_citations = 0
    quotes_provided = 0
    exact_matches = 0
    normalized_matches = 0
    valid_offset_matches = 0
    excluded_non_supported = 0

    for claim_text, eid, source_text in pairs:
        evaluation = eval_map.get((claim_text, eid))
        level_raw = evaluation.support_level if evaluation is not None else CitationSupportLevel.UNSUPPORTED.value
        try:
            support_level = CitationSupportLevel(level_raw)
        except ValueError:
            support_level = CitationSupportLevel.UNSUPPORTED

        raw_quote = (
            evaluation.supporting_quote.strip()
            if evaluation is not None and isinstance(evaluation.supporting_quote, str)
            else ""
        )
        quote_or_none = raw_quote or None

        if support_level != CitationSupportLevel.SUPPORTED or not eid.startswith("e_"):
            excluded_non_supported += 1
            # Verify production helper excludes non-SUPPORTED citations from offsets.
            excluded_map = _extract_verified_quote_map(
                claims=[
                    SemanticallyValidatedClaim(
                        claim_text=claim_text,
                        citations=[
                            ValidatedCitation(
                                evidence_id=eid,
                                support_level=support_level,
                                supporting_quote=quote_or_none,
                            )
                        ],
                        provenance=ClaimProvenance.DOCUMENT,
                    )
                ],
                source_registry=source_registry,
            )
            if excluded_map:
                return QuoteVerbatimCaseResult(
                    case_id=case.id,
                    description=case.description,
                    expect_supported=case.expect_supported,
                    supported_citations=supported_citations,
                    quotes_provided=quotes_provided,
                    verbatim_exact_matches=exact_matches,
                    verbatim_normalized_matches=normalized_matches,
                    valid_offset_matches=valid_offset_matches,
                    excluded_non_supported=excluded_non_supported,
                    passed=False,
                    error_message=f"Non-supported citation '{eid}' unexpectedly produced quote offsets.",
                    citations=citation_results,
                )
            citation_results.append(
                QuoteVerbatimCitationResult(
                    case_id=case.id,
                    evidence_id=eid,
                    support_level=support_level.value,
                    supporting_quote=quote_or_none,
                    quote_provided=bool(quote_or_none),
                    excluded_from_denominator=True,
                    reason="Excluded non-SUPPORTED citation from denominator.",
                )
            )
            continue

        supported_citations += 1
        if quote_or_none is not None:
            quotes_provided += 1

        verified_map = _extract_verified_quote_map(
            claims=[
                SemanticallyValidatedClaim(
                    claim_text=claim_text,
                    citations=[
                        ValidatedCitation(
                            evidence_id=eid,
                            support_level=CitationSupportLevel.SUPPORTED,
                            supporting_quote=quote_or_none,
                        )
                    ],
                    provenance=ClaimProvenance.DOCUMENT,
                )
            ],
            source_registry=source_registry,
        )
        direct_match = match_quote_in_chunk(quote_or_none, source_text)
        extracted_match = verified_map.get(eid)

        valid_offset = (
            extracted_match is not None
            and direct_match is not None
            and extracted_match == direct_match
            and 0 <= extracted_match.quote_start < extracted_match.quote_end <= len(source_text)
            and source_text[extracted_match.quote_start : extracted_match.quote_end] == extracted_match.quote
        )
        is_exact = bool(valid_offset and quote_or_none is not None and source_text.find(quote_or_none) != -1)
        is_normalized = bool(valid_offset and not is_exact)

        if valid_offset:
            valid_offset_matches += 1
            if is_exact:
                exact_matches += 1
            else:
                normalized_matches += 1

        reason: str | None = None
        if not quote_or_none:
            reason = "Missing supporting_quote for SUPPORTED citation."
        elif not valid_offset:
            reason = "supporting_quote could not be resolved to chunk character offsets."

        citation_results.append(
            QuoteVerbatimCitationResult(
                case_id=case.id,
                evidence_id=eid,
                support_level=support_level.value,
                supporting_quote=quote_or_none,
                quote_provided=quote_or_none is not None,
                exact_match=is_exact,
                normalized_match=is_normalized,
                valid_offset_match=valid_offset,
                quote_start=extracted_match.quote_start if valid_offset and extracted_match else None,
                quote_end=extracted_match.quote_end if valid_offset and extracted_match else None,
                excluded_from_denominator=False,
                reason=reason,
            )
        )

    case_passed = (
        valid_offset_matches == supported_citations
        if case.expect_supported
        else supported_citations == 0
    )
    error_message: str | None = None
    if not case.expect_supported and supported_citations > 0:
        error_message = "Negative unsupported-claim fixture was unexpectedly marked SUPPORTED."
    elif case.expect_supported and supported_citations == 0:
        error_message = "Expected SUPPORTED citations but received none."

    return QuoteVerbatimCaseResult(
        case_id=case.id,
        description=case.description,
        expect_supported=case.expect_supported,
        supported_citations=supported_citations,
        quotes_provided=quotes_provided,
        verbatim_exact_matches=exact_matches,
        verbatim_normalized_matches=normalized_matches,
        valid_offset_matches=valid_offset_matches,
        excluded_non_supported=excluded_non_supported,
        passed=case_passed and error_message is None,
        error_message=error_message,
        citations=citation_results,
    )


def evaluate_quote_verbatim_cases(
    cases: Sequence[QuoteVerbatimCase] | None = None,
    *,
    evaluate_fn: Callable[[list[tuple[str, str, str]]], list[RawCitationEvaluation]] | None = None,
    min_rate: float = 0.90,
    sleep_seconds: float = 0.0,
    output_path: Path | None = None,
    model_name: str | None = None,
) -> QuoteVerbatimReport:
    """Evaluate supporting_quote verbatim matching and offset resolution across cases."""
    if not math.isfinite(min_rate) or min_rate < 0.0 or min_rate > 1.0:
        raise ValueError("min_rate must be a finite float between 0.0 and 1.0.")
    if not math.isfinite(sleep_seconds) or sleep_seconds < 0.0:
        raise ValueError("sleep_seconds must be a finite non-negative float.")

    active_evaluate_fn = evaluate_fn or evaluate_citations
    active_cases = list(cases) if cases is not None else list(DEFAULT_QUOTE_VERBATIM_CASES)
    results: list[QuoteVerbatimCaseResult] = []
    for index, case in enumerate(active_cases):
        results.append(_evaluate_single_case(case, active_evaluate_fn))
        if sleep_seconds > 0 and index < len(active_cases) - 1:
            time.sleep(sleep_seconds)

    total_supported = sum(item.supported_citations for item in results)
    quotes_provided = sum(item.quotes_provided for item in results)
    exact_matches = sum(item.verbatim_exact_matches for item in results)
    normalized_matches = sum(item.verbatim_normalized_matches for item in results)
    valid_offsets = sum(item.valid_offset_matches for item in results)
    excluded_non_supported = sum(item.excluded_non_supported for item in results)
    has_errors = any(item.error_message is not None for item in results)

    quote_verbatim_rate = (valid_offsets / total_supported) if total_supported > 0 else 0.0
    passed = (
        not has_errors
        and total_supported > 0
        and quote_verbatim_rate >= min_rate
    )
    report = QuoteVerbatimReport(
        model=model_name or settings.gemini_model,
        min_rate=min_rate,
        status="PASS" if passed else "FAIL",
        total_cases=len(results),
        total_supported_citations=total_supported,
        quotes_provided=quotes_provided,
        verbatim_exact_matches=exact_matches,
        verbatim_normalized_matches=normalized_matches,
        valid_offset_matches=valid_offsets,
        excluded_non_supported=excluded_non_supported,
        quote_verbatim_rate=quote_verbatim_rate,
        results=results,
    )
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report
