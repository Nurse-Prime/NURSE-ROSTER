"""Tests for app.store roster persistence (A2, Postgres since P2).

These prove a generated week round-trips losslessly and, crucially, that
"the most recent prior week" — the value the week-seam reads back as next
week's carry_over — is selected correctly (strictly earlier, most recent
first, None on cold start). Each test runs against the truncated-per-test
local Postgres (conftest).
"""

import datetime

import pytest

from app import store
from engine.model import Nurse, Rank, RosterOutput, ShiftState
from tests.conftest import OWNER

_SUN = datetime.date(2026, 1, 4)  # a Sunday; weeks step by 7 days from here
_WORK_WEEK = [ShiftState.FULL] * 5 + [ShiftState.REST, ShiftState.REST]


@pytest.fixture
def conn(conn: store.Connection) -> store.Connection:
    """The shared clean connection, with one saved combined facility.

    TRUNCATE ... RESTART IDENTITY in the dsn fixture resets the id sequences, so
    the facility and its sole department are each id 1 — the constant the tests
    below use as the department (roster unit) id.
    """
    store.save_combined_facility(
        conn, OWNER, "Aranos HC", [Nurse("A. Martin", Rank.RN)]
    )
    return conn


def _output(week_start: datetime.date, *, streak: int) -> RosterOutput:
    """A minimal one-nurse RosterOutput; coverage/warnings are not persisted."""
    return RosterOutput(
        week_start=week_start,
        grid={"A. Martin": list(_WORK_WEEK)},
        weekly_hours={"A. Martin": 55},
        ending_streak={"A. Martin": streak},
        coverage=[],
        warnings=[],
    )


def test_save_then_load_round_trips(conn: store.Connection) -> None:
    """A saved roster reloads with identical grid, hours, streak and week."""
    store.save_roster(conn, 1, _output(_SUN, streak=2))

    loaded = store.load_roster(conn, 1, _SUN)

    assert loaded.week_start == _SUN
    assert loaded.grid == {"A. Martin": _WORK_WEEK}
    assert loaded.weekly_hours == {"A. Martin": 55}
    assert loaded.ending_streak == {"A. Martin": 2}


def test_grid_preserves_day_order(conn: store.Connection) -> None:
    """Cells reload in Sun..Sat order, not whatever order rows came back in."""
    distinct = [
        ShiftState.AM,
        ShiftState.PM,
        ShiftState.FULL,
        ShiftState.REST,
        ShiftState.REST_REQUESTED,
        ShiftState.LEAVE,
        ShiftState.AM,
    ]
    out = _output(_SUN, streak=0)
    out.grid["A. Martin"] = list(distinct)
    store.save_roster(conn, 1, out)

    assert store.load_roster(conn, 1, _SUN).grid["A. Martin"] == distinct


def test_latest_before_is_none_on_cold_start(conn: store.Connection) -> None:
    """With nothing stored, there is no prior week — a normal state, not error."""
    assert store.load_latest_roster_before(conn, 1, _SUN) is None


def test_latest_before_picks_most_recent_earlier_week(
    conn: store.Connection,
) -> None:
    """Given several weeks, the immediately preceding one is returned."""
    week2 = _SUN + datetime.timedelta(days=7)
    week3 = _SUN + datetime.timedelta(days=14)
    store.save_roster(conn, 1, _output(_SUN, streak=1))
    store.save_roster(conn, 1, _output(week2, streak=4))
    store.save_roster(conn, 1, _output(week3, streak=6))

    prior = store.load_latest_roster_before(conn, 1, week3)

    assert prior is not None
    assert prior.week_start == week2
    assert prior.ending_streak == {"A. Martin": 4}


def test_latest_before_is_strictly_earlier(conn: store.Connection) -> None:
    """A roster for the exact week does not count as 'before' it."""
    store.save_roster(conn, 1, _output(_SUN, streak=3))
    assert store.load_latest_roster_before(conn, 1, _SUN) is None


def test_duplicate_week_rejected(conn: store.Connection) -> None:
    """The same facility+week cannot be saved twice — no silent overwrite."""
    store.save_roster(conn, 1, _output(_SUN, streak=1))
    with pytest.raises(ValueError, match="already exists"):
        store.save_roster(conn, 1, _output(_SUN, streak=2))


def test_save_roster_unknown_facility_raises(conn: store.Connection) -> None:
    """Saving against a missing facility fails clearly, persisting nothing."""
    with pytest.raises(KeyError):
        store.save_roster(conn, 999, _output(_SUN, streak=0))


def test_load_missing_roster_raises(conn: store.Connection) -> None:
    """Loading a week that was never saved is an explicit KeyError."""
    with pytest.raises(KeyError):
        store.load_roster(conn, 1, _SUN)


def test_list_roster_weeks_is_empty_on_cold_start(conn: store.Connection) -> None:
    """A facility with no saved rosters lists no weeks — a normal state."""
    assert store.list_roster_weeks(conn, 1) == []


def test_list_roster_weeks_returns_all_weeks_newest_first(
    conn: store.Connection,
) -> None:
    """Every stored week is listed, most recent first (the order the UI shows)."""
    week2 = _SUN + datetime.timedelta(days=7)
    week3 = _SUN + datetime.timedelta(days=14)
    for week in (_SUN, week3, week2):  # saved out of order on purpose
        store.save_roster(conn, 1, _output(week, streak=0))

    assert store.list_roster_weeks(conn, 1) == [week3, week2, _SUN]


def test_removing_a_nurse_leaves_past_rosters_intact(conn: store.Connection) -> None:
    """A nurse who leaves still appears in rosters generated before they left.

    A stored week references her row, so removing her from the current team
    deactivates the row rather than deleting it — history the matron signed is
    never rewritten (B2, decision 020).
    """
    store.save_roster(conn, 1, _output(_SUN, streak=2))
    store.remove_nurse(conn, 1, "A. Martin")

    loaded = store.load_roster(conn, 1, _SUN)
    assert "A. Martin" in loaded.grid
    assert loaded.ending_streak == {"A. Martin": 2}
    members = store.load_department(conn, 1).members
    assert [(m.name, m.active) for m in members] == [("A. Martin", False)]
    assert store.load_department(conn, 1).nurses == []


def test_removing_a_nurse_no_week_holds_deletes_her_row(conn: store.Connection) -> None:
    """Nothing references a never-rostered nurse, so no inactive row lingers."""
    store.remove_nurse(conn, 1, "A. Martin")

    assert store.load_department(conn, 1).members == []


def test_a_namesake_new_hire_is_a_distinct_nurse(conn: store.Connection) -> None:
    """A new 'A. Martin' after the old one left is her own row: the stored week
    stays the old one's, and the newcomer has no history of her own."""
    store.save_roster(conn, 1, _output(_SUN, streak=2))
    store.remove_nurse(conn, 1, "A. Martin")
    store.add_nurse(conn, 1, Nurse("A. Martin", Rank.EN))

    members = store.load_department(conn, 1).members
    assert [(m.name, m.active, m.rank) for m in members] == [
        ("A. Martin", False, Rank.RN),
        ("A. Martin", True, Rank.EN),
    ]
    old_id = next(m.id for m in members if not m.active)
    new_id = next(m.id for m in members if m.active)
    stored = store.load_roster(conn, 1, _SUN)
    assert stored.nurse_ids == {"A. Martin": old_id}
    assert stored.for_members({new_id}).grid == {}
    assert stored.for_members({old_id}).ending_streak == {"A. Martin": 2}
    assert store.names_ever_rostered(conn, 1) == set()


def test_saving_a_week_for_a_nurse_not_on_the_team_is_refused(
    conn: store.Connection,
) -> None:
    """A stored week references nurse rows, so an unknown name has nothing to
    key on — refused up front, never a half-saved week."""
    output = RosterOutput(
        week_start=_SUN,
        grid={"A. Martin": list(_WORK_WEEK), "Nobody": list(_WORK_WEEK)},
        weekly_hours={"A. Martin": 55, "Nobody": 55},
        ending_streak={"A. Martin": 0, "Nobody": 0},
        coverage=[],
        warnings=[],
    )
    with pytest.raises(ValueError, match="Nobody"):
        store.save_roster(conn, 1, output)
    assert store.list_roster_weeks(conn, 1) == []


# --- deleting stored weeks (decision 013: a week takes every later one) ------


def test_delete_rosters_from_removes_that_week_and_every_later_one(
    conn: store.Connection,
) -> None:
    week2 = _SUN + datetime.timedelta(days=7)
    week3 = _SUN + datetime.timedelta(days=14)
    for week in (_SUN, week2, week3):
        store.save_roster(conn, 1, _output(week, streak=0))

    assert store.delete_rosters_from(conn, 1, week2) == [week2, week3]

    assert store.list_roster_weeks(conn, 1) == [_SUN]
    # The deleted weeks' grid rows cascaded away; one week x 7 days remains.
    cells = conn.execute("SELECT count(*) FROM roster_cell").fetchone()
    assert cells is not None and int(cells[0]) == 7


def test_delete_rosters_from_with_nothing_to_delete_is_empty(
    conn: store.Connection,
) -> None:
    """A double submit (the weeks already gone) returns [], never errors."""
    store.save_roster(conn, 1, _output(_SUN, streak=0))
    assert store.delete_rosters_from(conn, 1, _SUN + datetime.timedelta(days=7)) == []
    assert store.list_roster_weeks(conn, 1) == [_SUN]


def test_delete_rosters_from_leaves_cold_start_streaks(conn: store.Connection) -> None:
    """Deleting every week must not touch the streaks entered at team setup:
    they are exactly what the redo falls back to."""
    store.set_carry_over_streaks(conn, 1, {"A. Martin": 4})
    store.save_roster(conn, 1, _output(_SUN, streak=6))

    store.delete_rosters_from(conn, 1, _SUN)

    assert store.load_carry_over_streaks(conn, 1) == {"A. Martin": 4}


def test_delete_rosters_from_is_department_scoped(conn: store.Connection) -> None:
    """The same week in another department is untouched (tenant safety)."""
    store.save_combined_facility(
        conn, OWNER, "Other HC", [Nurse("A. Martin", Rank.RN)]
    )  # facility/department id 2
    store.save_roster(conn, 1, _output(_SUN, streak=0))
    store.save_roster(conn, 2, _output(_SUN, streak=0))

    assert store.delete_rosters_from(conn, 1, _SUN) == [_SUN]

    assert store.list_roster_weeks(conn, 1) == []
    assert store.list_roster_weeks(conn, 2) == [_SUN]


# ---------------------------------------------------------------------------
# add_nurses: the sheet's single submit (design 2026-08-20)
# ---------------------------------------------------------------------------


def test_add_nurses_inserts_a_whole_team_at_once(conn: store.Connection) -> None:
    store.add_nurses(
        conn,
        1,
        [
            Nurse(name="A. Eiman", rank=Rank.RN),
            Nurse(name="C. Saul", rank=Rank.EN),
        ],
    )

    names = [n.name for n in store.load_department(conn, 1).nurses]
    # The order entered: the seeded A. Martin first, then the two just added.
    assert names == ["A. Martin", "A. Eiman", "C. Saul"]


def test_add_nurses_rejects_a_duplicate_and_inserts_nothing(
    conn: store.Connection,
) -> None:
    """A partially-applied team would leave her unsure who actually saved."""
    with pytest.raises(ValueError, match="A. Martin"):
        store.add_nurses(
            conn,
            1,
            [
                Nurse(name="C. Saul", rank=Rank.EN),
                Nurse(name="A. Martin", rank=Rank.RN),  # the fixture's nurse
            ],
        )

    names = [n.name for n in store.load_department(conn, 1).nurses]
    assert names == ["A. Martin"]  # C. Saul was rolled back with the failure


def test_add_nurses_rejects_a_name_repeated_within_the_batch(
    conn: store.Connection,
) -> None:
    """Two blank lines filled with the same name is a typo, not a second nurse."""
    with pytest.raises(ValueError, match="C. Saul"):
        store.add_nurses(
            conn,
            1,
            [
                Nurse(name="C. Saul", rank=Rank.EN),
                Nurse(name="C. Saul", rank=Rank.RN),
            ],
        )

    assert [n.name for n in store.load_department(conn, 1).nurses] == ["A. Martin"]


def test_add_nurses_on_an_unknown_department_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.add_nurses(conn, 999, [Nurse(name="C. Saul", rank=Rank.EN)])


# ---------------------------------------------------------------------------
# names_ever_rostered: who already has derived history (ruling 2026-08-20)
# ---------------------------------------------------------------------------


def test_names_ever_rostered_is_empty_before_the_first_week(
    conn: store.Connection,
) -> None:
    assert store.names_ever_rostered(conn, 1) == set()


def test_names_ever_rostered_spans_every_stored_week(conn: store.Connection) -> None:
    """A nurse rostered once has derived history, even if she is absent since."""
    store.add_nurse(conn, 1, Nurse("B. Naris", Rank.EN))
    store.save_roster(conn, 1, _output(_SUN, streak=0))
    later = RosterOutput(
        week_start=_SUN + datetime.timedelta(days=7),
        grid={"B. Naris": list(_WORK_WEEK)},
        weekly_hours={"B. Naris": 55},
        ending_streak={"B. Naris": 0},
        coverage=[],
        warnings=[],
    )
    store.save_roster(conn, 1, later)

    assert store.names_ever_rostered(conn, 1) == {"A. Martin", "B. Naris"}


def test_names_ever_rostered_is_department_scoped(conn: store.Connection) -> None:
    """Another ward's history must never make a nurse here look established."""
    store.save_combined_facility(conn, OWNER, "Other HC", [Nurse("A. Martin", Rank.RN)])
    store.save_roster(conn, 2, _output(_SUN, streak=0))

    assert store.names_ever_rostered(conn, 1) == set()


# ---------------------------------------------------------------------------
# Reading a history is two round trips, however long it is (fix 7b)
# ---------------------------------------------------------------------------


def test_recent_weeks_load_in_three_queries_however_many_there_are(
    conn: store.Connection, query_log: list[str]
) -> None:
    """26 stored weeks (S17's whole lookback) come back in one query for the
    weeks, one for every summary and one for every cell — never two per week —
    and are exactly what loading each week on its own gives."""
    weeks = [_SUN + datetime.timedelta(days=7 * i) for i in range(26)]
    for i, week in enumerate(weeks):
        store.save_roster(conn, 1, _output(week, streak=i % 7))
    after = weeks[-1] + datetime.timedelta(days=7)

    query_log.clear()
    recent = store.load_recent_rosters_before(conn, 1, after, 26)

    assert len(query_log) == 3
    assert [w.week_start for w in recent] == list(reversed(weeks))
    assert recent == [store.load_roster(conn, 1, w) for w in reversed(weeks)]


def test_an_empty_history_costs_one_query(
    conn: store.Connection, query_log: list[str]
) -> None:
    query_log.clear()
    assert store.load_recent_rosters_before(conn, 1, _SUN, 26) == []
    assert len(query_log) == 1
