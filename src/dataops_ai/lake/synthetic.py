"""Deterministic synthetic HealthKit-shaped data. No external input."""

from collections.abc import Iterator
from typing import TypedDict

KINDS = (
    "heart_rate",
    "heart_rate_variability",
    "sleep_session",
    "sleep_stage",
    "steps",
    "active_energy",
    "workout",
)
EPOCH = 1_767_225_600


class Sample(TypedDict):
    record_id: int
    observed_at: int
    kind: str
    value: int


def samples(start: int, stop: int) -> Iterator[Sample]:
    if start < 0 or stop <= start or stop - start > 1_000_000:
        raise ValueError("Synthetic batch range is outside the accepted limits.")
    for offset in range(start, stop):
        yield Sample(
            record_id=offset,
            observed_at=EPOCH + offset * 60,
            kind=KINDS[offset % len(KINDS)],
            value=1 + offset * 17 % 120,
        )
