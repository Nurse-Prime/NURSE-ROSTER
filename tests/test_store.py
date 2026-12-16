"""Tests for app.store — facility/department/team persistence (A1, Postgres since P2).

These prove the round-trip is lossless (what you save is what you load) and that
the identity rules are enforced, not silently accepted: a facility name is unique
per owner, a department name is unique within its facility. Each test runs against
the local Supabase Postgres, truncated per test (the shared ``conn`` fixture in
conftest).

The hierarchy (departments spec, 2026-07-09): a **facility** is the building; a
**department** is the roster unit (team + weeks — coverage is fixed law since
the 2026-07-14 standard-week ruling, nothing left to configure per department).
A clinic is a ``combined`` facility with one implicit department, created by
:func:`store.save_combined_facility`; that helper returns ``(facility_id,
department_id)`` and most tests below work on the department (the unit).
"""

import datetime
import json
import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app import store
from app.last_off import LastOff
from engine.config import STATUTORY_LIMITS
from engine.model import (
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from tests.conftest import (
    MIGRATIONS,
    OTHER_OWNER,
    OWNER,
    apply_migration,
    scratch_database,
)


def _team() -> list[Nurse]:
    """A small mixed team: one SRN, one RN, one EN (a non-midwife among them)."""
    return [
        Nurse(name="A.M. Uukongo", rank=Rank.SRN),
        Nurse(name="J.P. Fillipus", rank=Rank.RN),
        Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=False),
    ]


def _save_unit(
    conn: store.Connection,
    name: str = "Aranos HC",
    team: list[Nurse] | None = None,
    owner: uuid.UUID = OWNER,
) -> int:
    """Create a combined facility; return its sole department id (the roster unit)."""
    _facility_id, department_id = store.save_combined_facility(
        conn,
        owner,
        name,
        _team() if team is None else team,
    )
    return department_id


# ---------------------------------------------------------------------------
# The hierarchy: a combined facility is a facility + its single department
# ---------------------------------------------------------------------------


def test_save_combined_facility_creates_facility_and_its_department(
    conn: store.Connection,
) -> None:
    """A clinic is one facility (kind='combined') plus one same-named department."""
    facility_id, department_id = store.save_combined_facility(
        conn, OWNER, "Aranos HC", _team()
    )
    facility = store.load_facility(conn, facility_id)
    assert facility.name == "Aranos HC"
    assert facility.kind == "combined"

    department = store.load_department(conn, department_id)
    assert department.name == "Aranos HC"
    assert department.facility_id == facility_id


def test_save_then_load_round_trips(conn: store.Connection) -> None:
    """A saved department reloads with the identical name and team."""
    department_id = _save_unit(conn, "Aranos HC")

    loaded = store.load_department(conn, department_id)

    assert loaded.id == department_id
    assert loaded.name == "Aranos HC"
    # The team comes back in the order it was typed, not alphabetically.
    assert loaded.nurses == _team()


def test_team_loads_in_the_order_it_was_entered(conn: store.Connection) -> None:
    """In-charges copy names off their current roster and answer the last-off
    question by following that list again, so entry order must survive."""
    team = [
        Nurse(name="Zed", rank=Rank.RN),
        Nurse(name="Amy", rank=Rank.RN),
        Nurse(name="Bob", rank=Rank.EN),
    ]
    department_id = _save_unit(conn, "Aranos HC", team)

    loaded = store.load_department(conn, department_id)

    assert [n.name for n in loaded.nurses] == ["Zed", "Amy", "Bob"]


def test_is_midwife_flag_survives_round_trip(conn: store.Connection) -> None:
    """The flag is a native boolean column and must come back as a real bool."""
    nurses = [
        Nurse(name="Midwife", rank=Rank.EN, is_midwife=True),
        Nurse(name="Accoucheur", rank=Rank.EN, is_midwife=False),
    ]
    did = _save_unit(conn, "F", team=nurses)

    by_name = {n.name: n for n in store.load_department(conn, did).nurses}

    assert by_name["Midwife"].is_midwife is True
    assert by_name["Accoucheur"].is_midwife is False


def test_load_facility_by_name(conn: store.Connection) -> None:
    """A facility can be fetched by its name, returning the parent (name + kind)."""
    store.save_combined_facility(conn, OWNER, "Aranos HC", _team())
    facility = store.load_facility_by_name(conn, OWNER, "Aranos HC")
    assert facility.name == "Aranos HC"
    assert facility.kind == "combined"


def test_list_facilities(conn: store.Connection) -> None:
    """Every saved facility is listed as (id, name, kind), ordered by name."""
    store.save_combined_facility(conn, OWNER, "Bravo", _team())
    store.save_combined_facility(conn, OWNER, "Alpha", _team())
    assert [(name, kind) for _id, name, kind in store.list_facilities(conn, OWNER)] == [
        ("Alpha", "combined"),
        ("Bravo", "combined"),
    ]


_SUN = datetime.date(2026, 1, 4)


def _store_week(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> None:
    """Save a minimal week for the ``_team()`` department starting ``week_start``."""
    names = [n.name for n in _team()]
    store.save_roster(
        conn,
        department_id,
        RosterOutput(
            week_start=week_start,
            grid={n: [ShiftState.FULL] * 5 + [ShiftState.REST] * 2 for n in names},
            weekly_hours={n: 55 for n in names},
            ending_streak={n: 0 for n in names},
            coverage=[],
            warnings=[],
        ),
    )


def test_facility_summaries_count_active_staff_only(conn: store.Connection) -> None:
    """A nurse who left is not counted; the list is ordered by name."""
    department_id = _save_unit(conn, "Bravo")
    _save_unit(conn, "Alpha", team=[Nurse(name="Solo", rank=Rank.RN)])
    store.remove_nurse(conn, department_id, "C.C. Saul")

    summaries = store.list_facility_summaries(conn, OWNER)

    assert [(s.name, s.staff, s.departments) for s in summaries] == [
        ("Alpha", 1, 1),
        ("Bravo", 2, 1),
    ]


def test_facility_summary_planned_week_is_the_newest_stored(
    conn: store.Connection,
) -> None:
    """A unit with no weeks has none; with weeks, the newest one."""
    department_id = _save_unit(conn)
    assert store.list_facility_summaries(conn, OWNER)[0].planned_week is None

    _store_week(conn, department_id, _SUN)
    _store_week(conn, department_id, _SUN + datetime.timedelta(days=7))

    summary = store.list_facility_summaries(conn, OWNER)[0]
    assert summary.planned_week == _SUN + datetime.timedelta(days=7)


def test_facility_summary_sums_departments_and_waits_for_every_one(
    conn: store.Connection,
) -> None:
    """Staff add up across wards; one unplanned ward leaves the facility unplanned."""
    facility_id = store.save_facility(conn, OWNER, "Katutura", kind="departmental")
    icu = store.save_department(conn, facility_id, "ICU", _team())
    ward = store.save_department(conn, facility_id, "Male Ward", _team())
    _store_week(conn, icu, _SUN + datetime.timedelta(days=7))

    summary = store.list_facility_summaries(conn, OWNER)[0]
    assert (summary.departments, summary.staff) == (2, 6)
    assert summary.planned_week is None

    _store_week(conn, ward, _SUN)
    summary = store.list_facility_summaries(conn, OWNER)[0]
    assert summary.planned_week == _SUN


def test_facility_summary_of_an_empty_departmental_facility(
    conn: store.Connection,
) -> None:
    """A hospital with no wards yet has no staff and no planned week."""
    store.save_facility(conn, OWNER, "New Hospital", kind="departmental")

    summary = store.list_facility_summaries(conn, OWNER)[0]
    assert (summary.departments, summary.staff, summary.planned_week) == (0, 0, None)


def test_facility_summaries_are_scoped_to_the_owner(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Another owner's facility never appears in this owner's summaries."""
    _save_unit(conn, "Mine")
    store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", _team())

    assert [s.name for s in store.list_facility_summaries(conn, OWNER)] == ["Mine"]
    assert [s.name for s in store.list_facility_summaries(other_conn, OTHER_OWNER)] == [
        "Theirs"
    ]


# ---------------------------------------------------------------------------
# Departmental facilities: several departments, each its own roster unit
# ---------------------------------------------------------------------------


def test_departmental_facility_holds_several_departments(
    conn: store.Connection,
) -> None:
    """A departmental facility holds many departments; list_departments lists them."""
    facility_id = store.save_facility(
        conn, OWNER, "Katutura Hospital", kind="departmental"
    )
    icu = store.save_department(conn, facility_id, "ICU", _team())
    ward = store.save_department(conn, facility_id, "Male Ward", _team())

    listed = store.list_departments(conn, facility_id)
    assert [name for _id, name in listed] == ["ICU", "Male Ward"]
    assert {did for did, _name in listed} == {icu, ward}


def test_two_facilities_can_each_have_a_department_of_the_same_name(
    conn: store.Connection,
) -> None:
    """Department names are unique per facility, not per owner — two 'Maternity' OK."""
    a = store.save_facility(conn, OWNER, "Hospital A", kind="departmental")
    b = store.save_facility(conn, OWNER, "Hospital B", kind="departmental")
    store.save_department(conn, a, "Maternity", _team())
    store.save_department(conn, b, "Maternity", _team())

    assert [n for _i, n in store.list_departments(conn, a)] == ["Maternity"]
    assert [n for _i, n in store.list_departments(conn, b)] == ["Maternity"]


def test_duplicate_department_name_in_one_facility_rejected(
    conn: store.Connection,
) -> None:
    """Two departments in the same facility cannot share a name."""
    facility_id = store.save_facility(conn, OWNER, "Hosp", kind="departmental")
    store.save_department(conn, facility_id, "ICU", _team())
    with pytest.raises(ValueError, match="already exists in this facility"):
        store.save_department(conn, facility_id, "ICU", _team())


def test_save_department_under_unknown_facility_raises(
    conn: store.Connection,
) -> None:
    """Adding a department to a facility that does not exist fails clearly."""
    with pytest.raises(ValueError, match="no facility with id"):
        store.save_department(conn, 999_999, "ICU", _team())


def test_delete_department_removes_only_that_department(
    conn: store.Connection,
) -> None:
    """Deleting one department leaves its siblings under the facility intact."""
    facility_id = store.save_facility(conn, OWNER, "Hosp", kind="departmental")
    keep = store.save_department(conn, facility_id, "ICU", _team())
    drop = store.save_department(conn, facility_id, "Male Ward", _team())

    store.delete_department(conn, drop)

    assert [name for _id, name in store.list_departments(conn, facility_id)] == ["ICU"]
    assert store.load_department(conn, keep).name == "ICU"
    with pytest.raises(KeyError):
        store.load_department(conn, drop)


def test_delete_unknown_department_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.delete_department(conn, 999_999)


# ---------------------------------------------------------------------------
# Carry-over streaks (on the department's team)
# ---------------------------------------------------------------------------


def test_carry_over_streaks_default_to_zero(conn: store.Connection) -> None:
    """A freshly added team has a zero (cold) carry-over for every nurse."""
    did = _save_unit(conn)
    assert store.load_carry_over_streaks(conn, did) == {
        "A.M. Uukongo": 0,
        "J.P. Fillipus": 0,
        "C.C. Saul": 0,
    }


def test_carry_over_streaks_round_trip(conn: store.Connection) -> None:
    """Set streaks reload exactly; unset nurses stay zero; foreign names are ignored."""
    did = _save_unit(conn)
    store.set_carry_over_streaks(
        conn, did, {"J.P. Fillipus": 6, "C.C. Saul": 2, "Nobody": 5}
    )
    assert store.load_carry_over_streaks(conn, did) == {
        "A.M. Uukongo": 0,  # never set
        "J.P. Fillipus": 6,
        "C.C. Saul": 2,
        # "Nobody" is not on the team → no row updated, nothing stored
    }


def test_carry_over_streaks_unknown_department_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.load_carry_over_streaks(conn, 999)
    with pytest.raises(KeyError):
        store.set_carry_over_streaks(conn, 999, {"X": 1})


# ---------------------------------------------------------------------------
# Last-off answers (spec §6)
# ---------------------------------------------------------------------------

_SEAM = datetime.date(2026, 12, 5)  # a Saturday


def test_last_off_is_empty_until_answered(conn: store.Connection) -> None:
    did = _save_unit(conn)
    assert store.load_last_off(conn, did) == {}


def test_last_off_round_trips_each_answer_kind(conn: store.Connection) -> None:
    did = _save_unit(conn)
    answers = {
        "A.M. Uukongo": LastOff(_SEAM, datetime.date(2026, 12, 2)),
        "J.P. Fillipus": LastOff(_SEAM, _SEAM),
        "C.C. Saul": LastOff(_SEAM, None),
    }
    store.set_last_off(conn, did, {**answers, "Nobody": LastOff(_SEAM, None)})
    assert store.load_last_off(conn, did) == answers


def test_set_last_off_also_writes_the_derived_streak(conn: store.Connection) -> None:
    did = _save_unit(conn)
    store.set_last_off(
        conn,
        did,
        {
            "A.M. Uukongo": LastOff(_SEAM, datetime.date(2026, 12, 2)),
            "C.C. Saul": LastOff(_SEAM, None),
        },
    )
    streaks = store.load_carry_over_streaks(conn, did)
    assert streaks["A.M. Uukongo"] == 3
    assert streaks["C.C. Saul"] == 6


def test_last_off_unknown_department_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.load_last_off(conn, 999)
    with pytest.raises(KeyError):
        store.set_last_off(conn, 999, {"X": LastOff(_SEAM, None)})


def test_last_off_out_of_range_is_refused_by_the_database(
    conn: store.Connection,
) -> None:
    did = _save_unit(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "UPDATE nurse SET last_off_as_of = %s, last_off = %s "
            "WHERE department_id = %s AND name = %s",
            (
                _SEAM,
                _SEAM + datetime.timedelta(days=1),
                did,
                "A.M. Uukongo",
            ),
        )


# ---------------------------------------------------------------------------
# Team building + validation
# ---------------------------------------------------------------------------


def test_add_nurse_extends_the_team(conn: store.Connection) -> None:
    """add_nurse appends to an existing department's team."""
    did = _save_unit(conn, "F")
    store.add_nurse(conn, did, Nurse(name="N.K. Mupunga", rank=Rank.RN))

    names = {n.name for n in store.load_department(conn, did).nurses}
    assert "N.K. Mupunga" in names
    assert len(names) == 4


def test_duplicate_facility_name_rejected(conn: store.Connection) -> None:
    """Two facilities cannot share a name — and the message says so."""
    store.save_combined_facility(conn, OWNER, "Aranos HC", _team())
    with pytest.raises(ValueError, match="already exists"):
        store.save_combined_facility(conn, OWNER, "Aranos HC", _team())


def test_duplicate_nurse_name_rejected_on_save(conn: store.Connection) -> None:
    """A name collision within a team is rejected, leaving no partial facility."""
    clash = [
        Nurse(name="A. Martin", rank=Rank.EN),
        Nurse(name="A. Martin", rank=Rank.RN),
    ]
    with pytest.raises(ValueError, match="unique within a department"):
        store.save_combined_facility(conn, OWNER, "F", clash)
    # The failed save must not have created the facility (transaction rolled back).
    assert store.list_facilities(conn, OWNER) == []


def test_duplicate_nurse_name_rejected_on_add(conn: store.Connection) -> None:
    """add_nurse refuses a name already present in the department."""
    did = _save_unit(conn, "F")
    with pytest.raises(ValueError, match="already has a nurse"):
        store.add_nurse(conn, did, Nurse(name="C.C. Saul", rank=Rank.EN))


def test_department_table_has_no_legal_columns(conn: store.Connection) -> None:
    """The legal envelope is never stored — there is no column to weaken (B1).

    This is the structural lock: because the law isn't a stored column (coverage
    config lives on the department), no saved row, edit, or future settings screen
    can relax it.
    """
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'department'"
    ).fetchall()
    columns = {row[0] for row in rows}
    assert "weekly_hours_cap" not in columns
    assert "max_consecutive_days" not in columns


def test_reloaded_department_yields_statutory_limits(conn: store.Connection) -> None:
    """A RosterInput built from a stored department always gets the statutory law.

    Storage carries only the team (2026-07-14 standard-week ruling — there is
    no editable config anymore); the engine fills the fixed legal envelope
    from STATUTORY_LIMITS by default, so a generated week is bound by the law
    no matter what was (or wasn't) saved.
    """
    did = _save_unit(conn, "Aranos HC")
    loaded = store.load_department(conn, did)

    roster_input = RosterInput(
        week_start=datetime.date(2026, 5, 31),
        nurses=loaded.nurses,
        requests=[],
        leave=[],
    )
    assert roster_input.limits == STATUTORY_LIMITS


def test_load_unknown_department_raises(conn: store.Connection) -> None:
    """Loading a missing id is an explicit KeyError, never a silent None."""
    with pytest.raises(KeyError):
        store.load_department(conn, 999)


def test_load_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.load_facility(conn, 999)


def test_add_nurse_to_unknown_department_raises(conn: store.Connection) -> None:
    """Adding to a missing department fails clearly rather than orphaning a row."""
    with pytest.raises(KeyError):
        store.add_nurse(conn, 999, Nurse(name="X", rank=Rank.EN))


# ---------------------------------------------------------------------------
# Team mutations: remove / update (B2)
# ---------------------------------------------------------------------------


def test_remove_nurse_shrinks_the_team(conn: store.Connection) -> None:
    """A removed nurse is gone from the current team."""
    did = _save_unit(conn, "F")
    store.remove_nurse(conn, did, "C.C. Saul")

    names = {n.name for n in store.load_department(conn, did).nurses}
    assert "C.C. Saul" not in names
    assert len(names) == 2


def test_remove_unknown_nurse_raises(conn: store.Connection) -> None:
    """Removing a nurse who is not on the team is an explicit KeyError."""
    did = _save_unit(conn, "F")
    with pytest.raises(KeyError):
        store.remove_nurse(conn, did, "Nobody")


def test_remove_nurse_unknown_department_raises(conn: store.Connection) -> None:
    """Removing from a missing department fails clearly, not silently."""
    with pytest.raises(KeyError):
        store.remove_nurse(conn, 999, "C.C. Saul")


# --- removing several nurses at once (bulk delete, team page) --------------


def test_remove_nurses_removes_exactly_the_given_names(
    conn: store.Connection,
) -> None:
    """Only the listed nurses go; the rest of the team survives."""
    did = _save_unit(conn, "F")

    removed = store.remove_nurses(conn, did, ["C.C. Saul", "A.M. Uukongo"])

    assert removed == ["A.M. Uukongo", "C.C. Saul"]  # sorted, regardless of input
    names = {n.name for n in store.load_department(conn, did).nurses}
    assert names == {"J.P. Fillipus"}


def test_remove_nurses_ignores_unknown_names(conn: store.Connection) -> None:
    """A nurse already gone (double submit) shrinks the result, never errors."""
    did = _save_unit(conn, "F")

    removed = store.remove_nurses(conn, did, ["C.C. Saul", "Nobody"])

    assert removed == ["C.C. Saul"]


def test_remove_nurses_empty_input_is_a_noop(conn: store.Connection) -> None:
    did = _save_unit(conn, "F")
    assert store.remove_nurses(conn, did, []) == []
    assert len(store.load_department(conn, did).nurses) == 3


def test_remove_nurses_is_department_scoped(conn: store.Connection) -> None:
    """The same name in another department is untouched (tenant safety)."""
    did_a = _save_unit(conn, "A")
    did_b = _save_unit(conn, "B")

    assert store.remove_nurses(conn, did_a, ["C.C. Saul"]) == ["C.C. Saul"]

    assert "C.C. Saul" not in {
        n.name for n in store.load_department(conn, did_a).nurses
    }
    assert "C.C. Saul" in {n.name for n in store.load_department(conn, did_b).nurses}


def test_remove_nurses_unknown_department_raises(conn: store.Connection) -> None:
    """Removing from a missing department fails clearly, not silently."""
    with pytest.raises(KeyError):
        store.remove_nurses(conn, 999, ["C.C. Saul"])


def test_update_nurse_changes_rank(conn: store.Connection) -> None:
    """A rank correction (EN -> RN) survives a reload."""
    did = _save_unit(conn, "F")
    store.update_nurse(conn, did, "C.C. Saul", rank=Rank.RN)

    by_name = {n.name: n for n in store.load_department(conn, did).nurses}
    assert by_name["C.C. Saul"].rank == Rank.RN


def test_update_nurse_changes_midwife_flag(conn: store.Connection) -> None:
    """The midwife flag can be toggled in place (C.C. Saul starts False)."""
    did = _save_unit(conn, "F")
    store.update_nurse(conn, did, "C.C. Saul", is_midwife=True)

    by_name = {n.name: n for n in store.load_department(conn, did).nurses}
    assert by_name["C.C. Saul"].is_midwife is True


def test_update_unknown_nurse_raises(conn: store.Connection) -> None:
    """Updating a nurse who is not on the team is an explicit KeyError."""
    did = _save_unit(conn, "F")
    with pytest.raises(KeyError):
        store.update_nurse(conn, did, "Nobody", rank=Rank.RN)


def test_update_nurse_with_no_fields_raises(conn: store.Connection) -> None:
    """Calling update with nothing to change is a clear ValueError, not a no-op."""
    did = _save_unit(conn, "F")
    with pytest.raises(ValueError, match="nothing to update"):
        store.update_nurse(conn, did, "C.C. Saul")


def test_update_nurse_clears_midwife_flag(conn: store.Connection) -> None:
    """The midwife flag can be turned back off in place (per nurse)."""
    nurses = [Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=True)]
    did = _save_unit(conn, "F", team=nurses)
    store.update_nurse(conn, did, "C.C. Saul", is_midwife=False)

    by_name = {n.name: n for n in store.load_department(conn, did).nurses}
    assert by_name["C.C. Saul"].is_midwife is False


# --- Schema ownership (P2): the store verifies, the migration creates ------


def test_unmigrated_database_is_refused(admin_dsn: str) -> None:
    """A database the migration never reached is refused, never half-used.

    The Postgres analogue of the old SQLite schema-version check: the schema is
    owned by supabase/migrations/, so connect() must fail loudly on a database
    without the tables rather than limp along and corrupt nothing-in-particular.
    (Creating the scratch database takes the admin role.)
    """
    admin = psycopg.connect(admin_dsn, autocommit=True)
    admin.execute("DROP DATABASE IF EXISTS roster_unmigrated_test")
    admin.execute("CREATE DATABASE roster_unmigrated_test")
    admin.close()
    empty_dsn = make_conninfo(admin_dsn, dbname="roster_unmigrated_test")
    with pytest.raises(RuntimeError, match="has not been migrated"):
        store.connect(empty_dsn)


def test_a_database_behind_the_code_is_refused_naming_what_is_missing(
    admin_dsn: str,
) -> None:
    """A migration the code needs but the database never received is refused
    at the first connection, naming the columns and the fix (decision 023).

    On 2026-10-07 the nurse-identity migration was merged but never pushed;
    the old check saw every table present and let the code limp into a 500 on
    every signed-in page. Replaying every migration before that one
    reproduces that database.
    """
    before_identity = sorted(
        p.name for p in MIGRATIONS.glob("*.sql") if p.name < "20261007"
    )
    with scratch_database(admin_dsn, "roster_behind_test") as (conn, scratch_dsn):
        for migration in before_identity:
            apply_migration(conn, migration)
        with pytest.raises(RuntimeError, match="nurse.active") as refused:
            store.connect(scratch_dsn)
    message = str(refused.value)
    assert "roster_nurse.nurse_id" in message and "roster_cell.nurse_id" in message
    assert "supabase db push" in message


# --- Multi-tenancy (P1 schema + P2 owner scoping) ---------------------------

# Each account's rows are written and read through a connection scoped to that
# account (``conn`` for OWNER, ``other_conn`` for OTHER_OWNER): under Row-Level
# Security that is the only connection the rows exist for (tests/test_rls.py).


def test_two_owners_can_each_have_a_facility_with_the_same_name(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Facility names are unique per owner, not globally — two 'Aranos' may exist."""
    store.save_combined_facility(conn, OWNER, "Aranos HC", _team())
    store.save_combined_facility(other_conn, OTHER_OWNER, "Aranos HC", _team())

    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").name == "Aranos HC"
    assert (
        store.load_facility_by_name(other_conn, OTHER_OWNER, "Aranos HC").name
        == "Aranos HC"
    )


def test_listing_is_scoped_to_the_owner(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """An owner's list never shows another owner's facilities."""
    store.save_combined_facility(conn, OWNER, "Mine", _team())
    store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", _team())

    assert [name for _id, name, _kind in store.list_facilities(conn, OWNER)] == ["Mine"]


def test_load_by_name_cannot_reach_another_owners_facility(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Looking up another owner's facility by name is a KeyError, not a leak."""
    store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", _team())
    with pytest.raises(KeyError):
        store.load_facility_by_name(conn, OWNER, "Theirs")


def test_unknown_owner_is_a_clear_error(dsn: str) -> None:
    """Saving under a nonexistent owner names the problem (and the fix).

    The connection is scoped to that owner, as the CLI's would be before
    ``init-dev-owner`` has run: the policy lets her write her own rows, and it
    is the foreign key to ``auth.users`` that then refuses, with the hint.
    """
    ghost = uuid.UUID("00000000-0000-0000-0000-00000000dead")
    conn = store.connect(dsn, owner=ghost)
    try:
        with pytest.raises(ValueError, match="does not exist"):
            store.save_combined_facility(conn, ghost, "F", _team())
    finally:
        conn.close()


# --- rename_nurse (review #3): the seam must survive a rename --------------


def test_rename_migrates_name_across_stored_rosters(conn: store.Connection) -> None:
    """A rename carries the name (and its carry-over streak) into stored rosters."""
    did = _save_unit(conn, "F", team=[Nurse("Old Name", Rank.RN)])
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn,
        did,
        RosterOutput(
            week_start=week,
            grid={"Old Name": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"Old Name": 55},
            ending_streak={"Old Name": 4},
            coverage=[],
            warnings=[],
        ),
    )

    before = store.load_department(conn, did).members

    store.rename_nurse(conn, did, "Old Name", "New Name")

    assert {n.name for n in store.load_department(conn, did).nurses} == {"New Name"}
    stored = store.load_roster(conn, did, week)
    assert stored.ending_streak == {"New Name": 4}  # streak preserved, not reset
    assert "Old Name" not in stored.grid
    assert "New Name" in stored.grid
    # One row changed: the stored week references her id, so it followed.
    after = store.load_department(conn, did).members
    assert [m.id for m in after] == [m.id for m in before]
    assert stored.nurse_ids == {"New Name": before[0].id}


def test_rename_may_not_take_a_departed_colleagues_name_on_a_shared_week(
    conn: store.Connection,
) -> None:
    """'Old' and 'Gone' share a stored week; after Gone leaves, renaming Old to
    'Gone' would show two rows under one name on that week — refused. A new
    hire may still be *added* as 'Gone' (she shares no week with her)."""
    did = _save_unit(conn, "F", team=[Nurse("Old", Rank.RN), Nurse("Gone", Rank.EN)])
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn,
        did,
        RosterOutput(
            week_start=week,
            grid={
                "Old": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2,
                "Gone": [ShiftState.AM] * 5 + [ShiftState.REST] * 2,
            },
            weekly_hours={"Old": 55, "Gone": 30},
            ending_streak={"Old": 5, "Gone": 5},
            coverage=[],
            warnings=[],
        ),
    )
    store.remove_nurse(conn, did, "Gone")

    with pytest.raises(ValueError, match="former team member"):
        store.rename_nurse(conn, did, "Old", "Gone")
    assert {n.name for n in store.load_department(conn, did).nurses} == {"Old"}

    store.add_nurse(conn, did, Nurse("Gone", Rank.EN))
    assert {n.name for n in store.load_department(conn, did).nurses} == {"Old", "Gone"}


def test_rename_to_an_existing_name_is_rejected(conn: store.Connection) -> None:
    did = _save_unit(conn, "F", team=[Nurse("A", Rank.RN), Nurse("B", Rank.EN)])
    with pytest.raises(ValueError, match="already has a nurse"):
        store.rename_nurse(conn, did, "A", "B")
    # The failed rename changed nothing.
    assert {n.name for n in store.load_department(conn, did).nurses} == {"A", "B"}


def test_rename_unknown_nurse_raises_keyerror(conn: store.Connection) -> None:
    did = _save_unit(conn, "F", team=[Nurse("A", Rank.RN)])
    with pytest.raises(KeyError):
        store.rename_nurse(conn, did, "Ghost", "X")


# --- account data rights: export + delete (checklist §6 / §13) ---------------


def test_export_round_trips_an_owners_data(conn: store.Connection) -> None:
    """The export carries the owner's facility, its department, team, week."""
    did = _save_unit(
        conn,
        "Aranos HC",
        team=[Nurse("J.P. Fillipus", Rank.RN), Nurse("C.C. Saul", Rank.EN)],
    )
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn,
        did,
        RosterOutput(
            week_start=week,
            grid={
                "J.P. Fillipus": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2,
                "C.C. Saul": [ShiftState.AM] * 5 + [ShiftState.REST] * 2,
            },
            weekly_hours={"J.P. Fillipus": 55, "C.C. Saul": 30},
            ending_streak={"J.P. Fillipus": 5, "C.C. Saul": 0},
            coverage=[],
            warnings=[],
        ),
    )

    export = store.export_owner_data(conn, OWNER)

    assert export["owner_id"] == str(OWNER)
    assert len(export["facilities"]) == 1
    facility = export["facilities"][0]
    assert facility["name"] == "Aranos HC"
    assert facility["kind"] == "combined"
    department = facility["departments"][0]
    assert {n["name"] for n in department["nurses"]} == {"J.P. Fillipus", "C.C. Saul"}
    assert department["rosters"][0]["week_start"] == "2026-05-31"
    assert "planned_target" not in department["rosters"][0]
    assert department["rosters"][0]["grid"]["J.P. Fillipus"][0] == ShiftState.FULL.value
    assert export["format"] == store.EXPORT_FORMAT
    assert all(n["active"] is True for n in department["nurses"])
    assert store.EXPORT_FORMAT == 6
    assert facility["holiday_marks"] == []
    assert department["rosters"][0]["leave_kinds"] == {}
    assert all(
        n["last_off_as_of"] is None and n["last_off"] is None
        for n in department["nurses"]
    )
    # It must be plain JSON — no custom encoder needed (dates/enums are strings).
    json.dumps(export)


def test_export_carries_the_facility_holiday_marks(conn: store.Connection) -> None:
    """Her own holiday marks change double-pay history, so they are her data."""
    facility_id = store.save_facility(conn, OWNER, "Aranos HC")
    store.set_holiday_mark(conn, facility_id, datetime.date(2026, 12, 24), True)
    store.set_holiday_mark(conn, facility_id, datetime.date(2026, 12, 26), False)

    [facility] = store.export_owner_data(conn, OWNER)["facilities"]
    assert facility["holiday_marks"] == [
        {"day": "2026-12-24", "is_holiday": True},
        {"day": "2026-12-26", "is_holiday": False},
    ]


def test_export_carries_all_departments_of_a_departmental_facility(
    conn: store.Connection,
) -> None:
    """A departmental facility exports every one of its departments."""
    facility_id = store.save_facility(conn, OWNER, "Hosp", kind="departmental")
    store.save_department(conn, facility_id, "ICU", _team())
    store.save_department(conn, facility_id, "Male Ward", _team())

    export = store.export_owner_data(conn, OWNER)
    facility = export["facilities"][0]
    assert facility["kind"] == "departmental"
    assert {d["name"] for d in facility["departments"]} == {"ICU", "Male Ward"}


def test_export_returns_only_the_requested_owners_data(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Two owners' data never bleeds across — the export is strictly owner-scoped."""
    store.save_combined_facility(conn, OWNER, "Mine", _team())
    store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", _team())

    mine = store.export_owner_data(conn, OWNER)
    theirs = store.export_owner_data(other_conn, OTHER_OWNER)

    assert [f["name"] for f in mine["facilities"]] == ["Mine"]
    assert [f["name"] for f in theirs["facilities"]] == ["Theirs"]
    # The whole serialised export of one owner must not mention the other's data.
    assert "Theirs" not in json.dumps(mine)


def test_export_of_an_owner_with_nothing_is_empty_not_an_error(
    conn: store.Connection,
) -> None:
    """A brand-new owner exports cleanly: an empty facilities list, no crash."""
    export = store.export_owner_data(conn, OWNER)
    assert export["facilities"] == []


def test_delete_removes_only_the_owners_data(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Deleting one owner's data leaves another owner's facilities untouched."""
    store.save_combined_facility(conn, OWNER, "Mine", _team())
    store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", _team())

    removed = store.delete_all_owner_data(conn, OWNER)

    assert removed == 1
    assert store.list_facilities(conn, OWNER) == []
    # The other owner's facility (and its team) survive.
    assert [
        name for _id, name, _kind in store.list_facilities(other_conn, OTHER_OWNER)
    ] == ["Theirs"]


def test_delete_cascades_through_department_team_and_rosters(
    conn: store.Connection,
) -> None:
    """Deleting a facility takes its department, nurses and rosters (FK cascade)."""
    did = _save_unit(conn, "F", team=[Nurse("A. Martin", Rank.RN)])
    week = datetime.date(2026, 1, 4)
    store.save_roster(
        conn,
        did,
        RosterOutput(
            week_start=week,
            grid={"A. Martin": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"A. Martin": 55},
            ending_streak={"A. Martin": 0},
            coverage=[],
            warnings=[],
        ),
    )

    store.delete_all_owner_data(conn, OWNER)

    # No orphaned rows in any table.
    for table in (
        "facility",
        "department",
        "nurse",
        "roster",
        "roster_nurse",
        "roster_cell",
    ):
        count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
        assert count is not None and count[0] == 0, table


def test_delete_of_an_owner_with_nothing_is_a_noop(conn: store.Connection) -> None:
    """Deleting an owner who stored nothing removes zero facilities, no error."""
    assert store.delete_all_owner_data(conn, OWNER) == 0


# --- delete_facility: one facility, owner-scoped (account-page work) ----------


def test_delete_facility_removes_only_that_facility(conn: store.Connection) -> None:
    """Deleting one facility takes its department + rosters and leaves the rest."""
    keep_fid, keep_did = store.save_combined_facility(conn, OWNER, "Keep", _team())
    drop_fid, drop_did = store.save_combined_facility(
        conn, OWNER, "Drop", [Nurse("A. Martin", Rank.RN)]
    )
    week = datetime.date(2026, 1, 4)
    store.save_roster(
        conn,
        drop_did,
        RosterOutput(
            week_start=week,
            grid={"A. Martin": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"A. Martin": 55},
            ending_streak={"A. Martin": 0},
            coverage=[],
            warnings=[],
        ),
    )

    store.delete_facility(conn, OWNER, drop_fid)

    # Only "Drop" is gone; "Keep" and its whole team survive.
    assert [name for _id, name, _kind in store.list_facilities(conn, OWNER)] == ["Keep"]
    assert len(store.load_department(conn, keep_did).nurses) == 3
    with pytest.raises(KeyError):
        store.load_facility(conn, drop_fid)
    # "Drop"'s child rows cascaded away — nothing orphaned under its department.
    for table in ("nurse", "roster"):
        count = conn.execute(
            f"SELECT count(*) FROM {table} WHERE department_id = %s",  # noqa: S608
            (drop_did,),
        ).fetchone()
        assert count is not None and count[0] == 0, table


def test_delete_facility_is_owner_scoped(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """One owner cannot delete another owner's facility — it raises and survives."""
    theirs_fid, _did = store.save_combined_facility(
        other_conn, OTHER_OWNER, "Theirs", _team()
    )
    with pytest.raises(KeyError):
        store.delete_facility(conn, OWNER, theirs_fid)
    # Still there for its real owner — the cross-account delete was refused.
    assert store.load_facility(other_conn, theirs_fid).name == "Theirs"


def test_delete_unknown_facility_raises(conn: store.Connection) -> None:
    """Deleting a facility id that doesn't exist is a KeyError, never a silent no-op."""
    with pytest.raises(KeyError):
        store.delete_facility(conn, OWNER, 999_999)


# --- the coverage target left no column behind (2026-07-14 ruling) ----------
# The per-week target choice and the per-department target/floor were
# abolished when the standard week became law; fix 4's migration dropped the
# three columns the store had kept writing constants to.


def test_no_coverage_column_survives(conn: store.Connection) -> None:
    """Coverage is law (engine.config), so there is no column to weaken."""
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name IN ('department', 'roster')"
    ).fetchall()
    columns = {(row[0], row[1]) for row in rows}
    assert ("department", "coverage_target") not in columns
    assert ("department", "coverage_floor") not in columns
    assert ("roster", "planned_target") not in columns


# --- short_staffed: facility standing declaration (rulings D2/D3) --------


def test_short_staffed_defaults_false(conn: store.Connection) -> None:
    """A new facility defaults to short_staffed=False."""
    department_id = _save_unit(conn)
    dept = store.load_department(conn, department_id)
    assert store.load_facility(conn, dept.facility_id).short_staffed is False


def test_set_short_staffed_round_trip(conn: store.Connection) -> None:
    """Setting short_staffed persists and both loaders see the change."""
    department_id = _save_unit(conn)
    dept = store.load_department(conn, department_id)
    store.set_short_staffed(conn, dept.facility_id, True)
    assert store.load_facility(conn, dept.facility_id).short_staffed is True
    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").short_staffed is True
    store.set_short_staffed(conn, dept.facility_id, False)
    assert store.load_facility(conn, dept.facility_id).short_staffed is False


def test_set_short_staffed_unknown_facility_raises(conn: store.Connection) -> None:
    """Setting short_staffed on a nonexistent facility raises KeyError."""
    with pytest.raises(KeyError):
        store.set_short_staffed(conn, 999_999, True)


def _week_with_leave(week: datetime.date) -> RosterOutput:
    """A week where J.P. is on leave Sun–Tue and C.C. works throughout."""
    return RosterOutput(
        week_start=week,
        grid={
            "J.P. Fillipus": [ShiftState.LEAVE] * 3 + [ShiftState.FULL] * 4,
            "C.C. Saul": [ShiftState.AM] * 5 + [ShiftState.REST] * 2,
        },
        weekly_hours={"J.P. Fillipus": 44, "C.C. Saul": 30},
        ending_streak={"J.P. Fillipus": 4, "C.C. Saul": 0},
        coverage=[],
        warnings=[],
    )


def _leave_unit(conn: store.Connection) -> int:
    return _save_unit(
        conn,
        "Aranos HC",
        team=[Nurse("J.P. Fillipus", Rank.RN), Nurse("C.C. Saul", Rank.EN)],
    )


def test_leave_kind_round_trips_with_the_week(conn: store.Connection) -> None:
    """Decision 039: the stored week keeps what kind of leave each day was."""
    did = _leave_unit(conn)
    week = datetime.date(2026, 5, 31)
    kinds = {
        "J.P. Fillipus": {0: LeaveType.SICK, 1: LeaveType.SICK, 2: LeaveType.WORKSHOP}
    }
    store.save_roster(conn, did, _week_with_leave(week), kinds)

    stored = store.load_roster(conn, did, week)

    assert stored.leave_kinds == kinds
    export = store.export_owner_data(conn, OWNER)
    roster = export["facilities"][0]["departments"][0]["rosters"][0]
    assert roster["leave_kinds"] == {
        "J.P. Fillipus": {"0": "sick", "1": "sick", "2": "workshop"}
    }


def test_a_week_saved_without_kinds_reads_back_none(conn: store.Connection) -> None:
    """Weeks stored before kinds were kept read back with no kind — plain Leave."""
    did = _leave_unit(conn)
    week = datetime.date(2026, 5, 31)
    store.save_roster(conn, did, _week_with_leave(week))

    stored = store.load_roster(conn, did, week)

    assert stored.leave_kinds == {}


def test_a_kind_is_never_written_on_a_day_that_is_not_leave(
    conn: store.Connection,
) -> None:
    """A kind given for a worked day is dropped, not stored against the shift."""
    did = _leave_unit(conn)
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn, did, _week_with_leave(week), {"C.C. Saul": {0: LeaveType.ANNUAL}}
    )

    stored = store.load_roster(conn, did, week)

    assert stored.leave_kinds == {}


def test_the_database_refuses_a_kind_on_a_worked_day(conn: store.Connection) -> None:
    did = _leave_unit(conn)
    week = datetime.date(2026, 5, 31)
    roster_id = store.save_roster(conn, did, _week_with_leave(week))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "UPDATE roster_cell SET leave_type = 'sick' "
            "WHERE roster_id = %s AND shift <> 'Leave'",
            (roster_id,),
        )


# ---------------------------------------------------------------------------
# Facility holiday marks (decision 042)
# ---------------------------------------------------------------------------


def test_holiday_marks_round_trip(conn: store.Connection) -> None:
    facility_id, _ = store.save_combined_facility(
        conn, OWNER, "F", [Nurse("A", Rank.RN)]
    )
    added, removed = datetime.date(2027, 5, 24), datetime.date(2027, 5, 25)
    store.set_holiday_mark(conn, facility_id, added, True)
    store.set_holiday_mark(conn, facility_id, removed, False)
    assert store.load_holiday_marks(conn, facility_id) == {added: True, removed: False}

    store.set_holiday_mark(conn, facility_id, added, False)  # an upsert, not a dup
    store.clear_holiday_mark(conn, facility_id, removed)
    assert store.load_holiday_marks(conn, facility_id) == {added: False}


def test_holiday_marks_go_with_their_facility(conn: store.Connection) -> None:
    facility_id, _ = store.save_combined_facility(
        conn, OWNER, "F", [Nurse("A", Rank.RN)]
    )
    store.set_holiday_mark(conn, facility_id, datetime.date(2027, 5, 24), True)
    store.delete_facility(conn, OWNER, facility_id)
    row = conn.execute("SELECT count(*) FROM facility_holiday").fetchone()
    assert row is not None and row[0] == 0


def test_holiday_mark_on_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.set_holiday_mark(conn, 999_999, datetime.date(2027, 5, 24), True)


# --- monthly view: facility setting, nudge dismissal (decision 043) --------


def _one_week(week: datetime.date) -> RosterOutput:
    """A minimal stored week for range queries: one RN, five fulls."""
    return RosterOutput(
        week_start=week,
        grid={"J.P. Fillipus": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
        weekly_hours={"J.P. Fillipus": 55},
        ending_streak={"J.P. Fillipus": 0},
        coverage=[],
        warnings=[],
    )


def test_monthly_view_defaults_off_and_toggles(conn: store.Connection) -> None:
    """Off for every facility until its in-charge turns it on."""
    facility_id = store.load_department(conn, _save_unit(conn)).facility_id
    assert store.load_facility(conn, facility_id).monthly_view is False
    store.set_monthly_view(conn, facility_id, True)
    assert store.load_facility(conn, facility_id).monthly_view is True
    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").monthly_view is True
    store.set_monthly_view(conn, facility_id, False)
    assert store.load_facility(conn, facility_id).monthly_view is False


def test_set_monthly_view_unknown_facility_raises(conn: store.Connection) -> None:
    """A stale id never silently no-ops."""
    with pytest.raises(KeyError):
        store.set_monthly_view(conn, 999_999, True)


def test_nudge_dismissal_is_stored_as_first_of_month(conn: store.Connection) -> None:
    """Dismissed on the 27th means dismissed for that month."""
    facility_id = store.load_department(conn, _save_unit(conn)).facility_id
    assert store.load_facility(conn, facility_id).monthly_nudge_dismissed is None
    store.set_monthly_nudge_dismissed(conn, facility_id, datetime.date(2026, 12, 27))
    loaded = store.load_facility(conn, facility_id)
    assert loaded.monthly_nudge_dismissed == datetime.date(2026, 12, 1)
    with pytest.raises(KeyError):
        store.set_monthly_nudge_dismissed(conn, 999_999, datetime.date(2026, 12, 1))


def test_load_rosters_between_is_inclusive_and_oldest_first(
    conn: store.Connection,
) -> None:
    """Both ends included, nothing outside, oldest first."""
    department_id = _save_unit(conn)
    for day in (31, 7, 14, 21):
        month = 5 if day == 31 else 6
        store.save_roster(
            conn, department_id, _one_week(datetime.date(2026, month, day))
        )

    weeks = store.load_rosters_between(
        conn, department_id, datetime.date(2026, 6, 7), datetime.date(2026, 6, 14)
    )

    assert [w.week_start for w in weeks] == [
        datetime.date(2026, 6, 7),
        datetime.date(2026, 6, 14),
    ]
    assert weeks[0].grid["J.P. Fillipus"][0] is ShiftState.FULL


def test_export_carries_monthly_view(conn: store.Connection) -> None:
    """Her standing setting is her data (export format 6)."""
    facility_id = store.save_facility(conn, OWNER, "Aranos HC")
    store.set_monthly_view(conn, facility_id, True)

    export = store.export_owner_data(conn, OWNER)

    assert export["format"] == 6
    assert export["facilities"][0]["monthly_view"] is True
