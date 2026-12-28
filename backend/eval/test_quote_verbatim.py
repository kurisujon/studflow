from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from eval import run_quote_verbatim
from eval.quote_verbatim import (
    DEFAULT_QUOTE_VERBATIM_CASES,
    QuoteVerbatimCase,
    evaluate_quote_verbatim_cases,
)
from services.ai_service import AIServiceError, RawCitationEvaluation


def _mock_exact_evaluator(pairs: list[tuple[str, str, str]]) -> list[RawCitationEvaluation]:
    results: list[RawCitationEvaluation] = []
    for claim_text, eid, source_text in pairs:
        if "moonlight into starch" in claim_text:
            results.append(
                RawCitationEvaluation(
                    claim_text=claim_text,
                    evidence_id=eid,
                    support_level="UNSUPPORTED",
                    reasoning="Claim contradicts chloroplast photosynthesis text.",
                    supporting_quote="Chloroplasts capture light energy",
                )
            )
            continue

        if "proton\u2013motive force" in source_text:
            quote = 'The "proton-motive force" across the inner membrane drives ATP synthase.'
        elif source_text.startswith("\U0001f9ec"):
            quote = "Oxidative phosphorylation generates most cellular ATP in eukaryotes."
        elif eid == "e_01" and "Glycolysis" in source_text:
            quote = "Glycolysis splits glucose into two pyruvate molecules"
        elif eid == "e_02":
            quote = "Pyruvate enters the mitochondria to fuel the citric acid cycle."
        else:
            quote = "mitochondria oxidize glucose with oxygen to synthesize ATP."

        results.append(
            RawCitationEvaluation(
                claim_text=claim_text,
                evidence_id=eid,
                support_level="SUPPORTED",
                reasoning="Source text explicitly states the claim.",
                supporting_quote=quote,
            )
        )
    return results


def test_quote_verbatim_metrics_exact_normalized_unicode_multi_chunk_and_unsupported() -> None:
    report = evaluate_quote_verbatim_cases(
        evaluate_fn=_mock_exact_evaluator,
        min_rate=1.0,
    )

    assert report.status == "PASS"
    assert report.total_cases == len(DEFAULT_QUOTE_VERBATIM_CASES)
    # 5 supported citations across the 4 positive cases (multi-chunk contributes 2).
    assert report.total_supported_citations == 5
    assert report.quotes_provided == 5
    assert report.verbatim_exact_matches == 4
    assert report.verbatim_normalized_matches == 1
    assert report.valid_offset_matches == 5
    assert report.excluded_non_supported == 1
    assert report.quote_verbatim_rate == pytest.approx(1.0)

    by_id = {item.case_id: item for item in report.results}

    normalized_cite = by_id["qv_normalized_punct"].citations[0]
    assert normalized_cite.normalized_match is True
    assert normalized_cite.exact_match is False
    assert normalized_cite.valid_offset_match is True
    chunk_norm = DEFAULT_QUOTE_VERBATIM_CASES[1].sources[0][1]
    assert chunk_norm[normalized_cite.quote_start : normalized_cite.quote_end] == chunk_norm

    unicode_cite = by_id["qv_unicode_emoji"].citations[0]
    chunk_unicode = DEFAULT_QUOTE_VERBATIM_CASES[2].sources[0][1]
    expected_span = "Oxidative phosphorylation generates most cellular ATP in eukaryotes."
    assert unicode_cite.valid_offset_match is True
    assert unicode_cite.quote_start == chunk_unicode.index(expected_span)
    assert unicode_cite.quote_end == chunk_unicode.index(expected_span) + len(expected_span)
    assert chunk_unicode[unicode_cite.quote_start : unicode_cite.quote_end] == expected_span

    unsupported = by_id["qv_unsupported_negative"].citations[0]
    assert unsupported.excluded_from_denominator is True
    assert unsupported.valid_offset_match is False


def test_hallucinated_or_missing_quote_lowers_quote_verbatim_rate() -> None:
    case = QuoteVerbatimCase(
        id="qv_hallucinated",
        description="Two supported claims where one quote is hallucinated.",
        sources=[
            ("e_01", "Alpha cells secrete glucagon when blood glucose drops."),
            ("e_02", "Beta cells release insulin when blood glucose rises."),
        ],
        claims=[
            ("Alpha cells secrete glucagon.", ["e_01"]),
            ("Beta cells release insulin.", ["e_02"]),
        ],
    )

    def _mixed_eval(pairs: list[tuple[str, str, str]]) -> list[RawCitationEvaluation]:
        return [
            RawCitationEvaluation(
                claim_text=pairs[0][0],
                evidence_id="e_01",
                support_level="SUPPORTED",
                reasoning="Supported.",
                supporting_quote="Alpha cells secrete glucagon",
            ),
            RawCitationEvaluation(
                claim_text=pairs[1][0],
                evidence_id="e_02",
                support_level="SUPPORTED",
                reasoning="Supported.",
                supporting_quote="Completely fabricated paraphrase absent from source...",
            ),
        ]

    failing_report = evaluate_quote_verbatim_cases([case], evaluate_fn=_mixed_eval, min_rate=0.90)
    assert failing_report.total_supported_citations == 2
    assert failing_report.quotes_provided == 2
    assert failing_report.valid_offset_matches == 1
    assert failing_report.quote_verbatim_rate == pytest.approx(0.5)
    assert failing_report.status == "FAIL"

    passing_report = evaluate_quote_verbatim_cases([case], evaluate_fn=_mixed_eval, min_rate=0.50)
    assert passing_report.status == "PASS"


def test_quote_verbatim_fails_cleanly_on_ai_service_error() -> None:
    def _failing_eval(_pairs: list[tuple[str, str, str]]) -> list[RawCitationEvaluation]:
        raise AIServiceError("simulated upstream outage")

    report = evaluate_quote_verbatim_cases(
        [DEFAULT_QUOTE_VERBATIM_CASES[0]],
        evaluate_fn=_failing_eval,
        min_rate=0.90,
    )
    assert report.status == "FAIL"
    assert report.results[0].error_message == "simulated upstream outage"


def test_run_quote_verbatim_cli_exit_codes_and_json_output(tmp_path: Path) -> None:
    output_file = tmp_path / "quote_report.json"
    with patch("eval.quote_verbatim.evaluate_citations", side_effect=_mock_exact_evaluator), patch(
        "eval.run_quote_verbatim.evaluate_quote_verbatim_cases",
        wraps=evaluate_quote_verbatim_cases,
    ):
        exit_pass = run_quote_verbatim.main(
            ["--sleep", "0", "--min-rate", "1.0", "--output", str(output_file)]
        )
    assert exit_pass == 0
    payload = json.loads(output_file.read_text(encoding="utf-8"))
    assert payload["status"] == "PASS"
    assert payload["total_supported_citations"] == 5
    assert payload["valid_offset_matches"] == 5

    with patch(
        "eval.run_quote_verbatim.evaluate_quote_verbatim_cases",
        return_value=evaluate_quote_verbatim_cases(evaluate_fn=lambda pairs: [
            RawCitationEvaluation(
                claim_text=c,
                evidence_id=eid,
                support_level="UNSUPPORTED",
                reasoning="none",
                supporting_quote=None,
            )
            for c, eid, _ in pairs
        ]),
    ):
        exit_fail = run_quote_verbatim.main(["--sleep", "0", "--min-rate", "0.90"])
    assert exit_fail == 1


@pytest.mark.parametrize(
    "bad_argv",
    [
        ["--sleep", "-1"],
        ["--sleep", "nan"],
        ["--sleep", "inf"],
        ["--min-rate", "-0.1"],
        ["--min-rate", "1.1"],
        ["--min-rate", "nan"],
        ["--min-rate", "inf"],
    ],
)
def test_run_quote_verbatim_cli_rejects_invalid_numeric_flags(bad_argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        run_quote_verbatim.parse_args(bad_argv)
