"""Unit tests for engine/capacity.py — the sustainable-target arithmetic.

Pure tests, no database. The numbers mirror the design doc
(docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md §3)
and the live 2026-07-12 find it was written from.
"""

import datetime

import pytest

from engine import (
    CapacityAdvice,
    CapacityState,
    DayOffRequest,
    FacilityConfig,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    advise_capacity,
)

_WEEK = datetime.date(2026, 5, 31)  # a Sunday


def _team(n_rn: int, n_en: int) -> list[Nurse]:
    return [Nurse(name=f"RN{i}", rank=Rank.RN) for i in range(n_rn)] + [
        Nurse(name=f"EN{i}", rank=Rank.EN) for i in range(n_en)
    ]


# --- the presences table (design §3): w workable days -> best <=40h presences


@pytest.mark.parametrize(
    ("off_days", "expected_supply"),
    [(0, 7), (1, 7), (2, 7), (3, 6), (4, 5), (5, 3), (6, 2), (7, 0)],
)
def test_presences_follow_the_leave_shortened_week_table(
    off_days: int, expected_supply: int
) -> None:
    # One nurse; off_days pinned as single-day leave entries. w = 7 - off_days;
    # table: w>=5 -> 7 (standard), 4 -> 6, 3 -> 5, 2 -> 3, 1 -> 2, 0 -> 0.
    nurse = Nurse(name="RN0", rank=Rank.RN)
    leave = [
        LeaveEntry(
            nurse_name="RN0",
            start=_WEEK + datetime.timedelta(days=i),
            end=_WEEK + datetime.timedelta(days=i),
            leave_type=LeaveType.ANNUAL,
        )
        for i in range(off_days)
    ]
    advice = advise_capacity(
        [nurse], FacilityConfig(coverage_target=1, coverage_floor=1), _WEEK, (), leave
    )
    assert advice.supply == expected_supply


def test_six_nurses_sustain_three_per_block() -> None:
    # The live find: 6 floor nurses x 7 presences = 42 -> 42 // 14 = 3.
    advice: CapacityAdvice = advise_capacity(_team(2, 4), FacilityConfig())
    assert advice.team_size == 6
    assert advice.supply == 42
    assert advice.sustainable == 3


def test_srn_is_excluded_from_the_floor_count() -> None:
    team = [Nurse(name="Matron", rank=Rank.SRN), *_team(2, 4)]
    advice = advise_capacity(team, FacilityConfig())
    assert advice.team_size == 6  # SRN sits outside coverage (spec section 2)
    assert advice.supply == 42


def test_sixteen_nurses_sustain_eight() -> None:
    advice = advise_capacity(
        _team(5, 11), FacilityConfig(coverage_target=6, coverage_floor=4)
    )
    assert advice.sustainable == 8
    assert advice.state is CapacityState.OK


def test_state_above_sustainable_with_the_live_find_numbers() -> None:
    # 6 nurses, target 4, floor 3: demand 56 vs supply 42 -> deficit 14,
    # estimate 70h (observed live: 71h above standard).
    advice = advise_capacity(_team(2, 4), FacilityConfig())
    assert advice.state is CapacityState.ABOVE_SUSTAINABLE
    assert advice.deficit == 14
    assert advice.overtime_estimate == 70


def test_state_below_floor_names_the_needed_team_size() -> None:
    # 5 nurses supply 35 < floor 3 x 14 = 42: no target avoids overtime.
    advice = advise_capacity(_team(2, 3), FacilityConfig())
    assert advice.state is CapacityState.BELOW_FLOOR
    assert advice.min_team == 6  # 2 x floor


def test_leave_awareness_drops_the_sustainable_number() -> None:
    # 8 nurses sustain 4 -- but with two on full-week leave, supply is
    # 6 x 7 = 42 -> 3 (the design's leave-awareness example).
    team = _team(3, 5)
    leave = [
        LeaveEntry(
            nurse_name=name,
            start=_WEEK,
            end=_WEEK + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for name in ("RN0", "EN0")
    ]
    week_only = advise_capacity(team, FacilityConfig(), _WEEK, (), leave)
    assert week_only.sustainable == 3
    assert advise_capacity(team, FacilityConfig()).sustainable == 4


def test_requests_and_leave_on_the_same_day_count_once() -> None:
    nurse = Nurse(name="RN0", rank=Rank.RN)
    day = _WEEK + datetime.timedelta(days=2)
    advice = advise_capacity(
        [nurse],
        FacilityConfig(coverage_target=1, coverage_floor=1),
        _WEEK,
        [DayOffRequest(nurse_name="RN0", date=day)],
        [LeaveEntry(nurse_name="RN0", start=day, end=day, leave_type=LeaveType.SICK)],
    )
    assert advice.supply == 7  # one off day still fits the standard week


def test_dates_outside_the_week_are_ignored() -> None:
    nurse = Nurse(name="RN0", rank=Rank.RN)
    advice = advise_capacity(
        [nurse],
        FacilityConfig(coverage_target=1, coverage_floor=1),
        _WEEK,
        [DayOffRequest(nurse_name="RN0", date=_WEEK - datetime.timedelta(days=1))],
        [
            LeaveEntry(
                nurse_name="RN0",
                start=_WEEK + datetime.timedelta(days=7),
                end=_WEEK + datetime.timedelta(days=9),
                leave_type=LeaveType.ANNUAL,
            )
        ],
    )
    assert advice.supply == 7


def test_off_entries_without_a_week_start_are_rejected() -> None:
    with pytest.raises(ValueError):
        advise_capacity(
            _team(1, 0),
            FacilityConfig(),
            None,
            [DayOffRequest(nurse_name="RN0", date=_WEEK)],
        )
