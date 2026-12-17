"""The application service: generate a week and remember it.

This is the verb layer between storage (:mod:`app.store`) and the engine. Its
one real job is closing the **week seam**: when you generate week N it derives
N's :class:`engine.WeekHistory` from the stored weeks before it — week N-1's
``ending_streak`` becomes N's ``carry_over``, so a nurse's consecutive-day count
carries across weeks instead of resetting at each Sunday. That seam — a 9-day
run appearing because weeks were built in isolation — is the problem this
product exists to prevent.

The service calls the engine but adds no scheduling logic of its own: rules
live in the engine, persistence lives in :mod:`app.store`.
"""

import datetime
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from app import store
from app.holidays import effective_holidays, week_holiday_indexes
from app.last_off import LastOff, seam_before, streak_on
from engine import (
    OVERDUE_MARGIN,
    DayOffRequest,
    DoublePayHistory,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    WeekHistory,
    solve_week,
)
from engine.double_pay import (
    behind_hours,
    premium_credit_hours,
    premium_days,
    surplus_hours,
)
from engine.weekend_off import completes_weekend_off

# The solver as this layer sees it. ``generate_week`` takes one as a parameter
# so the web app can bind its worker cap and the tests can replay a recorded
# answer (decision 016); the service owns the seam and the persistence, never
# the search.
SolveWeek = Callable[[RosterInput], RosterOutput | InfeasibleResult]

# S17 lookback: how many stored weeks feed the weekend-off rotation — at one
# weekend off per week a full cycle takes ~team-size weeks, so half a year
# covers any realistic ward (engine spec §1, "Weekend-off seam").
_WEEKEND_OFF_WEEKS = 26

# S16 lookback: a year of stored weeks, so a holiday worked in April still
# counts in July (spec §1 "Double-pay history", decision 042).
_DOUBLE_PAY_WEEKS = 52


class CarryOverGapError(Exception):
    """A roster was requested for a week not contiguous with the last stored one.

    Across a gap the stored streak is stale, and trusting it would re-open
    the over-6-day bug this product exists to close (H7, spec §10). Carries
    both week-starts so the caller can explain the gap and prompt for a fresh
    carry-over.
    """

    def __init__(
        self, last_stored_week: datetime.date, requested_week: datetime.date
    ) -> None:
        """Record both week-starts so the caller can name the gap and recover."""
        self.last_stored_week = last_stored_week
        self.requested_week = requested_week
        super().__init__(
            f"no contiguous prior week: last stored {last_stored_week.isoformat()}, "
            f"requested {requested_week.isoformat()} — fresh carry-over needed"
        )


class LaterWeekStoredError(Exception):
    """A roster was requested for a week that a later stored week already follows.

    Weeks are planned strictly forward (decision 013): changing an older week
    means deleting it and every week after it (:func:`delete_week_and_later`).
    Carries both week-starts so the caller can point at the week that can be
    planned.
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

    The team comes from storage and the history from the stored weeks before
    this one; the caller supplies this week's requests and leave. There is no
    coverage setting to pass (decision 026). ``solve`` is the solver to run,
    the real engine by default (decision 016).

    Returns the solver's result unchanged: a ``RosterOutput`` (persisted) or an
    ``InfeasibleResult`` (not persisted: there is no legal week to store).
    Raises ``KeyError`` for an unknown department, ``store.RosterExistsError``
    when the week is already stored (an approved week is never silently
    overwritten), and :class:`LaterWeekStoredError` when a later week is
    (decision 013).
    """
    department = store.load_department(conn, department_id)  # KeyError if unknown
    _ensure_week_free(conn, department_id, week_start)
    _ensure_no_later_week(conn, department_id, week_start)

    # The standing short-staffed declaration lives on the parent facility
    # (decision 027) and is passed through verbatim.
    facility = store.load_facility(conn, department.facility_id)

    recent = _recent_weeks_before(conn, department.id, week_start)
    # Only an immediately preceding week makes the seam valid (H7): across a
    # gap the stored streak is stale, so refuse rather than guess. The
    # view-time loader below simply finds no seam across a gap.
    if recent and recent[0].week_start != week_start - datetime.timedelta(days=7):
        raise CarryOverGapError(
            last_stored_week=recent[0].week_start, requested_week=week_start
        )
    holidays = _holidays_covering(conn, department, recent, week_start)
    roster_input = RosterInput(
        week_start=week_start,
        nurses=department.nurses,
        requests=requests or [],
        leave=leave or [],
        history=derive_week_history(
            department,
            week_start,
            recent,
            entered_streaks(conn, department.id, week_start),
            store.names_ever_rostered(conn, department.id),
            holidays,
        ),
        holidays=week_holiday_indexes(week_start, holidays),
        allow_short_staffed=facility.short_staffed,
    )

    result = solve(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(
            conn, department_id, result, _leave_kinds(week_start, roster_input.leave)
        )
    return result


def _leave_kinds(
    week_start: datetime.date, leave: list[LeaveEntry]
) -> dict[str, dict[int, LeaveType]]:
    """Which kind of leave each nurse is on, by day of this week (decision 039).

    The engine treats every kind alike and its grid says only "Leave", so the
    kind is read back off the entries it was given and stored beside the week.
    """
    kinds: dict[str, dict[int, LeaveType]] = {}
    for entry in leave:
        for day_index in range(7):
            day = week_start + datetime.timedelta(days=day_index)
            if entry.start <= day <= entry.end:
                kinds.setdefault(entry.nurse_name, {})[day_index] = entry.leave_type
    return kinds


@dataclass(frozen=True)
class CadenceFacts:
    """The self-calibrated overdue-rotation facts for one week (spec S17).

    Computed once by :func:`_cadence_facts` for both the week's history and
    the team page's rotation summary.
    """

    weekend_off_cycle_weeks: int | None
    weeks_since_weekend_off: dict[str, int]


def entered_streaks(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> dict[str, int]:
    """The onboarding carry-over for ``week_start``, worked out from each nurse's
    stored last-off answer (spec §6); a nurse with none keeps her legacy number."""
    return _streaks_on(
        store.load_carry_over_streaks(conn, department_id),
        store.load_last_off(conn, department_id),
        week_start,
    )


def _streaks_on(
    legacy_streaks: Mapping[str, int],
    last_off: Mapping[str, LastOff],
    week_start: datetime.date,
) -> dict[str, int]:
    """Combine legacy onboarding streaks with last-off answers at ``week_start``."""
    seam = seam_before(week_start)
    streaks = dict(legacy_streaks)
    for name, answer in last_off.items():
        streaks[name] = streak_on(answer, seam)
    return streaks


def week_history_for(
    conn: store.Connection,
    department: store.StoredDepartment,
    week_start: datetime.date,
    *,
    marks: Mapping[datetime.date, bool] | None = None,
) -> WeekHistory:
    """What the stored weeks before ``week_start`` contribute to it (spec §1).

    The one loader behind both generation and view time, so a stored week's
    warnings can never disagree with what generation computed. Read-only and
    tolerant: across a gap in the stored weeks the seam facts are simply
    unknown (empty), while the rotation facts still read what is there.
    """
    return week_histories_for(conn, department, [week_start], marks=marks)[week_start]


def week_histories_for(
    conn: store.Connection,
    department: store.StoredDepartment,
    week_starts: Sequence[datetime.date],
    *,
    known_weeks: Sequence[store.StoredRoster] = (),
    marks: Mapping[datetime.date, bool] | None = None,
) -> dict[datetime.date, WeekHistory]:
    """Derive :class:`WeekHistory` for several weeks in one database pass.

    Loads the lookback before the oldest target week, the onboarding answers,
    the ever-rostered set, and the facility's holiday marks once, then runs
    :func:`derive_week_history` per week in memory. ``known_weeks`` lets a
    caller (like the month view) reuse stored weeks it already loaded across
    the target span without fetching them again.
    """
    if not week_starts:
        return {}
    targets = sorted(set(week_starts))
    lookback = max(_WEEKEND_OFF_WEEKS, _DOUBLE_PAY_WEEKS)
    before_oldest = store.load_recent_rosters_before(
        conn, department.id, targets[0], lookback
    )
    pool_by_start: dict[datetime.date, store.StoredRoster] = {
        week.week_start: week for week in before_oldest
    }
    if known_weeks:
        for week in known_weeks:
            pool_by_start.setdefault(week.week_start, week)
    elif len(targets) > 1:
        between = store.load_rosters_between(
            conn, department.id, targets[0], targets[-1] - datetime.timedelta(days=1)
        )
        for week in between:
            pool_by_start.setdefault(week.week_start, week)

    pool = sorted(pool_by_start.values(), key=lambda w: w.week_start, reverse=True)
    legacy_streaks = store.load_carry_over_streaks(conn, department.id)
    last_off = store.load_last_off(conn, department.id)
    ever_rostered = store.names_ever_rostered(conn, department.id)
    holiday_marks = (
        marks
        if marks is not None
        else store.load_holiday_marks(conn, department.facility_id)
    )
    oldest_start = min([targets[0]] + [w.week_start for w in pool])
    holidays = effective_holidays(
        oldest_start, targets[-1] + datetime.timedelta(days=6), holiday_marks
    )

    return {
        ws: derive_week_history(
            department,
            ws,
            [w for w in pool if w.week_start < ws][:lookback],
            _streaks_on(legacy_streaks, last_off, ws),
            ever_rostered,
            holidays,
        )
        for ws in targets
    }


def week_holidays(
    conn: store.Connection,
    department: store.StoredDepartment,
    week_start: datetime.date,
    *,
    marks: Mapping[datetime.date, bool] | None = None,
) -> frozenset[int]:
    """Day indexes (0 = Sunday) of the week's public holidays (decision 042)."""
    holidays = _holidays_covering(conn, department, [], week_start, marks=marks)
    return week_holiday_indexes(week_start, holidays)


def _holidays_covering(
    conn: store.Connection,
    department: store.StoredDepartment,
    recent: list[store.StoredRoster],
    week_start: datetime.date,
    *,
    marks: Mapping[datetime.date, bool] | None = None,
) -> frozenset[datetime.date]:
    """The facility's public holidays from the oldest of ``recent`` to the end
    of ``week_start``'s week: the calendar after the in-charge's marks."""
    start = min([week_start] + [week.week_start for week in recent])
    holiday_marks = (
        marks
        if marks is not None
        else store.load_holiday_marks(conn, department.facility_id)
    )
    return effective_holidays(
        start, week_start + datetime.timedelta(days=6), holiday_marks
    )


def _recent_weeks_before(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> list[store.StoredRoster]:
    """The stored weeks before ``week_start``, newest first, over the longest
    lookback any history fact needs; the shorter ones slice it."""
    return store.load_recent_rosters_before(
        conn, department_id, week_start, max(_WEEKEND_OFF_WEEKS, _DOUBLE_PAY_WEEKS)
    )


def derive_week_history(
    department: store.StoredDepartment,
    week_start: datetime.date,
    recent: list[store.StoredRoster],
    entered_streaks: dict[str, int],
    ever_rostered: set[str],
    holidays: frozenset[datetime.date] = frozenset(),
) -> WeekHistory:
    """Derive a week's :class:`WeekHistory` from the stored weeks before it.

    Pure: ``recent`` is newest-first, ``entered_streaks`` the onboarding
    answers, ``ever_rostered`` every name any stored week holds.

    The seam facts (H7 carry-over, H9's Saturday 7-7 flag, S17's teed-up flag)
    come from the immediately preceding week only: a legal run is at most 6
    days. With no stored week the onboarding streaks stand in (spec §10); the
    two flags are not collected, so unknown reads as "no". A nurse no stored
    week has ever held also reads her onboarding answer, and a nurse the prior
    week covers never does (decision 008). The rotation facts (S16, S17, the
    cadence facts) read the whole lookback and tolerate gaps. With no stored
    week before it the week is a handover (decision 040).

    Nurses no longer on the team are dropped throughout, matched on the row
    id rather than the name (decision 020). Zero or false entries are dropped
    too: an absent name already means zero / not set.
    """
    current = {n.name for n in department.nurses}
    recent = [week.for_members(department.active_ids) for week in recent]
    prior = recent[0] if recent else None
    seam_week = week_start - datetime.timedelta(days=7)
    contiguous = prior is not None and prior.week_start == seam_week

    if prior is None:
        carry_over = {
            name: s for name, s in entered_streaks.items() if name in current and s
        }
    elif contiguous:
        carry_over = {
            name: streak
            for name, streak in prior.ending_streak.items()
            if name in current
        }
        for name in (current - ever_rostered) - carry_over.keys():
            if entered_streaks.get(name):
                carry_over[name] = entered_streaks[name]
    else:
        carry_over = {}  # a gap: the stored streak is stale, so nothing is known

    seam_grid = prior.grid if prior is not None and contiguous else {}
    # Only True entries are passed; an absent name already means False (H9).
    prev_saturday_full = {
        name: True
        for name, states in seam_grid.items()
        if name in current and states[-1] == ShiftState.FULL
    }
    # S17's teed-up flag: who ended the prior week with BOTH Fri and Sat off,
    # off for any reason (engine rest, D(r), leave).
    prev_weekend_rest = {
        name: True
        for name, states in seam_grid.items()
        if name in current and not states[5].is_working and not states[6].is_working
    }
    floor_names = {n.name for n in department.nurses if n.rank != Rank.SRN}
    weekend_window = recent[:_WEEKEND_OFF_WEEKS]
    cadence = _cadence_facts(floor_names, weekend_window, ever_rostered)
    return WeekHistory(
        carry_over=carry_over,
        prev_saturday_full=prev_saturday_full,
        double_pay_history=_double_pay_history_from(
            recent[:_DOUBLE_PAY_WEEKS], floor_names, holidays
        ),
        prev_weekend_rest=prev_weekend_rest,
        weekend_off_history=_weekend_off_history_from(weekend_window, current),
        weekend_off_cycle_weeks=cadence.weekend_off_cycle_weeks,
        weeks_since_weekend_off=cadence.weeks_since_weekend_off,
        handover=prior is None,
    )


def _double_pay_history_from(
    recent: list[store.StoredRoster],
    floor: set[str],
    holidays: frozenset[datetime.date],
) -> dict[str, DoublePayHistory]:
    """Each floor nurse's double-pay hours and weeks on the team (spec S16).

    A premium day is a Sunday or a holiday, judged by today's calendar and
    marks, so a day marked late still counts. Each counts what
    ``premium_credit_hours`` says: leave or D(r) there is taken, the tool's
    rest day is missed. A nurse in no week has no record.
    """
    hours: dict[str, int] = {}
    weeks: dict[str, int] = {}
    for week in recent:
        premium = premium_days(week_holiday_indexes(week.week_start, holidays))
        for name, states in week.grid.items():
            if name not in floor:
                continue
            weeks[name] = weeks.get(name, 0) + 1
            hours[name] = hours.get(name, 0) + sum(
                premium_credit_hours(states[day]) for day in premium
            )
    return {
        name: DoublePayHistory(hours=hours[name], weeks=weeks[name]) for name in weeks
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
            if completes_weekend_off(states, later.grid[name]):
                counts[name] = counts.get(name, 0) + 1
    return counts


def _cadence_facts(
    floor_names: set[str],
    recent: list[store.StoredRoster],
    ever_rostered: set[str],
) -> CadenceFacts:
    """The cadence facts shared by the week's history and the team page."""
    avg_weekend = _avg_weekend_off_completions_per_week(recent, floor_names)
    return CadenceFacts(
        weekend_off_cycle_weeks=_expected_cycle_weeks(len(floor_names), avg_weekend),
        weeks_since_weekend_off={
            name: weeks
            for name in floor_names
            if (weeks := _weeks_since_last_weekend_off(name, recent, ever_rostered))
            is not None
        },
    )


def _expected_cycle_weeks(
    floor_nurse_count: int, avg_per_week: float | None
) -> int | None:
    """Weeks for every floor nurse to get one turn at this team's observed rate.

    Self-calibrated, never configured (spec S16/S17). None when there is no
    observed rate to derive from: cold start, or a rate of exactly zero.
    """
    if not avg_per_week:
        return None
    return math.ceil(floor_nurse_count / avg_per_week)


def _avg_weekend_off_completions_per_week(
    recent: list[store.StoredRoster], current: set[str]
) -> float | None:
    """Mean completed weekend-offs per week over the seam pairs; None with no pair."""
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
        and completes_weekend_off(states, later.grid[name])
    )
    return total / len(pairs)


def _weeks_since_last_weekend_off(
    name: str,
    recent: list[store.StoredRoster],
    ever_rostered: set[str],
) -> int | None:
    """Weeks since ``name``'s last completed weekend off; None when never rostered.

    Scans the same seam pairs as ``_weekend_off_history_from``, newest first.
    With no completion in the window the answer is a lower bound: one more
    than the pairs she appears in on both sides, never the raw window length,
    which would overstate a recent transfer-in's tenure.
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
        if completes_weekend_off(states, later_states):
            return checked
    return checked + 1


@dataclass(frozen=True)
class NurseRotationSummary:
    """Double-pay and weekend-off fairness facts for one floor nurse, for the Team page.

    A display feature, not one of the engine's warnings. Facts, not finished
    sentences: ``web.i18n.rotation_summary_text`` renders them in the
    reader's language (decision 010). ``double_pay_behind_hours`` is None
    unless she is a full shift or more behind (S16); ``weekend_*`` are None
    when she is not overdue on that axis.
    """

    double_pay_weeks: int  # stored weeks she appears in, within the window
    double_pay_hours: int
    double_pay_behind_hours: int | None
    weekend_count: int
    weekend_overdue_weeks: int | None
    weekend_cycle_weeks: int | None
    weekend_teed_up: bool


def rotation_summary_for(
    conn: store.Connection,
    department: store.StoredDepartment,
    latest: store.StoredRoster | None,
) -> dict[str, NurseRotationSummary]:
    """The Team page's per-nurse fairness summary as of ``latest``; empty at cold start.

    Unlike ``week_history_for``, which reads strictly before a given week,
    this reads "as of now": the reference point is one week after ``latest``,
    so the most recent roster counts toward each nurse's totals and clock.
    """
    if latest is None:
        return {}
    floor = [n for n in department.nurses if n.rank != Rank.SRN]
    current = {n.name for n in floor}
    reference = latest.week_start + datetime.timedelta(days=7)
    recent = [
        week.for_members(department.active_ids)
        for week in store.load_recent_rosters_before(
            conn, department.id, reference, _DOUBLE_PAY_WEEKS
        )
    ]
    ever_rostered = store.names_ever_rostered(conn, department.id)
    weekend_window = recent[:_WEEKEND_OFF_WEEKS]
    weekend_hist = _weekend_off_history_from(weekend_window, current)
    cadence = _cadence_facts(current, weekend_window, ever_rostered)
    holidays = _holidays_covering(conn, department, recent, latest.week_start)
    double_pay = _double_pay_history_from(recent, current, holidays)
    surplus = surplus_hours(double_pay, sorted(current))

    summaries: dict[str, NurseRotationSummary] = {}
    for nurse in floor:
        name = nurse.name
        record = double_pay.get(name)
        behind = behind_hours(surplus[name])
        weekend_overdue_weeks, weekend_cycle_weeks, weekend_teed_up = (
            _weekend_overdue_facts(name, cadence, latest)
        )
        summaries[name] = NurseRotationSummary(
            double_pay_weeks=record.weeks if record else 0,
            double_pay_hours=record.hours if record else 0,
            double_pay_behind_hours=behind,
            weekend_count=weekend_hist.get(name, 0),
            weekend_overdue_weeks=weekend_overdue_weeks,
            weekend_cycle_weeks=weekend_cycle_weeks,
            weekend_teed_up=weekend_teed_up,
        )
    return summaries


def _weekend_overdue_facts(
    name: str, cadence: CadenceFacts, latest: store.StoredRoster
) -> tuple[int | None, int | None, bool]:
    """Her (weeks_since, cycle_weeks, teed_up) on the weekend-off axis.

    The first two are None when she is not overdue. No cause is claimed: a
    weekend off is a block the solver places, so a pin elsewhere in the week
    is not attributable the way a same-day Sunday pin is.
    """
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
