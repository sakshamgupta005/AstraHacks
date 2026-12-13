"""One-line structured logging: `ts level logger msg key=value ...`."""

from __future__ import annotations

import logging
import sys


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=level.upper(),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    # aiokafka is chatty at INFO during rebalances.
    logging.getLogger("aiokafka").setLevel(logging.WARNING)


def kv(**fields: object) -> str:
    """Format key=value pairs for a log line."""
    return " ".join(f"{k}={v}" for k, v in fields.items())
