"""Live F2 quote verbatim rate evaluation runner.

Usage (from backend/):
    python eval/run_quote_verbatim.py --sleep 15 --min-rate 0.90 --output eval/results/candidates/quote_verbatim_report.json

Calls live Gemini `evaluate_citations` against the built-in F2 citation-quote
fixture cases. Never invoked by offline pytest/unittest suites.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.quote_verbatim import evaluate_quote_verbatim_cases


def _parse_non_negative_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected float, got {raw!r}.") from exc
    if not math.isfinite(value) or value < 0.0:
        raise argparse.ArgumentTypeError(f"Value must be finite and >= 0.0, got {raw!r}.")
    return value


def _parse_unit_float(raw: str) -> float:
    value = _parse_non_negative_float(raw)
    if value > 1.0:
        raise argparse.ArgumentTypeError(f"Value must be <= 1.0, got {raw!r}.")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run live F2 citation quote verbatim rate evaluation.")
    parser.add_argument(
        "--sleep",
        type=_parse_non_negative_float,
        default=15.0,
        help="Seconds to wait between live cases (default: 15.0).",
    )
    parser.add_argument(
        "--min-rate",
        type=_parse_unit_float,
        default=0.90,
        help="Minimum passing quote_verbatim_rate in [0.0, 1.0] (default: 0.90).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report path.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = evaluate_quote_verbatim_cases(
        min_rate=args.min_rate,
        sleep_seconds=args.sleep,
        output_path=args.output,
    )
    print(f"QUOTE VERBATIM MODEL: {report.model}")
    print(
        f"QUOTE VERBATIM RATE: {report.quote_verbatim_rate:.2%} "
        f"({report.valid_offset_matches}/{report.total_supported_citations} valid offsets, "
        f"quotes_provided={report.quotes_provided}, exact={report.verbatim_exact_matches}, "
        f"normalized={report.verbatim_normalized_matches}, "
        f"excluded_non_supported={report.excluded_non_supported}, "
        f"min_rate={report.min_rate:.2%}, status={report.status})"
    )
    for item in report.results:
        verdict = "PASS" if item.passed else "FAIL"
        print(
            f"  [{verdict}] {item.case_id}: supported={item.supported_citations} "
            f"valid_offsets={item.valid_offset_matches} "
            f"exact={item.verbatim_exact_matches} normalized={item.verbatim_normalized_matches} "
            f"excluded={item.excluded_non_supported}"
        )
        if item.error_message:
            print(f"    error: {item.error_message}")
    return 0 if report.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
