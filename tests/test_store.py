"""Tests for app.store — facility/team persistence (A1).

These prove the round-trip is lossless (what you save is what you load) and that
the per-facility name-uniqueness rule is enforced, not silently accepted. Each
test uses an in-memory database, so nothing touches the disk.
"""

import datetime
import sqlite3

import pytest

from app import store
from engine.config import STATUTORY_LIMITS, FacilityConfig
from engine.model import Nurse, Rank, RosterInput, RosterOutput, ShiftState


@pytest.fixture
def conn() -> sqlite3.Connection:
    """A fresh in-memory database with the schema applied."""
    return store.connect(":memory:")


def _team() -> list[Nurse]:
    """A small mixed team: one SRN, one RN, one EN (a non-midwife among them)."""
    return [
        Nurse(name="A.M. Uukongo", rank=Rank.SRN),
        Nurse(name="J.P. Fillipus", rank=Rank.RN),
        Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=False),
    ]


def test_save_then_load_round_trips(conn: sqlite3.Connection) -> None:
    """A saved facility reloads with the identical config and team."""
    config = FacilityConfig(coverage_target=4, coverage_floor=3)
    facility_id = store.save_facility(conn, "Aranos HC", config, _team())

    loaded = store.load_facility(conn, facility_id)

    assert loaded.id == facility_id
    assert loaded.name == "Aranos HC"
    assert loaded.config == config
    # _load_nurses orders by name, so compare against the same ordering.
    assert loaded.nurses == sorted(_team(), key=lambda n: n.name)


def test_is_midwife_flag_survives_round_trip(conn: sqlite3.Connection) -> None:
    """The boolean is stored as 0/1 and must come back as a real bool."""
    nurses = [
        Nurse(name="Midwife", rank=Rank.EN, is_midwife=True),
        Nurse(name="Accoucheur", rank=Rank.EN, is_midwife=False),
    ]
    fid = store.save_facility(conn, "F", FacilityConfig(), nurses)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}

    assert by_name["Midwife"].is_midwife is True
    assert by_name["Accoucheur"].is_midwife is False


def test_load_by_name(conn: sqlite3.Connection) -> None:
    """A facility can be fetched by its name as well as its id."""
    store.save_facility(conn, "Aranos HC", FacilityConfig(), _team())
    assert store.load_facility_by_name(conn, "Aranos HC").name == "Aranos HC"


def test_add_nurse_extends_the_team(conn: sqlite3.Connection) -> None:
    """add_nurse appends to an existing facility's team."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    store.add_nurse(conn, fid, Nurse(name="N.K. Mupunga", rank=Rank.RN))

    names = {n.name for n in store.load_facility(conn, fid).nurses}
    assert "N.K. Mupunga" in names
    assert len(names) == 4


def test_list_facilities(conn: sqlite3.Connection) -> None:
    """Every saved facility is listed as (id, name), ordered by name."""
    store.save_facility(conn, "Bravo", FacilityConfig(), _team())
    store.save_facility(conn, "Alpha", FacilityConfig(), _team())
    assert [name for _id, name in store.list_facilities(conn)] == ["Alpha", "Bravo"]


def test_duplicate_facility_name_rejected(conn: sqlite3.Connection) -> None:
    """Two facilities cannot share a name — and the message says so."""
    store.save_facility(conn, "Aranos HC", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="already exists"):
        store.save_facility(conn, "Aranos HC", FacilityConfig(), _team())


def test_duplicate_nurse_name_rejected_on_save(conn: sqlite3.Connection) -> None:
    """A name collision within a team is rejected, leaving no partial facility."""
    clash = [
        Nurse(name="A. Martin", rank=Rank.EN),
        Nurse(name="A. Martin", rank=Rank.RN),
    ]
    with pytest.raises(ValueError, match="unique within a facility"):
        store.save_facility(conn, "F", FacilityConfig(), clash)
    # The failed save must not have created the facility (transaction rolled back).
    assert store.list_facilities(conn) == []


def test_duplicate_nurse_name_rejected_on_add(conn: sqlite3.Connection) -> None:
    """add_nurse refuses a name already present in the facility."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="already has a nurse"):
        store.add_nurse(conn, fid, Nurse(name="C.C. Saul", rank=Rank.EN))


def test_facility_table_has_no_legal_columns(conn: sqlite3.Connection) -> None:
    """The legal envelope is never stored — there is no column to weaken (B1).

    This is the structural lock: because the law isn't a facility column, no
    saved row, edit, or future settings screen can relax it.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(facility)")}
    assert "weekly_hours_cap" not in columns
    assert "max_consecutive_days" not in columns


def test_reloaded_facility_yields_statutory_limits(conn: sqlite3.Connection) -> None:
    """A RosterInput built from a stored facility always gets the statutory law.

    Storage carries only the editable config; the engine fills the fixed legal
    envelope from STATUTORY_LIMITS, so a generated week is bound by the law no
    matter what was (or wasn't) saved.
    """
    facility_id = store.save_facility(conn, "Aranos HC", FacilityConfig(), _team())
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


def test_load_unknown_facility_raises(conn: sqlite3.Connection) -> None:
    """Loading a missing id is an explicit KeyError, never a silent None."""
    with pytest.raises(KeyError):
        store.load_facility(conn, 999)


def test_add_nurse_to_unknown_facility_raises(conn: sqlite3.Connection) -> None:
    """Adding to a missing facility fails clearly rather than orphaning a row."""
    with pytest.raises(KeyError):
        store.add_nurse(conn, 999, Nurse(name="X", rank=Rank.EN))


# ---------------------------------------------------------------------------
# Team mutations: remove / update (B2)
# ---------------------------------------------------------------------------


def test_remove_nurse_shrinks_the_team(conn: sqlite3.Connection) -> None:
    """A removed nurse is gone from the current team."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    store.remove_nurse(conn, fid, "C.C. Saul")

    names = {n.name for n in store.load_facility(conn, fid).nurses}
    assert "C.C. Saul" not in names
    assert len(names) == 2


def test_remove_unknown_nurse_raises(conn: sqlite3.Connection) -> None:
    """Removing a nurse who is not on the team is an explicit KeyError."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    with pytest.raises(KeyError):
        store.remove_nurse(conn, fid, "Nobody")


def test_remove_nurse_unknown_facility_raises(conn: sqlite3.Connection) -> None:
    """Removing from a missing facility fails clearly, not silently."""
    with pytest.raises(KeyError):
        store.remove_nurse(conn, 999, "C.C. Saul")


def test_update_nurse_changes_rank(conn: sqlite3.Connection) -> None:
    """A rank correction (EN -> RN) survives a reload."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    store.update_nurse(conn, fid, "C.C. Saul", rank=Rank.RN)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].rank == Rank.RN


def test_update_nurse_changes_midwife_flag(conn: sqlite3.Connection) -> None:
    """The midwife flag can be toggled in place (C.C. Saul starts False)."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    store.update_nurse(conn, fid, "C.C. Saul", is_midwife=True)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].is_midwife is True


def test_update_unknown_nurse_raises(conn: sqlite3.Connection) -> None:
    """Updating a nurse who is not on the team is an explicit KeyError."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    with pytest.raises(KeyError):
        store.update_nurse(conn, fid, "Nobody", rank=Rank.RN)


def test_update_nurse_with_no_fields_raises(conn: sqlite3.Connection) -> None:
    """Calling update with nothing to change is a clear ValueError, not a no-op."""
    fid = store.save_facility(conn, "F", FacilityConfig(), _team())
    with pytest.raises(ValueError, match="nothing to update"):
        store.update_nurse(conn, fid, "C.C. Saul")


def test_update_nurse_clears_midwife_flag(conn: sqlite3.Connection) -> None:
    """The midwife flag can be turned back off in place (per nurse)."""
    nurses = [Nurse(name="C.C. Saul", rank=Rank.EN, is_midwife=True)]
    fid = store.save_facility(conn, "F", FacilityConfig(), nurses)
    store.update_nurse(conn, fid, "C.C. Saul", is_midwife=False)

    by_name = {n.name: n for n in store.load_facility(conn, fid).nurses}
    assert by_name["C.C. Saul"].is_midwife is False


# --- Schema versioning (review #9) ---------------------------------------


def test_fresh_db_is_stamped_with_schema_version(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = str(tmp_path / "r.db")
    conn = store.connect(path)
    row = conn.execute("PRAGMA user_version").fetchone()
    assert row[0] == store._SCHEMA_VERSION
    conn.close()


def test_reconnecting_keeps_schema_version(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = str(tmp_path / "r.db")
    store.connect(path).close()
    conn = store.connect(path)  # a second open must not error or change the version
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_future_schema_version_is_refused(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A DB from a newer build is refused, not silently opened (and risked)."""
    path = str(tmp_path / "r.db")
    conn = store.connect(path)
    conn.execute(f"PRAGMA user_version = {store._SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer version"):
        store.connect(path)


# --- rename_nurse (review #3): the seam must survive a rename --------------


def test_rename_migrates_name_across_stored_rosters(conn: sqlite3.Connection) -> None:
    """A rename carries the name (and its carry-over streak) into stored rosters."""
    fid = store.save_facility(conn, "F", FacilityConfig(), [Nurse("Old Name", Rank.RN)])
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


def test_rename_to_an_existing_name_is_rejected(conn: sqlite3.Connection) -> None:
    fid = store.save_facility(
        conn, "F", FacilityConfig(), [Nurse("A", Rank.RN), Nurse("B", Rank.EN)]
    )
    with pytest.raises(ValueError, match="already has a nurse"):
        store.rename_nurse(conn, fid, "A", "B")
    # The failed rename changed nothing.
    assert {n.name for n in store.load_facility(conn, fid).nurses} == {"A", "B"}


def test_rename_unknown_nurse_raises_keyerror(conn: sqlite3.Connection) -> None:
    fid = store.save_facility(conn, "F", FacilityConfig(), [Nurse("A", Rank.RN)])
    with pytest.raises(KeyError):
        store.rename_nurse(conn, fid, "Ghost", "X")
