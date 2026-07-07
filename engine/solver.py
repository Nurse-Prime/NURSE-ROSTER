"""Orchestrator: builds the CP-SAT model, applies constraints, and runs the solver.

solve_week() is the only public entry point. It returns either a RosterOutput
(a provably legal roster) or an InfeasibleResult (never a silently broken roster).
"""

import datetime

from ortools.sat.python import cp_model
from ortools.sat.python.cp_model_helper import CpSolverStatus

from engine.config import FacilityConfig, LegalLimits
from engine.constraints import (
    SCHED_STATES,
    ShiftVars,
    add_h1,
    add_h2,
    add_h3,
    add_h4,
    add_h5,
    add_h6,
    add_h7,
    add_h8,
    add_h9,
)
from engine.model import (
    NUM_DAYS,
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
from engine import objective
from engine.pins import pinned_cells
from engine.validation import validate_input
from engine.warnings import generate_warnings

_SOLVER_TIME_LIMIT_SECONDS = 30.0

# Phase A (counts only) gets this share of the budget — measured ~0.1s
# single-worker at real ward size, so half is generous headroom; phase B
# (full objective) gets whatever phase A left unused.
_PHASE_A_FRACTION = 0.5

# Phase B always gets at least this much, so a phase A that somehow ate the
# whole budget still leaves the warm start a chance to be accepted.
_PHASE_B_MIN_SECONDS = 1.0


class SolverTimedOut(RuntimeError):
    """Raised when the solver hits its time limit with no roster and no proof of none.

    A timeout is NOT a proof of infeasibility — the week may be solvable. Keeping it
    distinct from InfeasibleResult means the engine never tells a nurse a week is
    impossible when it merely ran out of time (the core trust guarantee).
    """


def solve_week(
    roster_input: RosterInput,
    *,
    time_limit_s: float = _SOLVER_TIME_LIMIT_SECONDS,
    num_workers: int | None = None,
) -> RosterOutput | InfeasibleResult:
    """Generate a legal weekly roster, or report why the week cannot be staffed.

    Returns RosterOutput if a valid roster exists, InfeasibleResult otherwise.
    Never returns a roster that violates any hard constraint.

    ``time_limit_s`` bounds total solve wall-clock; ``num_workers`` caps CP-SAT's
    parallelism (None = library default). Real callers use the defaults — the
    overrides exist so tests can starve the solver and prove quality holds.
    """
    validate_input(roster_input)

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
    add_h5(model, shift_vars, nurses, roster_input.limits)
    add_h6()
    add_h7(model, shift_vars, nurses, roster_input.carry_over, roster_input.limits)
    add_h8(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )
    add_h9(model, shift_vars, nurses, roster_input.prev_saturday_full)

    # Two-phase lexicographic solve (spec §5): phase A optimises coverage +
    # weekly counts alone, phase B locks that in and polishes everything else.
    # A weighted sum only honours "≫" when the search runs to completion; on a
    # slow host the time limit was observed returning rosters with the S2 layer
    # unoptimised (hours 17–51 where the healthy solve gives everyone 40h).
    counts = objective.count_terms(model, shift_vars, nurses, roster_input.config)
    arrangement = objective.arrangement_terms(
        model, shift_vars, nurses, roster_input.sunday_history
    )
    counts_expr = cp_model.LinearExpr.sum(counts)

    # --- Phase A: counts only. Measured ~0.1s single-worker at real ward size,
    # so half the budget is generous; the remainder goes to phase B polish.
    model.minimize(counts_expr)
    solver_a = _make_solver(time_limit_s * _PHASE_A_FRACTION, num_workers)
    status_a = solver_a.solve(model)

    if status_a == cp_model.INFEASIBLE:
        return _diagnose_infeasibility(
            nurses,
            roster_input.requests,
            roster_input.leave,
            roster_input.carry_over,
            roster_input.config,
            roster_input.limits,
            roster_input.week_start,
        )

    # UNKNOWN: the time limit hit before the week was proven solvable or impossible.
    # Never report "infeasible" here — we have not shown the week is impossible.
    if status_a == cp_model.UNKNOWN:
        raise SolverTimedOut(
            f"No roster found within {time_limit_s:.0f}s, and the week "
            "was not proven impossible — it may be solvable. Try again or simplify."
        )

    if status_a not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        # MODEL_INVALID etc. is a bug in how we built the model, not a user error.
        raise RuntimeError(
            f"Solver returned an unexpected status: {solver_a.status_name(status_a)}"
        )

    # --- Phase B: full objective, with the counts tier locked so it can improve
    # but never regress, warm-started from phase A's roster so the first
    # incumbent already has optimal counts. Stopping early costs polish only.
    model.add(counts_expr <= round(solver_a.objective_value))
    for n_idx in range(len(nurses)):
        for d in range(NUM_DAYS):
            for var in shift_vars[n_idx][d].values():
                model.add_hint(var, solver_a.value(var))
    model.minimize(counts_expr + cp_model.LinearExpr.sum(arrangement))

    remaining = max(time_limit_s - solver_a.wall_time, _PHASE_B_MIN_SECONDS)
    solver_b = _make_solver(remaining, num_workers)
    status_b = solver_b.solve(model)

    if status_b in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return _extract_solution(
            solver_b, shift_vars, nurses, srn, roster_input, status_a, status_b
        )

    if status_b == cp_model.UNKNOWN:
        # Phase B ran out of time before even accepting its warm start — fall
        # back to phase A's roster: provably legal, counts optimal, arrangement
        # unpolished. Never discard a legal roster for lack of polish.
        return _extract_solution(
            solver_a, shift_vars, nurses, srn, roster_input, status_a, status_b
        )

    # Phase A's own roster satisfies every phase-B constraint by construction,
    # so INFEASIBLE (or anything else) here is a model-building bug, never user error.
    raise RuntimeError(
        f"Phase B returned an impossible status: {solver_b.status_name(status_b)}"
    )


def _make_solver(time_limit_s: float, num_workers: int | None) -> cp_model.CpSolver:
    """A CP-SAT solver with the run's wall-clock and parallelism bounds applied.

    CP-SAT runs workers in parallel (fast), so the exact roster is not guaranteed
    identical run-to-run — but every roster it returns is provably legal, and the
    soft rules drive it to the same *quality* (see tests/test_golden_aranos).
    """
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    if num_workers is not None:
        solver.parameters.num_workers = num_workers
    return solver


# ---------------------------------------------------------------------------
# Infeasibility diagnosis
# ---------------------------------------------------------------------------


def _diagnose_infeasibility(
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    carry_over: dict[str, int],
    config: FacilityConfig,
    limits: LegalLimits,
    week_start: datetime.date,
) -> InfeasibleResult:
    """Scan each day for the first diagnosable hard-constraint violation.

    CP-SAT only reports "no solution" — this function identifies WHY by checking
    necessary conditions per day. Reports the first day where coverage or RN
    presence is provably impossible.
    """
    pinned = pinned_cells(requests, leave, nurses, week_start).all

    for d in range(NUM_DAYS):
        date = week_start + datetime.timedelta(days=d)

        available = [
            n
            for n in nurses
            if (n.name, d) not in pinned
            and not _carry_forces_rest(n.name, d, carry_over, limits)
        ]
        available_rns = [n for n in available if n.rank == Rank.RN]

        if len(available_rns) == 0:
            return InfeasibleResult(
                reason=(
                    f"No RN can work on {date.strftime('%A %d %b %Y')} — "
                    "H3 (RN presence in every block) cannot be met. "
                    "Check RN leave, D(r) requests, and carry-over on this day."
                ),
                failing_constraint="H3",
                failing_day=date,
            )

        if len(available) < config.coverage_floor:
            return InfeasibleResult(
                reason=(
                    f"Only {len(available)} nurse(s) available on "
                    f"{date.strftime('%A %d %b %Y')}, but coverage floor is "
                    f"{config.coverage_floor} — H4 cannot be met."
                ),
                failing_constraint="H4",
                failing_day=date,
            )

    # Hours cap (H5) and the interaction of H7 carry-over, H8 consecutive-rest
    # and H9 fulls-apart are hard to diagnose upfront.
    return InfeasibleResult(
        reason=(
            "No schedule satisfies all hard constraints for this week. "
            "The likely cause is H5 (hours cap too tight for required coverage), "
            "a complex H7 carry-over interaction, or the consecutive-rest (H8) / "
            "no-back-to-back-full (H9) rules colliding with coverage on a thin "
            "week. Check carry-over streaks, hours caps, and leave load."
        ),
        failing_constraint="unknown",
        failing_day=None,
    )


def _carry_forces_rest(
    nurse_name: str,
    day_idx: int,
    carry_over: dict[str, int],
    limits: LegalLimits,
) -> bool:
    """True when carry-over forces this nurse to rest on day_idx (conservative).

    Only guarantees rest on day 0 when carry_over == max_consecutive_days.
    A nurse with a full streak entering the week cannot legally work Sunday.
    See spec H7.
    """
    streak = carry_over.get(nurse_name, 0)
    return day_idx == 0 and streak >= limits.max_consecutive_days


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


def _trailing_work_streak(schedule: list[ShiftState], incoming: int) -> int:
    """Consecutive working days ending on the week's last day (Saturday).

    Starts from the incoming carry-over streak and resets on any rest, so a streak
    that spans the week seam is carried through. This is the value that becomes next
    week's carry_over (spec §10 / H7).
    """
    streak = incoming
    for state in schedule:
        streak = streak + 1 if state.is_working else 0
    return streak


def _quality_note(
    status_a: CpSolverStatus, status_b: CpSolverStatus
) -> str | None:
    """A transient note when the search was cut short in a way that matters.

    The phase statuses are the sharp signal the two-phase design buys — the old
    objective-gap heuristic fired even on healthy solves, because CP-SAT's bound
    stays loose long after the incumbent is optimal. Phase A OPTIMAL means the
    coverage + counts tier is *proven* best, so a phase B that merely ran out of
    proving time (FEASIBLE) is polish, not substance: stay silent rather than
    cry wolf on every week. Every roster this note rides on is already legal.
    """
    if status_a == cp_model.FEASIBLE:
        return (
            "The solver ran out of time improving this week's coverage and "
            "weekly counts. The roster is legal and every hard rule holds; "
            "generating again may find fairer counts."
        )
    if status_b == cp_model.UNKNOWN:
        return (
            "The solver ran out of time arranging this week's shifts. The "
            "roster is legal, every hard rule holds, and coverage and weekly "
            "counts are already as good as they can be; generating again may "
            "improve the arrangement."
        )
    return None


def _extract_solution(
    solver: cp_model.CpSolver,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    srn: Nurse | None,
    roster_input: RosterInput,
    status_a: CpSolverStatus,
    status_b: CpSolverStatus,
) -> RosterOutput:
    """Build a RosterOutput from the solved CP-SAT model."""
    week_start = roster_input.week_start
    config = roster_input.config

    pins = pinned_cells(roster_input.requests, roster_input.leave, nurses, week_start)
    requested_days, leave_days = pins.requested, pins.on_leave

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

    # SRN: fixed 4-7 Mon–Fri, REST on Sun and Sat (not a decision, not in coverage).
    # Her own pins still override the fixed schedule — H2 ("no shift on a D(r)/leave
    # date") applies to every nurse, so a day she requested off or is on leave shows
    # as that, never as 4-7. (She is outside coverage, so this affects only her row.)
    if srn is not None:
        srn_pins = pinned_cells(
            roster_input.requests, roster_input.leave, [srn], week_start
        )
        srn_schedule: list[ShiftState] = []
        for d in range(NUM_DAYS):
            if (srn.name, d) in srn_pins.requested:
                srn_schedule.append(ShiftState.REST_REQUESTED)
            elif (srn.name, d) in srn_pins.on_leave:
                srn_schedule.append(ShiftState.LEAVE)
            elif 1 <= d <= 5:
                srn_schedule.append(ShiftState.FOUR_SEVEN)
            else:
                srn_schedule.append(ShiftState.REST)
        grid[srn.name] = srn_schedule
        weekly_hours[srn.name] = 0  # SRN hours not tracked against clinical caps

    # Each nurse's trailing consecutive-work streak as of Saturday becomes next
    # week's incoming carry_over, closing the week seam automatically (spec §10).
    ending_streak = {
        name: _trailing_work_streak(schedule, roster_input.carry_over.get(name, 0))
        for name, schedule in grid.items()
    }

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

    warnings = generate_warnings(grid, weekly_hours, coverage, config, srn_name)

    return RosterOutput(
        week_start=week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        ending_streak=ending_streak,
        coverage=coverage,
        warnings=warnings,
        quality_note=_quality_note(status_a, status_b),
    )
