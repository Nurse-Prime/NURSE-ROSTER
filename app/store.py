"""SQLite persistence for facilities and their teams.

This is the lowest layer of the application package: it turns engine domain
objects (:class:`~engine.model.Nurse`, :class:`~engine.config.FacilityConfig`)
into rows and back, and knows nothing about *how* a roster is generated. The
engine never imports this module — dependencies point one way only (data model
-> engine -> application), so the rules stay testable in isolation.

Storage is the standard-library ``sqlite3``: no extra dependency, works
offline, and lives in a single file a nurse-in-charge could copy to a USB
stick. Nurse identity is the name, unique within a facility (the engine already
keys nurses by name), enforced by a UNIQUE constraint below.
"""

import sqlite3
from dataclasses import dataclass

from engine.config import FacilityConfig
from engine.model import Nurse, Rank

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

# One statement per table. Legal/scheduling parameters live on the facility row
# as plain columns (not a blob) so they are inspectable with any SQLite tool and
# map one-to-one onto FacilityConfig. ON DELETE CASCADE means deleting a facility
# takes its nurses with it — no orphan rows.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS facility (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    name                 TEXT    NOT NULL UNIQUE,
    coverage_target      INTEGER NOT NULL,
    coverage_floor       INTEGER NOT NULL,
    weekly_hours_cap     INTEGER NOT NULL,
    max_consecutive_days INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS nurse (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    rank        TEXT    NOT NULL,
    is_midwife  INTEGER NOT NULL,
    UNIQUE (facility_id, name)
);
"""


# ---------------------------------------------------------------------------
# Aggregate returned to callers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredFacility:
    """A facility as it lives in the database: its config plus its team.

    ``id`` is the database key; callers pass it back to load or extend the
    facility. ``config`` and ``nurses`` are plain engine types, so a caller can
    build a ``RosterInput`` from a StoredFacility without touching this module.
    """

    id: int
    name: str
    config: FacilityConfig
    nurses: list[Nurse]


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------


def connect(db_path: str) -> sqlite3.Connection:
    """Open (creating if absent) the database at ``db_path`` and ensure schema.

    Use ``":memory:"`` for a throwaway in-process database (tests do this).
    Foreign keys are off by default in SQLite, so we enable them per connection
    — otherwise the ON DELETE CASCADE above silently does nothing.
    """
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def save_facility(
    conn: sqlite3.Connection,
    name: str,
    config: FacilityConfig,
    nurses: list[Nurse],
) -> int:
    """Insert a new facility and its whole team in one transaction; return its id.

    Raises ``ValueError`` if the facility name already exists, or if two nurses
    share a name (our per-facility identity rule). The transaction means a
    duplicate nurse halfway through leaves *no* partial facility behind.
    """
    try:
        with conn:  # commits on success, rolls back on any exception
            cursor = conn.execute(
                "INSERT INTO facility "
                "(name, coverage_target, coverage_floor, "
                " weekly_hours_cap, max_consecutive_days) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    name,
                    config.coverage_target,
                    config.coverage_floor,
                    config.weekly_hours_cap,
                    config.max_consecutive_days,
                ),
            )
            facility_id = int(cursor.lastrowid or 0)
            _insert_nurses(conn, facility_id, nurses)
    except sqlite3.IntegrityError as exc:
        raise ValueError(_integrity_message(name, exc)) from exc
    return facility_id


def add_nurse(conn: sqlite3.Connection, facility_id: int, nurse: Nurse) -> None:
    """Add one nurse to an existing facility (how a team is built incrementally).

    Raises ``ValueError`` if the facility does not exist or the name is already
    taken within it.
    """
    _require_facility(conn, facility_id)
    try:
        with conn:
            _insert_nurses(conn, facility_id, [nurse])
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            f"facility {facility_id} already has a nurse named {nurse.name!r}"
        ) from exc


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def load_facility(conn: sqlite3.Connection, facility_id: int) -> StoredFacility:
    """Load a facility and its team by id. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor, "
        "weekly_hours_cap, max_consecutive_days "
        "FROM facility WHERE id = ?",
        (facility_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility with id {facility_id}")
    return _row_to_facility(conn, row)


def load_facility_by_name(conn: sqlite3.Connection, name: str) -> StoredFacility:
    """Load a facility and its team by name. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor, "
        "weekly_hours_cap, max_consecutive_days "
        "FROM facility WHERE name = ?",
        (name,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility named {name!r}")
    return _row_to_facility(conn, row)


def list_facilities(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """Return ``(id, name)`` for every stored facility, ordered by name."""
    rows = conn.execute("SELECT id, name FROM facility ORDER BY name").fetchall()
    return [(int(r[0]), str(r[1])) for r in rows]


# ---------------------------------------------------------------------------
# Internal helpers (one source of truth for row <-> object mapping)
# ---------------------------------------------------------------------------


def _insert_nurses(
    conn: sqlite3.Connection, facility_id: int, nurses: list[Nurse]
) -> None:
    """Insert nurse rows. Booleans become 0/1; the Rank enum stores its value."""
    conn.executemany(
        "INSERT INTO nurse (facility_id, name, rank, is_midwife) "
        "VALUES (?, ?, ?, ?)",
        [(facility_id, n.name, n.rank.value, 1 if n.is_midwife else 0) for n in nurses],
    )


def _row_to_facility(
    conn: sqlite3.Connection, row: tuple[object, ...]
) -> StoredFacility:
    """Build a StoredFacility from a facility row, fetching its nurses."""
    facility_id = _as_int(row[0])
    config = FacilityConfig(
        coverage_target=_as_int(row[2]),
        coverage_floor=_as_int(row[3]),
        weekly_hours_cap=_as_int(row[4]),
        max_consecutive_days=_as_int(row[5]),
    )
    return StoredFacility(
        id=facility_id,
        name=_as_str(row[1]),
        config=config,
        nurses=_load_nurses(conn, facility_id),
    )


def _load_nurses(conn: sqlite3.Connection, facility_id: int) -> list[Nurse]:
    """Load a facility's nurses, ordered by name for a stable, readable result."""
    rows = conn.execute(
        "SELECT name, rank, is_midwife FROM nurse "
        "WHERE facility_id = ? ORDER BY name",
        (facility_id,),
    ).fetchall()
    return [
        Nurse(
            name=_as_str(r[0]),
            rank=Rank(_as_str(r[1])),
            is_midwife=bool(_as_int(r[2])),
        )
        for r in rows
    ]


def _as_int(value: object) -> int:
    """Narrow an opaque SQLite cell to int (INTEGER columns come back as int)."""
    if not isinstance(value, int):
        raise TypeError(f"expected an integer from the database, got {value!r}")
    return value


def _as_str(value: object) -> str:
    """Narrow an opaque SQLite cell to str (TEXT columns come back as str)."""
    if not isinstance(value, str):
        raise TypeError(f"expected a string from the database, got {value!r}")
    return value


def _require_facility(conn: sqlite3.Connection, facility_id: int) -> None:
    """Raise ``KeyError`` unless the facility exists (clearer than a FK error)."""
    exists = conn.execute(
        "SELECT 1 FROM facility WHERE id = ?", (facility_id,)
    ).fetchone()
    if exists is None:
        raise KeyError(f"no facility with id {facility_id}")


def _integrity_message(name: str, exc: sqlite3.IntegrityError) -> str:
    """Turn a raw IntegrityError into a message that names the actual problem."""
    text = str(exc)
    if "facility.name" in text:
        return f"a facility named {name!r} already exists"
    if "nurse" in text:
        return "two nurses share a name (names must be unique within a facility)"
    return f"could not save facility {name!r}: {text}"
