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

from app import store
from engine import (
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    RosterInput,
    RosterOutput,
    ShiftState,
    solve_week,
)


class CarryOverGapError(Exception):
    """A roster was requested for a week not contiguous with the last stored one.

    The carry-over streak is only valid across an unbroken week seam: the legal
    maximum run is 6 days (< 7), so a real streak never reaches back past the
    immediately preceding week. With a gap, the stored streak is stale — and
    silently trusting it re-opens the >6-day bug this product exists to close. The
    in-charge must instead supply a fresh carry-over (engine spec §10). Carries
    both week-starts so the caller can explain the gap and prompt for re-entry.
    """

    def __init__(
        self, last_stored_week: datetime.date, requested_week: datetime.date
    ) -> None:
        self.last_stored_week = last_stored_week
        self.requested_week = requested_week
        super().__init__(
            f"no contiguous prior week: last stored {last_stored_week.isoformat()}, "
            f"requested {requested_week.isoformat()} — fresh carry-over needed"
        )


def generate_week(
    conn: store.Connection,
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

    carry_over, prev_saturday_full = _seam_inputs_for(conn, facility, week_start)
    roster_input = RosterInput(
        week_start=week_start,
        nurses=facility.nurses,
        carry_over=carry_over,
        requests=requests or [],
        leave=leave or [],
        config=facility.config,
        prev_saturday_full=prev_saturday_full,
    )

    result = solve_week(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(conn, facility_id, result)
    return result


def _seam_inputs_for(
    conn: store.Connection,
    facility: store.StoredFacility,
    week_start: datetime.date,
) -> tuple[dict[str, int], dict[str, bool]]:
    """The seam inputs for this week's solve: H7 carry-over streaks and the H9
    previous-Saturday 7-7 flags.

    For any week with an earlier stored roster, the previous week's ending streaks
    carry forward (the seam this layer exists to close), and its Saturday column
    says who ended on a 7-7 (the H9 seam). For the facility's very first week
    there is no prior roster, so the cold-start streaks entered at onboarding are
    used instead (engine spec §10) — most in-charges are already mid-register when
    they adopt the tool, and starting everyone at 0 could miss a nurse already
    near the 6-day limit. The Saturday 7-7 flag is not collected at onboarding:
    unknown reads as "not a full", the documented cold-start default (spec H9).

    Names no longer on the team (a nurse who has since left) are dropped — their
    seam data is irrelevant, and passing an unknown name would rightly fail engine
    validation. A nurse absent from the prior week reads as a zero (cold) start.
    """
    current = {n.name for n in facility.nurses}
    prior = store.load_latest_roster_before(conn, facility.id, week_start)
    if prior is None:
        # Cold start: the streaks entered at onboarding. Zero is the engine's
        # default for an absent name, so drop zeros — carry_over stays minimal and
        # a never-onboarded facility hands over an empty map, exactly as before.
        cold = store.load_carry_over_streaks(conn, facility.id)
        return {name: s for name, s in cold.items() if name in current and s}, {}
    # Only an *immediately preceding* week makes the seam valid: the legal max run
    # is 6 days (< 7), so a real streak never reaches back past last week. A gap
    # means the stored streak is stale — and silently trusting it re-opens the
    # >6-day bug this product exists to close (engine spec H7). Refuse and let the
    # caller collect a fresh carry-over (spec §10) instead of guessing.
    if prior.week_start != week_start - datetime.timedelta(days=7):
        raise CarryOverGapError(
            last_stored_week=prior.week_start, requested_week=week_start
        )
    carry_over = {
        name: streak for name, streak in prior.ending_streak.items() if name in current
    }
    # Only True entries are passed; an absent name already means False (spec H9).
    prev_saturday_full = {
        name: True
        for name, states in prior.grid.items()
        if name in current and states[-1] == ShiftState.FULL
    }
    return carry_over, prev_saturday_full


def _ensure_week_free(
    conn: store.Connection, facility_id: int, week_start: datetime.date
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
