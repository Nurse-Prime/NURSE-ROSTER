"""Unit tests for engine/capacity.py — precheck_week and team_summary.

Pure tests, no database. ``team_summary`` replaced the advisory
``advise_capacity``/``CapacityAdvice`` API on 2026-07-14 (standard-week
ruling, Task 3): there is no more target to advise against, only plain team
facts to show on the read-only settings card (design §6).
"""

import datetime

import pytest

from engine import DayOffRequest, LeaveEntry, LeaveType, Nurse, Rank, TeamSummary
from engine.capacity import precheck_week, team_summary

_WEEK = datetime.date(2026, 5, 31)  # a Sunday


def _team(n_rn: int, n_en: int) -> list[Nurse]:
    """A team of exactly ``n_rn`` RNs and ``n_en`` ENs, no SRN.

    Capacity arithmetic only counts *floor* nurses (the SRN sits outside the
    coverage count, spec §1), so these tests build teams without one and read
    the resulting numbers directly.
    """
    return [Nurse(name=f"RN{i}", rank=Rank.RN) for i in range(n_rn)] + [
        Nurse(name=f"EN{i}", rank=Rank.EN) for i in range(n_en)
    ]


# --- team_summary: read-only team facts (design §6) -------------------------


def test_team_of_ten_at_floor_three() -> None:
    # 10 floor nurses x 7 presences = 70 -> 70 // 14 = 5 sustainable per block.
    summary = team_summary(_team(4, 6), floor=3)
    assert summary == TeamSummary(team_size=10, rn_count=4, sustainable=5, min_team=6)


def test_six_nurses_sustain_three_per_block() -> None:
    # The live find: 6 floor nurses x 7 presences = 42 -> 42 // 14 = 3.
    summary = team_summary(_team(2, 4), floor=3)
    assert summary.team_size == 6
    assert summary.sustainable == 3


def test_srn_is_excluded_from_the_team_size() -> None:
    team = [Nurse(name="Matron", rank=Rank.SRN), *_team(2, 4)]
    summary = team_summary(team, floor=3)
    assert summary.team_size == 6  # SRN sits outside coverage (spec §1)


def test_rn_count_reflects_only_rns() -> None:
    summary = team_summary(_team(5, 11), floor=4)
    assert summary.rn_count == 5
    assert summary.team_size == 16


def test_min_team_is_twice_the_floor() -> None:
    assert team_summary(_team(1, 1), floor=3).min_team == 6
    assert team_summary(_team(1, 1), floor=2).min_team == 4


def test_empty_team_summary_has_zero_facts() -> None:
    summary = team_summary([], floor=3)
    assert summary.team_size == 0
    assert summary.rn_count == 0
    assert summary.sustainable == 0
    assert summary.min_team == 6


# --- precheck_week: pre-solve refusals (design §6) ---------------------------


def test_precheck_passes_a_comfortable_team() -> None:
    assert precheck_week(_team(3, 3), floor=3, week_start=_WEEK) is None


def test_precheck_refuses_a_team_below_min_team() -> None:
    result = precheck_week(_team(1, 2), floor=3, week_start=_WEEK)
    assert result is not None
    assert result.failing_constraint == "H4"


def test_precheck_refuses_fewer_than_two_rns() -> None:
    result = precheck_week(_team(1, 5), floor=3, week_start=_WEEK)
    assert result is not None
    assert result.failing_constraint == "H3"


def test_precheck_leave_awareness_can_still_refuse() -> None:
    team = _team(3, 3)
    leave = [
        LeaveEntry(
            nurse_name=name,
            start=_WEEK,
            end=_WEEK + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for name in ("EN0", "EN1", "EN2")
    ]
    result = precheck_week(team, floor=3, week_start=_WEEK, leave=leave)
    assert result is not None
    assert result.failing_constraint == "H4"


def test_precheck_refusals_carry_reason_keys() -> None:
    """Each precheck refusal names its kind and the facts the web copy needs
    (reason_key/reason_params are the i18n handle — engine spec §5 refusals)."""
    result = precheck_week(_team(1, 2), floor=3, week_start=_WEEK)
    assert result is not None
    assert result.reason_key == "team_too_small"
    assert result.reason_params == {"floor": 3, "min_team": 6, "team_size": 3}

    result = precheck_week(_team(1, 5), floor=3, week_start=_WEEK)
    assert result is not None
    assert result.reason_key == "too_few_rns"
    assert result.reason_params == {"rn_count": 1}

    # 2 RNs but one on full-week leave: RN block-supply 7 < 14 needed.
    week_leave = [
        LeaveEntry(
            nurse_name="RN1",
            start=_WEEK,
            end=_WEEK + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
    ]
    result = precheck_week(_team(2, 5), floor=3, week_start=_WEEK, leave=week_leave)
    assert result is not None
    assert result.reason_key == "rn_supply_short"
    assert result.reason_params == {"rn_supply": 7}

    # RN supply fine, total supply crushed by leave: 21 of 42 slots.
    en_leave = [
        LeaveEntry(
            nurse_name=name,
            start=_WEEK,
            end=_WEEK + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for name in ("EN0", "EN1", "EN2")
    ]
    result = precheck_week(_team(3, 3), floor=3, week_start=_WEEK, leave=en_leave)
    assert result is not None
    assert result.reason_key == "supply_short"
    assert result.reason_params == {"supply": 21, "required": 42, "floor": 3}


def test_precheck_requests_and_leave_on_the_same_day_count_once() -> None:
    team = _team(2, 4)
    day = _WEEK + datetime.timedelta(days=2)
    # A single overlapping off-day should not double-penalise supply.
    result = precheck_week(
        team,
        floor=3,
        week_start=_WEEK,
        requests=[DayOffRequest(nurse_name="EN0", date=day)],
        leave=[
            LeaveEntry(nurse_name="EN0", start=day, end=day, leave_type=LeaveType.SICK)
        ],
    )
    assert result is None


def test_precheck_off_entries_without_a_week_start_are_rejected() -> None:
    with pytest.raises(ValueError):
        precheck_week(
            _team(2, 4),
            floor=3,
            requests=[DayOffRequest(nurse_name="RN0", date=_WEEK)],
        )


# --- declared-mode precheck: H3 & H4 only (Task 3) ----


def _tiny_team() -> list[Nurse]:
    """The 1 RN + 3 EN ward the short-staffed declaration exists for (spec H4).

    Its arithmetic is the whole point: 4 nurses x 7 block-presences = 28,
    against the 42 that 3-per-block over 14 blocks would need. Undeclared it
    must be refused; declared it must be allowed to try, because 28 still
    clears the absolute F2 remnant of one body per block (14).
    """
    return [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]


def test_declared_small_team_passes_precheck() -> None:
    assert precheck_week(_tiny_team(), 3, allow_short_staffed=True) is None


def test_declared_zero_rn_still_refused() -> None:
    team = [n for n in _tiny_team() if n.rank is not Rank.RN]
    result = precheck_week(team, 3, allow_short_staffed=True)
    assert result is not None
    assert result.reason_key == "no_rn_on_team"
    assert result.failing_constraint == "H3"


def test_declared_supply_below_14_refused() -> None:
    result = precheck_week(_tiny_team()[:1], 3, allow_short_staffed=True)
    assert result is not None
    assert result.reason_key == "supply_short_declared"
    assert result.reason_params["supply"] == 7


def test_undeclared_small_team_refusal_unchanged() -> None:
    result = precheck_week(_tiny_team(), 3)
    assert result is not None
    assert result.reason_key == "team_too_small"
