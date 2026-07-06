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
    SundayHistory,
    solve_week,
)

# S16 lookback: how many stored weeks feed the Sunday-rotation history — about
# one rotation cycle at Aranos scale (engine spec §1, "Sunday history").
_SUNDAY_HISTORY_WEEKS = 4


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

    carry_over, prev_saturday_full, sunday_history = _seam_inputs_for(
        conn, facility, week_start
    )
    roster_input = RosterInput(
        week_start=week_start,
        nurses=facility.nurses,
        carry_over=carry_over,
        requests=requests or [],
        leave=leave or [],
        config=facility.config,
        prev_saturday_full=prev_saturday_full,
        sunday_history=sunday_history,
    )

    result = solve_week(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(conn, facility_id, result)
    return result


def _seam_inputs_for(
    conn: store.Connection,
    facility: store.StoredFacility,
    week_start: datetime.date,
) -> tuple[dict[str, int], dict[str, bool], dict[str, SundayHistory]]:
    """The stored-week inputs for this week's solve: H7 carry-over streaks, the
    H9 previous-Saturday 7-7 flags, and the S16 Sunday-rotation history.

    For any week with an earlier stored roster, the previous week's ending streaks
    carry forward (the seam this layer exists to close), and its Saturday column
    says who ended on a 7-7 (the H9 seam). For the facility's very first week
    there is no prior roster, so the cold-start streaks entered at onboarding are
    used instead (engine spec §10) — most in-charges are already mid-register when
    they adopt the tool, and starting everyone at 0 could miss a nurse already
    near the 6-day limit. The Saturday 7-7 flag is not collected at onboarding:
    unknown reads as "not a full", the documented cold-start default (spec H9).

    The Sunday history reads the last ``_SUNDAY_HISTORY_WEEKS`` stored weeks'
    Sunday columns (engine spec §1): counts of full and half Sundays per nurse,
    zero-count names dropped. Unlike the H7 seam it tolerates gaps — fairness
    over "the recent stored weeks" stays meaningful even if a middle week was
    deleted — so it never raises; at cold start it is simply empty.

    Names no longer on the team (a nurse who has since left) are dropped — their
    seam data is irrelevant, and passing an unknown name would rightly fail engine
    validation. A nurse absent from the prior week reads as a zero (cold) start.
    """
    current = {n.name for n in facility.nurses}
    recent = store.load_recent_rosters_before(
        conn, facility.id, week_start, _SUNDAY_HISTORY_WEEKS
    )
    if not recent:
        # Cold start: the streaks entered at onboarding. Zero is the engine's
        # default for an absent name, so drop zeros — carry_over stays minimal and
        # a never-onboarded facility hands over an empty map, exactly as before.
        cold = store.load_carry_over_streaks(conn, facility.id)
        return {name: s for name, s in cold.items() if name in current and s}, {}, {}
    prior = recent[0]  # newest stored week — the seam week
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
    return carry_over, prev_saturday_full, _sunday_history_from(recent, current)


def _sunday_history_from(
    recent: list[store.StoredRoster], current: set[str]
) -> dict[str, SundayHistory]:
    """Count each current nurse's full and half Sundays across the given weeks.

    Zero-count names are dropped — the engine reads an absent name as zero
    history (spec §1), keeping the input minimal like carry_over.
    """
    fulls: dict[str, int] = {}
    halves: dict[str, int] = {}
    for week in recent:
        for name, states in week.grid.items():
            if name not in current:
                continue
            if states[0] == ShiftState.FULL:
                fulls[name] = fulls.get(name, 0) + 1
            elif states[0] in (ShiftState.AM, ShiftState.PM):
                halves[name] = halves.get(name, 0) + 1
    return {
        name: SundayHistory(fulls=fulls.get(name, 0), halves=halves.get(name, 0))
        for name in fulls.keys() | halves.keys()
    }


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
