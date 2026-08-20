"""Short-staffed mode (understaffing rulings D2/D3, design 2026-07-17).

A standing facility declaration relaxes H3/H4 into phase-A-minimized,
warned shortfalls. Law tier untouched; never default.
"""

import datetime

from engine import InfeasibleResult, RosterOutput, solve_week
from engine.model import Nurse, Rank, RosterInput, ShiftState
from engine.warnings import coverage_summary

_WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _input(**kwargs: object) -> RosterInput:
    """A minimal RosterInput, with ``kwargs`` overriding any default field.

    Built field-by-field rather than from conftest's ``make_input`` so a test
    can assert on the *defaults themselves* — notably that
    ``allow_short_staffed`` is False unless a test sets it, which is the
    guarantee the whole declared-mode feature rests on.
    """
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


def _tiny_team() -> list[Nurse]:
    """The 1 RN + 3 EN ward from spec H4 — 28 block-presences against 42 needed.

    Too thin to staff 3-per-block legally, but thick enough to put one body on
    every block, which is exactly the gap short-staffed mode was ruled in to
    cover (2026-07-17/18).
    """
    return [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]


def _declared_input() -> RosterInput:
    """The tiny team with the standing declaration switched on — the mode's subject."""
    return _input(nurses=_tiny_team(), allow_short_staffed=True)


def test_declared_tiny_team_generates() -> None:
    assert isinstance(solve_week(_declared_input()), RosterOutput)


def test_declared_rn_less_blocks_are_the_arithmetic_minimum() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    rn_less = sum(1 for day in result.coverage for b in day if not b.rn_present)
    assert rn_less == 7  # one RN's standard week covers exactly 7 of 14 blocks


def test_declared_never_schedules_an_empty_block() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    assert all(b.staff_count >= 1 for day in result.coverage for b in day)


def test_declared_law_tier_still_holds() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    for name, hours in result.weekly_hours.items():
        assert hours <= 60
    for states in result.grid.values():  # H10: standard week untouched
        fulls = sum(s is ShiftState.FULL for s in states)
        halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in states)
        assert (fulls, halves) == (2, 3)


def test_undeclared_tiny_team_still_refused() -> None:
    result = solve_week(_input(nurses=_tiny_team()))
    assert isinstance(result, InfeasibleResult)
    assert result.reason_key == "team_too_small"


def test_declared_minimality_survives_a_starved_budget() -> None:
    # Mirrors test_two_phase: the structural counts must not depend on the
    # time limit (the decay-proofing this architecture exists for).
    result = solve_week(_declared_input(), time_limit_s=3.0, num_workers=1)
    assert isinstance(result, RosterOutput)
    assert sum(1 for day in result.coverage for b in day if not b.rn_present) == 7


def test_declared_fully_staffed_week_has_zero_shortfall(
    base_nurses: list[Nurse],
) -> None:
    # The mode costs a healthy team nothing: tiers prove 0 and pin.
    result = solve_week(_input(nurses=base_nurses, allow_short_staffed=True))
    assert isinstance(result, RosterOutput)
    assert all(
        b.rn_present and not b.below_floor for day in result.coverage for b in day
    )


def test_rn_less_block_warning_names_indirect_supervision() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    rn_less_warnings = [w for w in result.warnings if "NO REGISTERED NURSE" in w]
    assert len(rn_less_warnings) == 7
    assert all("indirect supervision" in w for w in rn_less_warnings)


def test_below_minimum_block_warning_names_the_count() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    assert any("below the legal staffing minimum" in w for w in result.warnings)


def test_fully_staffed_week_gets_no_short_staffed_warnings(
    base_nurses: list[Nurse],
) -> None:
    result = solve_week(_input(nurses=base_nurses, allow_short_staffed=True))
    assert isinstance(result, RosterOutput)
    assert not any("NO REGISTERED NURSE" in w for w in result.warnings)
    assert not any("below the legal staffing minimum" in w for w in result.warnings)


def test_declared_shortfall_is_the_arithmetic_minimum() -> None:
    # 4 nurses x 7 block-presences = 28 supplied vs 42 required (14 blocks
    # x floor 3): the locked tier must leave exactly 14 units short.
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    shortfall = sum(max(0, 3 - b.staff_count) for day in result.coverage for b in day)
    assert shortfall == 14
