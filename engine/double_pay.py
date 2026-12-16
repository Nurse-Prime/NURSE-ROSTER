"""Premium days: the days paid double, Sunday and public holidays (decision 042).

One source of truth for which days count, read by the objective (S15/S16)
and the warnings.
"""

from collections.abc import Iterable, Mapping

from engine.model import DoublePayHistory, ShiftState

SUNDAY = 0  # the roster week always starts on Sunday (engine.model)


def premium_days(holidays: frozenset[int]) -> frozenset[int]:
    """Sunday plus the week's public holidays; a Sunday holiday counts once."""
    return frozenset({SUNDAY}) | holidays


def surplus_hours(
    history: Mapping[str, DoublePayHistory], names: Iterable[str]
) -> dict[str, float]:
    """Each nurse's double-pay hours above (or below) her fair share (S16).

    Fair share = the team's rate (total hours ÷ total weeks over ``names``
    with a record) × her own weeks. Hours, not a rate, so one full shift
    weighs 11h however long the window. No record = at the average = 0.
    """
    names = list(names)
    records = {n: history[n] for n in names if n in history}
    total_weeks = sum(r.weeks for r in records.values())
    if not total_weeks:
        return {n: 0.0 for n in names}
    rate = sum(r.hours for r in records.values()) / total_weeks
    return {
        n: records[n].hours - rate * records[n].weeks if n in records else 0.0
        for n in names
    }


def behind_hours(surplus: float) -> int | None:
    """Whole hours behind her fair share, once that is a full shift or more.

    The one threshold for the behind warning and the Team page (spec S16).
    Below one full shift the gap is ordinary rotation and is not flagged.
    """
    if surplus > -ShiftState.FULL.paid_hours + 1e-9:  # slack for an exact share
        return None
    return round(-surplus)
