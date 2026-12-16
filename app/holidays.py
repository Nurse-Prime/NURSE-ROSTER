"""Namibia's public holidays, and the in-charge's corrections to them.

A holiday is staffed like any other day; it only matters to the engine because
it is paid double, like Sunday (spec S15/S16, decision 042). The statutory
list follows the Public Holidays Act 26 of 1990; the President can declare
more, which is why the facility's own marks can add a day or remove one.
"""

import datetime
from collections.abc import Mapping

# (month, day, first year observed)
_FIXED: tuple[tuple[int, int, int], ...] = (
    (1, 1, 1990),  # New Year's Day
    (3, 21, 1990),  # Independence Day
    (5, 1, 1990),  # Workers' Day
    (5, 4, 1990),  # Cassinga Day
    (5, 25, 1990),  # Africa Day
    (5, 28, 2025),  # Genocide Remembrance Day
    (8, 26, 1990),  # Heroes' Day
    (12, 10, 1990),  # Human Rights Day
    (12, 25, 1990),  # Christmas Day
    (12, 26, 1990),  # Family Day
)

_DAY = datetime.timedelta(days=1)


def _easter_sunday(year: int) -> datetime.date:
    """Gregorian Easter Sunday (the anonymous Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return datetime.date(year, month, day + 1)


def namibian_public_holidays(year: int) -> frozenset[datetime.date]:
    """The statutory public holidays falling in ``year``.

    A holiday on a Sunday also makes the following Monday a holiday (the Act).
    """
    easter = _easter_sunday(year)
    days = {datetime.date(year, m, d) for m, d, since in _FIXED if year >= since}
    days |= {easter - 2 * _DAY, easter + _DAY, easter + 39 * _DAY}
    days |= {d + _DAY for d in days if d.weekday() == 6}
    return frozenset(d for d in days if d.year == year)


def effective_holidays(
    start: datetime.date,
    end: datetime.date,
    marks: Mapping[datetime.date, bool],
) -> frozenset[datetime.date]:
    """The holidays in ``start``..``end`` (inclusive), after the facility's marks.

    A mark of True adds a declared day; False removes a built-in one.
    """
    built_in: set[datetime.date] = set()
    for year in range(start.year, end.year + 1):
        built_in |= namibian_public_holidays(year)
    added = {d for d, is_holiday in marks.items() if is_holiday}
    removed = {d for d, is_holiday in marks.items() if not is_holiday}
    return frozenset(d for d in (built_in | added) - removed if start <= d <= end)


def week_holiday_indexes(
    week_start: datetime.date, holidays: frozenset[datetime.date]
) -> frozenset[int]:
    """Day indexes (0 = Sunday … 6 = Saturday) of the week's holidays."""
    return frozenset(
        i for i in range(7) if week_start + datetime.timedelta(days=i) in holidays
    )
