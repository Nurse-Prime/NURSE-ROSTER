"""Tests for the Namibian public-holiday calendar (decision 042)."""

from datetime import date

from app.holidays import (
    effective_holidays,
    namibian_public_holidays,
    week_holiday_indexes,
)


def test_full_2026_calendar() -> None:
    assert namibian_public_holidays(2026) == {
        date(2026, 1, 1),
        date(2026, 3, 21),
        date(2026, 4, 3),  # Good Friday (Easter 5 Apr)
        date(2026, 4, 6),  # Easter Monday
        date(2026, 5, 1),
        date(2026, 5, 4),
        date(2026, 5, 14),  # Ascension
        date(2026, 5, 25),
        date(2026, 5, 28),
        date(2026, 8, 26),
        date(2026, 12, 10),
        date(2026, 12, 25),
        date(2026, 12, 26),
    }


def test_easter_based_days_2027() -> None:
    h = namibian_public_holidays(2027)
    assert {date(2027, 3, 26), date(2027, 3, 29), date(2027, 5, 6)} <= h


def test_fixed_days_include_genocide_remembrance_from_2025() -> None:
    assert date(2027, 5, 28) in namibian_public_holidays(2027)
    assert date(2024, 5, 28) not in namibian_public_holidays(2024)


def test_sunday_holiday_adds_monday() -> None:
    h = namibian_public_holidays(2027)  # 21 Mar and 26 Dec 2027 are Sundays
    assert {
        date(2027, 3, 21),
        date(2027, 3, 22),
        date(2027, 12, 26),
        date(2027, 12, 27),
    } <= h


def test_christmas_on_sunday_adds_only_the_monday_already_kept() -> None:
    h = namibian_public_holidays(2022)  # 25 Dec 2022 is a Sunday
    assert {date(2022, 12, 25), date(2022, 12, 26)} <= h
    assert date(2022, 12, 27) not in h


def test_week_across_new_year() -> None:
    hs = effective_holidays(date(2026, 12, 27), date(2027, 1, 2), {})
    assert week_holiday_indexes(date(2026, 12, 27), hs) == frozenset({5})


def test_marks_add_and_remove() -> None:
    hs = effective_holidays(
        date(2027, 5, 23),
        date(2027, 5, 29),
        {date(2027, 5, 24): True, date(2027, 5, 25): False},
    )
    assert date(2027, 5, 24) in hs
    assert date(2027, 5, 25) not in hs
    assert date(2027, 5, 28) in hs


def test_marks_outside_the_range_are_ignored() -> None:
    hs = effective_holidays(
        date(2027, 5, 23), date(2027, 5, 29), {date(2027, 6, 1): True}
    )
    assert date(2027, 6, 1) not in hs
