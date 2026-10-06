"""Test doubles for the engine's ``solve_week``.

The web and service layers are exercised against these instead of a CP-SAT
search (decision 016): the seeded fixture week replays the real engine's
recorded answer, any other input gets a deterministic standard-week template,
and two factories cover the refusal and timeout paths.

Every double keeps the engine's front door — input validation and the capacity
precheck — so a validation error or a provably impossible week reaches the page
exactly as the real engine would send it. Only the search is replaced.
"""

import json
from collections.abc import Callable
from pathlib import Path

from engine import (
    InfeasibleResult,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    SolverTimedOut,
    coverage_summary,
    generate_warnings,
    validate_input,
)
from engine.capacity import precheck_week
from engine.constraints import H10_COUNTS_BY_WORKABLE_DAYS
from engine.model import NUM_DAYS
from engine.pins import pinned_cells

SolveWeek = Callable[[RosterInput], RosterOutput | InfeasibleResult]

# The real engine's answer for the seeded team, written by
# scripts/record_seeded_week.py and replayed by ``replay_solver``.
FIXTURE = Path(__file__).parent / "fixtures" / "seeded_week.json"


def team_key(nurses: list[Nurse]) -> list[list[str]]:
    """A team's identity for the recording: ``[name, rank]`` pairs, sorted."""
    return sorted([n.name, n.rank.value] for n in nurses)


def replay_solver(ri: RosterInput) -> RosterOutput | InfeasibleResult:
    """The recorded real solve for the seeded team; the template otherwise.

    The recording is replayed for the seeded team on any week without pins —
    the same team gets the same roster, which is what a deterministic engine
    does too. Pins or a different team fall through to ``template_solver``.
    """
    refusal = _front_door(ri)
    if refusal is not None:
        return refusal
    recording = json.loads(FIXTURE.read_text())
    if team_key(ri.nurses) == recording["team"] and not ri.requests and not ri.leave:
        grid = {
            name: [ShiftState(code) for code in codes]
            for name, codes in recording["grid"].items()
        }
        return _output(ri, grid)
    return _output(ri, _template_grid(ri))


def template_solver(ri: RosterInput) -> RosterOutput | InfeasibleResult:
    """A deterministic standard-week roster for any team, pins honoured.

    Each floor nurse gets the H10 counts her workable days allow, laid out as
    full, half, full, half, half with her rest block starting on a day chosen
    by her position in the team; the SRN sits on 4-7 Mon–Fri. Legal enough for
    the pages to render and for the derived facts (hours, streaks, coverage,
    warnings) to be computed with the engine's own helpers; not a solver.
    """
    refusal = _front_door(ri)
    if refusal is not None:
        return refusal
    return _output(ri, _template_grid(ri))


def refusing(result: InfeasibleResult) -> SolveWeek:
    """A solver that refuses every week with ``result``."""

    def solve(ri: RosterInput) -> RosterOutput | InfeasibleResult:
        return result

    return solve


def returning(output: RosterOutput) -> SolveWeek:
    """A solver that answers every week with ``output`` (its week_start adjusted)."""

    def solve(ri: RosterInput) -> RosterOutput | InfeasibleResult:
        return RosterOutput(
            week_start=ri.week_start,
            grid=output.grid,
            weekly_hours=output.weekly_hours,
            ending_streak=output.ending_streak,
            coverage=output.coverage,
            warnings=output.warnings,
            quality_note=output.quality_note,
            solve_stats=output.solve_stats,
        )

    return solve


def timing_out(message: str = "No roster found within 30s") -> SolveWeek:
    """A solver that times out on every week, as the engine does when cut short."""

    def solve(ri: RosterInput) -> RosterOutput | InfeasibleResult:
        raise SolverTimedOut(message)

    return solve


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _front_door(ri: RosterInput) -> InfeasibleResult | None:
    """The engine's own pre-solve checks, unchanged.

    A malformed input raises ``InvalidRosterInput`` and a provably impossible
    week is refused before any search, exactly as ``engine.solve_week`` does,
    so the refusal and validation pages are tested against the real messages.
    """
    validate_input(ri)
    return precheck_week(
        ri.nurses,
        ri.limits.coverage_floor,
        ri.week_start,
        ri.requests,
        ri.leave,
        allow_short_staffed=ri.allow_short_staffed,
    )


def _template_grid(ri: RosterInput) -> dict[str, list[ShiftState]]:
    pins = pinned_cells(ri.requests, ri.leave, ri.nurses, ri.week_start)
    grid: dict[str, list[ShiftState]] = {}
    floor_index = 0
    for nurse in ri.nurses:
        requested = {d for (name, d) in pins.requested if name == nurse.name}
        on_leave = {d for (name, d) in pins.on_leave if name == nurse.name}
        if nurse.rank is Rank.SRN:
            states = [
                ShiftState.FOUR_SEVEN if 1 <= d <= 5 else ShiftState.REST
                for d in range(NUM_DAYS)
            ]
        else:
            states = _floor_pattern(floor_index, requested | on_leave)
            floor_index += 1
        for d in requested:
            states[d] = ShiftState.REST_REQUESTED
        for d in on_leave:
            states[d] = ShiftState.LEAVE
        grid[nurse.name] = states
    return grid


def _floor_pattern(index: int, pinned: set[int]) -> list[ShiftState]:
    """One floor nurse's week: H10 counts for her workable days, rests first."""
    fulls, halves = H10_COUNTS_BY_WORKABLE_DAYS[NUM_DAYS - len(pinned)]
    rests_needed = NUM_DAYS - len(pinned) - fulls - halves
    free = [d for d in range(NUM_DAYS) if d not in pinned]
    start = (2 * index) % 6
    ordered = [d for d in free if d >= start] + [d for d in free if d < start]
    rest_days = set(ordered[:rests_needed])
    working = [d for d in free if d not in rest_days]
    half_cycle = (
        (ShiftState.AM, ShiftState.PM)
        if index % 2 == 0
        else (ShiftState.PM, ShiftState.AM)
    )
    sequence = ("full", "half", "full", "half", "half")[: fulls + halves]
    states = [ShiftState.REST] * NUM_DAYS
    halves_placed = 0
    for day, kind in zip(working, sequence):
        if kind == "full":
            states[day] = ShiftState.FULL
        else:
            states[day] = half_cycle[halves_placed % 2]
            halves_placed += 1
    return states


def _trailing_streak(states: list[ShiftState], incoming: int) -> int:
    streak = incoming
    for state in states:
        streak = streak + 1 if state.is_working else 0
    return streak


def _output(ri: RosterInput, grid: dict[str, list[ShiftState]]) -> RosterOutput:
    """Derive everything else the engine would attach, with the engine's helpers."""
    srn_name = next((n.name for n in ri.nurses if n.rank is Rank.SRN), "")
    rn_names = {n.name for n in ri.nurses if n.rank is Rank.RN}
    weekly_hours = {
        name: sum(state.paid_hours for state in states) for name, states in grid.items()
    }
    ending_streak = {
        name: _trailing_streak(states, ri.carry_over.get(name, 0))
        for name, states in grid.items()
    }
    coverage = coverage_summary(grid, rn_names, srn_name, ri.limits.coverage_floor)
    warnings = generate_warnings(
        grid,
        weekly_hours,
        coverage,
        srn_name,
        rn_names,
        prev_saturday_full=ri.prev_saturday_full,
        sunday_cycle_weeks=ri.sunday_cycle_weeks,
        weeks_since_full_sunday=ri.weeks_since_full_sunday,
        weekend_off_cycle_weeks=ri.weekend_off_cycle_weeks,
        weeks_since_weekend_off=ri.weeks_since_weekend_off,
    )
    return RosterOutput(
        week_start=ri.week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        ending_streak=ending_streak,
        coverage=coverage,
        warnings=warnings,
    )
