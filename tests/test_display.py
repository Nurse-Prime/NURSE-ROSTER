"""Tests for web.display — the shift→appearance mapping and the hours label.

Pure presentation helpers, so these are fast unit tests with no database. The
hours-label cases pin down the SRN fix: a 4-7-only week reads as "office", not a
misleading "0" (build-plan: SRN role varies by facility).
"""

from engine import LeaveType, Nurse, Rank, ShiftState
from web.display import (
    cell_style,
    group_by_rank,
    order_by_rank,
    roster_rows,
)


def _nurse(name: str, rank: Rank) -> Nurse:
    """A nurse for ordering/grouping tests — only name and rank matter here."""
    return Nurse(name=name, rank=rank)


def test_cell_style_covers_every_shift_state() -> None:
    # Every ShiftState must have a style — a missing one should raise, not blank.
    for state in ShiftState:
        style = cell_style(state)
        assert style.css_class and style.label_key and style.title_key


def test_worked_nurse_shows_paid_hours() -> None:
    schedule = [ShiftState.FULL, ShiftState.AM] + [ShiftState.REST] * 5
    rows = roster_rows({"RN1": schedule}, {"RN1": 17})
    assert rows[0].hours_label == "17"


def test_office_srn_shows_office_not_zero() -> None:
    # A 4-7-only week credits 0 paid hours; show "office", not a misleading "0".
    schedule = [ShiftState.REST] + [ShiftState.FOUR_SEVEN] * 5 + [ShiftState.REST]
    rows = roster_rows({"SRN1": schedule}, {"SRN1": 0})
    assert rows[0].hours_label == "office"


def test_fully_idle_week_shows_zero() -> None:
    rows = roster_rows({"X": [ShiftState.LEAVE] * 7}, {"X": 0})
    assert rows[0].hours_label == "0"


def test_order_by_rank_is_highest_first_then_entry_order() -> None:
    nurses = [
        _nurse("Zara", Rank.EN),
        _nurse("Bea", Rank.RN),
        _nurse("Sam", Rank.SRN),
        _nurse("Anna", Rank.RN),
    ]
    assert [n.name for n in order_by_rank(nurses)] == ["Sam", "Bea", "Anna", "Zara"]


def test_group_by_rank_blocks_in_rank_order() -> None:
    nurses = [
        _nurse("Anna", Rank.RN),
        _nurse("Zara", Rank.EN),
        _nurse("Sam", Rank.SRN),
    ]
    groups = group_by_rank(nurses)
    assert [label for label, _ in groups] == ["SRN", "RN", "EN"]
    assert [n.name for _, members in groups for n in members] == ["Sam", "Anna", "Zara"]


def test_roster_rows_grouped_by_rank_when_team_given() -> None:
    week = [ShiftState.REST] * 7
    grid = {"Zara": week, "Sam": week, "Anna": week}
    nurses = [
        _nurse("Anna", Rank.RN),
        _nurse("Zara", Rank.EN),
        _nurse("Sam", Rank.SRN),
    ]
    rows = roster_rows(grid, {n: 0 for n in grid}, nurses)
    # Ordered highest-rank-first; each first-of-rank row flags a new block.
    assert [r.name for r in rows] == ["Sam", "Anna", "Zara"]
    assert [r.rank for r in rows] == ["SRN", "RN", "EN"]
    assert [r.group_start for r in rows] == [True, True, True]


def test_roster_rows_keeps_departed_nurse_after_current_team() -> None:
    # A name in the grid but no longer on the team (a nurse who left) is not
    # dropped — its historical row is listed after the current team, ungrouped.
    week = [ShiftState.REST] * 7
    grid = {"Gone": week, "Sam": week}
    rows = roster_rows(grid, {n: 0 for n in grid}, [_nurse("Sam", Rank.RN)])
    assert [r.name for r in rows] == ["Sam", "Gone"]
    assert rows[1].rank == ""


def test_roster_rows_without_team_is_ungrouped() -> None:
    # The no-team path (rank irrelevant) keeps grid order and flags no groups.
    rows = roster_rows({"B": [ShiftState.REST] * 7}, {"B": 0})
    assert rows[0].rank == "" and rows[0].group_start is False


def test_a_stored_leave_kind_shows_its_code() -> None:
    """Decision 039: a Leave day shows Ann / Sick / Vac / Comp / Wksp, and its
    full name for a screen reader, in the same leave colour."""
    style = cell_style(ShiftState.LEAVE, LeaveType.SICK)
    assert style.css_class == "leave"
    assert style.label_key == "leave.code.sick"
    assert style.title_key == "leave.sick"
    assert style.leave_kind == "sick"


def test_leave_without_a_kind_still_reads_leave() -> None:
    """Weeks stored before kinds were kept keep their old label."""
    assert cell_style(ShiftState.LEAVE) == cell_style(ShiftState.LEAVE, None)
    assert cell_style(ShiftState.LEAVE).label_key == "shift.leave.label"


def test_roster_rows_label_each_leave_day_with_its_kind() -> None:
    grid = {"A": [ShiftState.LEAVE, ShiftState.LEAVE] + [ShiftState.FULL] * 5}
    rows = roster_rows(grid, {"A": 55}, leave_kinds={"A": {1: LeaveType.WORKSHOP}})
    assert rows[0].cells[0].label_key == "shift.leave.label"
    assert rows[0].cells[1].label_key == "leave.code.workshop"
