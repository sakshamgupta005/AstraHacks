"""Score look-ahead follow-through using existing runs' offers.jsonl exports."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from bg.learn.follow_through import Example, evaluate_follow_through, examples_from_log


def read_offer_exports(runs: Sequence[Path]) -> tuple[list[Example], Counter[str]]:
    examples = []
    outcomes: Counter[str] = Counter()
    for run in dict.fromkeys(directory.resolve() for directory in runs):
        with (run / "offers.jsonl").open(encoding="utf-8") as file:
            rows = (json.loads(line) for line in file if line.strip())
            run_examples, run_outcomes = examples_from_log(str(run), rows)
        examples.extend(run_examples)
        outcomes.update(run_outcomes)
    return examples, outcomes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "runs", nargs="+", type=Path, help="run directories containing offers.jsonl"
    )
    parser.add_argument(
        "--target",
        choices=["swap", "visit"],
        default="swap",
        help="completed target swap or observed target visit (including unserved arrivals)",
    )
    args = parser.parse_args()
    outcomes: Counter[str] = Counter()
    try:
        examples, outcomes = read_offer_exports(args.runs)
        report = evaluate_follow_through(examples, outcome=args.target)
    except (OSError, ValueError, KeyError) as error:
        parser.error(f"{error}. Log outcomes read: {dict(outcomes)}")

    print(
        json.dumps(
            {
                "target": (
                    "offer followed by an observed visit to its target"
                    if args.target == "visit"
                    else "offer followed by a completed swap at its target"
                ),
                "log_outcomes": outcomes,
                **report,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
