"""H10 — the standard week is hard law (spec H10, design 2026-07-14).

Every nurse works exactly the counts her workable days allow: 2F+3H on a free
week, pro-rated by the H10 table when pins/leave shorten it. No week exceeds
40 paid hours, ever.
"""

import datetime
from collections.abc import Sequence

from engine.config import STATUTORY_LIMITS
from engine.constraints import legal_workdays
from engine.model import (
    DayOffRequest,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    WeekHistory,
)
from engine.solver import solve_week

WEEK = datetime.date(2026, 7, 19)  # a Sunday

# 8 nurses (3 RN + 5 EN): comfortably feasible at floor 3 with zero slack drama.
TEAM = [
    Nurse("Anna", Rank.RN),
    Nurse("Beata", Rank.RN),
    Nurse("Cecilia", Rank.RN),
    Nurse("Dora", Rank.EN),
    Nurse("Elina", Rank.EN),
    Nurse("Frieda", Rank.EN),
    Nurse("Gisela", Rank.EN),
    Nurse("Hilma", Rank.EN),
]


def _solve(
    requests: Sequence[DayOffRequest] = (),
    leave: Sequence[LeaveEntry] = (),
) -> RosterOutput:
    """Solve a week for the shared team, asserting it was feasible.

    Returns ``RosterOutput`` rather than the union so each test can read the
    grid directly. A refusal fails here with the engine's own reason attached,
    which is far easier to diagnose than an ``AttributeError`` further down.
    """
    result = solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=TEAM,
            requests=list(requests),
            leave=list(leave),
        )
    )
    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    return result


def _counts(schedule: list[ShiftState]) -> tuple[int, int]:
    """One nurse's ``(fulls, halves)`` for the week — the pair H10 fixes exactly."""
    fulls = sum(s is ShiftState.FULL for s in schedule)
    halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in schedule)
    return fulls, halves


def test_free_week_is_exactly_standard_for_everyone() -> None:
    out = _solve()
    for name, schedule in out.grid.items():
        assert _counts(schedule) == (2, 3), name
        assert out.weekly_hours[name] == 40, name


def test_no_week_ever_exceeds_40_hours() -> None:
    # One nurse pinned off two days: everyone else still standard, nobody >40h.
    reqs = [
        DayOffRequest("Dora", WEEK + datetime.timedelta(days=2)),
        DayOffRequest("Dora", WEEK + datetime.timedelta(days=3)),
    ]
    out = _solve(requests=reqs)
    assert all(h <= 40 for h in out.weekly_hours.values())


def test_prorated_counts_by_workable_days() -> None:
    # Leave Mon–Wed leaves Elina 4 workable days -> 2F + 2H = 34h (spec H10 table).
    leave = [
        LeaveEntry(
            "Elina",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=3),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Elina"]) == (2, 2)
    assert out.weekly_hours["Elina"] == 34


def test_one_workable_day_is_a_single_full() -> None:
    # Leave Mon–Sat leaves Frieda only Sunday -> 1 full, 11h (spec H10 table).
    leave = [
        LeaveEntry(
            "Frieda",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=6),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Frieda"]) == (1, 0)
    assert out.weekly_hours["Frieda"] == 11


def test_three_workable_days_is_two_full_one_half() -> None:
    # Leave Mon–Thu leaves Gisela Sun+Fri+Sat -> 3 workable -> 2F+1H = 28h
    # (spec H10 table).
    leave = [
        LeaveEntry(
            "Gisela",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=4),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Gisela"]) == (2, 1)
    assert out.weekly_hours["Gisela"] == 28


def test_two_workable_days_is_one_full_one_half() -> None:
    # Leave Mon–Fri leaves Hilma only Sun+Sat -> 2 workable -> 1F+1H = 17h
    # (spec H10 table).
    leave = [
        LeaveEntry(
            "Hilma",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=5),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Hilma"]) == (1, 1)
    assert out.weekly_hours["Hilma"] == 17


def test_zero_workable_days_is_an_all_leave_row() -> None:
    # Leave the whole week -> 0 workable -> 0F+0H = 0h, every cell LEAVE
    # (spec H10 table's w=0 row — a nurse contributes nothing, not a forced
    # single shift squeezed in around her own leave).
    leave = [
        LeaveEntry(
            "Dora",
            WEEK,
            WEEK + datetime.timedelta(days=6),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Dora"]) == (0, 0)
    assert out.weekly_hours["Dora"] == 0
    assert all(s == ShiftState.LEAVE for s in out.grid["Dora"])


# --- The 6-day limit can shorten a week too (decision 041) -------------------


def test_legal_workdays_counts_what_the_6_day_limit_allows() -> None:
    cap = STATUTORY_LIMITS.max_consecutive_days
    fri_sat = {5, 6}
    assert legal_workdays(fri_sat, 0, cap) == 5  # all five, a fresh run
    assert legal_workdays(fri_sat, 1, cap) == 5  # 1 + Sun-Thu = 6, legal
    assert legal_workdays(fri_sat, 2, cap) == 4  # 2 + 5 = 7: one more rest
    assert legal_workdays(set(), 6, cap) == 6  # rest Sunday, then six
    assert legal_workdays(set(), 0, cap) == 6  # never seven in a week


def test_a_fri_sat_request_after_a_run_shortens_her_week() -> None:
    """Vatuva's case from the 13-19 Dec replay: 2 days in, Fri+Sat requested.

    Working all five workable days would be 7 in a row, so she gets the
    4-day row (2F+2H, 34h) and the engine places her extra rest day.
    """
    requests = [DayOffRequest("Dora", WEEK + datetime.timedelta(d)) for d in (5, 6)]
    result = solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=TEAM,
            requests=requests,
            leave=[],
            history=WeekHistory(carry_over={"Dora": 2}),
        )
    )

    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    assert _counts(result.grid["Dora"]) == (2, 2)
    assert result.weekly_hours["Dora"] == 34
    assert any(
        "Dora" in w and "6-days-in-a-row limit (2 days carried in)" in w
        for w in result.warnings
    )


def test_a_long_run_without_requests_keeps_the_standard_week() -> None:
    result = solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=TEAM,
            requests=[],
            leave=[],
            history=WeekHistory(carry_over={"Dora": 6}),
        )
    )

    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    assert _counts(result.grid["Dora"]) == (2, 3)
    assert not any("6-days-in-a-row limit" in w for w in result.warnings)
