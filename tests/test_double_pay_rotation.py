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
)
from engine.solver import solve_week
from engine.validation import InvalidRosterInput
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


def test_overdue_sunday_warning_names_the_nurse() -> None:
    """A nurse past this team's own Sunday cadence (with margin) is flagged
    by name (design 2026-09-09-rotation-fairness-design.md §3)."""
    result = solve_week(
        make_input(
            _POOL,
            sunday_cycle_weeks=2,
            weeks_since_full_sunday={"EN_3": 5},
        )
    )
    assert isinstance(result, RosterOutput)
    if result.grid["EN_3"][0] != ShiftState.FULL:
        assert any(
            "EN_3" in w and "hasn't had a full Sunday" in w for w in result.warnings
        ), result.warnings


def test_no_overdue_sunday_warning_below_the_margin() -> None:
    """A nurse only slightly behind cadence (at, not past, the 1.5x margin)
    is not flagged."""
    result = solve_week(
        make_input(
            _POOL,
            sunday_cycle_weeks=4,
            weeks_since_full_sunday={"EN_3": 4},
        )
    )
    assert isinstance(result, RosterOutput)
    assert not any("hasn't had a full Sunday" in w for w in result.warnings)


def test_unknown_names_in_overdue_sunday_inputs_are_rejected() -> None:
    """The overdue-Sunday input validates names like every other seam input —
    a stale name is a real bug, not a warning that quietly never fires."""
    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_POOL, weeks_since_full_sunday={"Ghost": 3}))


def test_nonsensical_sunday_cycle_is_rejected() -> None:
    """A cycle length below 1 week is meaningless — caught as malformed input,
    not silently used as a warning threshold."""
    with pytest.raises(InvalidRosterInput, match="sunday_cycle_weeks"):
        solve_week(make_input(_POOL, sunday_cycle_weeks=0))
    with pytest.raises(InvalidRosterInput, match="sunday_cycle_weeks"):
        solve_week(make_input(_POOL, sunday_cycle_weeks=-3))
