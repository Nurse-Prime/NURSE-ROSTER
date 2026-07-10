"""Tests for the facilities→departments migration backfill (2026-07-09).

The migration renames the old ``facility`` table to ``department``, adds a
``facility`` parent, and backfills existing rows: each standalone unit (no group
label) becomes a ``combined`` facility named after it; units that shared a
``facility_group`` become one ``departmental`` facility named after the group,
with each unit a department under it.

This is the highest-value migration test: it guards the one-time transform of the
owner's real, live data. It replays the pre-hierarchy migrations on a scratch
database, inserts legacy-shaped rows (a standalone unit with a team + a saved
week, and two units sharing a group), applies the hierarchy migration, and
asserts the backfill result — including that the roster snapshot rows are
untouched by the rename.
"""

import pathlib
import uuid

import psycopg
from psycopg.conninfo import make_conninfo

_MIGRATIONS = pathlib.Path(__file__).resolve().parent.parent / "supabase" / "migrations"
_PRE_HIERARCHY = (
    "20260609110900_initial_schema.sql",
    "20260613120000_add_carry_over_streak.sql",
    "20260708120000_add_facility_group.sql",
)
_HIERARCHY = "20260709120000_facilities_departments_hierarchy.sql"

_SCRATCH_DB = "roster_backfill_test"


def _apply(conn: psycopg.Connection, filename: str) -> None:
    """Run a whole migration file (parameterless → psycopg's simple protocol)."""
    conn.execute((_MIGRATIONS / filename).read_text())


def test_backfill_transforms_legacy_rows(dsn: str) -> None:
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB}")
    admin.execute(f"CREATE DATABASE {_SCRATCH_DB}")
    admin.close()
    scratch = make_conninfo(dsn, dbname=_SCRATCH_DB)

    conn = psycopg.connect(scratch, autocommit=True)
    try:
        # The migrations reference Supabase's auth scaffolding; a plain database
        # has none, so stand up the minimum they touch. The `authenticated` role
        # is cluster-global (created by the local Supabase stack) and is reused.
        conn.execute("CREATE SCHEMA auth")
        conn.execute("CREATE TABLE auth.users (id uuid PRIMARY KEY)")
        conn.execute(
            "CREATE FUNCTION auth.uid() RETURNS uuid "
            "LANGUAGE sql AS 'SELECT NULL::uuid'"
        )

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
        admin = psycopg.connect(dsn, autocommit=True)
        admin.execute(f"DROP DATABASE IF EXISTS {_SCRATCH_DB}")
        admin.close()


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
