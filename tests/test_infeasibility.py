"""Tests for infeasibility detection and reporting (spec §6).

When a week cannot be staffed the engine must return an InfeasibleResult that
names the failing constraint and the day it fails on — never a broken roster,
and never a generic "unknown" for cases that are clearly diagnosable.
"""

import datetime

import pytest

from engine.model import (
    DayOffRequest,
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
    """No RNs available all week → failing_constraint must be 'H3'.

    Pre-solve refusal (precheck_week, design §6) now catches this: zero RN
    presence across the whole week is a week-wide certainty, not tied to one
    day, so failing_day is None here — contrast
    tests/test_edge_cases.py::test_everyone_off_the_same_day_is_infeasible,
    where a single-day D(r) pin still reaches the solver's per-day diagnosis
    and does report a specific day.
    """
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
    assert result.failing_day is None


def test_h4_violation_is_identified_with_constraint_id(
    base_nurses: list[Nurse],
) -> None:
    """2 nurses available (both RNs), floor=3 → failing_constraint must be 'H4'.

    Pre-solve refusal (precheck_week, design §6) now catches this before the
    solver runs. Both remaining nurses must be RNs — leaving only 2 of 3 RNs'
    worth of full-week presence (14) meets the RN-supply check exactly, so
    the *general* staffing-floor check is what fires, not the more specific
    RN check (see test_h3_violation_is_identified_with_constraint_id above
    for that path). failing_day is None: this is a week-wide supply
    shortfall, not a specific day.
    """
    non_srn = [n for n in base_nurses if n.rank != Rank.SRN]
    # Leave only non_srn[0] and non_srn[1] (RN_1, RN_2) available; H3's RN
    # count and RN-supply checks are both satisfied, so only H4 can fire.
    leave = [
        LeaveEntry(
            nurse_name=n.name,
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for n in non_srn[2:]
    ]
    result = solve_week(make_input(base_nurses, leave=leave))
    assert isinstance(result, InfeasibleResult)
    assert (
        result.failing_constraint == "H4"
    ), f"Expected H4, got '{result.failing_constraint}'"
    assert result.failing_day is None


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


# ---------------------------------------------------------------------------
# Pre-solve refusals (design §6) — provably-impossible weeks are refused
# before CP-SAT ever runs, with a plain-language, escalation-ready message.
# ---------------------------------------------------------------------------


def test_five_nurse_team_is_refused_with_min_team_message() -> None:
    """Below 2 x floor floor-nurses, no arrangement can ever meet H4 — refused
    on team size alone, before the solver runs."""
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(3)
    ]
    result = solve_week(make_input(team))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H4"
    assert "at least 6" in result.reason


def test_single_rn_week_is_refused_with_rn_message() -> None:
    """Fewer than 2 RNs on the floor can never cover 14 blocks each needing
    one — refused with the RN count named."""
    team = [Nurse("RNa", Rank.RN)] + [Nurse(f"EN{i}", Rank.EN) for i in range(5)]
    result = solve_week(make_input(team))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H3"
    assert "2 RNs" in result.reason


def test_carry_streak_plus_midweek_pin_names_the_nurse(
    base_nurses: list[Nurse],
) -> None:
    """The sharpest cold-start edge (standard-week follow-up #1): a 6-day
    carry-over forces Sunday rest (H7), a midweek D(r) pins a second, separate
    off day, and H10 leaves exactly one engine rest to give — so her off days
    can never form one block (H8). No arrangement of the *team* fixes this; the
    refusal must name her, cite the streak, and reference the colliding rules
    instead of the old generic 'unknown' paragraph that named nobody."""
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            requests=[DayOffRequest(nurse_name="EN_4", date=wednesday)],
        )
    )
    assert isinstance(result, InfeasibleResult)
    assert "EN_4" in result.reason
    lowered = result.reason.lower()
    assert "carry" in lowered or "streak" in lowered
    assert "H7" in result.failing_constraint
    assert "H8" in result.failing_constraint
    assert result.failing_day is None


def test_solo_collision_via_leave_names_the_nurse(base_nurses: list[Nurse]) -> None:
    """The same collision through a single midweek leave day (leave pins are
    off days too, spec H2/H8) must also be diagnosed per nurse, not generically."""
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            leave=[
                LeaveEntry(
                    nurse_name="EN_4",
                    start=wednesday,
                    end=wednesday,
                    leave_type=LeaveType.ANNUAL,
                )
            ],
        )
    )
    assert isinstance(result, InfeasibleResult)
    assert "EN_4" in result.reason
    assert "H7" in result.failing_constraint
    assert "H8" in result.failing_constraint


def test_every_solo_stuck_nurse_is_named(base_nurses: list[Nurse]) -> None:
    """Two nurses with the same personal collision: the refusal names both, so
    the in-charge fixes the week in one pass instead of one regenerate per nurse."""
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_3": 6, "EN_4": 6},
            requests=[
                DayOffRequest(nurse_name="EN_3", date=wednesday),
                DayOffRequest(nurse_name="EN_4", date=wednesday),
            ],
        )
    )
    assert isinstance(result, InfeasibleResult)
    assert "EN_3" in result.reason
    assert "EN_4" in result.reason


def test_streak_alone_is_never_reported_as_a_collision(
    base_nurses: list[Nurse],
) -> None:
    """A 6-day streak with no pins is a normal week (rest Sun+Mon) — the
    diagnosis must never turn a solvable input into a refusal."""
    result = solve_week(make_input(base_nurses, carry_over={"EN_4": 6}))
    assert not isinstance(result, InfeasibleResult)


# ---------------------------------------------------------------------------
# Structured refusals: every InfeasibleResult carries a machine-readable
# reason_key the web layer can translate, alongside the English reason.
# ---------------------------------------------------------------------------


def test_infeasible_result_defaults_to_generic_key() -> None:
    """Existing constructors (and hand-built test fixtures) stay valid."""
    result = InfeasibleResult(reason="x", failing_constraint="H3", failing_day=None)
    assert result.reason_key == "generic"
    assert result.reason_params == {}


def test_infeasible_result_rejects_unknown_reason_key() -> None:
    """reason_key is machine-read by the web layer — typos must fail loudly."""
    with pytest.raises(ValueError):
        InfeasibleResult(
            reason="x",
            failing_constraint="H3",
            failing_day=None,
            reason_key="not_a_real_key",
        )


def test_leave_crushed_week_is_refused_with_supply_message() -> None:
    """6 nurses, three on full-week leave: supply 21 < the 42 required slots."""
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN), Nurse("RNc", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(3)
    ]
    leave = [
        LeaveEntry(
            nurse_name=f"EN{i}",
            start=TEST_WEEK_START,
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for i in range(3)
    ]
    result = solve_week(make_input(team, leave=leave))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H4"
    assert "leave" in result.reason.lower()
