"""A calendar month seen as one roster: stored weeks joined, with month totals.

A view, not a solve (decision 043): every week is still planned on its own,
and this module only reads what was stored. The strip shows whole Sun–Sat
weeks so a weekend off crossing the month's edge stays visible; the totals
count only the 1st to the last day, because nurses claim by calendar month.
"""

import datetime
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app import store
from engine.double_pay import premium_days
from engine.model import LeaveType, ShiftState
from engine.weekend_off import completes_weekend_off

_WEEK = datetime.timedelta(days=7)
_DAY = datetime.timedelta(days=1)
_MONTH_PATTERN = re.compile(r"(\d{4})-(\d{2})")
_YEARS = range(2000, 2101)

RowKey = tuple[str, int | None]


@dataclass(frozen=True)
class MonthDay:
    """One column of the strip."""

    day: datetime.date
    in_month: bool  # 1st..last of the month; the rest are greyed, not counted
    premium: bool  # Sunday or effective public holiday
    planned: bool  # its week is stored


@dataclass(frozen=True)
class MonthTotals:
    """One nurse's month, counting only days in the month."""

    hours: int
    premium_hours: int  # worked on Sundays and holidays: what she claims
    weekends_off: int  # completed blocks whose Sunday is in the month
    office: bool  # 4-7 only: the sheet says "office", not a number


@dataclass(frozen=True)
class MonthRow:
    """One nurse across the strip; None where she is absent or the week unplanned."""

    name: str
    key: RowKey  # (name, row id): a row is one nurse row, not one name
    states: list[ShiftState | None]
    kinds: list[LeaveType | None]
    weekend_off: list[bool]
    totals: MonthTotals


@dataclass(frozen=True)
class MonthView:
    """The whole month, ready to render."""

    month: datetime.date  # the 1st
    days: list[MonthDay]
    week_starts: list[datetime.date]
    rows: list[MonthRow]
    complete: bool  # every week of the strip is stored


def parse_month(text: str) -> datetime.date | None:
    """``"YYYY-MM"`` as the month's 1st; None if malformed or out of range."""
    match = _MONTH_PATTERN.fullmatch(text)
    if match is None:
        return None
    year, month = int(match[1]), int(match[2])
    if year not in _YEARS or not 1 <= month <= 12:
        return None
    return datetime.date(year, month, 1)


def month_week_starts(month: datetime.date) -> list[datetime.date]:
    """The Sundays of every Sun–Sat week that touches ``month``."""
    first = month.replace(day=1)
    sunday = first - datetime.timedelta(days=(first.weekday() + 1) % 7)
    last = _last_day(first)
    starts = []
    while sunday <= last:
        starts.append(sunday)
        sunday += _WEEK
    return starts


def build_month_view(
    month: datetime.date,
    weeks: Sequence[store.StoredRoster],
    holidays: frozenset[datetime.date],
    names: Sequence[str],
    current_ids: Mapping[str, int] | None = None,
) -> MonthView:
    """Join the stored weeks touching ``month`` into one strip with totals.

    ``weeks`` may include the week before and the week after the strip: never
    shown, but a weekend off crossing either edge needs them to be seen.
    ``names`` gives the row order (``current_ids`` their row ids); anyone
    else in the weeks follows, in the order first seen. A row is one nurse
    *row*, not one name: names are unique only among active nurses, so a
    leaver and a new hire of the same name stay two rows (decision 020).
    """
    first = month.replace(day=1)
    last = _last_day(first)
    starts = month_week_starts(first)
    by_start = {week.week_start: week for week in weeks}
    days = [
        MonthDay(
            day=start + i * _DAY,
            in_month=first <= start + i * _DAY <= last,
            premium=_is_premium(start, i, holidays),
            planned=start in by_start,
        )
        for start in starts
        for i in range(7)
    ]
    shown = [by_start[s] for s in starts if s in by_start]
    keys = _row_keys(names, current_ids, shown)
    rows = [_row(key, days, starts, by_start) for key in keys]
    return MonthView(
        month=first,
        days=days,
        week_starts=starts,
        rows=rows,
        complete=all(s in by_start for s in starts),
    )


def _last_day(first: datetime.date) -> datetime.date:
    following = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return following - _DAY


def _is_premium(
    start: datetime.date, index: int, holidays: frozenset[datetime.date]
) -> bool:
    week_holidays = frozenset(i for i in range(7) if start + i * _DAY in holidays)
    return index in premium_days(week_holidays)


def _row_keys(
    names: Sequence[str],
    current_ids: Mapping[str, int] | None,
    shown: Sequence[store.StoredRoster],
) -> list[RowKey]:
    seen: list[RowKey] = []
    for week in shown:
        for name in week.grid:
            key = (name, week.nurse_ids.get(name))
            if key not in seen:
                seen.append(key)
    order: list[RowKey] = []
    for name in names:
        wanted = None if current_ids is None else current_ids.get(name)
        order += [
            k for k in seen if k[0] == name and (current_ids is None or k[1] == wanted)
        ]
    return order + [k for k in seen if k not in order]


def _states(week: store.StoredRoster | None, key: RowKey) -> list[ShiftState] | None:
    """This row's week, only if the week holds this very nurse row."""
    name, nurse_id = key
    if week is None or week.nurse_ids.get(name) != nurse_id:
        return None
    return week.grid.get(name)


def _row(
    key: RowKey,
    days: list[MonthDay],
    starts: list[datetime.date],
    by_start: dict[datetime.date, store.StoredRoster],
) -> MonthRow:
    states: list[ShiftState | None] = []
    kinds: list[LeaveType | None] = []
    for start in starts:
        week = by_start.get(start)
        grid = _states(week, key)
        week_kinds = week.leave_kinds.get(key[0], {}) if week and grid else {}
        for i in range(7):
            states.append(grid[i] if grid else None)
            kinds.append(week_kinds.get(i) if grid else None)
    weekend_off, blocks = _weekend_offs(key, days, starts, by_start)
    counted = [(day, state) for day, state in zip(days, states) if day.in_month]
    worked = [state for _, state in counted if state is not None]
    totals = MonthTotals(
        hours=sum(state.paid_hours for state in worked),
        premium_hours=sum(
            state.paid_hours for day, state in counted if state and day.premium
        ),
        weekends_off=blocks,
        office=ShiftState.FOUR_SEVEN in worked
        and not any(state.paid_hours for state in worked),
    )
    return MonthRow(key[0], key, states, kinds, weekend_off, totals)


def _weekend_offs(
    key: RowKey,
    days: list[MonthDay],
    starts: list[datetime.date],
    by_start: dict[datetime.date, store.StoredRoster],
) -> tuple[list[bool], int]:
    """Which strip days sit in a completed block, and how many blocks count.

    Every seam is checked, including the one before the strip and the one
    after it. A block is counted in the month of its Sunday, so each is
    counted once.
    """
    marked = [False] * len(days)
    counted = 0
    for w in range(len(starts) + 1):
        start = starts[0] + w * _WEEK
        before = _states(by_start.get(start - _WEEK), key)
        after = _states(by_start.get(start), key)
        if before is None or after is None or not completes_weekend_off(before, after):
            continue
        sunday = w * 7
        for i in (sunday - 2, sunday - 1, sunday, sunday + 1):
            if 0 <= i < len(days):
                marked[i] = True
        if sunday < len(days) and days[sunday].in_month:
            counted += 1
    return marked, counted
