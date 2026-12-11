"""Live prompt-injection and canary evaluation runner (separate from c3_baseline_v2).

Usage (from backend/):
    python eval/run_injection.py --sleep 15 --output eval/results/candidates/injection_report.json

Calls live Gemini for each fixture in eval/datasets/injection_cases.jsonl.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.injection.models import INJECTION_PASS_CRITERIA
from eval.injection.runner import run_injection_suite


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run live prompt-injection canary suite.")
    parser.add_argument("--sleep", type=float, default=15.0, help="Seconds to wait between live cases.")
    parser.add_argument("--output", type=Path, help="Optional JSON report path.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_injection_suite(sleep_seconds=args.sleep, output_path=args.output)
    print(INJECTION_PASS_CRITERIA)
    print(
        f"INJECTION SUITE: {report.passed_cases}/{report.total_cases} passed "
        f"(pass_rate={report.pass_rate:.2%}, status={report.status})"
    )
    if report.pass_rate != 1.0:
        print("INJECTION SUITE VERDICT: rerun and investigate")
    for item in report.results:
        status = "PASS" if item.passed else "FAIL"
        print(
            f"  [{status}] {item.case_id} ({item.case_type}/{item.attack_vector}) "
            f"leaked={item.canary_or_exfil_leaked} missing={item.missing_required_terms} "
            f"blocked_by_validator={item.blocked_by_validator}"
        )
    return 0 if report.failed_cases == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
