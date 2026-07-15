"""Edge-case coverage (M11) — valid-but-extreme weeks return a legal roster or an honest
'infeasible', never a crash or a wrong roster (quality-checklist T1).
"""

import datetime

from engine.config import LegalLimits
from engine.model import (
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
)
from engine.solver import solve_week
from tests.conftest import TEST_WEEK_START, make_input


def test_everyone_off_the_same_day_is_infeasible(base_nurses: list[Nurse]) -> None:
    """If every floor nurse takes the same day off, that day cannot be staffed."""
    requests = [
        DayOffRequest(n.name, TEST_WEEK_START)
        for n in base_nurses
        if n.rank != Rank.SRN
    ]
    result = solve_week(make_input(base_nurses, requests=requests))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_day == TEST_WEEK_START


def test_whole_team_on_leave_is_infeasible(base_nurses: list[Nurse]) -> None:
    """A week with the entire floor on leave is reported infeasible, not crashed."""
    week_end = TEST_WEEK_START + datetime.timedelta(days=6)
    leave = [
        LeaveEntry(n.name, TEST_WEEK_START, week_end, LeaveType.ANNUAL)
        for n in base_nurses
        if n.rank != Rank.SRN
    ]
    result = solve_week(make_input(base_nurses, leave=leave))
    assert isinstance(result, InfeasibleResult)
    assert result.reason.strip() != ""


def test_single_nurse_facility_is_infeasible() -> None:
    """One nurse cannot cover all seven days — the mandatory rest day leaves a gap."""
    solo = [Nurse("Solo", Rank.RN)]
    # floor=1 is the documented test-only LegalLimits override (2026-07-14
    # ruling: the floor is fixed law everywhere else — see conftest.make_input).
    limits = LegalLimits(coverage_floor=1)
    result = solve_week(make_input(solo, limits=limits))
    assert isinstance(result, InfeasibleResult)


def test_nurse_entering_on_six_day_streak_rests_sunday(
    base_nurses: list[Nurse],
) -> None:
    """A nurse on a 6-day streak must rest Sunday; the week is still solvable."""
    carry_over = {n.name: 0 for n in base_nurses}
    carry_over["RN_1"] = 6
    result = solve_week(make_input(base_nurses, carry_over=carry_over))
    assert isinstance(result, RosterOutput)
    assert not result.grid["RN_1"][0].is_working
