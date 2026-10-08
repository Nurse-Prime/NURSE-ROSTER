"""Tests for the two migrations that transformed the owner's live data.

Both replay the migrations that came before them on a scratch database,
insert legacy-shaped rows, apply the migration under test, and assert what
the backfill did. They are the highest-value migration tests: each guards a
one-time transform of real, stored weeks.

* **2026-07-09, facilities → departments:** the old ``facility`` table becomes
  ``department``, a ``facility`` parent is added, and existing rows are linked
  (standalone units → one ``combined`` facility each; units sharing a
  ``facility_group`` → one ``departmental`` facility).
* **2026-10-07, nurse identity by id (fix 4, decision 020):** stored weeks
  stop recording a nurse's *name* and reference her ``nurse`` row instead;
  departed nurses whose rows were deleted are reconstructed as inactive rows
  with unknown rank; the three dead coverage columns go.
"""

import pathlib
import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

_MIGRATIONS = pathlib.Path(__file__).resolve().parent.parent / "supabase" / "migrations"
_PRE_HIERARCHY = (
    "20260609110900_initial_schema.sql",
    "20260613120000_add_carry_over_streak.sql",
    "20260708120000_add_facility_group.sql",
)
_HIERARCHY = "20260709120000_facilities_departments_hierarchy.sql"
_PRE_IDENTITY = (
    *_PRE_HIERARCHY,
    _HIERARCHY,
    "20260714130000_roster_planned_target.sql",
    "20260718150000_add_short_staffed.sql",
)
_IDENTITY = "20261007120000_nurse_identity_by_id.sql"

_SCRATCH_DB = "roster_backfill_test"


def _apply(conn: psycopg.Connection, filename: str) -> None:
    """Run a whole migration file as one transaction, as Supabase does."""
    with conn.transaction():
        conn.execute((_MIGRATIONS / filename).read_text())


def _scratch(dsn: str) -> psycopg.Connection:
    """A fresh scratch database with Supabase's auth scaffolding stubbed.

    The migrations reference ``auth.users`` and ``auth.uid()``; a plain
    database has neither, so the minimum they touch is stood up. The
    ``authenticated`` role is cluster-global (created by the local Supabase
    stack) and is reused.
    """
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB}")
    admin.execute(f"CREATE DATABASE {_SCRATCH_DB}")
    admin.close()
    conn = psycopg.connect(make_conninfo(dsn, dbname=_SCRATCH_DB), autocommit=True)
    conn.execute("CREATE SCHEMA auth")
    conn.execute("CREATE TABLE auth.users (id uuid PRIMARY KEY)")
    conn.execute(
        "CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql AS 'SELECT NULL::uuid'"
    )
    return conn


def _drop_scratch(dsn: str) -> None:
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB}")
    admin.close()


def test_backfill_transforms_legacy_rows(admin_dsn: str) -> None:
    conn = _scratch(admin_dsn)
    try:
        for migration in _PRE_HIERARCHY:
            _apply(conn, migration)

        # --- legacy data (the old flat model) ---------------------------------
        owner = uuid.uuid4()
        conn.execute("INSERT INTO auth.users (id) VALUES (%s)", (owner,))
        # A standalone unit (no group) with a team and a saved week.
        conn.execute(
            "INSERT INTO facility (owner_id, name, coverage_target, coverage_floor) "
            "VALUES (%s, 'Aranos HC', 4, 3)",
            (owner,),
        )
        # Two units sharing a group label → one departmental facility.
        for unit in ("Maternity", "Casualty"):
            conn.execute(
                "INSERT INTO facility "
                "(owner_id, name, coverage_target, coverage_floor, facility_group) "
                "VALUES (%s, %s, 4, 3, 'Katutura HC')",
                (owner, unit),
            )
        aranos_fid = _one(conn, "SELECT id FROM facility WHERE name = 'Aranos HC'")
        conn.execute(
            "INSERT INTO nurse (facility_id, name, rank, is_midwife) "
            "VALUES (%s, 'A. Martin', 'RN', true)",
            (aranos_fid,),
        )
        conn.execute(
            "INSERT INTO roster (facility_id, week_start) VALUES (%s, '2026-05-31')",
            (aranos_fid,),
        )
        rid = _one(conn, "SELECT id FROM roster")
        conn.execute(
            "INSERT INTO roster_nurse "
            "(roster_id, nurse_name, weekly_hours, ending_streak) "
            "VALUES (%s, 'A. Martin', 55, 3)",
            (rid,),
        )
        conn.execute(
            "INSERT INTO roster_cell (roster_id, nurse_name, day_index, shift) "
            "VALUES (%s, 'A. Martin', 0, '7-7')",
            (rid,),
        )

        # Snapshot the roster rows so we can prove the rename left them untouched.
        before_nurse = conn.execute(
            "SELECT roster_id, nurse_name, weekly_hours, ending_streak "
            "FROM roster_nurse ORDER BY nurse_name"
        ).fetchall()
        before_cell = conn.execute(
            "SELECT roster_id, nurse_name, day_index, shift "
            "FROM roster_cell ORDER BY nurse_name, day_index"
        ).fetchall()

        # --- the transform under test -----------------------------------------
        _apply(conn, _HIERARCHY)

        # Standalone → one 'combined' facility named after it, with one department.
        combined = conn.execute(
            "SELECT id, kind FROM facility WHERE name = 'Aranos HC'"
        ).fetchone()
        assert combined is not None and combined[1] == "combined"
        assert _names(conn, "department", combined[0]) == ["Aranos HC"]

        # Grouped → one 'departmental' facility named after the group, two departments.
        grouped = conn.execute(
            "SELECT id, kind FROM facility WHERE name = 'Katutura HC'"
        ).fetchone()
        assert grouped is not None and grouped[1] == "departmental"
        assert set(_names(conn, "department", grouped[0])) == {"Maternity", "Casualty"}

        # Exactly the two parent facilities exist, and every department is linked.
        assert _one(conn, "SELECT count(*) FROM facility") == 2
        assert (
            _one(conn, "SELECT count(*) FROM department WHERE facility_id IS NULL") == 0
        )

        # The standalone unit's children moved with it (renamed table, same rows).
        aranos_did = _one(conn, "SELECT id FROM department WHERE name = 'Aranos HC'")
        assert (
            _one(conn, f"SELECT count(*) FROM nurse WHERE department_id = {aranos_did}")
            == 1
        )
        assert (
            _one(
                conn,
                f"SELECT count(*) FROM roster WHERE department_id = {aranos_did}",
            )
            == 1
        )

        # The roster snapshot rows are byte-identical — the rename never rewrote them.
        after_nurse = conn.execute(
            "SELECT roster_id, nurse_name, weekly_hours, ending_streak "
            "FROM roster_nurse ORDER BY nurse_name"
        ).fetchall()
        after_cell = conn.execute(
            "SELECT roster_id, nurse_name, day_index, shift "
            "FROM roster_cell ORDER BY nurse_name, day_index"
        ).fetchall()
        assert after_nurse == before_nurse
        assert after_cell == before_cell
    finally:
        conn.close()
        _drop_scratch(admin_dsn)


def test_identity_migration_keys_stored_weeks_by_nurse_row(admin_dsn: str) -> None:
    """The 2026-10-07 migration on name-keyed data (fix 4, decision 020).

    A ward of two: 'A. Martin' still on the team, 'B. Naris' removed before
    this migration (her nurse row is gone; her name survives only in the
    stored week). Both must come out keyed by a nurse row — Martin by her
    existing one, Naris by a reconstructed inactive row with unknown rank.
    """
    conn = _scratch(admin_dsn)
    try:
        for migration in _PRE_IDENTITY:
            _apply(conn, migration)

        # --- legacy data: name-keyed weeks, one departed nurse -----------------
        owner = uuid.uuid4()
        conn.execute("INSERT INTO auth.users (id) VALUES (%s)", (owner,))
        conn.execute(
            "INSERT INTO facility (owner_id, name) VALUES (%s, 'Aranos HC')", (owner,)
        )
        fid = _one(conn, "SELECT id FROM facility")
        conn.execute(
            "INSERT INTO department (facility_id, name, coverage_target, "
            "coverage_floor) VALUES (%s, 'Aranos HC', 4, 3)",
            (fid,),
        )
        did = _one(conn, "SELECT id FROM department")
        conn.execute(
            "INSERT INTO nurse (department_id, name, rank, is_midwife) "
            "VALUES (%s, 'A. Martin', 'RN', true)",
            (did,),
        )
        martin_id = _one(conn, "SELECT id FROM nurse")
        conn.execute(
            "INSERT INTO roster (department_id, week_start, planned_target) "
            "VALUES (%s, '2026-05-31', 3)",
            (did,),
        )
        rid = _one(conn, "SELECT id FROM roster")
        for name, hours, streak in (("A. Martin", 55, 3), ("B. Naris", 30, 0)):
            conn.execute(
                "INSERT INTO roster_nurse "
                "(roster_id, nurse_name, weekly_hours, ending_streak) "
                "VALUES (%s, %s, %s, %s)",
                (rid, name, hours, streak),
            )
            for day in range(7):
                conn.execute(
                    "INSERT INTO roster_cell (roster_id, nurse_name, day_index, shift) "
                    "VALUES (%s, %s, %s, 'Am')",
                    (rid, name, day),
                )

        # --- the transform under test -----------------------------------------
        _apply(conn, _IDENTITY)

        # Martin keeps her row; Naris is reconstructed, inactive, rank unknown.
        rows = conn.execute(
            "SELECT id, name, rank, is_midwife, active FROM nurse ORDER BY name"
        ).fetchall()
        assert rows[0] == (martin_id, "A. Martin", "RN", True, True)
        assert rows[1][1:] == ("B. Naris", None, None, False)
        naris_id = rows[1][0]

        # Every stored row is keyed by the right nurse; the name column is gone.
        assert conn.execute(
            "SELECT nurse_id, weekly_hours, ending_streak FROM roster_nurse "
            "ORDER BY nurse_id"
        ).fetchall() == [(martin_id, 55, 3), (naris_id, 30, 0)]
        assert conn.execute(
            "SELECT nurse_id, count(*) FROM roster_cell GROUP BY nurse_id "
            "ORDER BY nurse_id"
        ).fetchall() == [(martin_id, 7), (naris_id, 7)]
        columns = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public'"
            ).fetchall()
        }
        assert ("roster_nurse", "nurse_name") not in columns
        assert ("roster_cell", "nurse_name") not in columns
        assert ("department", "coverage_target") not in columns
        assert ("department", "coverage_floor") not in columns
        assert ("roster", "planned_target") not in columns

        # A namesake new hire is her own row: the name is free among active rows.
        conn.execute(
            "INSERT INTO nurse (department_id, name, rank, is_midwife) "
            "VALUES (%s, 'B. Naris', 'EN', true)",
            (did,),
        )
        assert _one(conn, "SELECT count(*) FROM nurse WHERE name = 'B. Naris'") == 2

        # A stray delete of a referenced nurse row fails: history is never
        # taken down by accident ...
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with conn.transaction():
                conn.execute("DELETE FROM nurse WHERE id = %s", (naris_id,))
        # ... while deleting the department still cascades through everything.
        conn.execute("DELETE FROM department WHERE id = %s", (did,))
        for table in ("nurse", "roster", "roster_nurse", "roster_cell"):
            assert _one(conn, f"SELECT count(*) FROM {table}") == 0  # noqa: S608
    finally:
        conn.close()
        _drop_scratch(admin_dsn)


def _one(conn: psycopg.Connection, query: str) -> int:
    """The single scalar of a one-row query (a count or an id)."""
    row = conn.execute(query).fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, int)
    return value


def _names(conn: psycopg.Connection, table: str, facility_id: int) -> list[str]:
    """The department names under a facility, name-ordered."""
    rows = conn.execute(
        f"SELECT name FROM {table} WHERE facility_id = %s ORDER BY name",  # noqa: S608
        (facility_id,),
    ).fetchall()
    return [r[0] for r in rows]
