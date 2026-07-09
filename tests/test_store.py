"""Tests for app.store — facility/team persistence (A1, Postgres since P2).

These prove the round-trip is lossless (what you save is what you load) and that
the per-facility name-uniqueness rule is enforced, not silently accepted. Each
test runs against the local Supabase Postgres, truncated per test (the shared
``conn`` fixture in conftest).
"""

import datetime
import json
import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app import store
from engine.config import STATUTORY_LIMITS, FacilityConfig
from engine.model import Nurse, Rank, RosterInput, RosterOutput, ShiftState
from tests.conftest import OWNER


def _team() -> list[Nurse]:
    """A small mixed team: one SRN, one RN, one EN (a non-midwife among them)."""
    return [
        Nurse(name="A.M. Uukongo", rank=Rank.SRN),
        Nurse(name="J.P. Fillipus", rank=Rank.RN),
        Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=False),
    ]


def test_carry_over_streaks_default_to_zero(conn: store.Connection) -> None:
    """A freshly added team has a zero (cold) carry-over for every nurse."""
    facility_id = store.save_facility(
        conn, OWNER, "Aranos HC", FacilityConfig(), _team()
    )
    assert store.load_carry_over_streaks(conn, facility_id) == {
        "A.M. Uukongo": 0,
        "J.P. Fillipus": 0,
        "C.C. Saul": 0,
    }


def test_carry_over_streaks_round_trip(conn: store.Connection) -> None:
    """Set streaks reload exactly; unset nurses stay zero; foreign names are ignored."""
    facility_id = store.save_facility(
        conn, OWNER, "Aranos HC", FacilityConfig(), _team()
    )
    store.set_carry_over_streaks(
        conn, facility_id, {"J.P. Fillipus": 6, "C.C. Saul": 2, "Nobody": 5}
    )
    assert store.load_carry_over_streaks(conn, facility_id) == {
        "A.M. Uukongo": 0,  # never set
        "J.P. Fillipus": 6,
        "C.C. Saul": 2,
        # "Nobody" is not on the team → no row updated, nothing stored
    }


def test_carry_over_streaks_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.load_carry_over_streaks(conn, 999)
    with pytest.raises(KeyError):
        store.set_carry_over_streaks(conn, 999, {"X": 1})


def test_update_facility_config_round_trips(conn: store.Connection) -> None:
    """The editable coverage settings can be changed and reload exactly."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    store.update_facility_config(
        conn, fid, FacilityConfig(coverage_target=5, coverage_floor=2)
    )
    reloaded = store.load_facility(conn, fid).config
    assert reloaded == FacilityConfig(coverage_target=5, coverage_floor=2)


def test_update_facility_config_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.update_facility_config(conn, 999, FacilityConfig())


def test_save_then_load_round_trips(conn: store.Connection) -> None:
    """A saved facility reloads with the identical config and team."""
    config = FacilityConfig(coverage_target=4, coverage_floor=3)
    facility_id = store.save_facility(conn, OWNER, "Aranos HC", config, _team())

    loaded = store.load_facility(conn, facility_id)

    assert loaded.id == facility_id
    assert loaded.name == "Aranos HC"
    assert loaded.config == config
    # _load_nurses orders by name, so compare against the same ordering.
    assert loaded.nurses == sorted(_team(), key=lambda n: n.name)


def test_is_midwife_flag_survives_round_trip(conn: store.Connection) -> None:
    """The flag is a native boolean column and must come back as a real bool."""
    nurses = [
        Nurse(name="Midwife", rank=Rank.EN, is_midwife=True),
        Nurse(name="Accoucheur", rank=Rank.EN, is_midwife=False),
    ]
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), nurses)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}

    assert by_name["Midwife"].is_midwife is True
    assert by_name["Accoucheur"].is_midwife is False


def test_load_by_name(conn: store.Connection) -> None:
    """A facility can be fetched by its name as well as its id."""
    store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())
    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").name == "Aranos HC"


def test_add_nurse_extends_the_team(conn: store.Connection) -> None:
    """add_nurse appends to an existing facility's team."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    store.add_nurse(conn, fid, Nurse(name="N.K. Mupunga", rank=Rank.RN))

    names = {n.name for n in store.load_facility(conn, fid).nurses}
    assert "N.K. Mupunga" in names
    assert len(names) == 4


def test_list_facilities(conn: store.Connection) -> None:
    """Every saved facility is listed as (id, name, group), ordered by name."""
    store.save_facility(conn, OWNER, "Bravo", FacilityConfig(), _team())
    store.save_facility(conn, OWNER, "Alpha", FacilityConfig(), _team())
    assert [name for _id, name, _group in store.list_facilities(conn, OWNER)] == [
        "Alpha",
        "Bravo",
    ]


def test_facility_group_round_trip(conn: store.Connection) -> None:
    """The optional larger-facility label survives save -> load, by id and by name."""
    fid = store.save_facility(
        conn,
        OWNER,
        "Maternity",
        FacilityConfig(),
        _team(),
        facility_group="Katutura Health Centre",
    )
    fac = store.load_facility(conn, fid)
    assert fac.facility_group == "Katutura Health Centre"
    assert fac.display_name == "Katutura Health Centre — Maternity"
    by_name = store.load_facility_by_name(conn, OWNER, "Maternity")
    assert by_name.facility_group == "Katutura Health Centre"


def test_facility_group_defaults_to_none(conn: store.Connection) -> None:
    """A facility saved without a label is standalone: no group, plain display name."""
    fid = store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())
    fac = store.load_facility(conn, fid)
    assert fac.facility_group is None
    assert fac.display_name == "Aranos HC"


def test_duplicate_facility_name_rejected(conn: store.Connection) -> None:
    """Two facilities cannot share a name — and the message says so."""
    store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="already exists"):
        store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())


def test_duplicate_nurse_name_rejected_on_save(conn: store.Connection) -> None:
    """A name collision within a team is rejected, leaving no partial facility."""
    clash = [
        Nurse(name="A. Martin", rank=Rank.EN),
        Nurse(name="A. Martin", rank=Rank.RN),
    ]
    with pytest.raises(ValueError, match="unique within a facility"):
        store.save_facility(conn, OWNER, "F", FacilityConfig(), clash)
    # The failed save must not have created the facility (transaction rolled back).
    assert store.list_facilities(conn, OWNER) == []


def test_duplicate_nurse_name_rejected_on_add(conn: store.Connection) -> None:
    """add_nurse refuses a name already present in the facility."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="already has a nurse"):
        store.add_nurse(conn, fid, Nurse(name="C.C. Saul", rank=Rank.EN))


def test_facility_table_has_no_legal_columns(conn: store.Connection) -> None:
    """The legal envelope is never stored — there is no column to weaken (B1).

    This is the structural lock: because the law isn't a facility column, no
    saved row, edit, or future settings screen can relax it.
    """
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'facility'"
    ).fetchall()
    columns = {row[0] for row in rows}
    assert "weekly_hours_cap" not in columns
    assert "max_consecutive_days" not in columns


def test_reloaded_facility_yields_statutory_limits(conn: store.Connection) -> None:
    """A RosterInput built from a stored facility always gets the statutory law.

    Storage carries only the editable config; the engine fills the fixed legal
    envelope from STATUTORY_LIMITS, so a generated week is bound by the law no
    matter what was (or wasn't) saved.
    """
    facility_id = store.save_facility(
        conn, OWNER, "Aranos HC", FacilityConfig(), _team()
    )
    loaded = store.load_facility(conn, facility_id)

    roster_input = RosterInput(
        week_start=datetime.date(2026, 5, 31),
        nurses=loaded.nurses,
        carry_over={},
        requests=[],
        leave=[],
        config=loaded.config,
    )
    assert roster_input.limits == STATUTORY_LIMITS


def test_load_unknown_facility_raises(conn: store.Connection) -> None:
    """Loading a missing id is an explicit KeyError, never a silent None."""
    with pytest.raises(KeyError):
        store.load_facility(conn, 999)


def test_add_nurse_to_unknown_facility_raises(conn: store.Connection) -> None:
    """Adding to a missing facility fails clearly rather than orphaning a row."""
    with pytest.raises(KeyError):
        store.add_nurse(conn, 999, Nurse(name="X", rank=Rank.EN))


# ---------------------------------------------------------------------------
# Team mutations: remove / update (B2)
# ---------------------------------------------------------------------------


def test_remove_nurse_shrinks_the_team(conn: store.Connection) -> None:
    """A removed nurse is gone from the current team."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    store.remove_nurse(conn, fid, "C.C. Saul")

    names = {n.name for n in store.load_facility(conn, fid).nurses}
    assert "C.C. Saul" not in names
    assert len(names) == 2


def test_remove_unknown_nurse_raises(conn: store.Connection) -> None:
    """Removing a nurse who is not on the team is an explicit KeyError."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    with pytest.raises(KeyError):
        store.remove_nurse(conn, fid, "Nobody")


def test_remove_nurse_unknown_facility_raises(conn: store.Connection) -> None:
    """Removing from a missing facility fails clearly, not silently."""
    with pytest.raises(KeyError):
        store.remove_nurse(conn, 999, "C.C. Saul")


def test_update_nurse_changes_rank(conn: store.Connection) -> None:
    """A rank correction (EN -> RN) survives a reload."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    store.update_nurse(conn, fid, "C.C. Saul", rank=Rank.RN)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].rank == Rank.RN


def test_update_nurse_changes_midwife_flag(conn: store.Connection) -> None:
    """The midwife flag can be toggled in place (C.C. Saul starts False)."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    store.update_nurse(conn, fid, "C.C. Saul", is_midwife=True)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].is_midwife is True


def test_update_unknown_nurse_raises(conn: store.Connection) -> None:
    """Updating a nurse who is not on the team is an explicit KeyError."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    with pytest.raises(KeyError):
        store.update_nurse(conn, fid, "Nobody", rank=Rank.RN)


def test_update_nurse_with_no_fields_raises(conn: store.Connection) -> None:
    """Calling update with nothing to change is a clear ValueError, not a no-op."""
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="nothing to update"):
        store.update_nurse(conn, fid, "C.C. Saul")


def test_update_nurse_clears_midwife_flag(conn: store.Connection) -> None:
    """The midwife flag can be turned back off in place (per nurse)."""
    nurses = [Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=True)]
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), nurses)
    store.update_nurse(conn, fid, "C.C. Saul", is_midwife=False)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].is_midwife is False


# --- Schema ownership (P2): the store verifies, the migration creates ------


def test_unmigrated_database_is_refused(dsn: str) -> None:
    """A database the migration never reached is refused, never half-used.

    The Postgres analogue of the old SQLite schema-version check: the schema is
    owned by supabase/migrations/, so connect() must fail loudly on a database
    without the tables rather than limp along and corrupt nothing-in-particular.
    """
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute("DROP DATABASE IF EXISTS roster_unmigrated_test")
    admin.execute("CREATE DATABASE roster_unmigrated_test")
    admin.close()
    empty_dsn = make_conninfo(dsn, dbname="roster_unmigrated_test")
    with pytest.raises(RuntimeError, match="has not been migrated"):
        store.connect(empty_dsn)


# --- Multi-tenancy (P1 schema + P2 owner scoping) ---------------------------

_OTHER_OWNER = uuid.UUID("00000000-0000-0000-0000-000000000002")


def _ensure_other_owner(conn: store.Connection) -> None:
    """A second account to prove owner scoping against (local auth.users row)."""
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
        (_OTHER_OWNER,),
    )


def test_two_owners_can_each_have_a_facility_with_the_same_name(
    conn: store.Connection,
) -> None:
    """Facility names are unique per owner, not globally — two 'Aranos' may exist."""
    _ensure_other_owner(conn)
    store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())
    store.save_facility(conn, _OTHER_OWNER, "Aranos HC", FacilityConfig(), _team())

    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").name == "Aranos HC"
    assert (
        store.load_facility_by_name(conn, _OTHER_OWNER, "Aranos HC").name == "Aranos HC"
    )


def test_listing_is_scoped_to_the_owner(conn: store.Connection) -> None:
    """An owner's list never shows another owner's facilities."""
    _ensure_other_owner(conn)
    store.save_facility(conn, OWNER, "Mine", FacilityConfig(), _team())
    store.save_facility(conn, _OTHER_OWNER, "Theirs", FacilityConfig(), _team())

    assert [name for _id, name, _group in store.list_facilities(conn, OWNER)] == [
        "Mine"
    ]


def test_load_by_name_cannot_reach_another_owners_facility(
    conn: store.Connection,
) -> None:
    """Looking up another owner's facility by name is a KeyError, not a leak."""
    _ensure_other_owner(conn)
    store.save_facility(conn, _OTHER_OWNER, "Theirs", FacilityConfig(), _team())
    with pytest.raises(KeyError):
        store.load_facility_by_name(conn, OWNER, "Theirs")


def test_unknown_owner_is_a_clear_error(conn: store.Connection) -> None:
    """Saving under a nonexistent owner names the problem (and the fix)."""
    ghost = uuid.UUID("00000000-0000-0000-0000-00000000dead")
    with pytest.raises(ValueError, match="does not exist"):
        store.save_facility(conn, ghost, "F", FacilityConfig(), _team())


# --- rename_nurse (review #3): the seam must survive a rename --------------


def test_rename_migrates_name_across_stored_rosters(conn: store.Connection) -> None:
    """A rename carries the name (and its carry-over streak) into stored rosters."""
    fid = store.save_facility(
        conn, OWNER, "F", FacilityConfig(), [Nurse("Old Name", Rank.RN)]
    )
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn,
        fid,
        RosterOutput(
            week_start=week,
            grid={"Old Name": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"Old Name": 55},
            ending_streak={"Old Name": 4},
            coverage=[],
            warnings=[],
        ),
    )

    store.rename_nurse(conn, fid, "Old Name", "New Name")

    assert {n.name for n in store.load_facility(conn, fid).nurses} == {"New Name"}
    stored = store.load_roster(conn, fid, week)
    assert stored.ending_streak == {"New Name": 4}  # streak preserved, not reset
    assert "Old Name" not in stored.grid
    assert "New Name" in stored.grid


def test_rename_to_an_existing_name_is_rejected(conn: store.Connection) -> None:
    fid = store.save_facility(
        conn, OWNER, "F", FacilityConfig(), [Nurse("A", Rank.RN), Nurse("B", Rank.EN)]
    )
    with pytest.raises(ValueError, match="already has a nurse"):
        store.rename_nurse(conn, fid, "A", "B")
    # The failed rename changed nothing.
    assert {n.name for n in store.load_facility(conn, fid).nurses} == {"A", "B"}


def test_rename_unknown_nurse_raises_keyerror(conn: store.Connection) -> None:
    fid = store.save_facility(conn, OWNER, "F", FacilityConfig(), [Nurse("A", Rank.RN)])
    with pytest.raises(KeyError):
        store.rename_nurse(conn, fid, "Ghost", "X")


# --- account data rights: export + delete (checklist §6 / §13) ---------------


def test_export_round_trips_an_owners_data(conn: store.Connection) -> None:
    """The export carries the owner's facility, settings, team and saved week."""
    fid = store.save_facility(
        conn,
        OWNER,
        "Aranos HC",
        FacilityConfig(coverage_target=4, coverage_floor=3),
        [Nurse("J.P. Fillipus", Rank.RN), Nurse("C.C. Saul", Rank.EN)],
    )
    week = datetime.date(2026, 5, 31)
    store.save_roster(
        conn,
        fid,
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
    assert facility["coverage_target"] == 4 and facility["coverage_floor"] == 3
    assert {n["name"] for n in facility["nurses"]} == {"J.P. Fillipus", "C.C. Saul"}
    assert facility["rosters"][0]["week_start"] == "2026-05-31"
    assert facility["rosters"][0]["grid"]["J.P. Fillipus"][0] == ShiftState.FULL.value
    # It must be plain JSON — no custom encoder needed (dates/enums are strings).
    json.dumps(export)


def test_export_returns_only_the_requested_owners_data(
    conn: store.Connection,
) -> None:
    """Two owners' data never bleeds across — the export is strictly owner-scoped."""
    _ensure_other_owner(conn)
    store.save_facility(conn, OWNER, "Mine", FacilityConfig(), _team())
    store.save_facility(conn, _OTHER_OWNER, "Theirs", FacilityConfig(), _team())

    mine = store.export_owner_data(conn, OWNER)
    theirs = store.export_owner_data(conn, _OTHER_OWNER)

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


def test_delete_removes_only_the_owners_data(conn: store.Connection) -> None:
    """Deleting one owner's data leaves another owner's facilities untouched."""
    _ensure_other_owner(conn)
    store.save_facility(conn, OWNER, "Mine", FacilityConfig(), _team())
    store.save_facility(conn, _OTHER_OWNER, "Theirs", FacilityConfig(), _team())

    removed = store.delete_all_owner_data(conn, OWNER)

    assert removed == 1
    assert store.list_facilities(conn, OWNER) == []
    # The other owner's facility (and its team) survive.
    assert [
        name for _id, name, _group in store.list_facilities(conn, _OTHER_OWNER)
    ] == ["Theirs"]


def test_delete_cascades_through_team_and_rosters(conn: store.Connection) -> None:
    """Deleting a facility takes its nurses and saved rosters with it (FK cascade)."""
    fid = store.save_facility(
        conn, OWNER, "F", FacilityConfig(), [Nurse("A. Martin", Rank.RN)]
    )
    week = datetime.date(2026, 1, 4)
    store.save_roster(
        conn,
        fid,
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

    # No orphaned rows in any child table.
    for table in ("facility", "nurse", "roster", "roster_nurse", "roster_cell"):
        count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
        assert count is not None and count[0] == 0, table


def test_delete_of_an_owner_with_nothing_is_a_noop(conn: store.Connection) -> None:
    """Deleting an owner who stored nothing removes zero facilities, no error."""
    assert store.delete_all_owner_data(conn, OWNER) == 0


# --- delete_facility: one facility, owner-scoped (account-page work) ----------


def test_delete_facility_removes_only_that_facility(conn: store.Connection) -> None:
    """Deleting one facility takes its team + rosters and leaves the rest intact."""
    keep = store.save_facility(conn, OWNER, "Keep", FacilityConfig(), _team())
    drop = store.save_facility(
        conn, OWNER, "Drop", FacilityConfig(), [Nurse("A. Martin", Rank.RN)]
    )
    week = datetime.date(2026, 1, 4)
    store.save_roster(
        conn,
        drop,
        RosterOutput(
            week_start=week,
            grid={"A. Martin": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"A. Martin": 55},
            ending_streak={"A. Martin": 0},
            coverage=[],
            warnings=[],
        ),
    )

    store.delete_facility(conn, OWNER, drop)

    # Only "Drop" is gone; "Keep" and its whole team survive.
    assert [name for _id, name, _group in store.list_facilities(conn, OWNER)] == [
        "Keep"
    ]
    assert len(store.load_facility(conn, keep).nurses) == 3
    with pytest.raises(KeyError):
        store.load_facility(conn, drop)
    # "Drop"'s child rows cascaded away — nothing orphaned under its id.
    for table, column in (("nurse", "facility_id"), ("roster", "facility_id")):
        count = conn.execute(
            f"SELECT count(*) FROM {table} WHERE {column} = %s",  # noqa: S608
            (drop,),
        ).fetchone()
        assert count is not None and count[0] == 0, table


def test_delete_facility_is_owner_scoped(conn: store.Connection) -> None:
    """One owner cannot delete another owner's facility — it raises and survives."""
    _ensure_other_owner(conn)
    theirs = store.save_facility(
        conn, _OTHER_OWNER, "Theirs", FacilityConfig(), _team()
    )
    with pytest.raises(KeyError):
        store.delete_facility(conn, OWNER, theirs)
    # Still there for its real owner — the cross-account delete was refused.
    assert store.load_facility(conn, theirs).name == "Theirs"


def test_delete_unknown_facility_raises(conn: store.Connection) -> None:
    """Deleting a facility id that doesn't exist is a KeyError, never a silent no-op."""
    with pytest.raises(KeyError):
        store.delete_facility(conn, OWNER, 999_999)


def test_list_facilities_ungrouped_first_then_groups_clustered(
    conn: store.Connection,
) -> None:
    """Ordering contract for the facilities page: standalone units first (A-Z,
    today's look), then grouped units clustered by group (A-Z inside each)."""
    store.save_facility(conn, OWNER, "Bravo", FacilityConfig(), _team())
    store.save_facility(
        conn,
        OWNER,
        "Maternity",
        FacilityConfig(),
        _team(),
        facility_group="Katutura Health Centre",
    )
    store.save_facility(conn, OWNER, "Alpha", FacilityConfig(), _team())
    store.save_facility(
        conn,
        OWNER,
        "Casualty",
        FacilityConfig(),
        _team(),
        facility_group="Katutura Health Centre",
    )
    assert [
        (name, group) for _id, name, group in store.list_facilities(conn, OWNER)
    ] == [
        ("Alpha", None),
        ("Bravo", None),
        ("Casualty", "Katutura Health Centre"),
        ("Maternity", "Katutura Health Centre"),
    ]


def test_export_includes_facility_group(conn: store.Connection) -> None:
    """Data-portability (§6): the export carries the label, None and set alike."""
    store.save_facility(
        conn,
        OWNER,
        "Maternity",
        FacilityConfig(),
        [],
        facility_group="Katutura Health Centre",
    )
    export = store.export_owner_data(conn, OWNER)
    assert export["facilities"][0]["facility_group"] == "Katutura Health Centre"


def test_update_facility_group_sets_and_clears(conn: store.Connection) -> None:
    """The label is editable after creation — set it, change it, clear it."""
    fid = store.save_facility(conn, OWNER, "Maternity", FacilityConfig(), _team())
    store.update_facility_group(conn, fid, "Katutura Health Centre")
    assert store.load_facility(conn, fid).facility_group == "Katutura Health Centre"
    store.update_facility_group(conn, fid, None)
    assert store.load_facility(conn, fid).facility_group is None


def test_update_facility_group_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.update_facility_group(conn, 999_999, "Anywhere")
