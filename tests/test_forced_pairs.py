"""The H9 amendment: RN adjacent-full pairs exist only when forced.

Ruling 2026-07-14 (design doc §3): EN pairs stay hard-banned; RN pairs are
minimized structurally by phase A and each realized pair is warned by name.
"""

import datetime

from engine.model import (
    DayOffRequest,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week

WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _solve(team: list[Nurse]) -> RosterOutput | object:
    """Solve a free week for ``team``: no pins, no leave, no carry-over.

    Everything is left empty so any adjacent-full pair in the result is forced
    by RN supply alone (H9's exemption), not by something a test set up.
    """
    return solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=team,
            carry_over={},
            requests=[],
            leave=[],
        )
    )


def _pairs(schedule: list[ShiftState]) -> int:
    """Count in-week back-to-back 7-7 days in one nurse's row (H9).

    In-week only — the seam pair (last Saturday + this Sunday) is not visible
    in a single week's grid and is asserted separately.
    """
    return sum(
        schedule[d] is ShiftState.FULL and schedule[d + 1] is ShiftState.FULL
        for d in range(6)
    )


def test_three_rn_ward_has_zero_pairs() -> None:
    team = [Nurse(f"RN{i}", Rank.RN) for i in range(3)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput), getattr(out, "reason", out)
    assert all(_pairs(s) == 0 for s in out.grid.values())


def test_two_rn_ward_generates_at_standard_hours_with_pair_warnings() -> None:
    # The first external user's shape: 2 RN + 4 EN. Impossible without pairs;
    # must generate WITH pairs, everyone at exactly 40h, and warn each pair.
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput), getattr(out, "reason", out)
    assert all(h == 40 for h in out.weekly_hours.values())
    rn_pairs = _pairs(out.grid["RNa"]) + _pairs(out.grid["RNb"])
    assert rn_pairs >= 1  # forced by construction on a 2-RN ward
    assert sum("back-to-back" in w for w in out.warnings) == rn_pairs


def test_en_pairs_stay_hard_banned() -> None:
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput)
    for name, schedule in out.grid.items():
        if name.startswith("EN"):
            assert _pairs(schedule) == 0, name


def test_seam_pair_is_warned_by_name() -> None:
    """The reviewer's probe: a seam pair must be warned, not silently dropped.

    RNa is pinned off Sun+Sat via D(r), so RNb is the only RN available on
    both days and H3 (RN floor, both blocks) forces her onto a 7-7 each time.
    With the stored previous week's Saturday flagged full for RNb, this
    week's Sunday 7-7 IS the seam half of a forced back-to-back pair — spec's
    H9 amendment promises every realized pair is a durable warning naming the
    nurse and the days, in-week or across the seam alike.
    """
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(5)
    ]
    requests = [
        DayOffRequest("RNa", WEEK),
        DayOffRequest("RNa", WEEK + datetime.timedelta(days=6)),
    ]
    out = solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=team,
            carry_over={},
            requests=requests,
            leave=[],
            prev_saturday_full={"RNb": True},
        )
    )
    assert isinstance(out, RosterOutput), getattr(out, "reason", out)
    assert out.grid["RNb"][0] is ShiftState.FULL
    assert any("RNb" in w and "back-to-back" in w for w in out.warnings), out.warnings
