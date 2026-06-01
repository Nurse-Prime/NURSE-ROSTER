"""Orchestrator: builds the CP-SAT model, applies constraints, and runs the solver.

solve_week() is the only public entry point. It returns either a RosterOutput
(a provably legal roster) or an InfeasibleResult (never a silently broken roster).
"""

import datetime

from ortools.sat.python import cp_model

from engine.constraints import (
    NUM_DAYS,
    SCHED_STATES,
    ShiftVars,
    add_h1,
    add_h2,
    add_h3,
    add_h4,
    add_h5,
    add_h6,
    add_h7,
)
from engine.model import (
    BlockCoverage,
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)

_SOLVER_TIME_LIMIT_SECONDS = 30.0


def solve_week(roster_input: RosterInput) -> RosterOutput | InfeasibleResult:
    """Generate a legal weekly roster, or report why the week cannot be staffed.

    Returns RosterOutput if a valid roster exists, InfeasibleResult otherwise.
    Never returns a roster that violates any hard constraint.
    """
    if roster_input.week_start.weekday() != 6:  # 6 = Sunday in Python's weekday()
        raise ValueError(
            f"week_start must be a Sunday; got {roster_input.week_start} "
            f"({roster_input.week_start.strftime('%A')})"
        )

    # Separate the SRN (pre-set schedule, not a decision variable) from floor nurses
    srn = next((n for n in roster_input.nurses if n.rank == Rank.SRN), None)
    nurses = [n for n in roster_input.nurses if n.rank != Rank.SRN]

    model = cp_model.CpModel()
    shift_vars = _make_vars(model, nurses)

    add_h1(model, shift_vars, len(nurses))
    add_h2(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )
    add_h3(model, shift_vars, nurses)
    add_h4(model, shift_vars, nurses, roster_input.config)
    add_h5(model, shift_vars, nurses, roster_input.config)
    add_h6()
    add_h7(model, shift_vars, nurses, roster_input.carry_over, roster_input.config)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = _SOLVER_TIME_LIMIT_SECONDS
    status = solver.solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return InfeasibleResult(
            reason=(
                "No schedule satisfies all hard constraints for this week. "
                "Consider checking leave/request load, RN availability, and "
                "consecutive-day carry-overs."
            ),
            failing_constraint="unknown",  # detailed diagnosis added in M3
            failing_day=None,
        )

    return _extract_solution(solver, shift_vars, nurses, srn, roster_input)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _make_vars(model: cp_model.CpModel, nurses: list[Nurse]) -> ShiftVars:
    """Create a BoolVar for every (nurse, day, schedulable_state) combination."""
    return [
        [
            {
                state: model.new_bool_var(f"x_n{n}_d{d}_{state.value}")
                for state in SCHED_STATES
            }
            for d in range(NUM_DAYS)
        ]
        for n in range(len(nurses))
    ]


def _build_pin_sets(
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    nurses: list[Nurse],
    week_start: datetime.date,
) -> tuple[set[tuple[str, int]], set[tuple[str, int]]]:
    """Return (requested_days, leave_days) as sets of (nurse_name, day_idx) pairs."""
    nurse_names = {n.name for n in nurses}

    requested: set[tuple[str, int]] = set()
    for req in requests:
        if req.nurse_name not in nurse_names:
            continue
        day_idx = (req.date - week_start).days
        if 0 <= day_idx < NUM_DAYS:
            requested.add((req.nurse_name, day_idx))

    on_leave: set[tuple[str, int]] = set()
    for entry in leave:
        if entry.nurse_name not in nurse_names:
            continue
        d = entry.start
        while d <= entry.end:
            day_idx = (d - week_start).days
            if 0 <= day_idx < NUM_DAYS:
                on_leave.add((entry.nurse_name, day_idx))
            d += datetime.timedelta(days=1)

    return requested, on_leave


def _extract_solution(
    solver: cp_model.CpSolver,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    srn: Nurse | None,
    roster_input: RosterInput,
) -> RosterOutput:
    """Build a RosterOutput from the solved CP-SAT model."""
    week_start = roster_input.week_start
    config = roster_input.config

    requested_days, leave_days = _build_pin_sets(
        roster_input.requests, roster_input.leave, nurses, week_start
    )

    grid: dict[str, list[ShiftState]] = {}
    weekly_hours: dict[str, int] = {}

    # Decision-variable nurses (non-SRN)
    for n_idx, nurse in enumerate(nurses):
        schedule: list[ShiftState] = []
        hours = 0
        for d in range(NUM_DAYS):
            assigned = ShiftState.REST
            for state in SCHED_STATES:
                if solver.value(shift_vars[n_idx][d][state]) == 1:
                    assigned = state
                    break
            # Map engine-chosen REST back to the correct display state
            if assigned == ShiftState.REST:
                if (nurse.name, d) in requested_days:
                    assigned = ShiftState.REST_REQUESTED
                elif (nurse.name, d) in leave_days:
                    assigned = ShiftState.LEAVE
            schedule.append(assigned)
            hours += assigned.paid_hours
        grid[nurse.name] = schedule
        weekly_hours[nurse.name] = hours

    # SRN: fixed 4-7 Mon–Fri, REST on Sun and Sat (not a decision, not in coverage)
    if srn is not None:
        srn_schedule = [
            ShiftState.FOUR_SEVEN if 1 <= d <= 5 else ShiftState.REST
            for d in range(NUM_DAYS)
        ]
        grid[srn.name] = srn_schedule
        weekly_hours[srn.name] = 0  # SRN hours not tracked against clinical caps

    # Coverage summary per day
    rn_names = {n.name for n in nurses if n.rank == Rank.RN}
    srn_name = srn.name if srn is not None else ""

    coverage: list[tuple[BlockCoverage, BlockCoverage]] = []
    for d in range(NUM_DAYS):
        morning_count = 0
        morning_rn = False
        afternoon_count = 0
        afternoon_rn = False

        for name, schedule in grid.items():
            if name == srn_name:
                continue  # SRN excluded from floor count
            state = schedule[d]
            if state.counts_morning:
                morning_count += 1
                if name in rn_names:
                    morning_rn = True
            if state.counts_afternoon:
                afternoon_count += 1
                if name in rn_names:
                    afternoon_rn = True

        coverage.append(
            (
                BlockCoverage(
                    staff_count=morning_count,
                    rn_present=morning_rn,
                    at_floor=morning_count == config.coverage_floor,
                ),
                BlockCoverage(
                    staff_count=afternoon_count,
                    rn_present=afternoon_rn,
                    at_floor=afternoon_count == config.coverage_floor,
                ),
            )
        )

    return RosterOutput(
        week_start=week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        coverage=coverage,
        warnings=[],  # detailed warning generation added in M4
    )
