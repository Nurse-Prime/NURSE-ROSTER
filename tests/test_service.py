"""Tests for app.service.generate_week (A3).

The wiring (what carry_over the engine receives, what gets persisted) is proven
with a stubbed engine so the assertions are exact and fast; one end-to-end test
then runs the *real* engine across two weeks to prove the seam holds in
practice. Truncated-per-test local Postgres throughout (conftest).
"""

import datetime
import uuid

import pytest

from app import cli, service, store
from app.last_off import LastOff
from engine.model import (
    DayOffRequest,
    DoublePayHistory,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from tests.conftest import OWNER

_SUN = datetime.date(2026, 5, 31)  # a Sunday (matches conftest.TEST_WEEK_START)
_DAY = datetime.timedelta(days=1)


def _week(n: int) -> datetime.date:
    """The Sunday n weeks after the baseline."""
    return _SUN + datetime.timedelta(days=7 * n)


def _output(week_start: datetime.date, ending: dict[str, int]) -> RosterOutput:
    """A canned RosterOutput for the nurses named in `ending`."""
    return RosterOutput(
        week_start=week_start,
        grid={n: [ShiftState.FULL] * 5 + [ShiftState.REST] * 2 for n in ending},
        weekly_hours={n: 55 for n in ending},
        ending_streak=ending,
        coverage=[],
        warnings=[],
    )


def _save_unit(
    conn: store.Connection,
    owner: uuid.UUID,
    name: str,
    nurses: list[Nurse],
) -> int:
    """Create a combined facility and return its department id (the roster unit)."""
    _facility_id, department_id = store.save_combined_facility(
        conn, owner, name, nurses
    )
    return department_id


@pytest.fixture
def solo_facility(conn: store.Connection) -> int:
    """A facility with a single nurse 'A'; returns its id."""
    return _save_unit(conn, OWNER, "F", [Nurse("A", Rank.RN)])


def test_cold_start_passes_empty_carry_over(
    conn: store.Connection, solo_facility: int
) -> None:
    """With no prior week, the engine is handed an empty carry_over."""
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    service.generate_week(conn, solo_facility, _week(0), solve=fake_solve)

    assert seen["ri"].history.carry_over == {}


def test_cold_start_uses_onboarding_carry_over(
    conn: store.Connection, solo_facility: int
) -> None:
    """With no prior week, the carry-over entered at onboarding feeds the solve."""
    store.set_carry_over_streaks(conn, solo_facility, {"A": 4})
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 5})

    service.generate_week(conn, solo_facility, _week(0), solve=fake_solve)

    assert seen["ri"].history.carry_over == {"A": 4}


def test_the_first_roster_is_a_handover(
    conn: store.Connection, solo_facility: int
) -> None:
    """No stored week before it: the unit's first roster (decision 040)."""
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    service.generate_week(conn, solo_facility, _week(0), solve=fake_solve)

    assert seen["ri"].history.handover is True


def test_the_second_roster_is_not_a_handover(
    conn: store.Connection, solo_facility: int
) -> None:
    """Once a week is stored every streak is the tool's own: H7 is absolute."""
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 6}))
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert seen["ri"].history.handover is False
    assert seen["ri"].history.carry_over == {"A": 6}


def test_the_stored_first_week_is_still_viewed_as_a_handover(
    conn: store.Connection, solo_facility: int
) -> None:
    """View time re-derives the same fact, so the sheet keeps its warnings."""
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 1}))
    department = store.load_department(conn, solo_facility)

    assert service.week_history_for(conn, department, _week(0)).handover is True
    assert service.week_history_for(conn, department, _week(1)).handover is False


def test_prior_week_supersedes_onboarding_carry_over(
    conn: store.Connection, solo_facility: int
) -> None:
    """Once a week is stored, its ending streak wins over the onboarding value —
    the onboarding number only ever seeds week one (spec §10)."""
    store.set_carry_over_streaks(conn, solo_facility, {"A": 4})
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 2}))
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert seen["ri"].history.carry_over == {
        "A": 2
    }  # the stored week, not the onboarding 4


@pytest.mark.real_solver
def test_onboarding_streak_forces_rest_in_first_week(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """The cold-start guarantee BINDS through the real engine: a 6-day onboarding
    streak makes the engine rest that nurse on the very first week's Sunday (H7).

    This is the seam the product exists to close — a nurse already mid-run when the
    facility adopts the tool must not be scheduled a 7th day in week one.
    """
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    store.set_carry_over_streaks(conn, facility_id, {"EN_1": 6})

    week0 = service.generate_week(conn, facility_id, _week(0))

    assert isinstance(week0, RosterOutput)
    # carry_over=6 leaves no legal working day on Sunday — H7 must force her to rest.
    assert not week0.grid["EN_1"][0].is_working


def test_uses_prior_week_ending_streak_as_carry_over(
    conn: store.Connection, solo_facility: int
) -> None:
    """Generating week N feeds week N-1's ending_streak in as carry_over."""
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 3}))
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 5})

    service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert seen["ri"].history.carry_over == {"A": 3}
    # and the new week's result was persisted with its own ending streak
    assert store.load_roster(conn, solo_facility, _week(1)).ending_streak == {"A": 5}


def test_carry_over_drops_departed_nurses(
    conn: store.Connection, solo_facility: int
) -> None:
    """A streak for a nurse no longer on the team is dropped, not passed on."""
    # Prior week recorded a streak for 'A' and for 'Gone', who has since left.
    store.add_nurse(conn, solo_facility, Nurse("Gone", Rank.EN))
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 2, "Gone": 6}))
    store.remove_nurse(conn, solo_facility, "Gone")
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert seen["ri"].history.carry_over == {"A": 2}  # 'Gone' filtered out


def test_successful_roster_is_persisted(
    conn: store.Connection, solo_facility: int
) -> None:
    """A RosterOutput is stored so the next week can read it back."""
    service.generate_week(
        conn, solo_facility, _week(0), solve=lambda ri: _output(ri.week_start, {"A": 4})
    )

    assert store.load_roster(conn, solo_facility, _week(0)).ending_streak == {"A": 4}


def test_infeasible_is_returned_but_not_persisted(
    conn: store.Connection, solo_facility: int
) -> None:
    """An infeasible week is handed back, but nothing is stored for it."""
    infeasible = InfeasibleResult(
        reason="too few RNs", failing_constraint="H3", failing_day=None
    )

    result = service.generate_week(
        conn, solo_facility, _week(0), solve=lambda ri: infeasible
    )

    assert result is infeasible
    with pytest.raises(KeyError):
        store.load_roster(conn, solo_facility, _week(0))


def test_unknown_facility_raises(conn: store.Connection) -> None:
    """Generating for a facility that does not exist fails clearly."""
    with pytest.raises(KeyError):
        service.generate_week(conn, 999, _week(0))


def test_existing_week_rejected_before_solving(
    conn: store.Connection, solo_facility: int
) -> None:
    """A week that already has a roster is refused, without re-running the solver."""
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 1}))
    calls: list[RosterInput] = []

    def fake_solve(ri: RosterInput) -> RosterOutput:
        calls.append(ri)
        return _output(ri.week_start, {"A": 1})

    with pytest.raises(ValueError, match="already exists"):
        service.generate_week(conn, solo_facility, _week(0), solve=fake_solve)
    assert calls == []  # failed fast, before the solver ran


@pytest.mark.real_solver
def test_end_to_end_two_weeks_real_engine(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """The real engine generates two consecutive legal weeks, seam intact."""
    # base_nurses is 7 floor nurses (conftest, sized for hard H10's fixed
    # 42-presence demand) — enough headroom that week 0's ending can never
    # legitimately corner week 1; the seam mechanics are what's under test.
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)

    week0 = service.generate_week(conn, facility_id, _week(0))
    week1 = service.generate_week(conn, facility_id, _week(1))

    assert isinstance(week0, RosterOutput)
    assert isinstance(week1, RosterOutput)
    # Week 1's seam loader sees week 0 as the immediately prior stored week,
    # and reads back exactly the ending streaks week 0 produced.
    prior = store.load_latest_roster_before(conn, facility_id, _week(1))
    assert prior is not None
    assert prior.week_start == _week(0)
    assert prior.ending_streak == week0.ending_streak


@pytest.mark.real_solver
def test_removed_nurse_drops_out_of_next_week(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """Removing a nurse after week N leaves them out of N+1, seam still holding.

    This exercises the assumption the service was already built around
    (`_carry_over_from_prior` drops departed nurses) now that a nurse can
    actually be removed (B2): the next week generates legally without them, while
    the stored earlier week still records them.
    """
    # An extra nurse beyond base_nurses so the point under test is the
    # *removal/seam*, not coverage stress: the service now always solves at
    # the fixed statutory floor (3, 2026-07-14 ruling — there is no more
    # per-department floor override to lean on), and base_nurses' 7 floor
    # nurses would drop to exactly 6 after removal — hard H10's 42-presence
    # supply at floor 3, zero slack, where feasibility would hinge on which
    # week-0 ending the solver happened to pick. The 8th nurse keeps the
    # removal week comfortable (7 remaining nurses, 7 presences of slack).
    nurses = [*base_nurses, Nurse(name="EN_5", rank=Rank.EN)]
    facility_id = _save_unit(conn, OWNER, "Aranos", nurses)
    week0 = service.generate_week(conn, facility_id, _week(0))
    assert isinstance(week0, RosterOutput)

    store.remove_nurse(conn, facility_id, "EN_3")
    week1 = service.generate_week(conn, facility_id, _week(1))

    assert isinstance(week1, RosterOutput)
    assert "EN_3" not in week1.grid  # gone from the new week
    assert "EN_3" in week0.grid  # but still in the historical week


@pytest.mark.real_solver
def test_carry_over_streak_forces_rest_in_next_generated_week(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """The seam BINDS end to end, not just round-trips: a stored 6-day streak makes
    the real engine rest that nurse on the next week's Sunday (H7), through
    store -> service -> engine.

    Other tests prove the streak data round-trips; this proves the engine actually
    *honours* the carried streak — the product's core guarantee.
    """
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    # Store week 0 with EN_1 ending on a full 6-day run (everyone else rested).
    ending = {n.name: (6 if n.name == "EN_1" else 0) for n in base_nurses}
    store.save_roster(conn, facility_id, _output(_week(0), ending))

    week1 = service.generate_week(conn, facility_id, _week(1))

    assert isinstance(week1, RosterOutput)
    # carry_over=6 leaves no legal working day on Sunday — H7 must force her to rest.
    assert not week1.grid["EN_1"][0].is_working


@pytest.mark.real_solver
def test_rename_preserves_the_carry_over_seam(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """Renaming a nurse between weeks must NOT reset her carry-over (review #3).

    Before rename_nurse existed, a typo fix (remove + re-add under a new name) made
    the engine see a fresh 0 streak — free to schedule 6 more days on top of a real
    run, the >6-day bug this product prevents. With rename migrating stored rosters,
    the streak follows the new name.
    """
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    ending = {n.name: (6 if n.name == "EN_1" else 0) for n in base_nurses}
    store.save_roster(conn, facility_id, _output(_week(0), ending))

    store.rename_nurse(conn, facility_id, "EN_1", "EN_1 Renamed")
    week1 = service.generate_week(conn, facility_id, _week(1))

    assert isinstance(week1, RosterOutput)
    assert "EN_1 Renamed" in week1.grid and "EN_1" not in week1.grid
    # The 6-day streak followed her: H7 still forces a Sunday rest under the new name.
    assert not week1.grid["EN_1 Renamed"][0].is_working


def test_gap_week_must_not_silently_reuse_a_stale_streak(
    conn: store.Connection, solo_facility: int
) -> None:
    """A non-contiguous gap must NOT be treated as a clean week seam (seam-gap bug).

    Store week 0 with nurse 'A' on a 6-day run, then generate week *2* — week 1 was
    never generated by the tool (the in-charge did it on paper, or simply skipped).
    Week 0's ending streak is now two weeks stale. Trusting it as if it were the
    immediately prior week is wrong in BOTH directions; the dangerous one is
    intermittent use, where the stored streak understates reality and the engine is
    then free to schedule days on top of a run it cannot see — the very >6-day bug
    this product exists to prevent.

    The service refuses to silently reuse a streak across a gap: it raises
    CarryOverGapError so the caller can collect a fresh carry-over (spec §10),
    and it never reaches the solver with stale data.
    """
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 6}))
    calls: list[RosterInput] = []

    def fake_solve(ri: RosterInput) -> RosterOutput:
        calls.append(ri)
        return _output(ri.week_start, {"A": 1})

    with pytest.raises(service.CarryOverGapError) as excinfo:
        service.generate_week(
            conn, solo_facility, _week(2), solve=fake_solve
        )  # GAP: week 1 skipped

    # Failed fast, before the solver ran — no roster built on a stale streak.
    assert calls == []
    assert excinfo.value.last_stored_week == _week(0)
    assert excinfo.value.requested_week == _week(2)


# --- deleting a week and redoing it (delete-week feature) --------------------


@pytest.mark.real_solver
def test_deleted_only_week_falls_back_to_team_setup_carry_over(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """Redoing the FIRST week reuses the last-6-days data from team setup.

    The cold-start streaks entered when the team was added are stored on the
    nurse rows and never consumed: generate, delete, regenerate must all read
    the same carry-over — the engine resting the streak-6 nurse on Sunday
    proves the value actually reached it both times.
    """
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    store.set_carry_over_streaks(conn, facility_id, {"EN_1": 6})

    first = service.generate_week(conn, facility_id, _week(0))
    assert isinstance(first, RosterOutput)
    assert not first.grid["EN_1"][0].is_working  # cold streak 6 → Sunday rest

    service.delete_week_and_later(conn, facility_id, _week(0))

    redo = service.generate_week(conn, facility_id, _week(0))
    assert isinstance(redo, RosterOutput)  # no RosterExistsError — slot is free
    assert not redo.grid["EN_1"][0].is_working  # same team-setup carry-over


def test_a_week_with_a_later_stored_week_is_refused(
    conn: store.Connection, solo_facility: int
) -> None:
    """Weeks are planned strictly forward (decision 013).

    Week 2 was planned against week 1's ending. Re-creating week 1 after it was
    removed (here with raw SQL: weeks deleted this way before the rule shipped
    may still sit in production)
    would leave week 2 planned against a past that no longer exists — a nurse
    could then run past 6 days across that seam with nothing to catch it.
    """
    for n in range(3):
        store.save_roster(conn, solo_facility, _output(_week(n), {"A": 1}))
    conn.execute(
        "DELETE FROM roster WHERE department_id = %s AND week_start = %s",
        (solo_facility, _week(1)),
    )
    calls: list[RosterInput] = []

    def fake_solve(ri: RosterInput) -> RosterOutput:
        calls.append(ri)
        return _output(ri.week_start, {"A": 1})

    with pytest.raises(service.LaterWeekStoredError) as excinfo:
        service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert calls == []  # refused before the solver ran
    assert excinfo.value.latest_stored_week == _week(2)
    assert excinfo.value.requested_week == _week(1)
    assert store.list_roster_weeks(conn, solo_facility) == [_week(2), _week(0)]


def test_a_week_before_the_first_stored_week_is_refused(
    conn: store.Connection, solo_facility: int
) -> None:
    """Planning backwards from the first week is the same hazard: the stored
    first week was planned from the onboarding answers, not from this one."""
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 1}))

    with pytest.raises(service.LaterWeekStoredError) as excinfo:
        service.generate_week(conn, solo_facility, _week(-1))

    assert excinfo.value.latest_stored_week == _week(0)


def test_deleting_a_week_deletes_every_later_week_too(
    conn: store.Connection, solo_facility: int
) -> None:
    for n in range(4):
        store.save_roster(conn, solo_facility, _output(_week(n), {"A": 1}))

    assert service.weeks_deleted_with(conn, solo_facility, _week(1)) == [
        _week(1),
        _week(2),
        _week(3),
    ]
    deleted = service.delete_week_and_later(conn, solo_facility, _week(1))

    assert deleted == [_week(1), _week(2), _week(3)]
    assert store.list_roster_weeks(conn, solo_facility) == [_week(0)]


def test_deleting_the_latest_week_deletes_only_that_week(
    conn: store.Connection, solo_facility: int
) -> None:
    for n in range(2):
        store.save_roster(conn, solo_facility, _output(_week(n), {"A": 1}))

    assert service.delete_week_and_later(conn, solo_facility, _week(1)) == [_week(1)]
    assert store.list_roster_weeks(conn, solo_facility) == [_week(0)]


def _longest_run(carry_in: int, weeks: list[list[ShiftState]]) -> int:
    """The longest run of consecutive working days, counting the carried streak."""
    run = longest = carry_in
    for day in (state for week in weeks for state in week):
        run = run + 1 if day.is_working else 0
        longest = max(longest, run)
    return longest


@pytest.mark.real_solver
def test_redoing_an_older_week_keeps_the_seam_legal_end_to_end(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """The real engine, through store → service: three stored weeks, redo the
    middle one with new leave, plan forward again — no nurse ever works more
    than 6 days in a row across either seam (spec H7).

    The three starting weeks are stored directly (the two later ones are
    deleted unread), so only the two weeks under test are solved. Week 0 ends
    EN_2 on a 5-day streak, which puts real pressure on the first seam.
    """
    facility_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    ending = {n.name: 5 if n.name == "EN_2" else 1 for n in base_nurses}
    for n in range(3):
        store.save_roster(conn, facility_id, _output(_week(n), ending))

    service.delete_week_and_later(conn, facility_id, _week(1))
    assert store.list_roster_weeks(conn, facility_id) == [_week(0)]

    # Sun–Mon, not mid-week: two leave days after a carried streak can trip the
    # H10-vs-H7 refusal still awaiting a ruling (review 2026-09-30, ruling #1),
    # which is not what this test is about.
    leave = [LeaveEntry("EN_1", _week(1), _week(1) + _DAY, LeaveType.SICK)]
    week1 = service.generate_week(conn, facility_id, _week(1), leave=leave)
    week2 = service.generate_week(conn, facility_id, _week(2))
    assert isinstance(week1, RosterOutput) and isinstance(week2, RosterOutput)

    week0 = store.load_roster(conn, facility_id, _week(0))
    for nurse in base_nurses:
        if nurse.rank == Rank.SRN:
            continue
        run = _longest_run(
            week0.ending_streak.get(nurse.name, 0),
            [week1.grid[nurse.name], week2.grid[nurse.name]],
        )
        assert run <= 6, f"{nurse.name} works {run} days in a row"


# ---------------------------------------------------------------------------
# S16 Sunday history (spec §1: derived from the last 4 stored weeks)
# ---------------------------------------------------------------------------


def _output_with_sundays(
    week_start: datetime.date, sundays: dict[str, ShiftState]
) -> RosterOutput:
    """A canned RosterOutput where each nurse's Sunday cell is chosen exactly."""
    return RosterOutput(
        week_start=week_start,
        grid={
            n: [state] + [ShiftState.PM] * 4 + [ShiftState.REST] * 2
            for n, state in sundays.items()
        },
        weekly_hours={n: 40 for n in sundays},
        ending_streak=dict.fromkeys(sundays, 0),
        coverage=[],
        warnings=[],
    )


@pytest.fixture
def trio_facility(conn: store.Connection) -> int:
    """A facility with nurses A/B/C; returns its id."""
    nurses = [Nurse("A", Rank.RN), Nurse("B", Rank.EN), Nurse("C", Rank.EN)]
    return _save_unit(conn, OWNER, "F", nurses)


# ---------------------------------------------------------------------------
# Double-pay history (spec S16, decision 042)
# ---------------------------------------------------------------------------

_F, _H, _L = ShiftState.FULL, ShiftState.PM, ShiftState.LEAVE
_REST = ShiftState.REST
_MAY_WEEK = datetime.date(2026, 5, 24)  # holidays Mon 25 (Africa Day), Thu 28


def _store_may_week(conn: store.Connection, department_id: int) -> None:
    """The week before _week(0): A works Sunday 7-7 and both holidays as
    halves, B only the Thursday holiday, C is on leave Sun+Mon and rests Thu."""
    store.save_roster(
        conn,
        department_id,
        _output_with_grid(
            _MAY_WEEK,
            {
                "A": [_F, _H, _REST, _REST, _H, _REST, _REST],
                "B": [_REST, _REST, _H, _H, _H, _H, _H],
                "C": [_L, _L, _H, _H, _REST, _H, _H],
            },
        ),
    )


def test_double_pay_history_counts_sundays_and_holidays(
    conn: store.Connection, trio_facility: int
) -> None:
    _store_may_week(conn, trio_facility)
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 0, "B": 0, "C": 0})

    service.generate_week(conn, trio_facility, _week(0), solve=fake_solve)

    history = seen["ri"].history.double_pay_history
    assert history["A"] == DoublePayHistory(hours=23, weeks=1)  # 11 + 6 + 6
    assert history["B"] == DoublePayHistory(hours=6, weeks=1)


def test_premium_days_taken_off_count_as_taken_routine_rest_as_missed(
    conn: store.Connection, trio_facility: int
) -> None:
    """Primus 2026-12-16: leave or D(r) on a Sunday/holiday credits a half
    shift (6h); the tool's own rest day (D) there earns nothing — she is owed."""
    _store_may_week(conn, trio_facility)
    department = store.load_department(conn, trio_facility)
    history = service.week_history_for(conn, department, _week(0))
    # C: leave on Sunday and the Monday holiday, routine rest on Thursday's.
    assert history.double_pay_history["C"] == DoublePayHistory(hours=12, weeks=1)
    # B: routine rest on Sunday and Monday, a half on Thursday.
    assert history.double_pay_history["B"] == DoublePayHistory(hours=6, weeks=1)


def test_a_requested_day_off_on_a_sunday_counts_as_taken(
    conn: store.Connection, trio_facility: int
) -> None:
    asked = ShiftState.REST_REQUESTED
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(-2),  # 17–23 May 2026: no public holiday, only Sunday counts
            {
                "A": [asked, _H, _H, _H, _F, _F, _REST],
                "B": [_REST, _H, _H, _H, _F, _F, _REST],
                "C": [_F, _H, _H, _H, _F, _REST, _REST],
            },
        ),
    )
    department = store.load_department(conn, trio_facility)
    history = service.week_history_for(conn, department, _week(0))
    assert history.double_pay_history["A"] == DoublePayHistory(hours=6, weeks=1)
    assert history.double_pay_history["B"] == DoublePayHistory(hours=0, weeks=1)


def test_unmarking_a_holiday_rederives_history_not_grids(
    conn: store.Connection, trio_facility: int
) -> None:
    _store_may_week(conn, trio_facility)
    department = store.load_department(conn, trio_facility)
    before = store.load_roster(conn, trio_facility, _MAY_WEEK).grid

    store.set_holiday_mark(
        conn, department.facility_id, datetime.date(2026, 5, 25), False
    )
    history = service.week_history_for(conn, department, _week(0))

    assert history.double_pay_history["A"] == DoublePayHistory(hours=17, weeks=1)
    assert store.load_roster(conn, trio_facility, _MAY_WEEK).grid == before


def test_double_pay_history_window_is_52_weeks(
    conn: store.Connection, trio_facility: int
) -> None:
    """53 stored weeks: only A's oldest Sunday 7-7 falls outside the window."""
    start = _week(0) - datetime.timedelta(days=7 * 53)
    for n in range(53):
        sunday = _F if n == 0 else _REST
        store.save_roster(
            conn,
            trio_facility,
            _output_with_grid(
                start + datetime.timedelta(days=7 * n),
                {name: [sunday] + [_REST] * 6 for name in "ABC"},
            ),
        )
    department = store.load_department(conn, trio_facility)
    history = service.week_history_for(conn, department, _week(0))
    assert history.double_pay_history["A"].weeks == 52
    assert history.double_pay_history["A"].hours == 0


def test_srn_has_no_double_pay_history(conn: store.Connection) -> None:
    department_id = _save_unit(
        conn, OWNER, "S", [Nurse("SRN", Rank.SRN), Nurse("A", Rank.RN)]
    )
    office = ShiftState.FOUR_SEVEN
    store.save_roster(
        conn,
        department_id,
        _output_with_grid(
            _MAY_WEEK,
            {
                "SRN": [_REST, office, office, office, office, office, _REST],
                "A": [_F, _H, _REST, _REST, _H, _REST, _REST],
            },
        ),
    )
    department = store.load_department(conn, department_id)
    history = service.week_history_for(conn, department, _week(0))
    assert "SRN" not in history.double_pay_history
    assert history.double_pay_history["A"] == DoublePayHistory(hours=23, weeks=1)


def test_solve_receives_week_holiday_indexes(
    conn: store.Connection, trio_facility: int
) -> None:
    """The week of 27 Dec 2026 holds New Year's Day on its Friday."""
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 0, "B": 0, "C": 0})

    service.generate_week(
        conn, trio_facility, datetime.date(2026, 12, 27), solve=fake_solve
    )
    assert seen["ri"].holidays == frozenset({5})


# ---------------------------------------------------------------------------
# S17 weekend-off seam (spec §1: derived from stored weeks, never hand-entered)
# ---------------------------------------------------------------------------


def _output_with_grid(
    week_start: datetime.date, grid: dict[str, list[ShiftState]]
) -> RosterOutput:
    """A canned RosterOutput with every cell chosen exactly (7 per nurse)."""
    return RosterOutput(
        week_start=week_start,
        grid=grid,
        weekly_hours=dict.fromkeys(grid, 40),
        ending_streak=dict.fromkeys(grid, 0),
        coverage=[],
        warnings=[],
    )


_W = ShiftState.PM  # a worked day
_R = ShiftState.REST  # an engine-chosen rest day


def test_weekend_seam_derived_from_stored_weeks(
    conn: store.Connection, trio_facility: int
) -> None:
    """Week N's input says who ended week N-1 Fri+Sat off (teed up) and who has
    completed 4-day blocks (S17 rotation history).

    A rested Fri+Sat in week 0 and Sun+Mon in week 1 — one completed block.
    B ends week 1 off via a requested rest day and leave: off days count
    toward a block whatever their source (H2 pins are still days off).
    """
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {
                "A": [_W, _W, _W, _W, _W, _R, _R],
                "B": [_R, _R, _W, _W, _W, _W, _W],
                "C": [_W, _W, _W, _W, _W, _W, _W],
            },
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {
                "A": [_R, _R, _W, _W, _W, _W, _W],
                "B": [_W, _W, _W, _W, _W, ShiftState.REST_REQUESTED, ShiftState.LEAVE],
                "C": [_W, _W, _W, _W, _W, _W, _W],
            },
        ),
    )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_R] * 7 for n in ("A", "B", "C")})

    service.generate_week(conn, trio_facility, _week(2), solve=fake_solve)

    assert seen["ri"].history.prev_weekend_rest == {"B": True}
    assert seen["ri"].history.weekend_off_history == {"A": 1}


def test_weekend_history_skips_gap_pairs_and_departed_nurses(
    conn: store.Connection, trio_facility: int
) -> None:
    """A block cannot span a missing week, and departed nurses are dropped.

    Week 1 was deleted: A's Fri+Sat off (week 0) + Sun+Mon off (week 2) is NOT
    a completed block across that gap. 'Departed' ends week 2 off but is no
    longer on the team, so neither S17 input may name her.
    """
    store.add_nurse(conn, trio_facility, Nurse("Departed", Rank.EN))
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {
                "A": [_W, _W, _W, _W, _W, _R, _R],
                "B": [_W, _W, _W, _W, _W, _W, _W],
                "C": [_W, _W, _W, _W, _W, _W, _W],
                "Departed": [_W, _W, _W, _W, _W, _R, _R],
            },
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(2),
            {
                "A": [_R, _R, _W, _W, _W, _W, _W],
                "B": [_W, _W, _W, _W, _W, _W, _W],
                "C": [_W, _W, _W, _W, _W, _W, _W],
                "Departed": [_W, _W, _W, _W, _W, _R, _R],
            },
        ),
    )
    store.remove_nurse(conn, trio_facility, "Departed")
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_R] * 7 for n in ("A", "B", "C")})

    service.generate_week(conn, trio_facility, _week(3), solve=fake_solve)

    assert seen["ri"].history.weekend_off_history == {}
    assert seen["ri"].history.prev_weekend_rest == {}


@pytest.mark.real_solver
def test_end_to_end_weekend_off_seam_reaches_the_engine(conn: store.Connection) -> None:
    """Two really-generated weeks on a roomy ward: the S17 seam facts the
    engine receives for week 1 are exactly what week 0's stored grid says, and
    both weeks stay legal across the seam (H7).

    EN_1 is pinned off on week 0's Fri+Sat, so a teed-up block exists for
    certain (off for any reason counts — spec S17) and the assertion is never
    vacuous. The test does NOT assert that anyone *completes* the 4-day block:
    completion is a soft outcome that phase B keeps only when its search runs
    long enough to find the roster that does (decision 009 measured it at 9–15
    of 21 runs; on this ward, CI's deterministic budget completes none while a
    four-times budget completes one). A test cannot promise what the engine
    does not, so it checks the plumbing the service owns instead.
    """
    nurses = [Nurse(f"RN_{i}", Rank.RN) for i in (1, 2, 3)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]
    fid = _save_unit(conn, OWNER, "Roomy", nurses)
    seen: list[RosterInput] = []
    real_solve = service.solve_week

    def spy(ri: RosterInput) -> RosterOutput | InfeasibleResult:
        seen.append(ri)
        return real_solve(ri)

    fri, sat = _week(0) + 5 * _DAY, _week(0) + 6 * _DAY
    first = service.generate_week(
        conn,
        fid,
        _week(0),
        requests=[DayOffRequest("EN_1", fri), DayOffRequest("EN_1", sat)],
        solve=spy,
    )
    second = service.generate_week(conn, fid, _week(1), solve=spy)
    assert isinstance(first, RosterOutput)
    assert isinstance(second, RosterOutput)

    teed_up = {
        name
        for name, states in first.grid.items()
        if not states[5].is_working and not states[6].is_working
    }
    assert "EN_1" in teed_up
    assert seen[0].history.prev_weekend_rest == {}  # cold start: nothing stored yet
    assert seen[1].history.prev_weekend_rest == {name: True for name in teed_up}
    assert seen[1].history.weekend_off_history == {}  # a block needs two stored weeks
    assert seen[1].history.carry_over == first.ending_streak
    for nurse in nurses:
        run = _longest_run(0, [first.grid[nurse.name], second.grid[nurse.name]])
        assert run <= 6, f"{nurse.name} works {run} days in a row"


def test_weekend_off_cycle_weeks_derived_from_observed_rate(
    conn: store.Connection, trio_facility: int
) -> None:
    """3 floor nurses, 1 completed weekend-off observed across the only seam
    pair -> ceil(3 / 1.0) = 3 weeks expected per cycle."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {"A": [_W, _W, _W, _W, _W, _R, _R], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {"A": [_R, _R, _W, _W, _W, _W, _W], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_W] * 7 for n in ("A", "B", "C")})

    service.generate_week(conn, trio_facility, _week(2), solve=fake_solve)

    assert seen["ri"].history.weekend_off_cycle_weeks == 3


def test_weeks_since_weekend_off_flags_the_overdue_nurse(
    conn: store.Connection, trio_facility: int
) -> None:
    """A completed a weekend-off at the most recent seam pair (weeks_since =
    1); B and C never did, so both get the lower-bound estimate of
    checked + 1 = 2 (one seam pair examined)."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {"A": [_W, _W, _W, _W, _W, _R, _R], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {"A": [_R, _R, _W, _W, _W, _W, _W], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_W] * 7 for n in ("A", "B", "C")})

    service.generate_week(conn, trio_facility, _week(2), solve=fake_solve)

    assert seen["ri"].history.weeks_since_weekend_off == {"A": 1, "B": 2, "C": 2}


# ---------------------------------------------------------------------------
# The small-team trap, re-verified under hard H10 (design doc §7: the
# 2026-07-12 finding). There is no target to override anymore (2026-07-14
# standard-week ruling deleted target_override along with FacilityConfig).
# ---------------------------------------------------------------------------


@pytest.mark.real_solver
def test_two_rn_ward_generates_a_standard_week_with_pair_warnings(
    dsn: str, conn: store.Connection
) -> None:
    """The 2026-07-12 live find, re-verified under the standard-week law.

    Originally (pre-2026-07-14) this needed a 3rd RN as a workaround: with only
    2 RNs, H3 forced whichever RN was not resting to cover both blocks solo on
    the other's days off, which collided with the then-absolute H9 and pushed
    both RNs to 51h weeks. The 2026-07-14 H9 amendment (spec H9, design doc §3)
    closes that hole directly instead of dodging it: adjacent full-day pairs
    are allowed for RNs specifically when the RN floor forces them, so a 2-RN
    ward now generates a fully legal, standard 40h week WITH a pair rather than
    an oversized one — matching
    tests/test_forced_pairs.py::test_two_rn_ward_generates_at_standard_hours_with_pair_warnings,
    exercised here through the real store/service/CLI path. H10 makes the
    coverage target moot (40h is hard now, not a soft target to approach), so
    this test needs no target/floor choice at all anymore.
    """
    assert cli.main(["--db", dsn, "add-facility", "Trap"]) == 0
    for name, rank in [
        ("RN1", "RN"),
        ("RN2", "RN"),
        ("EN1", "EN"),
        ("EN2", "EN"),
        ("EN3", "EN"),
        ("EN4", "EN"),
    ]:
        assert cli.main(["--db", dsn, "add-nurse", "Trap", name, "--rank", rank]) == 0

    fac = store.load_facility_by_name(conn, OWNER, "Trap")
    dept_id = store.list_departments(conn, fac.id)[0][0]
    result = service.generate_week(conn, dept_id, datetime.date(2026, 5, 31))

    assert isinstance(result, RosterOutput)
    assert set(result.weekly_hours.values()) == {40}  # everyone standard, H10 hard
    assert not any("above 40h" in w for w in result.warnings)
    # The 2-RN floor forces at least one adjacent-full pair (spec H9 amendment);
    # each realized pair carries its own warning naming the nurse and days.
    assert sum("back-to-back" in w for w in result.warnings) >= 1


# ---------------------------------------------------------------------------
# Nurse identity is the row, not the name (decision 020): a namesake who
# joins after a nurse left inherits none of her history.
# ---------------------------------------------------------------------------


def test_a_namesake_new_hire_does_not_inherit_the_departed_nurses_streak(
    conn: store.Connection, solo_facility: int
) -> None:
    """'B' leaves on a 6-day streak; a new 'B' joins the next week and must be
    handed her own onboarding answer (0 here — she is asked), never the old
    B's streak: that would be the >6-day seam bug in reverse, and the exact
    case the name-keyed history could not tell apart."""
    store.add_nurse(conn, solo_facility, Nurse("B", Rank.EN))
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 2, "B": 6}))
    store.remove_nurse(conn, solo_facility, "B")
    store.add_nurse(conn, solo_facility, Nurse("B", Rank.RN))
    assert "B" not in store.names_ever_rostered(conn, solo_facility)  # asked
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1, "B": 1})

    service.generate_week(conn, solo_facility, _week(1), solve=fake_solve)

    assert seen["ri"].history.carry_over == {"A": 2}  # the old B's 6 is not hers


# ---------------------------------------------------------------------------
# short_staffed declaration plumbing (ruling D2/D3): the facility's standing
# declaration must reach the engine unchanged, so H3/H4 can be relaxed (Tasks 1–5).
# ---------------------------------------------------------------------------


@pytest.mark.real_solver
def test_generate_respects_the_standing_declaration(
    conn: store.Connection, week_start: datetime.date
) -> None:
    """Without the short_staffed declaration, a small team is rejected outright.
    With it set, the same team generates a roster with relaxed H3/H4."""
    team = [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]
    _fid, department_id = store.save_combined_facility(conn, OWNER, "Tiny Clinic", team)
    refused = service.generate_week(conn, department_id, week_start)
    assert isinstance(refused, InfeasibleResult)  # undeclared: refused

    store.set_short_staffed(conn, _fid, True)
    result = service.generate_week(conn, department_id, week_start)
    assert isinstance(result, RosterOutput)  # declared: generates + persists
    assert store.load_roster(conn, department_id, week_start)


# ---------------------------------------------------------------------------
# The mid-run joiner's seam (ruling 2026-08-20, extending engine spec §10)
# ---------------------------------------------------------------------------


@pytest.mark.real_solver
def test_a_nurse_who_joins_mid_run_carries_her_entered_streak(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """A nurse added after the first week has no ending streak to carry forward.

    Before this ruling her carry_over silently defaulted to 0 — "walks in
    fresh" — so the engine could lawfully hand her six more days on top of a
    real run: eleven straight on the ward, the exact failure in project brief
    §2. Her onboarding answer is the only record of those days, so it is read
    for any nurse the tool has never rostered, not only at cold start.
    """
    department_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    store.save_roster(
        conn, department_id, _output(_week(0), {n.name: 0 for n in base_nurses})
    )

    joiner = Nurse(name="RN_Late", rank=Rank.RN)
    store.add_nurses(conn, department_id, [joiner])
    store.set_carry_over_streaks(conn, department_id, {"RN_Late": 6})

    week1 = service.generate_week(conn, department_id, _week(1))

    assert isinstance(week1, RosterOutput)
    # A 6-day streak leaves no legal working day on Sunday — H7 must rest her.
    assert not week1.grid["RN_Late"][0].is_working


def test_a_rostered_nurses_derived_streak_beats_a_stale_entered_one(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """The prior week is authoritative for anyone it covers.

    The stored answer is a cold-start fact with no expiry, so once the tool has
    actually rostered her it must never win over what the tool itself produced —
    otherwise an old onboarding tap silently re-enters the seam years later.
    """
    department_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    store.save_roster(
        conn, department_id, _output(_week(0), {n.name: 0 for n in base_nurses})
    )
    # A stale answer claiming a 6-day run for someone the prior week ended at 0.
    store.set_carry_over_streaks(conn, department_id, {"EN_1": 6})

    history = service.week_history_for(
        conn, store.load_department(conn, department_id), _week(1)
    )

    assert history.carry_over["EN_1"] == 0  # derived history wins, always


def test_the_joiner_seam_leaves_cold_start_untouched(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """With no stored week at all the cold-start branch is still the one used."""
    department_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    store.set_carry_over_streaks(conn, department_id, {"EN_1": 4})

    history = service.week_history_for(
        conn, store.load_department(conn, department_id), _week(0)
    )

    assert history.carry_over == {"EN_1": 4}  # zeros dropped, exactly as before


def test_generation_and_the_view_read_the_same_history(
    conn: store.Connection, base_nurses: list[Nurse]
) -> None:
    """One loader behind both (fix 3): the history the solver was handed for
    week 2 equals what the sheet re-derives for it afterwards, so a stored
    week's warnings can never disagree with what generation computed."""
    department_id = _save_unit(conn, OWNER, "Aranos", base_nurses)
    streaks = {n.name: i % 3 for i, n in enumerate(base_nurses)}
    store.save_roster(conn, department_id, _output(_week(0), streaks))
    seen: dict[str, RosterInput] = {}

    def fake(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {n.name: 0 for n in ri.nurses})

    service.generate_week(conn, department_id, _week(1), solve=fake)

    department = store.load_department(conn, department_id)
    assert seen["ri"].history == service.week_history_for(conn, department, _week(1))
    assert seen["ri"].history.carry_over == streaks


_PLAN_WEEK = datetime.date(2026, 12, 6)  # a Sunday; its seam is Sat 5 Dec


def test_entered_streak_is_derived_for_the_planned_week(
    conn: store.Connection, solo_facility: int
) -> None:
    """Last off Wed 2 Dec, asked as of Sat 5 Dec: three days worked into the week."""
    answer = LastOff(datetime.date(2026, 12, 5), datetime.date(2026, 12, 2))
    store.set_last_off(conn, solo_facility, {"A": answer})

    assert service.entered_streaks(conn, solo_facility, _PLAN_WEEK)["A"] == 3


def test_time_moves_on_and_the_count_only_rises(
    conn: store.Connection, solo_facility: int
) -> None:
    """The same answer read a week later gives the cap, never less (spec §8)."""
    answer = LastOff(datetime.date(2026, 12, 5), datetime.date(2026, 12, 2))
    store.set_last_off(conn, solo_facility, {"A": answer})

    later = service.entered_streaks(conn, solo_facility, datetime.date(2026, 12, 13))

    assert later["A"] == 6


def test_a_legacy_streak_still_reaches_the_engine(
    conn: store.Connection, solo_facility: int
) -> None:
    """An old row with only the stored number keeps feeding that number."""
    store.set_carry_over_streaks(conn, solo_facility, {"A": 4})

    assert service.entered_streaks(conn, solo_facility, _PLAN_WEEK) == {"A": 4}


def test_a_ward_planned_ahead_derives_from_its_own_seam(
    conn: store.Connection, solo_facility: int
) -> None:
    """An answer about a Saturday months ahead still reads by the formula."""
    answer = LastOff(datetime.date(2027, 3, 6), datetime.date(2027, 3, 4))
    store.set_last_off(conn, solo_facility, {"A": answer})

    streaks = service.entered_streaks(conn, solo_facility, datetime.date(2027, 3, 7))

    assert streaks["A"] == 2


def test_view_time_history_matches_generation(
    conn: store.Connection, solo_facility: int
) -> None:
    """Generation and the view-time loader read one derivation, so they agree."""
    answer = LastOff(datetime.date(2026, 12, 5), datetime.date(2026, 12, 2))
    store.set_last_off(conn, solo_facility, {"A": answer})
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput) -> RosterOutput:
        seen["ri"] = ri
        return _output(ri.week_start, {"A": 1})

    # A week after the answer's seam: the legacy column still holds 3, the
    # derivation says 6, so only the new path passes.
    week = _PLAN_WEEK + datetime.timedelta(days=7)

    service.generate_week(conn, solo_facility, week, solve=fake_solve)
    department = store.load_department(conn, solo_facility)

    assert seen["ri"].history.carry_over == {"A": 6}
    assert service.week_history_for(conn, department, week).carry_over == {"A": 6}


def test_generate_stores_each_leave_days_kind(
    conn: store.Connection, solo_facility: int
) -> None:
    """Decision 039: the engine's grid says only "Leave"; the service stores
    which kind each day was, read off the entries it was given, and only for
    the days of this week."""
    week = _week(0)

    def fake_solve(ri: RosterInput) -> RosterOutput:
        out = _output(ri.week_start, {"A": 0})
        out.grid["A"][:3] = [ShiftState.LEAVE] * 3
        return out

    leave = [
        LeaveEntry("A", week - datetime.timedelta(days=2), week, LeaveType.SICK),
        LeaveEntry(
            "A",
            week + datetime.timedelta(days=1),
            week + datetime.timedelta(days=2),
            LeaveType.WORKSHOP,
        ),
    ]
    service.generate_week(conn, solo_facility, week, leave=leave, solve=fake_solve)

    assert store.load_roster(conn, solo_facility, week).leave_kinds == {
        "A": {0: LeaveType.SICK, 1: LeaveType.WORKSHOP, 2: LeaveType.WORKSHOP}
    }


def test_derive_week_history_excludes_srn_from_weekend_off_cadence() -> None:
    """Only floor nurses count toward observed weekend-off completions, so an
    SRN off Fri–Mon never shrinks the floor team's derived cycle."""
    department = store.StoredDepartment(
        id=1,
        facility_id=1,
        name="Ward",
        members=[
            store.StoredNurse(1, "SRN", Rank.SRN, False, True),
            store.StoredNurse(2, "RN1", Rank.RN, True, True),
            store.StoredNurse(3, "EN1", Rank.EN, False, True),
            store.StoredNurse(4, "EN2", Rank.EN, False, True),
        ],
    )
    ids = {"SRN": 1, "RN1": 2, "EN1": 3, "EN2": 4}
    fri_sat_off = [_W, _W, _W, _W, _W, _R, _R]
    sun_mon_off = [_R, _R, _W, _W, _W, _W, _W]
    w0 = store.StoredRoster(
        week_start=_week(0),
        grid={
            "SRN": fri_sat_off,
            "RN1": fri_sat_off,
            "EN1": [_W] * 7,
            "EN2": [_W] * 7,
        },
        weekly_hours={"SRN": 0, "RN1": 40, "EN1": 40, "EN2": 40},
        ending_streak={"SRN": 0, "RN1": 0, "EN1": 6, "EN2": 6},
        nurse_ids=ids,
    )
    w1 = store.StoredRoster(
        week_start=_week(1),
        grid={
            "SRN": sun_mon_off,
            "RN1": sun_mon_off,
            "EN1": [_W] * 7,
            "EN2": [_W] * 7,
        },
        weekly_hours={"SRN": 0, "RN1": 40, "EN1": 40, "EN2": 40},
        ending_streak={"SRN": 5, "RN1": 5, "EN1": 6, "EN2": 6},
        nurse_ids=ids,
    )

    history = service.derive_week_history(department, _week(2), [w1, w0], {}, set(ids))

    # 3 floor nurses / 1 floor completion = 3 (would be ceil(3/2)=2 if SRN counted)
    assert history.weekend_off_cycle_weeks == 3


def test_week_histories_for_matches_single_week_loader(
    conn: store.Connection, trio_facility: int
) -> None:
    """Batching several weeks produces the exact WeekHistory of week_history_for."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {"A": [_W, _W, _W, _W, _W, _R, _R], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {"A": [_R, _R, _W, _W, _W, _W, _W], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(_week(2), {"A": [_W] * 7, "B": [_W] * 7, "C": [_W] * 7}),
    )
    department = store.load_department(conn, trio_facility)
    targets = [_week(0), _week(1), _week(2)]

    batched = service.week_histories_for(conn, department, targets)

    assert batched == {
        ws: service.week_history_for(conn, department, ws) for ws in targets
    }
