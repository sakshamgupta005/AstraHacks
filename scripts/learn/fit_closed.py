"""Fit the rule copy first. Require validation evidence before using hindsight labels."""

import argparse
import time
from pathlib import Path

from bg.learn.imitation import fit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", choices=["rule", "teacher"])
    ap.add_argument("--root", type=Path, default=Path("data/closed"))
    args = ap.parse_args()
    if args.source == "teacher":
        from scripts.learn.score_closed import clone_check

        clone_check(args.root)
    start = time.monotonic()
    fit(args.root, range(100, 106), args.source)
    print(args.source, time.monotonic() - start)


if __name__ == "__main__":
    main()
