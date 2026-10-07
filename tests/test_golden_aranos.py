"""Golden regression test — the real Aranos week (M8: T0 gate + v1 definition of done).

Feeds the engine the confirmed Aranos inputs (samples/aranos.py) and asserts the result
is correct *by its properties*, not by a frozen grid:

- every hard rule (H2/H3/H4/H5/H7) re-derived independently from the output grid,
- the arrangement guarantees: no back-to-back full shifts (hard H9), rest days kept
  together (hard H8), every working nurse on 2F/3H/2R (hard H10 — no unfair
  1-full-4-half), morning/afternoon balanced with the morning never lighter (S10),
  and each nurse's half-days split across Am/Pm (S11),
- coverage met, and the SRN on her fixed 4-7 Mon-Fri schedule.

CP-SAT runs in parallel and may return any of several equally-optimal rosters, so an
exact-grid snapshot would be brittle. These properties hold for *every* optimal Aranos
roster — making the test both stable and a real guard against a rule slipping.

Re-blessed under the standard-week law (2026-07-14): owner approved the regenerated
Aranos week on 2026-07-15 — solves in ~2s with phases A+B both OPTIMAL and zero RN
adjacent-full pairs. The S10/S11 arrangement checks below were re-verified against
three fresh sequential solves at that approval and their skip markers removed.
"""

import pytest

from engine.model import Rank, RosterOutput, ShiftState
from engine.solver import solve_week
from samples.aranos import WEEK_START, aranos_input


@pytest.fixture(scope="module")
def roster() -> RosterOutput:
    """Solve the real Aranos week once; it must be feasible."""
    result = solve_week(aranos_input())
    assert isinstance(result, RosterOutput), "the Aranos week must be feasible"
    return result


def _srn_name() -> str:
    """The SRN's name, so the coverage assertions below can exclude her.

    She works a fixed 4-7 outside the clinical floor count (spec §1), so
    counting her would make every block look one body better staffed than it is.
    """
    return next(n.name for n in aranos_input().nurses if n.rank == Rank.SRN)


def test_aranos_week_is_feasible(roster: RosterOutput) -> None:
    """The real Aranos week must produce a roster at all — the v1 proof milestone.

    Everything below re-derives one hard rule from this same grid, so if this
    fails first the rest are noise.
    """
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
    floor = ri.limits.coverage_floor
    srn = _srn_name()
    for d in range(7):
        am = sum(roster.grid[n][d].counts_morning for n in roster.grid if n != srn)
        pm = sum(roster.grid[n][d].counts_afternoon for n in roster.grid if n != srn)
        assert am >= floor and pm >= floor, f"below floor day {d}: am={am} pm={pm}"


def test_h5_no_nurse_exceeds_the_hours_cap(roster: RosterOutput) -> None:
    cap = aranos_input().limits.weekly_hours_cap
    for name, hours in roster.weekly_hours.items():
        assert hours <= cap, f"{name}: {hours}h"


def test_h7_no_more_than_six_consecutive_days(roster: RosterOutput) -> None:
    ri = aranos_input()
    max_consec = ri.limits.max_consecutive_days
    srn = _srn_name()
    for name, sched in roster.grid.items():
        if name == srn:
            continue
        streak = ri.history.carry_over.get(name, 0)
        for d, state in enumerate(sched):
            streak = streak + 1 if state.is_working else 0
            assert streak <= max_consec, f"{name}: {streak} consecutive by day {d}"


# --- arrangement: the soft rules that reach zero penalty at the optimum ------


def test_s6_no_back_to_back_full_shifts(roster: RosterOutput) -> None:
    """H9 (hard, was S6): two 11h full shifts must not fall on adjacent days."""
    for name, sched in roster.grid.items():
        for d in range(6):
            assert not (
                sched[d] == ShiftState.FULL and sched[d + 1] == ShiftState.FULL
            ), f"{name}: back-to-back full shifts on days {d},{d + 1}"


def test_s5_rest_days_are_consecutive(roster: RosterOutput) -> None:
    """H8 (hard, was S5): each nurse's days off form a single block, not scattered.

    The SRN is excluded — her fixed 4-7 Mon–Fri schedule rests Sun and Sat, which are
    deliberately split (she is not a solver decision).
    """
    srn = _srn_name()
    for name, sched in roster.grid.items():
        if name == srn:
            continue
        off = [not s.is_working for s in sched]
        blocks = sum(1 for d in range(7) if off[d] and (d == 0 or not off[d - 1]))
        assert blocks <= 1, f"{name}: rest days split into {blocks} blocks"


def test_s2_weekly_count_is_held_for_every_working_nurse(roster: RosterOutput) -> None:
    """H10 (hard, was S2): every non-SRN, non-leave nurse works exactly
    2 full + 3 half + 2 off (40h).

    This is the guard against an unfair distribution like 1 full + 4 half.
    """
    srn = _srn_name()
    for name, sched in roster.grid.items():
        if name == srn or any(s == ShiftState.LEAVE for s in sched):
            continue
        full = sum(s == ShiftState.FULL for s in sched)
        half = sum(s in (ShiftState.AM, ShiftState.PM) for s in sched)
        off = sum(not s.is_working for s in sched)
        assert (full, half, off) == (2, 3, 2), f"{name}: {full}F/{half}H/{off}off"
        assert roster.weekly_hours[name] == 40


def test_s10_morning_and_afternoon_are_balanced(roster: RosterOutput) -> None:
    """S10: each day's two blocks carry similar numbers, morning never the lighter.

    The SRN's fixed 4-7 is outside coverage, so she is excluded from the counts.

    S10 is still a genuinely soft, weighted preference (unlike S2/S5/S6, which
    H10/H8/H9 now guarantee structurally regardless of which specific optimum
    CP-SAT lands on) — but the property held across all three re-blessing runs
    (2026-07-15), so it is asserted here as a real guard, not just observed.
    """
    srn = _srn_name()
    for d in range(7):
        am = sum(roster.grid[n][d].counts_morning for n in roster.grid if n != srn)
        pm = sum(roster.grid[n][d].counts_afternoon for n in roster.grid if n != srn)
        assert am >= pm, f"day {d}: afternoon-heavy ({am} Am vs {pm} Pm)"
        assert am - pm <= 2, f"day {d}: blocks too far apart ({am} vs {pm})"


def test_s11_each_nurse_splits_half_days_across_am_and_pm(
    roster: RosterOutput,
) -> None:
    """S11: a working nurse's half-days split across Am/Pm, not all on one side.

    See test_s10_morning_and_afternoon_are_balanced's docstring — same
    reasoning, same 2026-07-15 re-blessing evidence.
    """
    srn = _srn_name()
    for name, sched in roster.grid.items():
        if name == srn or any(s == ShiftState.LEAVE for s in sched):
            continue
        am = sum(s == ShiftState.AM for s in sched)
        pm = sum(s == ShiftState.PM for s in sched)
        assert abs(am - pm) <= 1, f"{name}: lopsided half-days ({am} Am vs {pm} Pm)"


def test_srn_keeps_her_fixed_four_seven_schedule(roster: RosterOutput) -> None:
    """The SRN works 4-7 Mon–Fri and rests the weekend — never a solver decision."""
    expected = [
        ShiftState.REST,
        ShiftState.FOUR_SEVEN,
        ShiftState.FOUR_SEVEN,
        ShiftState.FOUR_SEVEN,
        ShiftState.FOUR_SEVEN,
        ShiftState.FOUR_SEVEN,
        ShiftState.REST,
    ]
    assert roster.grid[_srn_name()] == expected
