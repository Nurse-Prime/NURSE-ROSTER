"""Tests for the hard arrangement rules H8 (consecutive rest) and H9 (fulls apart).

Promoted from soft S5/S6 on 2026-07-04 after production returned scattered rests
and back-to-back 7-7s when the solver timed out on a slow host. As hard rules
they must hold in EVERY returned roster, no matter when the search stops — so
each test asserts on properties of the output grid, and the infeasibility test
proves the engine refuses rather than bends (the core trust guarantee).
"""

import datetime

from engine.config import LegalLimits
from engine.model import (
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week
from tests.conftest import TEST_WEEK_START, make_input

# Any non-working state counts as "off" for H8: engine rest, requested rest,
# and leave form one continuous break when adjacent (spec H8).
_OFF_STATES = (ShiftState.REST, ShiftState.REST_REQUESTED, ShiftState.LEAVE)


def _off_blocks(schedule: list[ShiftState]) -> int:
    """Number of consecutive runs of off days in a week's schedule."""
    blocks = 0
    previous_off = False
    for state in schedule:
        off = state in _OFF_STATES
        if off and not previous_off:
            blocks += 1
        previous_off = off
    return blocks


# ---------------------------------------------------------------------------
# H8 — rest days are consecutive
# ---------------------------------------------------------------------------


def test_h8_unpinned_rest_days_form_one_block(base_nurses: list[Nurse]) -> None:
    """With no pins, every floor nurse's off days sit in exactly one block."""
    result = solve_week(make_input(base_nurses))
    assert isinstance(result, RosterOutput)
    for nurse in base_nurses:
        if nurse.rank == Rank.SRN:
            continue  # fixed 4-7 schedule rests Sun AND Sat — not a decision
        schedule = result.grid[nurse.name]
        assert any(s in _OFF_STATES for s in schedule), f"{nurse.name} never rests"
        assert _off_blocks(schedule) == 1, (
            f"{nurse.name}: off days split into {_off_blocks(schedule)} blocks — "
            f"{[s.value for s in schedule]}"
        )


def test_h8_engine_rest_attaches_to_a_single_pin(base_nurses: list[Nurse]) -> None:
    """One requested day off: any engine-added rest must extend that block."""
    result = solve_week(
        make_input(
            base_nurses,
            requests=[DayOffRequest(nurse_name="EN_1", date=TEST_WEEK_START)],
        )
    )
    assert isinstance(result, RosterOutput)
    schedule = result.grid["EN_1"]
    assert schedule[0] == ShiftState.REST_REQUESTED
    assert _off_blocks(schedule) == 1, (
        "engine added a rest day away from the requested one: "
        f"{[s.value for s in schedule]}"
    )


def test_h8_a_nurses_own_split_request_stands(base_nurses: list[Nurse]) -> None:
    """Split D(r) pins are the nurse's choice: honoured, and never worsened."""
    sunday = TEST_WEEK_START
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            requests=[
                DayOffRequest(nurse_name="EN_1", date=sunday),
                DayOffRequest(nurse_name="EN_1", date=wednesday),
            ],
        )
    )
    assert isinstance(result, RosterOutput)
    schedule = result.grid["EN_1"]
    assert schedule[0] == ShiftState.REST_REQUESTED
    assert schedule[3] == ShiftState.REST_REQUESTED
    # Her two pins form two blocks; the engine may not create a third.
    assert _off_blocks(schedule) <= 2, (
        "engine created a new off-block beyond the nurse's own split request: "
        f"{[s.value for s in schedule]}"
    )


def test_h8_engine_rest_glues_to_leave(base_nurses: list[Nurse]) -> None:
    """Rest adjacent to leave is continuous time off — one block together."""
    result = solve_week(
        make_input(
            base_nurses,
            leave=[
                LeaveEntry(
                    nurse_name="EN_2",
                    start=TEST_WEEK_START + datetime.timedelta(days=2),
                    end=TEST_WEEK_START + datetime.timedelta(days=3),
                    leave_type=LeaveType.ANNUAL,
                )
            ],
        )
    )
    assert isinstance(result, RosterOutput)
    schedule = result.grid["EN_2"]
    assert schedule[2] == ShiftState.LEAVE
    assert schedule[3] == ShiftState.LEAVE
    assert _off_blocks(schedule) == 1, (
        "engine rest days did not glue to the leave block: "
        f"{[s.value for s in schedule]}"
    )


# ---------------------------------------------------------------------------
# H8 forced-split exemption (design 2026-07-17, ruling D1): the engine may
# open an extra off-block ONLY when the week is otherwise infeasible — the
# count is minimized in phase A and locked, so it can never fire for
# convenience (the unpinned test above stays the guard for that). One rest
# day still gives the legal 36 continuous hours (H7); splits bend comfort,
# never law.
# ---------------------------------------------------------------------------


def test_tired_rns_week_generates_with_minimal_splits() -> None:
    """The Onandjokwe class (all RNs on a 5+ streak) now GENERATES: resting
    Sunday alone resets a streak, so one split frees Monday's RN cover —
    this exact input was a refusal before the exemption (PR #59 era)."""
    team = [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]
    result = solve_week(
        make_input(team, carry_over={"RN_1": 5, "RN_2": 5, "RN_3": 6})
    )
    assert isinstance(result, RosterOutput)
    splits = sum(
        max(0, _off_blocks(schedule) - 1) for schedule in result.grid.values()
    )
    # Provably >= 1 (Monday's RN must have rested Sunday, away from her
    # second rest day); a healthy solve needs no more than 2.
    assert 1 <= splits <= 2, f"expected a forced minimum of splits, got {splits}"


def test_streak_plus_midweek_pin_generates_with_a_split(
    base_nurses: list[Nurse],
) -> None:
    """PR #55's solo-collision refusal (streak 6 + midweek pin) dissolves:
    the law forces Sunday rest, her pin holds Wednesday, and the second
    off-block that used to be banned is now the forced split."""
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            requests=[DayOffRequest(nurse_name="EN_4", date=wednesday)],
        )
    )
    assert isinstance(result, RosterOutput)
    schedule = result.grid["EN_4"]
    assert schedule[0] == ShiftState.REST  # Sunday rest forced by H7 (law)
    assert schedule[3] == ShiftState.REST_REQUESTED  # her pin stands (H2)


def test_all_streak_six_week_is_still_refused() -> None:
    """Splits bend comfort, never law: when EVERY nurse enters on a 6-day
    streak, Sunday itself is unstaffable (H7) and the week stays refused."""
    team = [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]
    result = solve_week(make_input(team, carry_over={n.name: 6 for n in team}))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_day == TEST_WEEK_START  # Sunday, day 0


# ---------------------------------------------------------------------------
# H9 — no back-to-back 7-7 days
# ---------------------------------------------------------------------------


def test_h9_no_adjacent_fulls_in_week(base_nurses: list[Nurse]) -> None:
    result = solve_week(make_input(base_nurses))
    assert isinstance(result, RosterOutput)
    for name, schedule in result.grid.items():
        for d in range(6):
            assert not (
                schedule[d] == ShiftState.FULL and schedule[d + 1] == ShiftState.FULL
            ), f"{name} works 7-7 on days {d} and {d + 1}"


def test_h9_seam_saturday_full_blocks_sunday_full(base_nurses: list[Nurse]) -> None:
    """A nurse who ended last week on a 7-7 may not open this week with one."""
    result = solve_week(make_input(base_nurses, prev_saturday_full={"RN_1": True}))
    assert isinstance(result, RosterOutput)
    assert result.grid["RN_1"][0] != ShiftState.FULL


def test_h9_seam_makes_impossible_week_infeasible() -> None:
    """When Sunday coverage forces a 7-7 from an EN who ended Saturday on one,
    the engine must refuse — never quietly break H9.

    The 2026-07-14 H9 amendment (spec H9 amendment) exempts RNs from the
    seam ban — an RN may open Sunday with a 7-7, counted as a forced pair
    rather than refused — so the old construction (seam-flag the whole team)
    can't prove the ban anymore; the refusal must be forced through an EN.

    Construction (all consequences of hard H10 + H8 accounted for): 3 RN +
    4 EN; RN_2, RN_3, EN_3, EN_4 pinned off BOTH Sunday and Saturday. Two
    non-adjacent single-day pins leave each of them 5 workable days -> H10
    owes 2F+3H with zero engine rest, so their week is exactly Mon-Fri and
    the pins never cascade onto Monday (pinning Sunday alone would: H8 glues
    the engine's second rest day to the pinned Sunday, starving Monday too).
    Sunday then has exactly 3 available (RN_1, EN_1, EN_2); floor 3 in both
    blocks needs 6 presence-slots and 3 bodies supply at most 2 each -> all
    three MUST work 7-7, EN_1 included. Seam-blocking EN_1 alone (RNs stay
    exempt — the amendment's whole point) caps Sunday supply at RN_1 full
    (2) + EN_2 full (2) + EN_1 half (1) = 5 < 6: infeasible. The same input
    without EN_1's seam flag must be feasible (proving the seam, not
    ordinary coverage, is what bites).
    """
    nurses = [Nurse(f"RN_{i}", Rank.RN) for i in (1, 2, 3)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in (1, 2, 3, 4)
    ]
    sunday = TEST_WEEK_START
    saturday = TEST_WEEK_START + datetime.timedelta(days=6)
    requests = [
        DayOffRequest(nurse_name=name, date=day)
        for name in ("RN_2", "RN_3", "EN_3", "EN_4")
        for day in (sunday, saturday)
    ]

    feasible = solve_week(make_input(nurses, requests=requests))
    assert isinstance(feasible, RosterOutput), "control week must be feasible"

    blocked = solve_week(
        make_input(nurses, requests=requests, prev_saturday_full={"EN_1": True})
    )
    assert isinstance(blocked, InfeasibleResult), (
        "EN_1 ended Saturday on a 7-7 and Sunday's floor needs her full — "
        "the engine must declare the week infeasible, not violate H9"
    )


# ---------------------------------------------------------------------------
# S12 — kind week-ending: chained weeks never dead-end on a small ward
# ---------------------------------------------------------------------------


def test_s12_small_ward_chains_four_weeks_without_dead_ends() -> None:
    """Week N's ending must leave week N+1 staffable (spec S12).

    Without S12 a 6-nurse floor-3 ward was cornered — week N+1 provably
    infeasible purely because of how week N ended — in up to half of chained
    weeks (measured 2026-07-05). With S12 the chain must hold, seam data
    (H7 streaks + H9 Saturday flags) carried forward exactly as the app does.
    """
    nurses = [Nurse(name=f"RN_{i}", rank=Rank.RN) for i in (1, 2)] + [
        Nurse(name=f"EN_{i}", rank=Rank.EN) for i in (1, 2, 3, 4)
    ]
    # floor=2 (the documented test-only LegalLimits override — the floor is
    # fixed law of 3 everywhere else since the 2026-07-14 standard-week
    # ruling). There is no target to chase anymore: H10 is hard, so every
    # nurse's weekly count is already fixed by her workable days regardless of
    # coverage demand — only the floor (bodies needed per block) still varies.
    limits = LegalLimits(coverage_floor=2)

    carry: dict[str, int] = {}
    sat_full: dict[str, bool] = {}
    week = TEST_WEEK_START
    for k in range(4):
        result = solve_week(
            make_input(
                nurses,
                week_start=week,
                carry_over=carry or {n.name: 0 for n in nurses},
                prev_saturday_full=sat_full,
                limits=limits,
            )
        )
        assert isinstance(result, RosterOutput), (
            f"week {k + 1} of the chain came back infeasible — "
            "the previous week's ending cornered it (S12 regression)"
        )
        carry = {n: min(s, 6) for n, s in result.ending_streak.items()}
        sat_full = {n: f for n, f in result.ending_saturday_full.items() if f}
        week += datetime.timedelta(days=7)
