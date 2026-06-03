"""Shared pytest fixtures for the nurse-roster test suite."""

import datetime

import pytest

from engine.config import STATUTORY_LIMITS, FacilityConfig, LegalLimits
from engine.model import DayOffRequest, LeaveEntry, Nurse, Rank, RosterInput

# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

# A known Sunday for all weekly tests (2026-05-31 = Sunday).
TEST_WEEK_START = datetime.date(2026, 5, 31)


@pytest.fixture
def week_start() -> datetime.date:
    return TEST_WEEK_START


# ---------------------------------------------------------------------------
# Nurse pools
# ---------------------------------------------------------------------------


@pytest.fixture
def base_nurses() -> list[Nurse]:
    """A representative pool: 1 SRN, 2 RNs, 3 ENs.

    Five non-SRN nurses with floor=3 gives comfortable coverage headroom for tests.
    """
    return [
        Nurse(name="SRN_1", rank=Rank.SRN),
        Nurse(name="RN_1", rank=Rank.RN),
        Nurse(name="RN_2", rank=Rank.RN),
        Nurse(name="EN_1", rank=Rank.EN),
        Nurse(name="EN_2", rank=Rank.EN),
        Nurse(name="EN_3", rank=Rank.EN),
    ]


# ---------------------------------------------------------------------------
# RosterInput factory
# ---------------------------------------------------------------------------


def make_input(
    nurses: list[Nurse],
    week_start: datetime.date = TEST_WEEK_START,
    carry_over: dict[str, int] | None = None,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
    config: FacilityConfig | None = None,
    limits: LegalLimits | None = None,
) -> RosterInput:
    """Construct a RosterInput with sensible defaults for tests.

    limits defaults to the statutory envelope; pass a custom LegalLimits only to
    exercise the legal rules (H5 hours cap, H7 consecutive days).
    """
    return RosterInput(
        week_start=week_start,
        nurses=nurses,
        carry_over=carry_over or {n.name: 0 for n in nurses},
        requests=requests or [],
        leave=leave or [],
        config=config or FacilityConfig(),
        limits=limits or STATUTORY_LIMITS,
    )


# ---------------------------------------------------------------------------
# Valid "baseline" input fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_input(base_nurses: list[Nurse]) -> RosterInput:
    """A clearly solvable input: full pool, no leave, no requests, zero carry-over."""
    return make_input(base_nurses)
