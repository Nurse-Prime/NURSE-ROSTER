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
import math
from collections.abc import Callable
from dataclasses import dataclass

from app import store
from engine import (
    OVERDUE_MARGIN,
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    SundayHistory,
    solve_week,
)

# The solver as this layer sees it: a RosterInput in, the engine's answer out.
# ``generate_week`` takes one as a parameter, with the real CP-SAT engine as the
# default, so a caller can substitute a configured variant of the real thing
# (the web app binds its host's worker cap) or a recorded answer (the test
# suite, see tests/fakes.py). The service owns the seam and the persistence,
# never the search, so it does not care which it was handed.
SolveWeek = Callable[[RosterInput], RosterOutput | InfeasibleResult]

# S16 lookback: how many stored weeks feed the Sunday-rotation history — about
# one rotation cycle at Aranos scale (engine spec §1, "Sunday history").
_SUNDAY_HISTORY_WEEKS = 4

# S17 lookback: how many stored weeks feed the weekend-off rotation — at one
# weekend off per week a full cycle takes ~team-size weeks, so half a year
# covers any realistic ward (engine spec §1, "Weekend-off seam").
_WEEKEND_OFF_WEEKS = 26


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
        """Record both week-starts so the caller can name the gap and recover.

        The web layer uses them to point the form at the first week that *is*
        contiguous and explain why it moved (see ``web.views.generate``), which
        is why the dates are attributes and not just interpolated into the
        message.
        """
        self.last_stored_week = last_stored_week
        self.requested_week = requested_week
        super().__init__(
            f"no contiguous prior week: last stored {last_stored_week.isoformat()}, "
            f"requested {requested_week.isoformat()} — fresh carry-over needed"
        )


class LaterWeekStoredError(Exception):
    """A roster was requested for a week that a later stored week already follows.

    Weeks are planned strictly forward (decision 013): each stored week was
    planned against the ending of the one before it. Creating or re-creating an
    earlier week would leave the later week planned against a past that no
    longer exists, so a nurse could run past 6 days across that seam (spec H7)
    with nothing to catch it. Only the week after the newest stored week can be
    planned; changing an older week means deleting it and every week after it
    (:func:`delete_week_and_later`). Carries both week-starts so the caller can
    point at the week that *can* be planned.
    """

    def __init__(
        self, latest_stored_week: datetime.date, requested_week: datetime.date
    ) -> None:
        """Record both week-starts so the caller can name them and recover."""
        self.latest_stored_week = latest_stored_week
        self.requested_week = requested_week
        super().__init__(
            f"a later week is already stored: latest {latest_stored_week.isoformat()}, "
            f"requested {requested_week.isoformat()} — weeks are planned in order"
        )


def weeks_deleted_with(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> list[datetime.date]:
    """The stored weeks deleting ``week_start`` takes with it, oldest first.

    That week and every stored week after it (decision 013) — what a confirm
    page lists before :func:`delete_week_and_later` does it.
    """
    return sorted(
        w for w in store.list_roster_weeks(conn, department_id) if w >= week_start
    )


def delete_week_and_later(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> list[datetime.date]:
    """Delete a stored week and every week after it; return what was deleted.

    The only way to change an older week (decision 013): the later weeks were
    planned against it, so they cannot outlive it. One transaction.
    """
    return store.delete_rosters_from(conn, department_id, week_start)


def generate_week(
    conn: store.Connection,
    department_id: int,
    week_start: datetime.date,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
    *,
    solve: SolveWeek = solve_week,
) -> RosterOutput | InfeasibleResult:
    """Generate, persist, and return one week's roster for a department.

    The team comes from storage (single source of truth); the ``carry_over``
    is derived from the most recent earlier stored week. Per-week requests and
    leave belong to the week being generated, not the department, so the
    caller supplies them. There is no coverage demand to choose anymore
    (2026-07-14 standard-week ruling): the floor is fixed law and every nurse
    works the standard week her workable days allow (H10), so the engine's
    ``RosterInput`` needs no facility config — only the team and this week's
    pins.

    ``solve`` is the solver to run — the real engine by default; the web app
    passes the engine with its worker cap bound in, and tests pass a fake.

    Returns the solver's result unchanged: a ``RosterOutput`` (which is
    persisted) or an ``InfeasibleResult`` (which is not — there is no legal week
    to store). Raises ``KeyError`` if the department is unknown,
    ``store.RosterExistsError`` if a roster for this week already exists (an
    approved week is never silently overwritten), and
    :class:`LaterWeekStoredError` if a later week is already stored (weeks are
    planned in order — decision 013).
    """
    department = store.load_department(conn, department_id)  # KeyError if unknown
    _ensure_week_free(conn, department_id, week_start)
    _ensure_no_later_week(conn, department_id, week_start)

    # The standing short-staffed declaration lives on the parent facility
    # (rulings D2/D3): one load, passed through verbatim — the service adds
    # no scheduling judgement of its own.
    facility = store.load_facility(conn, department.facility_id)

    seam = _seam_inputs_for(conn, department, week_start)
    roster_input = RosterInput(
        week_start=week_start,
        nurses=department.nurses,
        carry_over=seam.carry_over,
        requests=requests or [],
        leave=leave or [],
        prev_saturday_full=seam.prev_saturday_full,
        sunday_history=seam.sunday_history,
        prev_weekend_rest=seam.prev_weekend_rest,
        weekend_off_history=seam.weekend_off_history,
        sunday_cycle_weeks=seam.sunday_cycle_weeks,
        weeks_since_full_sunday=seam.weeks_since_full_sunday,
        weekend_off_cycle_weeks=seam.weekend_off_cycle_weeks,
        weeks_since_weekend_off=seam.weeks_since_weekend_off,
        allow_short_staffed=facility.short_staffed,
    )

    result = solve(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(conn, department_id, result)
    return result


@dataclass(frozen=True)
class _SeamInputs:
    """Everything the stored weeks contribute to one week's solve (spec §1)."""

    carry_over: dict[str, int]
    prev_saturday_full: dict[str, bool]
    sunday_history: dict[str, SundayHistory]
    prev_weekend_rest: dict[str, bool]
    weekend_off_history: dict[str, int]
    sunday_cycle_weeks: int | None
    weeks_since_full_sunday: dict[str, int]
    weekend_off_cycle_weeks: int | None
    weeks_since_weekend_off: dict[str, int]


@dataclass(frozen=True)
class CadenceFacts:
    """The four self-calibrated overdue-rotation facts for one week (design
    2026-09-09-rotation-fairness-design.md §3-§4) — shared by generation
    time (_seam_inputs_for) and view-time re-derivation
    (web.views._week_warnings), so a stored week's warnings can never
    disagree with what generation would have computed.
    """

    sunday_cycle_weeks: int | None
    weeks_since_full_sunday: dict[str, int]
    weekend_off_cycle_weeks: int | None
    weeks_since_weekend_off: dict[str, int]


def _seam_inputs_for(
    conn: store.Connection,
    department: store.StoredDepartment,
    week_start: datetime.date,
) -> _SeamInputs:
    """The stored-week inputs for this week's solve: H7 carry-over streaks, the
    H9 previous-Saturday 7-7 flags, the S16 Sunday-rotation history, and the
    S17 weekend-off seam (who ended last week Fri+Sat off, plus each nurse's
    completed weekend-off count over the lookback).

    For any week with an earlier stored roster, the previous week's ending streaks
    carry forward (the seam this layer exists to close), and its Saturday column
    says who ended on a 7-7 (the H9 seam). For the department's very first week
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
    current = {n.name for n in department.nurses}
    # One read covers both lookbacks: S17's window is the longest, and the
    # Sunday history simply slices the newest _SUNDAY_HISTORY_WEEKS from it.
    recent = store.load_recent_rosters_before(
        conn, department.id, week_start, _WEEKEND_OFF_WEEKS
    )
    if not recent:
        # Cold start: the streaks entered at onboarding. Zero is the engine's
        # default for an absent name, so drop zeros — carry_over stays minimal and
        # a never-onboarded department hands over an empty map, exactly as before.
        cold = store.load_carry_over_streaks(conn, department.id)
        return _SeamInputs(
            carry_over={name: s for name, s in cold.items() if name in current and s},
            prev_saturday_full={},
            sunday_history={},
            prev_weekend_rest={},
            weekend_off_history={},
            sunday_cycle_weeks=None,
            weeks_since_full_sunday={},
            weekend_off_cycle_weeks=None,
            weeks_since_weekend_off={},
        )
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
    # A nurse the tool has never rostered has no ending streak to carry, and
    # would otherwise default to 0 — "walks in fresh", the most permissive
    # assumption there is. Her onboarding answer is the only record of the days
    # she has already worked, so it is read here too (ruling 2026-08-20,
    # extending spec §10 from "the very first roster" to "any nurse with no
    # stored history"). A mid-run transfer is exactly the person who arrives
    # partway through a run; left at 0 the engine could lawfully add six more
    # days on top, which is the >6-day failure this product exists to prevent.
    # Anyone the prior week covers keeps the derived value above: a stored
    # answer never overrides history the tool itself produced.
    never_rostered = current - store.names_ever_rostered(conn, department.id)
    if never_rostered:
        entered = store.load_carry_over_streaks(conn, department.id)
        for name in never_rostered - carry_over.keys():
            if entered.get(name):  # zero is the engine's default for an absent name
                carry_over[name] = entered[name]
    # Only True entries are passed; an absent name already means False (spec H9).
    prev_saturday_full = {
        name: True
        for name, states in prior.grid.items()
        if name in current and states[-1] == ShiftState.FULL
    }
    # S17's teed-up flag: who ended the prior week with BOTH Fri and Sat off.
    # Off for any reason counts (engine rest, D(r), leave) — spec S17.
    prev_weekend_rest = {
        name: True
        for name, states in prior.grid.items()
        if name in current and not states[5].is_working and not states[6].is_working
    }
    floor_names = {n.name for n in department.nurses if n.rank != Rank.SRN}
    ever_rostered = store.names_ever_rostered(conn, department.id)
    # One computation, shared with the view-time path (cadence_facts_for), so a
    # stored week's warnings can never disagree with what generation produced.
    cadence = _cadence_facts(floor_names, current, recent, ever_rostered)
    return _SeamInputs(
        carry_over=carry_over,
        prev_saturday_full=prev_saturday_full,
        sunday_history=_sunday_history_from(recent[:_SUNDAY_HISTORY_WEEKS], current),
        prev_weekend_rest=prev_weekend_rest,
        weekend_off_history=_weekend_off_history_from(recent, current),
        sunday_cycle_weeks=cadence.sunday_cycle_weeks,
        weeks_since_full_sunday=cadence.weeks_since_full_sunday,
        weekend_off_cycle_weeks=cadence.weekend_off_cycle_weeks,
        weeks_since_weekend_off=cadence.weeks_since_weekend_off,
    )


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


def _weekend_off_history_from(
    recent: list[store.StoredRoster], current: set[str]
) -> dict[str, int]:
    """Count each current nurse's completed weekend-off blocks (spec §1, S17).

    A completed block is Fri+Sat off in week k continued by Sun+Mon off in
    week k+1 — four consecutive days across an unbroken seam, off for any
    reason (rest, D(r), leave). ``recent`` is newest-first; a pair with a
    missing week between them is skipped (a block cannot span a gap). Zero
    counts are dropped — the engine reads an absent name as zero (cold start).
    """
    counts: dict[str, int] = {}
    for later, earlier in zip(recent, recent[1:]):
        if earlier.week_start != later.week_start - datetime.timedelta(days=7):
            continue
        for name, states in earlier.grid.items():
            if name not in current or name not in later.grid:
                continue
            start = later.grid[name]
            if (
                not states[5].is_working
                and not states[6].is_working
                and not start[0].is_working
                and not start[1].is_working
            ):
                counts[name] = counts.get(name, 0) + 1
    return counts


def _cadence_facts(
    floor_names: set[str],
    current: set[str],
    recent: list[store.StoredRoster],
    ever_rostered: set[str],
) -> CadenceFacts:
    """Pure computation shared by generation time (_seam_inputs_for) and
    view time (cadence_facts_for) — see design 2026-09-09-rotation-fairness-
    design.md §3-§4."""
    avg_full = _avg_full_sundays_per_week(recent)
    avg_weekend = _avg_weekend_off_completions_per_week(recent, current)
    return CadenceFacts(
        sunday_cycle_weeks=_expected_cycle_weeks(len(floor_names), avg_full),
        weeks_since_full_sunday={
            name: weeks
            for name in floor_names
            if (weeks := _weeks_since_last_full_sunday(name, recent, ever_rostered))
            is not None
        },
        weekend_off_cycle_weeks=_expected_cycle_weeks(len(floor_names), avg_weekend),
        weeks_since_weekend_off={
            name: weeks
            for name in floor_names
            if (
                weeks := _weeks_since_last_weekend_off(
                    name, recent, current, ever_rostered
                )
            )
            is not None
        },
    )


def _expected_cycle_weeks(
    floor_nurse_count: int, avg_per_week: float | None
) -> int | None:
    """How many weeks it should take, at this team's own observed rate, for
    every floor nurse to get one turn (design 2026-09-09-rotation-fairness-
    design.md §3-§4 — the S13/S14-style self-calibrated target, shared by
    both Sunday and weekend-off). None when there's no observed rate to
    derive from (cold start, or a rate of exactly zero)."""
    if not avg_per_week:
        return None
    return math.ceil(floor_nurse_count / avg_per_week)


def _avg_full_sundays_per_week(recent: list[store.StoredRoster]) -> float | None:
    """Mean full-Sunday count per week across ``recent`` (up to
    ``_WEEKEND_OFF_WEEKS`` stored weeks — a wider read than S16's own 4-week
    ranking window, for a more stable average). None when there is no stored
    week to measure from."""
    if not recent:
        return None
    total = sum(
        1
        for week in recent
        for schedule in week.grid.values()
        if schedule[0] == ShiftState.FULL
    )
    return total / len(recent)


def _weeks_since_last_full_sunday(
    name: str, recent: list[store.StoredRoster], ever_rostered: set[str]
) -> int | None:
    """Weeks since ``name``'s most recent full Sunday, or None to suppress
    the warning (she's never been rostered — too new to judge as overdue).

    ``recent`` is newest-first. A nurse rostered before but with no full
    Sunday anywhere in the read window returns a lower-bound estimate
    bounded by how many of the read weeks she actually appears in — not the
    raw window length, which would wildly overstate a recent transfer-in's
    tenure (design 2026-09-09-rotation-fairness-design.md §3; regression
    found in final review — a nurse who joined one week ago was reported as
    27 weeks overdue on a 26-week read).
    """
    if name not in ever_rostered:
        return None
    appearances = 0
    for i, week in enumerate(recent):
        schedule = week.grid.get(name)
        if schedule is None:
            continue
        appearances += 1
        if schedule[0] == ShiftState.FULL:
            return i + 1
    return appearances + 1


def _avg_weekend_off_completions_per_week(
    recent: list[store.StoredRoster], current: set[str]
) -> float | None:
    """Mean completed weekend-offs per week, across the same seam pairs
    ``_weekend_off_history_from`` already checks. None when fewer than two
    stored weeks exist to form even one seam pair."""
    pairs = [
        (later, earlier)
        for later, earlier in zip(recent, recent[1:])
        if earlier.week_start == later.week_start - datetime.timedelta(days=7)
    ]
    if not pairs:
        return None
    total = sum(
        1
        for later, earlier in pairs
        for name, states in earlier.grid.items()
        if name in current
        and name in later.grid
        and not states[5].is_working
        and not states[6].is_working
        and not later.grid[name][0].is_working
        and not later.grid[name][1].is_working
    )
    return total / len(pairs)


def _weeks_since_last_weekend_off(
    name: str,
    recent: list[store.StoredRoster],
    current: set[str],
    ever_rostered: set[str],
) -> int | None:
    """Weeks since ``name``'s most recently COMPLETED weekend-off, or None to
    suppress the warning (never rostered). Scans the same adjacent seam
    pairs as ``_weekend_off_history_from``, newest first, tolerating the
    same gaps. A nurse rostered before but with no completion in the window
    returns a lower-bound estimate bounded by how many seam pairs she
    actually appears in on both sides — not every pair examined regardless
    of her presence (same fix as ``_weeks_since_last_full_sunday``, same
    reasoning).
    """
    if name not in ever_rostered:
        return None
    checked = 0
    for later, earlier in zip(recent, recent[1:]):
        if earlier.week_start != later.week_start - datetime.timedelta(days=7):
            continue
        states = earlier.grid.get(name)
        later_states = later.grid.get(name)
        if states is None or later_states is None:
            continue  # she wasn't on the roster for this pair — doesn't count
        checked += 1
        if (
            not states[5].is_working
            and not states[6].is_working
            and not later_states[0].is_working
            and not later_states[1].is_working
        ):
            return checked
    return checked + 1


def cadence_facts_for(
    conn: store.Connection,
    department_id: int,
    nurses: list[Nurse],
    week_start: datetime.date,
) -> CadenceFacts:
    """The overdue-rotation facts for ``week_start``, derived from stored
    weeks strictly before it (design 2026-09-09-rotation-fairness-design.md
    §3-§4). Read-only view-time entry point for web.views._week_warnings —
    mirrors _prev_saturday_full_for's role for the H9 seam flag. ``nurses``
    comes from the caller's already-resolved team (the same list
    _week_warnings already has via its ResolvedUnit), so this needs no
    extra department lookup.
    """
    current = {n.name for n in nurses}
    floor_names = {n.name for n in nurses if n.rank != Rank.SRN}
    recent = store.load_recent_rosters_before(
        conn, department_id, week_start, _WEEKEND_OFF_WEEKS
    )
    ever_rostered = store.names_ever_rostered(conn, department_id)
    return _cadence_facts(floor_names, current, recent, ever_rostered)


@dataclass(frozen=True)
class NurseRotationSummary:
    """Structural Sunday/weekend-off fairness facts for one floor nurse, for
    the Team page (brainstormed 2026-09-10). A display feature, not part of
    the engine's spec-contract warnings (engine/warnings.py).

    Deliberately facts, not finished sentences: this module stays UI-language-
    agnostic, the same split ``web.i18n.infeasible_reason`` already uses for
    the engine's ``InfeasibleResult`` — ``web.i18n.rotation_summary_text``
    renders these into the reader's language (fixing a 2026-09-10 gap where
    this feature shipped English-only sentences built here).

    ``*_overdue_weeks``/``*_cycle_weeks`` are None when she's not overdue on
    that axis — the raw counts alone are the whole story, no badge
    manufactured to say so.
    """

    sunday_window_weeks: int
    sunday_fulls: int
    sunday_halves: int
    sunday_overdue_weeks: int | None
    sunday_cycle_weeks: int | None
    sunday_self_requested_misses: int
    weekend_count: int
    weekend_overdue_weeks: int | None
    weekend_cycle_weeks: int | None
    weekend_teed_up: bool


def rotation_summary_for(
    conn: store.Connection,
    department_id: int,
    nurses: list[Nurse],
    latest: store.StoredRoster | None,
) -> dict[str, NurseRotationSummary]:
    """The Team page's per-nurse fairness summary, as of the most recently
    generated week (``latest``). None when nothing has ever been generated —
    cold start, nothing to summarize yet.

    Unlike ``cadence_facts_for`` (used to re-derive a *specific* stored
    week's own warnings, so it reads history strictly before that week),
    this reads "as of right now": ``latest`` itself is folded into the
    lookback by treating the reference point as one week after it, so a
    nurse's most recent roster counts toward her totals and her overdue
    clock, rather than being held out as "the week not yet generated."
    """
    if latest is None:
        return {}
    floor = [n for n in nurses if n.rank != Rank.SRN]
    current = {n.name for n in floor}
    reference = latest.week_start + datetime.timedelta(days=7)
    recent = store.load_recent_rosters_before(
        conn, department_id, reference, _WEEKEND_OFF_WEEKS
    )
    ever_rostered = store.names_ever_rostered(conn, department_id)
    sunday_window = recent[:_SUNDAY_HISTORY_WEEKS]
    sunday_hist = _sunday_history_from(sunday_window, current)
    weekend_hist = _weekend_off_history_from(recent, current)
    cadence = _cadence_facts(current, current, recent, ever_rostered)

    summaries: dict[str, NurseRotationSummary] = {}
    for nurse in floor:
        name = nurse.name
        history = sunday_hist.get(name, SundayHistory(fulls=0, halves=0))
        sunday_overdue_weeks, sunday_cycle_weeks, sunday_misses = _sunday_overdue_facts(
            name, cadence, sunday_window
        )
        weekend_overdue_weeks, weekend_cycle_weeks, weekend_teed_up = (
            _weekend_overdue_facts(name, cadence, latest)
        )
        summaries[name] = NurseRotationSummary(
            sunday_window_weeks=_SUNDAY_HISTORY_WEEKS,
            sunday_fulls=history.fulls,
            sunday_halves=history.halves,
            sunday_overdue_weeks=sunday_overdue_weeks,
            sunday_cycle_weeks=sunday_cycle_weeks,
            sunday_self_requested_misses=sunday_misses,
            weekend_count=weekend_hist.get(name, 0),
            weekend_overdue_weeks=weekend_overdue_weeks,
            weekend_cycle_weeks=weekend_cycle_weeks,
            weekend_teed_up=weekend_teed_up,
        )
    return summaries


def _sunday_overdue_facts(
    name: str, cadence: CadenceFacts, sunday_window: list[store.StoredRoster]
) -> tuple[int | None, int | None, int]:
    """Her (weeks_since, cycle_weeks, self_requested_misses) on the Sunday
    axis. The first two are None when she's not overdue. ``misses`` only
    counts a cause when it's a direct fact read off her own grid cell — never
    a guess at coverage squeezes or other nurses' pins, which aren't reliably
    attributable (brainstormed 2026-09-10)."""
    cycle = cadence.sunday_cycle_weeks
    weeks_since = cadence.weeks_since_full_sunday.get(name)
    if cycle is None or weeks_since is None or weeks_since <= cycle * OVERDUE_MARGIN:
        return None, None, 0
    misses = sum(
        1
        for week in sunday_window
        if (schedule := week.grid.get(name)) is not None
        and schedule[0] in (ShiftState.REST_REQUESTED, ShiftState.LEAVE)
    )
    return weeks_since, cycle, misses


def _weekend_overdue_facts(
    name: str, cadence: CadenceFacts, latest: store.StoredRoster
) -> tuple[int | None, int | None, bool]:
    """Her (weeks_since, cycle_weeks, teed_up) on the weekend-off axis. The
    first two are None when she's not overdue. No cause is ever claimed here
    — unlike Sunday, a weekend-off is a 2-day block the solver places, so a
    pin elsewhere in the week could just as easily be a colleague's, not
    hers, and reliably telling those apart isn't a direct fact the way a
    same-day pin is (brainstormed 2026-09-10)."""
    cycle = cadence.weekend_off_cycle_weeks
    weeks_since = cadence.weeks_since_weekend_off.get(name)
    if cycle is None or weeks_since is None or weeks_since <= cycle * OVERDUE_MARGIN:
        return None, None, False
    schedule = latest.grid.get(name)
    teed_up = (
        schedule is not None
        and not schedule[5].is_working
        and not schedule[6].is_working
    )
    return weeks_since, cycle, teed_up


def _ensure_week_free(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> None:
    """Fail before solving if this department already has a roster for the week."""
    try:
        store.load_roster(conn, department_id, week_start)
    except KeyError:
        return  # no roster yet — good to proceed
    raise store.RosterExistsError(
        f"a roster for the week of {week_start.isoformat()} already exists "
        f"for department {department_id}"
    )


def _ensure_no_later_week(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> None:
    """Fail before solving if any stored week comes after this one (decision 013)."""
    later = [w for w in store.list_roster_weeks(conn, department_id) if w > week_start]
    if later:
        raise LaterWeekStoredError(
            latest_stored_week=max(later), requested_week=week_start
        )
