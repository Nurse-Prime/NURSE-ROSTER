"""Tests for the spread rules: S13 (even daily presence), S14 (RN depth), S15
(Sunday halves) — added 2026-07-05 from first-user feedback.

The fixture is the real week that produced the feedback: Aranos, week of Sun
05 Jul 2026, 17 day-duty nurses (5 RN + 12 EN), four nurses requested off
Sun + Mon. The engine's first live output for it was legal but clumpy:

- block presence swung from 6 (Mon/Tue) to 14 (Fri) — over half the team off
  on one day,
- 7 of 14 blocks ran on a single RN (4 of 5 RNs rested together Mon AND Tue),
- Sunday carried 10 7-7s (Sunday day-shift is overtime — that concentrates
  the premium on a few nurses instead of sharing it).

These tests assert output properties, not exact grids (CP-SAT may return any
equally-good roster), in the same style as tests/test_golden_aranos.py.
"""

import datetime

import pytest

from engine.model import (
    DayOffRequest,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week
from tests.conftest import make_input

# Week of Sun 05 Jul 2026 — the first-dogfood-feedback week.
JULY5 = datetime.date(2026, 7, 5)

_RNS = [
    "A.F. Eiman",
    "J.P. Fillipus",
    "L.A. Kisting",
    "P. Shetunyenga",
    "A.K. Mupunga",
]
_ENS = [
    "A. Martin",
    "C.C. Saul",
    "D.D. Dhlamini",
    "F. Ausiku",
    "F.B. Jahs",
    "H. Nekundi",
    "M. Aileka",
    "M.J. Felis",
    "N.S. Mafwila",
    "R. Namhadi",
    "S. Ashimbanga",
    "W. Gideon",
]
_TEAM_SIZE = len(_RNS) + len(_ENS)  # 17

# The four Sun+Mon request-book pins from the real week.
_OFF_SUN_MON = ["A.K. Mupunga", "D.D. Dhlamini", "F.B. Jahs", "M. Aileka"]


def july5_input() -> RosterInput:
    """The real 17-nurse Aranos week of 5 July that produced the S13 feedback.

    Kept as an exact transcription — team, ranks, and the four Sun+Mon
    request-book pins — because this is the week where the in-charge saw
    blocks of 6 on Mon/Tue against 14 on Fri, and more than half the team off
    on one day. S13 exists because of this input, so the tests below assert
    against the real thing rather than a synthetic team.
    """
    nurses = [Nurse(name, Rank.RN) for name in _RNS] + [
        Nurse(name, Rank.EN) for name in _ENS
    ]
    requests = [
        DayOffRequest(nurse_name=name, date=JULY5 + datetime.timedelta(days=d))
        for name in _OFF_SUN_MON
        for d in (0, 1)
    ]
    return make_input(nurses, week_start=JULY5, requests=requests)


@pytest.fixture(scope="module")
def roster() -> RosterOutput:
    """Solve the feedback week once; it must be feasible."""
    result = solve_week(july5_input())
    assert isinstance(result, RosterOutput), "the July-5 week must be feasible"
    return result


def _block_presences(roster: RosterOutput) -> list[int]:
    """All 14 per-block staff counts (AM and PM for each of the 7 days)."""
    counts: list[int] = []
    for d in range(7):
        counts.append(sum(roster.grid[n][d].counts_morning for n in roster.grid))
        counts.append(sum(roster.grid[n][d].counts_afternoon for n in roster.grid))
    return counts


def _workers_per_day(roster: RosterOutput) -> list[int]:
    """Headcount on duty each day — S13's second facet, distinct from presence.

    Not derivable from block presence: 8 fulls and 4 fulls + 9 halves give
    identical presence but put very different numbers of people on the floor,
    and it is headcount the ">half the team off today" complaint is about.
    """
    return [sum(roster.grid[n][d].is_working for n in roster.grid) for d in range(7)]


# --- S13: even daily presence ------------------------------------------------


def test_s13_block_presence_is_even_across_the_week(roster: RosterOutput) -> None:
    """S13(i): no clumped week — block presence stays in a narrow band.

    The live output before S13 swung 6 to 14; the hand-made sheet for the same
    week ran ~8-10 everywhere.
    """
    presences = _block_presences(roster)
    spread = max(presences) - min(presences)
    assert spread <= 3, f"presence spread {spread}: {presences}"


def test_s13_no_day_leaves_more_than_half_the_team_off(
    roster: RosterOutput,
) -> None:
    """S13(ii): on-duty headcount is even — never >50% of the team off in a day.

    This is the user's rule verbatim ("it should be a rule not to have 40 if
    not 50% of the team off in a day"), enforced through the headcount band.
    """
    for d, workers in enumerate(_workers_per_day(roster)):
        assert workers >= -(-_TEAM_SIZE // 2), f"day {d}: only {workers} on duty"


# --- S14: RN depth -----------------------------------------------------------


def test_s14_every_block_has_at_least_two_rns(roster: RosterOutput) -> None:
    """S14: aim 3, settle for 2 — with 5 RNs no block should run on a lone RN.

    Before S14, 7 of 14 blocks ran on exactly one RN (one sick call away from
    an illegal shift), all carried by the same two RNs.
    """
    for d in range(7):
        am = sum(roster.grid[n][d].counts_morning for n in _RNS)
        pm = sum(roster.grid[n][d].counts_afternoon for n in _RNS)
        assert am >= 2, f"day {d} AM: only {am} RN(s)"
        assert pm >= 2, f"day {d} PM: only {pm} RN(s)"


def test_s14_a_thin_rn_pool_is_still_feasible() -> None:
    """S14 is soft: a 2-RN ward must still get a legal roster.

    Two RNs cannot cover every block twice (both would need seven straight
    fulls, which H9 bans), so the depth target is unreachable — the rule must
    settle, never harden into infeasibility. (A 1-RN ward is genuinely
    infeasible under H3+H9 regardless of S14, so 2 is the guard case.)

    6 nurses (2 RN + 4 EN), not 5: under hard H10 (2026-07-14) every nurse's
    week is a fixed 2F+3H, so 5 nurses supply only 35 of the 42 block-presences
    a floor-3 week needs — infeasible on team size alone, before S14 even
    enters it. 6 is the minimum viable team (see spec H10 design doc §6); it
    is legal only via the H9 amendment's forced RN pairs (see
    tests/test_forced_pairs.py::test_two_rn_ward_generates_at_standard_hours_with_pair_warnings),
    which is exactly what this test is now really proving.
    """
    nurses = [Nurse("RN_1", Rank.RN), Nurse("RN_2", Rank.RN)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 5)
    ]
    result = solve_week(make_input(nurses))
    assert isinstance(result, RosterOutput)


# --- S15: Sunday halves ------------------------------------------------------


def test_s15_sunday_fulls_only_as_many_as_coverage_forces(
    roster: RosterOutput,
) -> None:
    """S15: Sunday is overtime — fulls are shared out, not stacked.

    13 nurses are available this Sunday; an even week needs ~17 Sunday
    presences, so ~4 fulls are forced and no more. The live output before S15
    stacked 10; the hand-made sheet used 4.
    """
    sunday_fulls = sum(roster.grid[n][0] == ShiftState.FULL for n in roster.grid)
    assert sunday_fulls <= 5, f"{sunday_fulls} fulls on Sunday"
