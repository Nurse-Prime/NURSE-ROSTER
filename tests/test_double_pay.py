"""Public holidays as premium days (spec §1 "Public holidays", S15; decision 042).

A holiday is staffed like any other day and changes no hours; it is paid
double, like Sunday, so S15 prefers halves on it too.
"""

import datetime

import pytest

from engine.double_pay import premium_credit_hours, premium_days
from engine.model import Nurse, Rank, RosterOutput, ShiftState
from engine.solver import solve_week
from engine.validation import InvalidRosterInput
from tests.conftest import make_input

_POOL = [
    Nurse("SRN_1", Rank.SRN),
    Nurse("RN_1", Rank.RN),
    Nurse("RN_2", Rank.RN),
    Nurse("EN_1", Rank.EN),
    Nurse("EN_2", Rank.EN),
    Nurse("EN_3", Rank.EN),
    Nurse("EN_4", Rank.EN),
    Nurse("EN_5", Rank.EN),
    Nurse("EN_6", Rank.EN),
]

WEEK = datetime.date(2026, 7, 5)  # a Sunday
MONDAY = 1
THURSDAY = 4


def _solve(holidays: frozenset[int]) -> RosterOutput:
    result = solve_week(make_input(_POOL, week_start=WEEK, holidays=holidays))
    assert isinstance(result, RosterOutput)
    return result


def _counts(states: list[ShiftState]) -> tuple[int, int]:
    fulls = sum(s == ShiftState.FULL for s in states)
    halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in states)
    return fulls, halves


def _fulls_on(roster: RosterOutput, day: int) -> int:
    return sum(states[day] == ShiftState.FULL for states in roster.grid.values())


def test_premium_days_are_sunday_and_the_holidays() -> None:
    assert premium_days(frozenset()) == frozenset({0})
    assert premium_days(frozenset({THURSDAY})) == frozenset({0, THURSDAY})


def test_sunday_that_is_a_holiday_counts_once() -> None:
    assert premium_days(frozenset({0})) == frozenset({0})


def test_holiday_week_keeps_every_standard_count() -> None:
    plain = _solve(frozenset())
    holiday = _solve(frozenset({THURSDAY}))
    for name in plain.grid:
        assert _counts(holiday.grid[name]) == _counts(plain.grid[name]), name


def test_weekday_holiday_prefers_halves() -> None:
    """S13 spreads this pool's 16 fulls at 2-3 a day and puts 3 on Monday;
    made a holiday, Monday carries no more fulls than any ordinary day (S15)."""
    plain = _solve(frozenset())
    holiday = _solve(frozenset({MONDAY}))
    plain_fulls = [_fulls_on(plain, d) for d in range(7)]
    ordinary = [_fulls_on(holiday, d) for d in range(2, 7)]
    assert plain_fulls[MONDAY] > min(plain_fulls[2:])
    assert _fulls_on(holiday, MONDAY) <= min(ordinary)


def test_srn_keeps_office_shift_on_weekday_holiday() -> None:
    holiday = _solve(frozenset({THURSDAY}))
    assert holiday.grid["SRN_1"][THURSDAY] == ShiftState.FOUR_SEVEN


def test_holiday_index_out_of_range_is_invalid() -> None:
    with pytest.raises(InvalidRosterInput, match="holidays"):
        solve_week(make_input(_POOL, week_start=WEEK, holidays=frozenset({7})))


def test_a_premium_day_taken_off_counts_as_a_half_shift() -> None:
    # Primus 2026-12-16: leave or a requested day off on a Sunday or holiday
    # is her choice — it counts as taken (6h), never as missed double pay.
    assert premium_credit_hours(ShiftState.LEAVE) == 6
    assert premium_credit_hours(ShiftState.REST_REQUESTED) == 6


def test_a_routine_rest_day_on_a_premium_day_is_missed_not_taken() -> None:
    # The tool's own rest day was her turn, not her choice: she is still owed.
    assert premium_credit_hours(ShiftState.REST) == 0


def test_a_worked_premium_day_counts_its_paid_hours() -> None:
    assert premium_credit_hours(ShiftState.FULL) == 11
    assert premium_credit_hours(ShiftState.AM) == 6
    assert premium_credit_hours(ShiftState.PM) == 6
