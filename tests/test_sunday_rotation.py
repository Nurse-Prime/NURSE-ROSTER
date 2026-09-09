"""Tests for S16 — Sunday rotation (spec §4, added 2026-07-05).

Sunday day-shift is overtime. S15 already keeps the number of Sunday 7-7s to
the coverage-forced minimum; S16 decides WHO gets them: assigning a Sunday
full costs proportionally to a nurse's recent full-Sunday count (and a half
to her half-Sunday count), so the premium rotates through the team instead of
landing on the same nurses week after week — the in-charge's ruling: over a
cycle everyone gets ~1 full + ~3 half Sundays, never everyone at once.

A small 8-nurse pool keeps solves fast; rotation logic is size-independent.
"""

import datetime

import pytest

from engine.model import (
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
    SundayHistory,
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


def _sunday_fulls(roster: RosterOutput) -> set[str]:
    """Who drew a 7-7 on Sunday (day 0) — the shift S16 rotates.

    A set, not a count: S15 already fixes *how many* Sunday fulls a week has,
    so these tests are about **who** carries the 11 overtime hours.
    """
    return {n for n, s in roster.grid.items() if s[0] == ShiftState.FULL}


def test_s16_sunday_fulls_avoid_nurses_who_just_had_one() -> None:
    """A nurse with a recent full Sunday is not handed another while
    zero-history teammates are available."""
    history = {
        "RN_1": SundayHistory(fulls=1, halves=0),
        "EN_1": SundayHistory(fulls=1, halves=0),
        "EN_2": SundayHistory(fulls=1, halves=1),
    }
    result = solve_week(make_input(_POOL, week_start=WEEK_1, sunday_history=history))
    assert isinstance(result, RosterOutput)

    repeat_offenders = _sunday_fulls(result) & set(history)
    assert not repeat_offenders, (
        f"Sunday fulls went to {repeat_offenders} despite their recent full "
        f"Sundays, with five zero-history nurses available"
    )


def test_s16_two_week_chain_rotates_the_sunday_fulls() -> None:
    """Chained weeks: whoever carried week 1's Sunday fulls is spared week 2's.

    This is the rotation working end to end — week 2's history is exactly what
    the service would derive from week 1's stored grid.
    """
    week1 = solve_week(make_input(_POOL, week_start=WEEK_1))
    assert isinstance(week1, RosterOutput)
    first_takers = _sunday_fulls(week1)
    assert first_takers, "an even 8-nurse week needs at least one Sunday full"

    history = {
        name: SundayHistory(
            fulls=int(states[0] == ShiftState.FULL),
            halves=int(states[0] in (ShiftState.AM, ShiftState.PM)),
        )
        for name, states in week1.grid.items()
    }
    week2 = solve_week(
        make_input(
            _POOL,
            week_start=WEEK_2,
            carry_over=week1.ending_streak,
            prev_saturday_full=week1.ending_saturday_full,
            sunday_history=history,
        )
    )
    assert isinstance(week2, RosterOutput)

    repeats = _sunday_fulls(week2) & first_takers
    assert not repeats, f"{repeats} took the Sunday full two weeks running"


def test_s16_cold_start_without_history_still_solves() -> None:
    """No stored weeks yet → no history → S16 is silent and the week solves."""
    result = solve_week(make_input(_POOL, week_start=WEEK_1))
    assert isinstance(result, RosterOutput)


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
