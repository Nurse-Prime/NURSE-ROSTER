"""Tests for S16 — double-pay rotation (spec S16, rewritten 2026-12-16, decision 042).

Sunday and public-holiday work is paid double, so S16 shares one measure:
each nurse's double-pay hours against her fair share (the team's rate times
her weeks on the team). A premium shift costs in proportion to how far a
nurse sits ahead of the most-behind nurse, so it flows to whoever is short.

A small 8-nurse pool keeps solves fast; rotation logic is size-independent.
"""

import datetime

import pytest

from engine.double_pay import surplus_hours
from engine.model import (
    DoublePayHistory,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
    WeekHistory,
)
from engine.objective import _W_S13, _s16_weight
from engine.solver import solve_week
from engine.validation import InvalidRosterInput
from engine.warnings import coverage_summary, generate_warnings
from tests.conftest import make_input

_POOL = [
    Nurse("RN_1", Rank.RN),
    Nurse("RN_2", Rank.RN),
    Nurse("EN_1", Rank.EN),
    Nurse("EN_2", Rank.EN),
    Nurse("EN_3", Rank.EN),
    Nurse("EN_4", Rank.EN),
    Nurse("EN_5", Rank.EN),
    Nurse("EN_6", Rank.EN),
]

WEEK_1 = datetime.date(2026, 7, 5)  # a Sunday
WEEK_2 = WEEK_1 + datetime.timedelta(days=7)
THURSDAY = 4

# Three nurses one full shift ahead over four weeks; the rest have none.
_AHEAD = {"RN_1", "EN_1", "EN_2"}
_HISTORY = {
    n.name: DoublePayHistory(hours=11 if n.name in _AHEAD else 0, weeks=4)
    for n in _POOL
}


def _fulls_on(roster: RosterOutput, day: int) -> set[str]:
    """Who drew a 7-7 on ``day`` — S15 fixes how many, S16 who."""
    return {n for n, s in roster.grid.items() if s[day] == ShiftState.FULL}


def test_surplus_measures_hours_against_fair_share() -> None:
    history = {
        "A": DoublePayHistory(hours=44, weeks=4),
        "B": DoublePayHistory(hours=0, weeks=4),
        "C": DoublePayHistory(hours=22, weeks=2),
    }
    surplus = surplus_hours(history, ["A", "B", "C"])  # rate 66 / 10 = 6.6
    assert surplus == pytest.approx({"A": 17.6, "B": -26.4, "C": 8.8})


def test_transfer_in_sits_at_average() -> None:
    history = {"A": DoublePayHistory(hours=11, weeks=1)}
    assert surplus_hours(history, ["A", "New"])["New"] == 0.0


def test_no_history_means_no_surplus() -> None:
    assert surplus_hours({}, ["A", "B"]) == {"A": 0.0, "B": 0.0}


def test_premium_full_goes_to_the_nurse_behind() -> None:
    """Nurses a full shift ahead are not handed the Sunday 7-7 while five
    teammates behind them are available."""
    result = solve_week(
        make_input(_POOL, week_start=WEEK_1, double_pay_history=_HISTORY)
    )
    assert isinstance(result, RosterOutput)
    assert not _fulls_on(result, 0) & _AHEAD


def test_holiday_full_goes_to_the_nurse_behind() -> None:
    """A holiday weighs the same as a Sunday: the ahead nurses are spared its
    7-7s too."""
    result = solve_week(
        make_input(
            _POOL,
            week_start=WEEK_1,
            double_pay_history=_HISTORY,
            holidays=frozenset({THURSDAY}),
        )
    )
    assert isinstance(result, RosterOutput)
    assert not _fulls_on(result, THURSDAY) & _AHEAD


def test_two_week_chain_rotates_the_sunday_fulls() -> None:
    """Chained weeks: whoever carried week 1's Sunday fulls is spared week 2's.

    Week 2's history is exactly what the service would derive from week 1.
    """
    week1 = solve_week(make_input(_POOL, week_start=WEEK_1))
    assert isinstance(week1, RosterOutput)
    first_takers = _fulls_on(week1, 0)
    assert first_takers, "an even 8-nurse week needs at least one Sunday full"

    history = {
        name: DoublePayHistory(hours=states[0].paid_hours, weeks=1)
        for name, states in week1.grid.items()
    }
    week2 = solve_week(
        make_input(
            _POOL,
            week_start=WEEK_2,
            carry_over=week1.ending_streak,
            prev_saturday_full=week1.ending_saturday_full,
            double_pay_history=history,
        )
    )
    assert isinstance(week2, RosterOutput)
    repeats = _fulls_on(week2, 0) & first_takers
    assert not repeats, f"{repeats} took the Sunday full two weeks running"


def test_cold_start_without_history_still_solves() -> None:
    result = solve_week(make_input(_POOL, week_start=WEEK_1))
    assert isinstance(result, RosterOutput)


@pytest.mark.parametrize(
    "record, match",
    [
        (DoublePayHistory(hours=-1, weeks=4), "negative"),
        (DoublePayHistory(hours=11, weeks=0), "at least 1 week"),
    ],
)
def test_bad_double_pay_history_is_invalid(
    record: DoublePayHistory, match: str
) -> None:
    with pytest.raises(InvalidRosterInput, match=match):
        solve_week(make_input(_POOL, double_pay_history={"EN_1": record}))


def test_double_pay_history_for_unknown_nurse_is_invalid() -> None:
    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(
            make_input(
                _POOL,
                double_pay_history={"Ghost": DoublePayHistory(hours=0, weeks=1)},
            )
        )


F, A, P, D = ShiftState.FULL, ShiftState.AM, ShiftState.PM, ShiftState.REST
OFF = ShiftState.FOUR_SEVEN

# A hand-made week: Thursday (4) is a holiday. "Behind" works only plain days.
_GRID: dict[str, list[ShiftState]] = {
    "SRN": [D, OFF, OFF, OFF, OFF, OFF, D],
    "Behind": [D, F, A, P, D, F, A],
    "Sunday": [F, A, D, D, P, F, A],
    "Holiday": [D, A, F, D, P, F, A],
}


def _warnings(
    history: dict[str, DoublePayHistory], grid: dict[str, list[ShiftState]] = _GRID
) -> list[str]:
    hours = {n: sum(s.paid_hours for s in states) for n, states in grid.items()}
    coverage = coverage_summary(grid, {"Behind"}, "SRN", 3)
    return generate_warnings(
        grid,
        hours,
        coverage,
        "SRN",
        {"Behind"},
        history=WeekHistory(double_pay_history=history),
        holidays=frozenset({THURSDAY}),
    )


def _behind(warnings: list[str]) -> list[str]:
    return [w for w in warnings if "behind on double-pay hours" in w]


def test_holiday_duty_lists_who_works_it() -> None:
    warnings = _warnings({})
    assert "Sunday duty: Sunday" in warnings
    assert "Public holiday duty (Thursday): Holiday, Sunday" in warnings


def test_behind_warning_fires_one_full_shift_behind() -> None:
    history = {  # rate 11h/week; Behind's share 11h, she has 0
        "Behind": DoublePayHistory(hours=0, weeks=1),
        "Sunday": DoublePayHistory(hours=22, weeks=1),
    }
    assert _behind(_warnings(history)) == [
        "Behind: 11h behind on double-pay hours (Sundays and public holidays)"
    ]


def test_no_behind_warning_under_one_full_shift() -> None:
    history = {  # rate 11h/week; Behind is 10h short
        "Behind": DoublePayHistory(hours=1, weeks=1),
        "Sunday": DoublePayHistory(hours=21, weeks=1),
    }
    assert _behind(_warnings(history)) == []


def test_no_behind_warning_when_she_works_a_premium_shift() -> None:
    history = {
        "Holiday": DoublePayHistory(hours=0, weeks=1),
        "Sunday": DoublePayHistory(hours=22, weeks=1),
    }
    assert _behind(_warnings(history)) == []


def test_no_behind_warning_when_she_takes_a_premium_day_off() -> None:
    # Leave on Sunday is her own choice this week: nothing to flag.
    history = {
        "Behind": DoublePayHistory(hours=0, weeks=1),
        "Sunday": DoublePayHistory(hours=22, weeks=1),
    }
    grid = {**_GRID, "Behind": [ShiftState.LEAVE, F, A, P, D, F, A]}
    assert _behind(_warnings(history, grid)) == []


def test_srn_is_never_named_behind() -> None:
    history = {
        "SRN": DoublePayHistory(hours=0, weeks=4),
        "Sunday": DoublePayHistory(hours=44, weeks=4),
    }
    assert not any("SRN" in w for w in _behind(_warnings(history)))


def test_s16_never_outweighs_even_presence_however_far_behind() -> None:
    # A nurse 150h behind must not price the rest of the team off Sundays and
    # holidays: one premium shift may never cost more than one staff missing
    # from a block (S13 outranks S16, spec §5).
    for state in (ShiftState.FULL, ShiftState.AM, ShiftState.PM):
        assert _s16_weight(150, state) < _W_S13
        assert _s16_weight(150, state) == _s16_weight(22, state)
