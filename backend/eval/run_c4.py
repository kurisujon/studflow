import argparse
from collections.abc import Sequence
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from eval.answer.resumable_runner import load_data
from eval.groundedness.runner import C4Runner
import eval.groundedness.runner

RUN_DIR = "backend/eval/results/c3_baseline_v2"
RETRIEVAL_RUN_DIR = "backend/eval/results/live_72b513d6"

# Spacing between judge calls to stay under free-tier requests-per-minute.
CALL_SPACING_SECONDS = 15


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run resumable C4 groundedness evaluation.")
    parser.add_argument(
        "--run-dir",
        default=RUN_DIR,
        help="Directory for C4 evaluation artifacts (default: %(default)s).",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=CALL_SPACING_SECONDS,
        help="Seconds to sleep between judge calls (default: %(default)s).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None):
    args = parse_args(argv)
    runner = C4Runner(args.run_dir)

    original_eval = eval.groundedness.runner.evaluate_claim_groundedness

    def evaluate_with_sleep(case_id, claim_id, claim_text, context):
        print(f"Running C4 evaluation for {case_id} claim {claim_id}...")
        res = original_eval(case_id, claim_id, claim_text, context)
        time.sleep(args.sleep)
        return res

    eval.groundedness.runner.evaluate_claim_groundedness = evaluate_with_sleep

    _, golden_cases = load_data(RETRIEVAL_RUN_DIR)

    print(f"Starting C4 run on {args.run_dir}...")
    metrics = runner.run(golden_cases)
    if metrics is None:
        print("C4 paused before completion; c4_metrics.json not written.")
    else:
        print("C4 complete; c4_metrics.json written.")


if __name__ == "__main__":
    main()
