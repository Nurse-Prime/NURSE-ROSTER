"""Tests for the AM/PM balance soft rules: S10 (daily) and S11 (per-nurse).

Small, fast checks on the baseline pool (independent of the Aranos sample): a
generated week must keep the two blocks balanced with the morning never lighter,
and must not pile a nurse's half-days all on one side.
"""

from engine.model import RosterInput, RosterOutput, ShiftState
from engine.solver import solve_week


def test_daily_blocks_are_balanced_morning_not_lighter(
    valid_input: RosterInput,
) -> None:
    """S10: each day's morning and afternoon counts are close, morning >= afternoon."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    for d, (morning, afternoon) in enumerate(result.coverage):
        am, pm = morning.staff_count, afternoon.staff_count
        assert am >= pm, f"day {d}: afternoon-heavy ({am} Am vs {pm} Pm)"
        assert am - pm <= 2, f"day {d}: blocks too far apart ({am} vs {pm})"


def test_no_nurse_gets_all_one_block(valid_input: RosterInput) -> None:
    """S11: a working nurse's half-days split across Am and Pm, not all one side."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    for name, sched in result.grid.items():
        am = sum(s == ShiftState.AM for s in sched)
        pm = sum(s == ShiftState.PM for s in sched)
        assert abs(am - pm) <= 1, f"{name}: lopsided half-days ({am} Am vs {pm} Pm)"
