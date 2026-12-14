"""The first roster is a handover (H7's handover exemption, decision 040).

A unit's first roster inherits the paper roster's runs: a carried-in run may
continue past the legal limit, counted as inherited-overrun days and
minimised; windows wholly inside the week stay hard.
"""

from ortools.sat.python import cp_model

from engine.constraints import add_h1, add_h7
from engine.model import STATUTORY_LIMITS, Nurse, Rank, ShiftState
from engine.solver import _make_vars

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


def _solve(model: cp_model.CpModel) -> tuple[cp_model.CpSolver, int]:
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
