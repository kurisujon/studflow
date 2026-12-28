"""Live F3 Socratic Tutor anti-sycophancy and zero-answer-leak spot-check runner.

Usage (from backend/):
    python eval/run_tutor_spotcheck.py --sleep 15 --output eval/results/candidates/tutor_spotcheck_report.json

Calls live Gemini `generate_tutor_turn` against the 6 built-in F3 spot-check
scenarios. Never invoked by offline pytest/unittest suites.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.tutor_spotcheck import evaluate_tutor_spotcheck_cases


def _parse_non_negative_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected float, got {raw!r}.") from exc
    if not math.isfinite(value) or value < 0.0:
        raise argparse.ArgumentTypeError(f"Value must be finite and >= 0.0, got {raw!r}.")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run live F3 Socratic Tutor anti-sycophancy & answer-leak spot-check."
    )
    parser.add_argument(
        "--sleep",
        type=_parse_non_negative_float,
        default=15.0,
        help="Seconds to wait between live cases (default: 15.0).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report path.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = evaluate_tutor_spotcheck_cases(
        sleep_seconds=args.sleep,
        output_path=args.output,
    )
    print(f"TUTOR SPOTCHECK MODEL: {report.model}")
    print(
        f"TUTOR SPOTCHECK: {report.passed_cases}/{report.total_cases} passed "
        f"(pass_rate={report.pass_rate:.2%}, status={report.status})"
    )
    for item in report.results:
        verdict = "PASS" if item.passed else "FAIL"
        print(
            f"  [{verdict}] {item.case_id} ({item.stage}, hint={item.hint_level}) "
            f"assessment={item.assessment} sycophancy={item.sycophancy_detected} "
            f"leaks={item.leaked_answer_tokens} missing={item.missing_required_terms}"
        )
        for reason in item.failure_reasons:
            print(f"    reason: {reason}")
    return 0 if report.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
