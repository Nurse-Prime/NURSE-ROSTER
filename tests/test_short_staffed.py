"""Short-staffed mode (understaffing rulings D2/D3, design 2026-07-17).

A standing facility declaration relaxes H3/H4 into phase-A-minimized,
warned shortfalls. Law tier untouched; never default.
"""

import datetime

from engine.model import Nurse, Rank, RosterInput, ShiftState
from engine.warnings import coverage_summary

_WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _input(**kwargs: object) -> RosterInput:
    base: dict[str, object] = dict(
        week_start=_WEEK,
        nurses=[Nurse(name="R.N. Amakali", rank=Rank.RN)],
        carry_over={},
        requests=[],
        leave=[],
    )
    base.update(kwargs)
    return RosterInput(**base)  # type: ignore[arg-type]


def test_short_staffed_is_never_the_default() -> None:
    assert _input().allow_short_staffed is False


def test_coverage_summary_flags_below_floor_blocks() -> None:
    # RN on the morning half only, EN on the afternoon half only — so the
    # afternoon is genuinely RN-less (a FULL would cover both blocks).
    grid = {
        "R.N. Amakali": [ShiftState.AM] + [ShiftState.REST] * 6,
        "E.N. Beukes": [ShiftState.PM] + [ShiftState.REST] * 6,
    }
    coverage = coverage_summary(grid, {"R.N. Amakali"}, "", 3)
    morning, afternoon = coverage[0]
    assert morning.staff_count == 1 and morning.below_floor and not morning.at_floor
    assert morning.rn_present
    assert afternoon.staff_count == 1 and afternoon.below_floor
    assert not afternoon.rn_present  # the RN-less fact task 5 warns on
