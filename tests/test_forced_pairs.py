"""The H9 amendment: RN adjacent-full pairs exist only when forced.

Ruling 2026-07-14 (design doc §3): EN pairs stay hard-banned; RN pairs are
minimized structurally by phase A and each realized pair is warned by name.
"""

import datetime

from engine.config import FacilityConfig
from engine.model import Nurse, Rank, RosterInput, RosterOutput, ShiftState
from engine.solver import solve_week

WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _solve(team: list[Nurse]) -> RosterOutput | object:
    return solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=team,
            carry_over={},
            requests=[],
            leave=[],
            config=FacilityConfig(),
        )
    )


def _pairs(schedule: list[ShiftState]) -> int:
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
