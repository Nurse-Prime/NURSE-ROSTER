"""The first roster is a handover (H7's handover exemption, decision 040).

A unit's first roster inherits the paper roster's runs: a carried-in run may
continue past the legal limit, counted as inherited-overrun days and
minimised; windows wholly inside the week stay hard.
"""

import dataclasses

from ortools.sat.python import cp_model

from engine.config import STATUTORY_LIMITS
from engine.constraints import add_h1, add_h7
from engine.model import (
    DayOffRequest,
    InfeasibleResult,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    WeekHistory,
)
from engine.solver import _make_vars, _tiers_for, solve_week
from engine.warnings import generate_warnings
from samples.aranos import aranos_input

_WORKING = (ShiftState.AM, ShiftState.PM, ShiftState.FULL)


def _one_nurse(
    streak: int, *, handover: bool
) -> tuple[cp_model.CpModel, list[cp_model.IntVar], list[cp_model.IntVar]]:
    """A one-nurse model under H1 + H7 only, so H7 alone decides the outcome.

    Returns the model, her per-day "working" indicators and H7's overruns.
    """
    nurse = Nurse("E", Rank.EN)
    model = cp_model.CpModel()
    shift_vars = _make_vars(model, [nurse])
    add_h1(model, shift_vars, 1)
    overruns = add_h7(
        model,
        shift_vars,
        [nurse],
        {"E": streak} if streak else {},
        STATUTORY_LIMITS,
        handover=handover,
    )
    working = []
    for d, cell in enumerate(shift_vars[0]):
        w = model.new_bool_var(f"w{d}")
        model.add(sum(cell[s] for s in _WORKING) == w)
        working.append(w)
    return model, working, overruns


def _solve(
    model: cp_model.CpModel,
) -> tuple[cp_model.CpSolver, cp_model.CpSolverStatus]:
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    return solver, solver.solve(model)


def test_without_handover_a_capped_streak_still_forces_sunday_rest() -> None:
    model, working, overruns = _one_nurse(6, handover=False)
    model.add(working[0] == 1)

    _, status = _solve(model)

    assert status == cp_model.INFEASIBLE
    assert overruns == []


def test_handover_lets_a_capped_streak_work_sunday_and_counts_it() -> None:
    model, working, overruns = _one_nurse(6, handover=True)
    model.add(working[0] == 1)
    model.add(working[1] == 0)

    solver, status = _solve(model)

    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    assert sum(solver.value(v) for v in overruns) == 1


def test_handover_never_allows_a_new_run_inside_the_week() -> None:
    model, working, _ = _one_nurse(0, handover=True)
    for w in working:
        model.add(w == 1)

    _, status = _solve(model)

    assert status == cp_model.INFEASIBLE


def test_handover_counts_only_days_beyond_the_limit() -> None:
    """Streak 4: Sun is day 5, Mon day 6, Tue day 7, Wed day 8 — two overruns."""
    model, working, overruns = _one_nurse(4, handover=True)
    for d in range(4):
        model.add(working[d] == 1)
    model.add(working[4] == 0)

    solver, status = _solve(model)

    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    assert sum(solver.value(v) for v in overruns) == 2


# --- The tier on a real ward (Task 3) ---------------------------------------


def _capped_ens(ri: RosterInput) -> RosterInput:
    """Aranos with every floor EN coming in at the legal limit, on a handover."""
    cap = STATUTORY_LIMITS.max_consecutive_days
    carry = dict(ri.history.carry_over)
    for n in ri.nurses:
        if n.rank == Rank.EN:
            carry[n.name] = cap
    return dataclasses.replace(
        ri, history=dataclasses.replace(ri.history, carry_over=carry, handover=True)
    )


def _overrun_days(out: RosterOutput, carry: dict[str, int]) -> int:
    """Worked days of each carried-in run beyond the limit, read off the grid."""
    cap = STATUTORY_LIMITS.max_consecutive_days
    total = 0
    for name, states in out.grid.items():
        streak = carry.get(name, 0)
        if not streak:
            continue
        for d, state in enumerate(states):
            if not state.is_working:
                break
            if streak + d + 1 > cap:
                total += 1
    return total


def _sunday_available_uncapped(ri: RosterInput) -> int:
    """Floor staff free on Sunday whose carried-in run allows Sunday anyway."""
    cap = STATUTORY_LIMITS.max_consecutive_days
    pinned = {r.nurse_name for r in ri.requests if r.date == ri.week_start}
    pinned |= {e.nurse_name for e in ri.leave if e.start <= ri.week_start <= e.end}
    return sum(
        1
        for n in ri.nurses
        if n.rank != Rank.SRN
        and n.name not in pinned
        and ri.history.carry_over.get(n.name, 0) < cap
    )


def test_a_handover_week_with_the_floor_at_the_limit_generates() -> None:
    ri = _capped_ens(aranos_input())

    out = solve_week(ri)

    assert isinstance(out, RosterOutput), out
    for name, states in out.grid.items():
        assert not all(s.is_working for s in states), name  # in-week H7 holds
    forced = STATUTORY_LIMITS.coverage_floor - _sunday_available_uncapped(ri)
    assert _overrun_days(out, ri.history.carry_over) == forced


def test_the_same_week_without_handover_is_still_refused() -> None:
    ri = _capped_ens(aranos_input())
    ri = dataclasses.replace(
        ri, history=dataclasses.replace(ri.history, handover=False)
    )

    out = solve_week(ri)

    assert isinstance(out, InfeasibleResult)
    assert out.reason_key == "floor_short_on_day_carry"


def test_a_coverable_handover_week_extends_nobody() -> None:
    ri = aranos_input()
    cap = STATUTORY_LIMITS.max_consecutive_days
    carry = {**ri.history.carry_over, "J.P. Fillipus": cap}
    ri = dataclasses.replace(
        ri, history=dataclasses.replace(ri.history, carry_over=carry, handover=True)
    )

    out = solve_week(ri)

    assert isinstance(out, RosterOutput), out
    assert not out.grid["J.P. Fillipus"][0].is_working
    assert _overrun_days(out, carry) == 0


def test_a_pinned_sunday_beats_the_handover() -> None:
    ri = aranos_input()
    cap = STATUTORY_LIMITS.max_consecutive_days
    carry = {**ri.history.carry_over, "C.C. Saul": cap}
    ri = dataclasses.replace(
        ri,
        requests=[*ri.requests, DayOffRequest("C.C. Saul", ri.week_start)],
        history=dataclasses.replace(ri.history, carry_over=carry, handover=True),
    )

    out = solve_week(ri)

    assert isinstance(out, RosterOutput), out
    assert out.grid["C.C. Saul"][0] == ShiftState.REST_REQUESTED
    assert _overrun_days(out, carry) == 0


def test_tier_order_on_a_declared_first_roster() -> None:
    model = cp_model.CpModel()
    e = cp_model.LinearExpr.sum([model.new_bool_var("v")])

    with_overrun = _tiers_for(True, e, e, e, e, e, [])
    without = _tiers_for(True, e, e, None, e, e, [])

    assert [t.name for t in with_overrun] == [
        "rn_less",
        "shortfall",
        "overrun",
        "splits",
        "pairs",
    ]
    assert "overrun" not in [t.name for t in without]


# --- The warning (Task 4) ----------------------------------------------------

_AM, _PM, _FULL, _REST = ShiftState.AM, ShiftState.PM, ShiftState.FULL, ShiftState.REST


def _warnings_for(
    grid: dict[str, list[ShiftState]], carry: dict[str, int], *, handover: bool
) -> list[str]:
    return generate_warnings(
        grid,
        dict.fromkeys(grid, 40),
        [],
        "",
        set(),
        history=WeekHistory(carry_over=carry, handover=handover),
    )


def test_overrun_warning_names_days_and_first_day_off() -> None:
    grid = {"E": [_PM, _AM, _REST, _REST, _FULL, _AM, _FULL]}

    warnings = _warnings_for(grid, {"E": 6}, handover=True)

    assert warnings[0] == (
        "E: works Sun, Mon past the legal 6 days in a row — a run carried in "
        "from the previous roster, continued only because this week could not "
        "be staffed otherwise; first day off: Tue"
    )


def test_no_overrun_warning_outside_a_handover() -> None:
    grid = {"E": [_PM, _AM, _REST, _REST, _FULL, _AM, _FULL]}

    warnings = _warnings_for(grid, {"E": 6}, handover=False)

    assert not any("past the legal 6 days" in w for w in warnings)


def test_no_overrun_warning_when_she_rests_sunday() -> None:
    grid = {"E": [_REST, _REST, _PM, _AM, _FULL, _AM, _FULL]}

    warnings = _warnings_for(grid, {"E": 6}, handover=True)

    assert not any("past the legal 6 days" in w for w in warnings)
