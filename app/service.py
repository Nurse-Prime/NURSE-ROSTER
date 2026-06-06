"""The application service: generate a week and remember it.

This is the verb layer between storage (:mod:`app.store`) and the engine. Its
one real job is closing the **week seam**: when you generate week N it loads
week N-1's stored ``ending_streak`` and feeds it in as N's ``carry_over``, so a
nurse's consecutive-day count carries across weeks instead of resetting at each
Sunday. That seam — a 9-day run appearing because weeks were built in isolation
— is the problem this product exists to prevent.

The service calls the engine but adds no scheduling logic of its own: rules
live in the engine, persistence lives in :mod:`app.store`.
"""

import datetime
import sqlite3

from app import store
from engine import (
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    RosterInput,
    RosterOutput,
    solve_week,
)


def generate_week(
    conn: sqlite3.Connection,
    facility_id: int,
    week_start: datetime.date,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
) -> RosterOutput | InfeasibleResult:
    """Generate, persist, and return one week's roster for a facility.

    The team and config come from storage (single source of truth); the
    ``carry_over`` is derived from the most recent earlier stored week. Per-week
    requests and leave belong to the week being generated, not the facility, so
    the caller supplies them.

    Returns the engine's result unchanged: a ``RosterOutput`` (which is
    persisted) or an ``InfeasibleResult`` (which is not — there is no legal week
    to store). Raises ``KeyError`` if the facility is unknown, and
    ``store.RosterExistsError`` if a roster for this week already exists (an
    approved week is never silently overwritten).
    """
    facility = store.load_facility(conn, facility_id)  # KeyError if unknown
    _ensure_week_free(conn, facility_id, week_start)

    roster_input = RosterInput(
        week_start=week_start,
        nurses=facility.nurses,
        carry_over=_carry_over_from_prior(conn, facility, week_start),
        requests=requests or [],
        leave=leave or [],
        config=facility.config,
    )

    result = solve_week(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(conn, facility_id, result)
    return result


def _carry_over_from_prior(
    conn: sqlite3.Connection,
    facility: store.StoredFacility,
    week_start: datetime.date,
) -> dict[str, int]:
    """Map the previous stored week's ending streaks onto the current team.

    Names no longer on the team (a nurse who has since left) are dropped — their
    streak is irrelevant, and passing an unknown name would rightly fail engine
    validation. A nurse absent from the prior week has no entry, which the engine
    reads as a zero (cold) start. Returns an empty dict when there is no prior
    week at all.
    """
    prior = store.load_latest_roster_before(conn, facility.id, week_start)
    if prior is None:
        return {}
    current = {n.name for n in facility.nurses}
    return {
        name: streak for name, streak in prior.ending_streak.items() if name in current
    }


def _ensure_week_free(
    conn: sqlite3.Connection, facility_id: int, week_start: datetime.date
) -> None:
    """Fail before solving if this facility already has a roster for the week."""
    try:
        store.load_roster(conn, facility_id, week_start)
    except KeyError:
        return  # no roster yet — good to proceed
    raise store.RosterExistsError(
        f"a roster for the week of {week_start.isoformat()} already exists "
        f"for facility {facility_id}"
    )
