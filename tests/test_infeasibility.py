"""Tests for infeasibility detection and reporting (spec §6).

When a week cannot be staffed the engine must return an InfeasibleResult that
names the failing constraint and the day it fails on — never a broken roster,
and never a generic "unknown" for cases that are clearly diagnosable.
"""

import datetime

import pytest

from engine.model import (
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
)
from engine.solver import SolverTimedOut, solve_week
from tests.conftest import TEST_WEEK_START, make_input


def test_impossible_week_returns_infeasible_result(base_nurses: list[Nurse]) -> None:
    """An impossible input must always produce InfeasibleResult, not RosterOutput."""
    all_leave = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in base_nurses
        if n.rank != Rank.SRN
    ]
    result = solve_week(make_input(base_nurses, leave=all_leave))
    assert isinstance(result, InfeasibleResult)


def test_infeasible_reason_is_human_readable(base_nurses: list[Nurse]) -> None:
    """InfeasibleResult.reason must be a non-empty, human-readable string."""
    all_leave = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in base_nurses
        if n.rank != Rank.SRN
    ]
    result = solve_week(make_input(base_nurses, leave=all_leave))
    assert isinstance(result, InfeasibleResult)
    assert result.reason.strip() != ""


def test_h3_violation_is_identified_with_constraint_id(
    base_nurses: list[Nurse],
) -> None:
    """No RNs available → failing_constraint must be 'H3' with failing_day set."""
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
    result = solve_week(make_input(base_nurses, leave=rn_leave))
    assert isinstance(result, InfeasibleResult)
    assert (
        result.failing_constraint == "H3"
    ), f"Expected H3, got '{result.failing_constraint}'"
    assert result.failing_day is not None
    # Sunday (TEST_WEEK_START) is the first day checked; it must be the reported day.
    assert result.failing_day == TEST_WEEK_START


def test_h4_violation_is_identified_with_constraint_id(
    base_nurses: list[Nurse],
) -> None:
    """1 nurse available, floor=3 → failing_constraint must be 'H4' with day set."""
    non_srn = [n for n in base_nurses if n.rank != Rank.SRN]
    # Leave only non_srn[0] (RN_1) available; H3 is satisfied but H4 cannot be.
    leave = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in non_srn[1:]
    ]
    result = solve_week(make_input(base_nurses, leave=leave))
    assert isinstance(result, InfeasibleResult)
    assert (
        result.failing_constraint == "H4"
    ), f"Expected H4, got '{result.failing_constraint}'"
    assert result.failing_day is not None
    assert result.failing_day == TEST_WEEK_START


def test_failing_day_is_within_the_roster_week(base_nurses: list[Nurse]) -> None:
    """When a failing_day is reported it must fall within the 7-day roster window."""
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
    result = solve_week(make_input(base_nurses, leave=rn_leave))
    assert isinstance(result, InfeasibleResult)
    if result.failing_day is not None:
        week_end = TEST_WEEK_START + datetime.timedelta(days=6)
        assert TEST_WEEK_START <= result.failing_day <= week_end


def test_solver_timeout_raises_rather_than_reporting_infeasible(
    valid_input: RosterInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout (CP-SAT UNKNOWN) must raise SolverTimedOut, never be called infeasible.

    Telling a nurse a solvable week is impossible is the one thing the engine must
    never do; a run that merely ran out of time is a distinct, honest outcome.
    """
    from ortools.sat.python import cp_model

    monkeypatch.setattr(
        cp_model.CpSolver, "solve", lambda self, model: cp_model.UNKNOWN
    )
    with pytest.raises(SolverTimedOut):
        solve_week(valid_input)
