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
    RosterOutput,
    ShiftState,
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


def _counts(schedule: list[ShiftState]) -> tuple[int, int]:
    fulls = sum(s == ShiftState.FULL for s in schedule)
    halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in schedule)
    return fulls, halves


def test_carry_streak_plus_heavy_pins_shortens_her_week(
    base_nurses: list[Nurse],
) -> None:
    """A 6-day streak plus two pins: 5 workable days, but Sunday must be rest,
    so she can legally work only 4. Once refused (H7+H10 collision); since
    decision 041 her week is the 4-day row (2F+2H) and the week generates."""
    thursday = TEST_WEEK_START + datetime.timedelta(days=4)
    saturday = TEST_WEEK_START + datetime.timedelta(days=6)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            requests=[
                DayOffRequest(nurse_name="EN_4", date=thursday),
                DayOffRequest(nurse_name="EN_4", date=saturday),
            ],
        )
    )
    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    assert not result.grid["EN_4"][0].is_working
    assert _counts(result.grid["EN_4"]) == (2, 2)


def test_carry_streak_plus_leave_shortens_her_week(
    base_nurses: list[Nurse],
) -> None:
    """The same through leave (leave pins are off days too, spec H2): 3 leave
    days leave Sun-Wed, Sunday must be rest, so 3 legal days -> 2F+1H."""
    thursday = TEST_WEEK_START + datetime.timedelta(days=4)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            leave=[
                LeaveEntry(
                    nurse_name="EN_4",
                    start=thursday,
                    end=thursday + datetime.timedelta(days=2),
                    leave_type=LeaveType.ANNUAL,
                )
            ],
        )
    )
    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    assert not result.grid["EN_4"][0].is_working
    assert _counts(result.grid["EN_4"]) == (2, 1)


def test_every_solo_stuck_nurse_is_named(base_nurses: list[Nurse]) -> None:
    """Two nurses with the same personal collision: the refusal names both, so
    the in-charge fixes the week in one pass instead of one regenerate per nurse.

    The collision: an EN whose previous Saturday was a 7-7, pinned off Wed-Sat,
    has Sun-Tue for 2F+1H — Sunday cannot be full (H9 seam), so her two fulls
    would fall back-to-back on Mon+Tue, which H9 never allows an EN.
    """
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_3": 1, "EN_4": 1},
            prev_saturday_full={"EN_3": True, "EN_4": True},
            requests=[
                DayOffRequest(
                    nurse_name=name, date=TEST_WEEK_START + datetime.timedelta(d)
                )
                for name in ("EN_3", "EN_4")
                for d in (3, 4, 5, 6)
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
    assert result.reason_key == "supply_short"


# ---------------------------------------------------------------------------
# Carry-over refusals after the forced-split exemption (design 2026-07-17):
# only the pure-law claim remains — a 6-day streak cannot work Sunday (H7).
# The short-lived day-1 "Monday trap" refusal (PR #59) became the forced-split
# generate path; see tests/test_h8_h9.py for those weeks succeeding.
# ---------------------------------------------------------------------------


def _ten_nurse_team() -> list[Nurse]:
    """3 RNs + 7 ENs — comfortably staffable, so no refusal comes from thin supply."""
    return [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]


def test_carry_forces_rest_claims_sunday_only() -> None:
    """The per-day scan may claim a forced rest ONLY for a 6-day streak on Sunday.

    Guards the PR #59 rollback. That release also claimed Monday was forced
    for a 5-day streak (the "Monday trap"), which was true only while H8
    banned split rest days. Once H8 gained its forced-split exemption
    (2026-07-17), resting Sunday *alone* legally resets a streak — Sat 19:00
    to Mon 07:00 clears H7's 36 continuous hours — so those weeks generate
    with a split warning instead of being refused. A diagnosis that still
    claimed Monday would refuse weeks the solver can actually staff, which is
    the one failure mode this product must never have.
    """
    from engine.config import STATUTORY_LIMITS
    from engine.solver import _carry_forces_rest

    limits = STATUTORY_LIMITS
    # Streak 6: Sunday (day 0) is forced rest — pure H7 law.
    assert _carry_forces_rest("A", 0, {"A": 6}, limits)
    # Streak 5 forces nothing the scan may claim: resting Sunday alone
    # (a forced split) legally frees Monday.
    assert not _carry_forces_rest("A", 0, {"A": 5}, limits)
    assert not _carry_forces_rest("A", 1, {"A": 5}, limits)
    assert not _carry_forces_rest("A", 1, {"A": 6}, limits)


def test_all_tired_rns_refusal_names_sunday_and_the_rns() -> None:
    """Every RN entered on a full 6-day streak → no RN may legally work
    Sunday, and the refusal says exactly that, naming them — no spec codes."""
    result = solve_week(
        make_input(_ten_nurse_team(), carry_over={"RN_1": 6, "RN_2": 6, "RN_3": 6})
    )
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H3"
    assert result.failing_day == TEST_WEEK_START  # Sunday
    assert result.reason_key == "no_rn_on_day_carry"
    for name in ("RN_1", "RN_2", "RN_3"):
        assert name in result.reason
    assert "6 days" in result.reason
    assert "H3" not in result.reason  # plain language, no spec codes in prose


def test_nearly_all_tired_week_now_generates() -> None:
    """9 of 10 on a 5-day streak used to collapse Monday (the PR #59 trap);
    forced splits now stagger the Sunday rests and the week generates."""
    team = _ten_nurse_team()
    carry = {n.name: 5 for n in team if n.name != "RN_1"}
    result = solve_week(make_input(team, carry_over=carry))
    assert not isinstance(result, InfeasibleResult)


def test_tired_ens_with_fresh_rns_still_solves() -> None:
    """The boundary: 7 tired ENs but fresh RNs — Monday still staffable, so
    the diagnosis change must never have turned this solvable week away."""
    team = _ten_nurse_team()
    carry = {n.name: 5 for n in team if n.rank == Rank.EN}
    result = solve_week(make_input(team, carry_over=carry))
    assert not isinstance(result, InfeasibleResult)


def test_streak_five_alone_is_never_a_refusal(base_nurses: list[Nurse]) -> None:
    """One streak-5 nurse, no pins: a normal week (rest Sun+Mon or Mon+Tue)."""
    result = solve_week(make_input(base_nurses, carry_over={"EN_4": 5}))
    assert not isinstance(result, InfeasibleResult)


def test_generic_fallback_speaks_plain_language() -> None:
    """When no sharper layer fires, the fallback must carry no spec codes in
    prose and must not blame the retired H5 hours cap (impossible since hard
    H10 fixed every week at 40h)."""
    from engine.solver import _generic_refusal

    result = _generic_refusal()
    assert result.reason_key == "generic"
    for code in ("H5", "H7", "H8", "H9"):
        assert code not in result.reason
    assert "6 days" in result.reason
