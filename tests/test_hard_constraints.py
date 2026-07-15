"""Tests for hard constraints H1–H7.

For each constraint: one test proving a valid input produces a legal roster,
and one test proving an impossible input is refused (never silently broken).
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
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week
from tests.conftest import TEST_WEEK_START, make_input

# ---------------------------------------------------------------------------
# H1 — one state per nurse per day
# ---------------------------------------------------------------------------


def test_h1_every_cell_has_exactly_one_state(valid_input: RosterInput) -> None:
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    for nurse_name, schedule in result.grid.items():
        assert len(schedule) == 7, f"{nurse_name} has {len(schedule)} days, expected 7"
        for d, state in enumerate(schedule):
            assert isinstance(
                state, ShiftState
            ), f"{nurse_name} day {d} is not a ShiftState"


# ---------------------------------------------------------------------------
# H2 — pins are fixed
# ---------------------------------------------------------------------------


def test_h2_requested_day_off_appears_in_grid(base_nurses: list[Nurse]) -> None:
    """D(r) pin on Sunday must appear as REST_REQUESTED in the output."""
    roster_input = make_input(
        base_nurses,
        requests=[DayOffRequest(nurse_name="RN_1", date=TEST_WEEK_START)],
    )
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    assert result.grid["RN_1"][0] == ShiftState.REST_REQUESTED


def test_h2_leave_day_appears_in_grid(base_nurses: list[Nurse]) -> None:
    """Formal leave must appear as LEAVE in the output."""
    roster_input = make_input(
        base_nurses,
        leave=[
            LeaveEntry(
                nurse_name="EN_1",
                start=TEST_WEEK_START,
                end=TEST_WEEK_START,
                leave_type=LeaveType.ANNUAL,
            )
        ],
    )
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    assert result.grid["EN_1"][0] == ShiftState.LEAVE


def test_h2_srn_leave_overrides_her_fixed_schedule(base_nurses: list[Nurse]) -> None:
    """The SRN's own leave overrides her fixed 4-7 — H2 applies to every nurse.

    Regression: the SRN used to be hard-pinned to 4-7 Mon–Fri, silently ignoring
    her own leave/D(r), so the roster showed her at work on a day she was off.
    """
    monday = TEST_WEEK_START + datetime.timedelta(days=1)
    roster_input = make_input(
        base_nurses,
        leave=[
            LeaveEntry(
                nurse_name="SRN_1",
                start=monday,
                end=monday,
                leave_type=LeaveType.ANNUAL,
            )
        ],
    )
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    assert result.grid["SRN_1"][1] == ShiftState.LEAVE  # Monday: on leave, not 4-7
    assert result.grid["SRN_1"][2] == ShiftState.FOUR_SEVEN  # Tuesday: still 4-7


def test_h2_srn_requested_day_off_overrides_her_fixed_schedule(
    base_nurses: list[Nurse],
) -> None:
    """An SRN D(r) request overrides her fixed 4-7 schedule."""
    tuesday = TEST_WEEK_START + datetime.timedelta(days=2)
    roster_input = make_input(
        base_nurses,
        requests=[DayOffRequest(nurse_name="SRN_1", date=tuesday)],
    )
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    assert result.grid["SRN_1"][2] == ShiftState.REST_REQUESTED


# ---------------------------------------------------------------------------
# H3 — RN floor
# ---------------------------------------------------------------------------


def test_h3_every_block_has_an_rn(valid_input: RosterInput) -> None:
    """A valid roster must show rn_present=True on every block."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    for d, (morning, afternoon) in enumerate(result.coverage):
        assert morning.rn_present, f"No RN in morning block on day {d}"
        assert afternoon.rn_present, f"No RN in afternoon block on day {d}"


def test_h3_infeasible_when_all_rns_on_leave(base_nurses: list[Nurse]) -> None:
    """If no RN can work any day, the week must be declared infeasible."""
    rn_leave = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in base_nurses
        if n.rank == Rank.RN
    ]
    roster_input = make_input(base_nurses, leave=rn_leave)
    result = solve_week(roster_input)
    assert isinstance(result, InfeasibleResult)


# ---------------------------------------------------------------------------
# H4 — staffing floor
# ---------------------------------------------------------------------------


def test_h4_every_block_meets_floor(valid_input: RosterInput) -> None:
    """Each block in a valid roster must have at least coverage_floor staff."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    floor = valid_input.limits.coverage_floor
    for d, (morning, afternoon) in enumerate(result.coverage):
        assert morning.staff_count >= floor, f"Morning day {d} below floor"
        assert afternoon.staff_count >= floor, f"Afternoon day {d} below floor"


def test_h4_infeasible_when_too_few_nurses_available(base_nurses: list[Nurse]) -> None:
    """With fewer available nurses than the floor, the week must be infeasible."""
    # Put all but 2 nurses on leave for the whole week (floor=3 needs at least 3)
    non_srn = [n for n in base_nurses if n.rank != Rank.SRN]
    nurses_on_leave = non_srn[2:]  # leave only 2 nurses available
    leave_entries = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in nurses_on_leave
    ]
    roster_input = make_input(base_nurses, leave=leave_entries)
    result = solve_week(roster_input)
    assert isinstance(result, InfeasibleResult)


# ---------------------------------------------------------------------------
# H5 — weekly hours cap
# ---------------------------------------------------------------------------


def test_h5_no_nurse_exceeds_weekly_hours_cap(valid_input: RosterInput) -> None:
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    cap = valid_input.limits.weekly_hours_cap
    for nurse_name, hours in result.weekly_hours.items():
        assert hours <= cap, f"{nurse_name} has {hours}h, cap is {cap}h"


def test_h5_infeasible_when_coverage_forces_hours_over_cap(
    base_nurses: list[Nurse],
) -> None:
    """2 RNs, floor=1, cap=10: H10 fixes both at the standard 40h week — over cap.

    Needs 2 RNs (not 1): with hard H10 (spec H10, 2026-07-14), every floor
    nurse with no pins/leave is forced to the full 2F+3H=40h week regardless
    of whether coverage needs her, so a *single*-RN team of the same shape
    is now refused earlier by the pre-solve min-team check (precheck_week,
    design §6) before H10/H5 ever get to collide — that would test team-size
    arithmetic, not the hours cap. 2 RNs is the smallest team that clears the
    precheck (floor=1 needs a team of >= 2) and still lets CP-SAT itself find
    the H5 violation: both are pinned to 40h by H10, and 40h > this cap.
    """
    tiny_pool = [
        Nurse(name="RN_1", rank=Rank.RN),
        Nurse(name="RN_2", rank=Rank.RN),
    ]
    # H10 fixes every floor nurse's week at 40h (2 fulls + 3 halves) here; any
    # cap below that is already violated, regardless of coverage. floor=1 is
    # the documented test-only LegalLimits override (2026-07-14 ruling: the
    # floor is fixed law everywhere else — see tests/conftest.py's make_input).
    limits = LegalLimits(weekly_hours_cap=10, coverage_floor=1)
    roster_input = make_input(tiny_pool, limits=limits)
    result = solve_week(roster_input)
    assert isinstance(result, InfeasibleResult)


# ---------------------------------------------------------------------------
# H6 — 12h rest (non-binding in day-shift)
# ---------------------------------------------------------------------------


def test_h6_day_shift_automatically_satisfies_rest_gap(
    valid_input: RosterInput,
) -> None:
    """In day-shift-only, the 12h gap is structural — no adjacent shifts can overlap."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    # H6 holds by construction in day-shift, but assert it with teeth rather than
    # "a roster exists": for every adjacent pair of working days, the gap from one
    # day's end to the next day's start must be >= 12h. This would fail loudly if a
    # state outside the day-shift envelope (a v2 night shift) ever slipped in.
    hours = {  # (start, end) on a 24h clock
        ShiftState.AM: (7, 13),
        ShiftState.PM: (13, 19),
        ShiftState.FULL: (7, 19),
        ShiftState.FOUR_SEVEN: (7, 16),
    }
    for name, schedule in result.grid.items():
        for d in range(len(schedule) - 1):
            today, tomorrow = schedule[d], schedule[d + 1]
            if today in hours and tomorrow in hours:
                end_today = hours[today][1]
                start_tomorrow = hours[tomorrow][0] + 24  # the next calendar day
                assert start_tomorrow - end_today >= 12, f"{name} day {d}: <12h gap"


# ---------------------------------------------------------------------------
# H7 — consecutive days (week-seam check)
# ---------------------------------------------------------------------------


def test_h7_valid_roster_respects_consecutive_day_limit(
    base_nurses: list[Nurse],
) -> None:
    """Even with carry_over=3, the solver must produce a legal roster.

    carry_over=5 with 5 nurses and floor=3 is mathematically infeasible:
    H7 limits each nurse to at most 1 of (Sunday, Monday), making it impossible
    to staff both days at floor=3.  carry_over=3 (e.g. Thu/Fri/Sat worked) is
    a realistic scenario with enough remaining headroom.
    """
    carry_over = {n.name: 3 for n in base_nurses if n.rank != Rank.SRN}
    roster_input = make_input(base_nurses, carry_over=carry_over)
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    # Verify post-hoc: no nurse exceeds 6 consecutive days including carry-over.
    for name, schedule in result.grid.items():
        nurse = next(n for n in base_nurses if n.name == name)
        if nurse.rank == Rank.SRN:
            continue
        streak = carry_over.get(name, 0)
        for d, state in enumerate(schedule):
            if state.is_working:
                streak += 1
            else:
                streak = 0
            assert streak <= 6, f"{name} has streak of {streak} on day {d}"


def test_h7_infeasible_when_carry_over_forces_rest_but_no_coverage(
    base_nurses: list[Nurse],
) -> None:
    """Carry-over of 6 forces Sunday rest for those nurses.

    If the only available RN has carry_over=6 and must rest Sunday, and no other
    RN can cover, Sunday is infeasible (H3 cannot be met).
    """
    # Put RN_2 and all ENs on leave for the whole week — only RN_1 can cover.
    # Give RN_1 carry_over=6 so she must rest Sunday.
    non_srn_except_rn1 = [
        n for n in base_nurses if n.rank != Rank.SRN and n.name != "RN_1"
    ]
    leave_all_week = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in non_srn_except_rn1
    ]
    carry_over = {**{n.name: 0 for n in base_nurses}, "RN_1": 6}
    # floor=1 is the documented test-only LegalLimits override (2026-07-14
    # ruling); see the note on test_h5_infeasible_when_coverage_forces_hours...
    limits = LegalLimits(coverage_floor=1)
    roster_input = make_input(
        base_nurses, carry_over=carry_over, leave=leave_all_week, limits=limits
    )
    result = solve_week(roster_input)
    assert isinstance(result, InfeasibleResult)
