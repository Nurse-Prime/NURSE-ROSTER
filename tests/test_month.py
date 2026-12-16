"""The month view's arithmetic (design 2026-12-16, decision 043).

Pure: stored weeks are built directly, no database. Totals count only the
calendar month's days; Sun/PH hours are hours worked; a weekend off is
counted in the month of its Sunday.
"""

import datetime

import pytest

from app import store
from app.month import (
    MonthRow,
    MonthView,
    build_month_view,
    month_week_starts,
    parse_month,
)
from engine.model import LeaveType
from engine.model import ShiftState as S

D = datetime.date
WORKWEEK = [S.FULL, S.AM, S.PM, S.FULL, S.AM, S.REST, S.REST]  # 40h


def _week(
    start: datetime.date,
    grid: dict[str, list[S]],
    leave_kinds: dict[str, dict[int, LeaveType]] | None = None,
) -> store.StoredRoster:
    """A stored week with just a grid: the month view reads nothing else."""
    return store.StoredRoster(
        week_start=start,
        grid=grid,
        weekly_hours={},
        ending_streak={},
        nurse_ids={},
        leave_kinds=leave_kinds or {},
    )


def _row(view: MonthView, name: str) -> MonthRow:
    return next(r for r in view.rows if r.name == name)


def _day_index(view: MonthView, day: datetime.date) -> int:
    return [d.day for d in view.days].index(day)


def test_month_week_starts_covers_whole_weeks() -> None:
    assert month_week_starts(D(2027, 1, 1)) == [
        D(2026, 12, 27),
        D(2027, 1, 3),
        D(2027, 1, 10),
        D(2027, 1, 17),
        D(2027, 1, 24),
        D(2027, 1, 31),
    ]
    # A month that starts on a Sunday starts its own first week.
    assert month_week_starts(D(2026, 2, 1))[0] == D(2026, 2, 1)
    assert len(month_week_starts(D(2026, 2, 1))) == 4


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027-01", D(2027, 1, 1)),
        ("2026-12", D(2026, 12, 1)),
        ("2026-13", None),
        ("abc", None),
        ("0001-01", None),
        ("9999-12", None),
        ("2027-1", None),
        ("", None),
    ],
)
def test_parse_month(text: str, expected: datetime.date | None) -> None:
    assert parse_month(text) == expected


def test_totals_count_only_days_in_the_month() -> None:
    """Jan 2027 starts on a Friday: only Fri 1 + Sat 2 of that week count."""
    weeks = [_week(D(2026, 12, 27), {"A": [S.FULL] * 7})]

    view = build_month_view(D(2027, 1, 1), weeks, frozenset(), ["A"])

    assert _row(view, "A").totals.hours == 22
    first = view.days[0]
    assert first.day == D(2026, 12, 27) and first.in_month is False
    assert view.days[_day_index(view, D(2027, 1, 1))].in_month is True


def test_premium_hours_are_worked_only() -> None:
    """Worked Sunday AM (6) + holiday FULL (11); leave/D(r) Sundays claim 0."""
    holiday = D(2026, 6, 10)  # a Wednesday
    weeks = [
        _week(D(2026, 6, 7), {"A": [S.AM, S.REST, S.REST, S.FULL] + [S.PM] * 3}),
        _week(D(2026, 6, 14), {"A": [S.LEAVE] + [S.AM] * 6}),
        _week(D(2026, 6, 21), {"A": [S.REST_REQUESTED] + [S.AM] * 6}),
    ]

    view = build_month_view(D(2026, 6, 1), weeks, frozenset({holiday}), ["A"])

    assert _row(view, "A").totals.premium_hours == 17
    assert view.days[_day_index(view, holiday)].premium is True


def test_block_whose_sunday_is_the_first_is_counted() -> None:
    """Aug 2027 starts on a Sunday; the block's Fri+Sat are in July."""
    july = _week(D(2027, 7, 25), {"A": [S.FULL] * 5 + [S.REST, S.REST]})
    august = _week(D(2027, 8, 1), {"A": [S.REST, S.REST] + [S.AM] * 5})

    view = build_month_view(D(2027, 8, 1), [august, july], frozenset(), ["A"])

    row = _row(view, "A")
    assert row.totals.weekends_off == 1
    assert row.weekend_off[_day_index(view, D(2027, 8, 1))] is True
    assert row.weekend_off[_day_index(view, D(2027, 8, 2))] is True
    assert all(d.day >= D(2027, 8, 1) for d in view.days)  # July week not shown


def test_block_is_counted_in_the_month_of_its_sunday() -> None:
    """Fri 29 + Sat 30 Jan, Sun 31 Jan + Mon 1 Feb 2027: January's block."""
    weeks = [
        _week(D(2027, 1, 24), {"A": [S.AM] * 5 + [S.REST, S.REST]}),
        _week(D(2027, 1, 31), {"A": [S.REST, S.REST] + [S.AM] * 5}),
    ]

    january = build_month_view(D(2027, 1, 1), weeks, frozenset(), ["A"])
    february = build_month_view(D(2027, 2, 1), weeks, frozenset(), ["A"])

    assert _row(january, "A").totals.weekends_off == 1
    assert _row(february, "A").totals.weekends_off == 0
    monday = _day_index(february, D(2027, 2, 1))
    assert _row(february, "A").weekend_off[monday] is True


def test_gap_breaks_weekend_off_and_marks_incomplete() -> None:
    """Week 2 of Feb 2026 missing: unplanned, and no block across the gap."""
    weeks = [
        _week(D(2026, 2, 1), {"A": [S.AM] * 5 + [S.REST, S.REST]}),
        _week(D(2026, 2, 15), {"A": [S.REST, S.REST] + [S.AM] * 5}),
    ]

    view = build_month_view(D(2026, 2, 1), weeks, frozenset(), ["A"])

    assert view.complete is False
    gap = range(_day_index(view, D(2026, 2, 8)), _day_index(view, D(2026, 2, 15)))
    assert all(view.days[i].planned is False for i in gap)
    assert all(_row(view, "A").states[i] is None for i in gap)
    assert _row(view, "A").totals.weekends_off == 0


def test_nurse_absent_from_a_week_has_blank_cells() -> None:
    """A transfer-in appears in week 2 only; week 1 is blank, not counted."""
    weeks = [
        _week(D(2026, 2, 1), {"A": WORKWEEK}),
        _week(D(2026, 2, 8), {"A": WORKWEEK, "B": WORKWEEK}),
    ]

    view = build_month_view(D(2026, 2, 1), weeks, frozenset(), ["A"])

    b = _row(view, "B")  # appended after the given order: first seen in a week
    assert [r.name for r in view.rows] == ["A", "B"]
    assert b.states[:7] == [None] * 7
    assert b.totals.hours == 40


def test_leave_kind_travels_with_the_cell() -> None:
    weeks = [
        _week(
            D(2026, 2, 1),
            {"A": [S.LEAVE] + WORKWEEK[1:]},
            leave_kinds={"A": {0: LeaveType.SICK}},
        )
    ]

    view = build_month_view(D(2026, 2, 1), weeks, frozenset(), ["A"])

    assert _row(view, "A").kinds[0] is LeaveType.SICK
    assert _row(view, "A").kinds[1] is None


def test_office_srn_shows_office() -> None:
    office = [S.REST] + [S.FOUR_SEVEN] * 5 + [S.REST]
    weeks = [_week(D(2026, 2, 1), {"Srn": office, "A": WORKWEEK})]

    view = build_month_view(D(2026, 2, 1), weeks, frozenset(), ["Srn", "A"])

    assert _row(view, "Srn").totals.office is True
    assert _row(view, "A").totals.office is False


def test_month_hours_match_the_weekly_sheet() -> None:
    """Feb 2026 is four whole weeks: month hours = the weekly sheets summed."""
    grids = [
        {"A": WORKWEEK, "B": [S.FULL, S.FULL] + [S.AM] * 3 + [S.REST] * 2},
        {"A": [S.AM] * 5 + [S.REST] * 2, "B": WORKWEEK},
        {"A": WORKWEEK, "B": WORKWEEK},
        {"A": [S.FULL] * 3 + [S.REST] * 4, "B": [S.PM] * 6 + [S.REST]},
    ]
    weeks = [
        _week(D(2026, 2, 1) + datetime.timedelta(weeks=i), g)
        for i, g in enumerate(grids)
    ]

    view = build_month_view(D(2026, 2, 1), weeks, frozenset(), ["A", "B"])

    assert view.complete is True
    for name in ("A", "B"):
        weekly = sum(s.paid_hours for g in grids for s in g[name])
        assert _row(view, name).totals.hours == weekly


def test_block_crossing_the_months_end_is_shaded_not_counted() -> None:
    """July 2027 ends Sat 31: Fri 30 + Sat 31 shaded, counted in August."""
    weeks = [
        _week(D(2027, 7, 25), {"A": [S.AM] * 5 + [S.REST, S.REST]}),
        _week(D(2027, 8, 1), {"A": [S.REST, S.REST] + [S.AM] * 5}),
    ]

    view = build_month_view(D(2027, 7, 1), weeks, frozenset(), ["A"])

    row = _row(view, "A")
    assert row.weekend_off[_day_index(view, D(2027, 7, 30))] is True
    assert row.weekend_off[_day_index(view, D(2027, 7, 31))] is True
    assert row.totals.weekends_off == 0
    assert all(d.day <= D(2027, 7, 31) for d in view.days)  # August not shown


def _week_ids(
    start: datetime.date, grid: dict[str, list[S]], ids: dict[str, int]
) -> store.StoredRoster:
    return store.StoredRoster(
        week_start=start, grid=grid, weekly_hours={}, ending_streak={}, nurse_ids=ids
    )


def test_a_leaver_and_a_namesake_are_two_rows() -> None:
    """Names are unique only among active nurses: a leaver and a new hire
    called the same must not share a row, totals, or a weekend off."""
    weeks = [
        _week_ids(D(2026, 2, 1), {"Anna": [S.AM] * 5 + [S.REST] * 2}, {"Anna": 1}),
        _week_ids(D(2026, 2, 8), {"Anna": [S.REST] * 2 + [S.FULL] * 5}, {"Anna": 2}),
    ]

    view = build_month_view(
        D(2026, 2, 1), weeks, frozenset(), ["Anna"], current_ids={"Anna": 2}
    )

    assert [r.name for r in view.rows] == ["Anna", "Anna"]
    current, leaver = view.rows
    assert current.key == ("Anna", 2) and leaver.key == ("Anna", 1)
    assert current.totals.hours == 55 and leaver.totals.hours == 30
    assert current.totals.weekends_off == 0 and leaver.totals.weekends_off == 0
    assert not any(current.weekend_off) and not any(leaver.weekend_off)
