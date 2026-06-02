"""Golden regression test — the real Aranos week (M8: T0 gate + v1 definition of done).

Feeds the engine the confirmed Aranos inputs (samples/aranos.py) and asserts the output
is (1) legal — every hard rule re-derived independently from the grid — (2) meets the
coverage floor, and (3) matches a frozen, approved snapshot. The snapshot is the roster
the nurse-in-charge approved on 2026-06-02; any change that alters it fails here, so it
gets a deliberate re-review rather than drifting silently.

The snapshot reflects OR-Tools' deterministic output (single worker + fixed seed, set in
engine/solver.py). A solver-version upgrade can legitimately surface a different but
equally-optimal roster; if that happens, the legality and coverage checks below still
guard correctness, and the snapshot is re-generated and re-approved on purpose.
"""

import pytest

from engine.model import Rank, RosterOutput, ShiftState
from engine.solver import solve_week
from samples.aranos import WEEK_START, aranos_input

# --- approved baseline — frozen 2026-06-02 ----------------------------------

EXPECTED_GRID = {
    "A.F. Eiman": ["D(r)", "D(r)", "7-7", "7-7", "Pm", "Am", "Pm"],
    "J.P. Fillipus": ["Am", "Pm", "7-7", "D", "7-7", "Pm", "D"],
    "P. Shetunyenga": ["D(r)", "D(r)", "Am", "7-7", "Pm", "7-7", "Pm"],
    "A.K. Mupunga": ["Pm", "7-7", "D", "D", "Am", "Pm", "7-7"],
    "V. Aochamus": ["D(r)", "D(r)", "Am", "Pm", "7-7", "7-7", "Am"],
    "C.C. Saul": ["Am", "D", "Pm", "7-7", "Am", "D", "7-7"],
    "D.D. Dhlamini": ["Leave", "Leave", "Leave", "Leave", "Leave", "Leave", "Leave"],
    "A. Martin": ["D(r)", "D(r)", "7-7", "Am", "Pm", "7-7", "Am"],
    "R. Namhadi": ["D(r)", "D(r)", "Am", "7-7", "Am", "7-7", "Am"],
    "S. Ashimbanga": ["Pm", "Am", "7-7", "D", "D", "Am", "7-7"],
    "M. Aileka": ["Pm", "D", "D", "7-7", "Am", "Am", "7-7"],
    "H. Nekundi": ["Pm", "Am", "D", "7-7", "Am", "D", "7-7"],
    "M.T. Petersen": ["D", "Pm", "7-7", "7-7", "Am", "D", "Pm"],
    "M.J. Fele": ["D", "7-7", "D", "Pm", "7-7", "Am", "Pm"],
    "F.B. Jahs": ["Am", "D", "7-7", "7-7", "D", "Am", "Pm"],
    "N.S. Matwila": ["D(r)", "D(r)", "Pm", "Pm", "7-7", "7-7", "Am"],
    "L. Kuhlewind": ["Am", "D", "7-7", "Am", "Am", "D", "7-7"],
    "A.M. Uukongo": ["D", "4-7", "4-7", "4-7", "4-7", "4-7", "D"],
}

EXPECTED_HOURS = {
    "A.F. Eiman": 40,
    "J.P. Fillipus": 40,
    "P. Shetunyenga": 40,
    "A.K. Mupunga": 40,
    "V. Aochamus": 40,
    "C.C. Saul": 40,
    "D.D. Dhlamini": 0,
    "A. Martin": 40,
    "R. Namhadi": 40,
    "S. Ashimbanga": 40,
    "M. Aileka": 40,
    "H. Nekundi": 40,
    "M.T. Petersen": 40,
    "M.J. Fele": 40,
    "F.B. Jahs": 40,
    "N.S. Matwila": 40,
    "L. Kuhlewind": 40,
    "A.M. Uukongo": 0,
}

EXPECTED_STREAK = {
    "A.F. Eiman": 5,
    "J.P. Fillipus": 0,
    "P. Shetunyenga": 5,
    "A.K. Mupunga": 3,
    "V. Aochamus": 5,
    "C.C. Saul": 1,
    "D.D. Dhlamini": 0,
    "A. Martin": 5,
    "R. Namhadi": 5,
    "S. Ashimbanga": 2,
    "M. Aileka": 4,
    "H. Nekundi": 1,
    "M.T. Petersen": 1,
    "M.J. Fele": 4,
    "F.B. Jahs": 2,
    "N.S. Matwila": 5,
    "L. Kuhlewind": 1,
    "A.M. Uukongo": 0,
}


@pytest.fixture(scope="module")
def roster() -> RosterOutput:
    """Solve the real Aranos week once; it must be feasible."""
    result = solve_week(aranos_input())
    assert isinstance(result, RosterOutput), "the Aranos week must be feasible"
    return result


def test_aranos_week_is_feasible(roster: RosterOutput) -> None:
    assert len(roster.grid) == 18  # 1 SRN + 5 RN + 12 EN


# --- legality: every hard rule re-derived from the grid ---------------------


def test_h2_requests_and_leave_are_respected(roster: RosterOutput) -> None:
    ri = aranos_input()
    for req in ri.requests:
        day = (req.date - WEEK_START).days
        assert roster.grid[req.nurse_name][day] == ShiftState.REST_REQUESTED
    assert all(s == ShiftState.LEAVE for s in roster.grid["D.D. Dhlamini"])


def test_h3_an_rn_is_present_in_every_block(roster: RosterOutput) -> None:
    rn_names = {n.name for n in aranos_input().nurses if n.rank == Rank.RN}
    for d in range(7):
        assert any(roster.grid[n][d].counts_morning for n in rn_names), f"AM day {d}"
        assert any(roster.grid[n][d].counts_afternoon for n in rn_names), f"PM day {d}"


def test_h4_floor_is_met_in_every_block(roster: RosterOutput) -> None:
    ri = aranos_input()
    floor = ri.config.coverage_floor
    srn = next(n.name for n in ri.nurses if n.rank == Rank.SRN)
    for d in range(7):
        am = sum(roster.grid[n][d].counts_morning for n in roster.grid if n != srn)
        pm = sum(roster.grid[n][d].counts_afternoon for n in roster.grid if n != srn)
        assert am >= floor and pm >= floor, f"below floor day {d}: am={am} pm={pm}"


def test_h5_no_nurse_exceeds_the_hours_cap(roster: RosterOutput) -> None:
    cap = aranos_input().config.weekly_hours_cap
    for name, hours in roster.weekly_hours.items():
        assert hours <= cap, f"{name}: {hours}h"


def test_h7_no_more_than_six_consecutive_days(roster: RosterOutput) -> None:
    ri = aranos_input()
    max_consec = ri.config.max_consecutive_days
    srn = next(n.name for n in ri.nurses if n.rank == Rank.SRN)
    for name, sched in roster.grid.items():
        if name == srn:
            continue
        streak = ri.carry_over.get(name, 0)
        for d, state in enumerate(sched):
            streak = streak + 1 if state.is_working else 0
            assert streak <= max_consec, f"{name}: {streak} consecutive by day {d}"


# --- frozen snapshot --------------------------------------------------------


def test_grid_matches_approved_snapshot(roster: RosterOutput) -> None:
    actual = {name: [s.value for s in sched] for name, sched in roster.grid.items()}
    assert actual == EXPECTED_GRID


def test_weekly_hours_match_approved_snapshot(roster: RosterOutput) -> None:
    assert roster.weekly_hours == EXPECTED_HOURS


def test_ending_streak_matches_approved_snapshot(roster: RosterOutput) -> None:
    assert roster.ending_streak == EXPECTED_STREAK
