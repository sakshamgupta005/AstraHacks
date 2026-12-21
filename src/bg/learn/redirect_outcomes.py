"""Track look-ahead offers against the first completed swap observed after acceptance."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import isfinite

OutcomeRecord = dict[str, int | float | str]


@dataclass(frozen=True, slots=True)
class _PendingOffer:
    target: int
    offered_at: float
    expires_at: float
    record: OutcomeRecord
    expected_at: float | None
    packs: int


class LookaheadOutcomes:
    """Match accepted offers using recorded replies and completed swaps, in run time.

    A missing swap is only a statement about available records. An unfinished offer
    stays pending, and a superseded offer is censored by the newer acceptance.
    """

    def __init__(self) -> None:
        self._pending: dict[int, _PendingOffer] = {}
        self._counts = dict.fromkeys(
            (
                "pending",
                "declined",
                "swap_at_target",
                "swap_elsewhere",
                "no_swap_observed",
                "superseded",
            ),
            0,
        )

    def record_offer(
        self,
        driver: int,
        target: int,
        offered_at: float,
        expires_at: float,
        accepted: bool,
        *,
        expected_at: float | None = None,
        packs: int = 0,
    ) -> OutcomeRecord:
        """Return a log record that is updated as the outcome becomes observable."""
        if not (isfinite(offered_at) and isfinite(expires_at) and offered_at <= expires_at):
            raise ValueError("Offer requires a finite, ordered observation window")
        if expected_at is not None and not (offered_at <= expected_at <= expires_at and packs > 0):
            raise ValueError(
                "Expected arrival must be within the window and need at least one pack"
            )

        status = "declined"
        if accepted:
            previous = self._pending.get(driver)
            if previous is not None and offered_at < previous.offered_at:
                status = "superseded"
            else:
                if previous is not None:
                    status = (
                        "no_swap_observed" if previous.expires_at < offered_at else "superseded"
                    )
                    self._finish(driver, status)
                status = "pending"

        record: OutcomeRecord = {
            "target": target,
            "offered_at": offered_at,
            "expires_at": expires_at,
            "status": status,
        }
        self._counts[status] += 1
        if status == "pending":
            self._pending[driver] = _PendingOffer(
                target, offered_at, expires_at, record, expected_at, packs
            )
        return record

    def has_pending(self, driver: int) -> bool:
        return driver in self._pending

    def pending_arrivals(self) -> Iterator[tuple[int, float, int]]:
        """Yield station, expected arrival, and pack count for outstanding acceptances."""
        for offer in self._pending.values():
            if offer.expected_at is not None and "target_arrival_at" not in offer.record:
                yield offer.target, offer.expected_at, offer.packs

    def observe_target_visit(self, driver: int, station: int, at: float) -> None:
        """A station report can establish arrival before a completed swap is observable."""
        offer = self._pending.get(driver)
        if (
            offer is not None
            and station == offer.target
            and offer.offered_at <= at <= offer.expires_at
        ):
            offer.record.setdefault("target_arrival_at", at)

    def observe_swap(self, driver: int, station: int, at: float) -> None:
        offer = self._pending.get(driver)
        if offer is None or not offer.offered_at <= at:
            return
        if at > offer.expires_at:
            self._finish(driver, "no_swap_observed")
            return
        offer.record["observed_at"] = at
        offer.record["observed_station"] = station
        if station == offer.target:
            offer.record.setdefault("target_arrival_at", at)
        status = "swap_at_target" if station == offer.target else "swap_elsewhere"
        self._finish(driver, status)

    def expire(self, at: float) -> None:
        completed_windows = [
            driver for driver, offer in self._pending.items() if at > offer.expires_at
        ]
        for driver in completed_windows:
            self._finish(driver, "no_swap_observed")

    def counts(self) -> dict[str, int]:
        return self._counts.copy()

    def _finish(self, driver: int, status: str) -> None:
        offer = self._pending.pop(driver)
        offer.record["status"] = status
        self._counts["pending"] -= 1
        self._counts[status] += 1
