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

import datetime
import sqlite3
from dataclasses import dataclass

from engine.config import FacilityConfig
from engine.model import Nurse, Rank, RosterOutput, ShiftState


class RosterExistsError(ValueError):
    """Raised when saving a week a facility already has — never overwrite silently.

    A subclass of ``ValueError`` so existing ``except ValueError`` callers still
    catch it, but a distinct type so a caller (e.g. the web layer) can tell "this
    week is already saved" apart from a malformed-input ``ValueError`` and show the
    right message instead of conflating the two.
    """


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

# One statement per table. Only the *editable* facility settings (coverage) are
# stored as plain columns — inspectable with any SQLite tool, mapping one-to-one
# onto FacilityConfig. The legal envelope (LegalLimits) is deliberately NOT a
# column: the law is version-controlled code, not per-facility data, so there is
# no row a user could edit to weaken it (build-plan B1 / brief §5). ON DELETE
# CASCADE means deleting a facility takes its nurses with it — no orphan rows.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS facility (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE,
    coverage_target INTEGER NOT NULL,
    coverage_floor  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS nurse (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    rank        TEXT    NOT NULL,
    is_midwife  INTEGER NOT NULL,
    UNIQUE (facility_id, name)
);

-- One generated week per facility. week_start is an ISO date string
-- (YYYY-MM-DD) so it both sorts and compares correctly as text.
CREATE TABLE IF NOT EXISTS roster (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    week_start  TEXT    NOT NULL,
    UNIQUE (facility_id, week_start)
);

-- Per-nurse weekly summary. ending_streak is the value the *next* week reads
-- back as carry_over — the seam this whole layer exists to close — so it is
-- stored as generated, never recomputed on load.
CREATE TABLE IF NOT EXISTS roster_nurse (
    roster_id     INTEGER NOT NULL REFERENCES roster(id) ON DELETE CASCADE,
    nurse_name    TEXT    NOT NULL,
    weekly_hours  INTEGER NOT NULL,
    ending_streak INTEGER NOT NULL,
    PRIMARY KEY (roster_id, nurse_name)
);

-- The grid itself: one row per (nurse, day). shift stores ShiftState.value.
CREATE TABLE IF NOT EXISTS roster_cell (
    roster_id  INTEGER NOT NULL REFERENCES roster(id) ON DELETE CASCADE,
    nurse_name TEXT    NOT NULL,
    day_index  INTEGER NOT NULL,
    shift      TEXT    NOT NULL,
    PRIMARY KEY (roster_id, nurse_name, day_index)
);
"""

# Bumped whenever the schema above changes in a way an existing DB file must be
# migrated to match. Stored in the DB's `PRAGMA user_version`; see _migrate().
_SCHEMA_VERSION = 1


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


@dataclass(frozen=True)
class StoredRoster:
    """A generated week as persisted: the grid plus its per-nurse summary.

    Deliberately leaner than :class:`~engine.model.RosterOutput` — coverage and
    warnings are advisory/derivable and are not stored, so this type never
    pretends to carry data it doesn't have. ``ending_streak`` is the field the
    following week reads back as its ``carry_over``.
    """

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]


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
    # WAL lets one writer and many readers share the file without blocking. The web
    # layer runs several requests against one DB; DELETE-mode journaling (the default)
    # would throw "database is locked" under that. No-op for an in-memory DB.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(_SCHEMA)  # CREATE TABLE IF NOT EXISTS — safe on an existing DB
    _migrate(conn)
    conn.commit()
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring the DB's schema up to the version this code understands.

    The version lives in SQLite's ``PRAGMA user_version`` (0 for a brand-new DB and
    for any DB created before versioning existed — both are the v1 schema, so we
    simply stamp v1). A DB stamped *higher* than this build understands is refused
    rather than risked: opening a future schema with old code could corrupt it.

    A future schema change adds one step here, e.g.::

        if version < 2:
            conn.executescript("ALTER TABLE ...")
            version = 2
    """
    row = conn.execute("PRAGMA user_version").fetchone()
    version = int(row[0]) if row is not None else 0

    if version > _SCHEMA_VERSION:
        raise RuntimeError(
            f"this database was written by a newer version of the tool (schema "
            f"v{version}); this build understands up to v{_SCHEMA_VERSION} — update "
            "the tool to open it"
        )
    if version < _SCHEMA_VERSION:
        # No intermediate migrations exist yet (v1 is the first stamped version).
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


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
                "INSERT INTO facility (name, coverage_target, coverage_floor) "
                "VALUES (?, ?, ?)",
                (name, config.coverage_target, config.coverage_floor),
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


def remove_nurse(conn: sqlite3.Connection, facility_id: int, name: str) -> None:
    """Remove one nurse from a facility's current team.

    Raises ``KeyError`` if the facility or the nurse does not exist — never a
    silent no-op. Past rosters are untouched: roster rows store the nurse's name
    as a snapshot with no foreign key back to this table, so historical weeks
    stay an accurate record of who was actually scheduled.
    """
    _require_facility(conn, facility_id)
    with conn:
        cursor = conn.execute(
            "DELETE FROM nurse WHERE facility_id = ? AND name = ?",
            (facility_id, name),
        )
        if cursor.rowcount == 0:
            raise KeyError(f"facility {facility_id} has no nurse named {name!r}")


def update_nurse(
    conn: sqlite3.Connection,
    facility_id: int,
    name: str,
    *,
    rank: Rank | None = None,
    is_midwife: bool | None = None,
) -> None:
    """Change a nurse's rank and/or midwife flag in place.

    Only the fields supplied are changed. Raises ``ValueError`` if neither is
    given (nothing to do), and ``KeyError`` if the facility or nurse is unknown.

    The name is the identity key and is *not* changeable here: renaming must also
    migrate stored rosters (the week seam matches nurses by name), so it is a
    separate operation, not a field update.
    """
    _require_facility(conn, facility_id)

    # Build the SET clause from only the fields provided. The column fragments are
    # fixed literals (no user text), and every value is bound — no injection risk.
    assignments: list[str] = []
    values: list[object] = []
    if rank is not None:
        assignments.append("rank = ?")
        values.append(rank.value)
    if is_midwife is not None:
        assignments.append("is_midwife = ?")
        values.append(1 if is_midwife else 0)
    if not assignments:
        raise ValueError("nothing to update: pass a new rank and/or midwife flag")

    values.extend([facility_id, name])
    with conn:
        cursor = conn.execute(
            f"UPDATE nurse SET {', '.join(assignments)} "
            "WHERE facility_id = ? AND name = ?",
            values,
        )
        if cursor.rowcount == 0:
            raise KeyError(f"facility {facility_id} has no nurse named {name!r}")


def rename_nurse(
    conn: sqlite3.Connection, facility_id: int, old_name: str, new_name: str
) -> None:
    """Rename a nurse, migrating the name across all of this facility's stored rosters.

    The week seam matches nurses by name and historical roster rows store the name as
    a snapshot, so a rename must update the team row AND every stored ``roster_nurse``
    / ``roster_cell`` row in one transaction — otherwise the renamed nurse's
    carry-over streak would silently reset to 0 (the >6-consecutive-day bug this
    product exists to prevent). This is why a rename is a dedicated operation, not a
    field update (build-plan B2).

    Raises ``ValueError`` if ``new_name`` is blank or already used by another nurse in
    the facility, and ``KeyError`` if the facility or ``old_name`` is unknown.
    """
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("the new name cannot be blank")
    _require_facility(conn, facility_id)

    if new_name == old_name:  # no-op, but still confirm the nurse exists
        if (
            conn.execute(
                "SELECT 1 FROM nurse WHERE facility_id = ? AND name = ?",
                (facility_id, old_name),
            ).fetchone()
            is None
        ):
            raise KeyError(f"facility {facility_id} has no nurse named {old_name!r}")
        return

    try:
        with conn:
            cursor = conn.execute(
                "UPDATE nurse SET name = ? WHERE facility_id = ? AND name = ?",
                (new_name, facility_id, old_name),
            )
            if cursor.rowcount == 0:
                raise KeyError(
                    f"facility {facility_id} has no nurse named {old_name!r}"
                )
            # Carry the name across stored rosters so the seam still matches and the
            # historical record stays accurate. Table names are fixed literals.
            for table in ("roster_nurse", "roster_cell"):
                conn.execute(
                    f"UPDATE {table} SET nurse_name = ? "
                    "WHERE nurse_name = ? AND roster_id IN "
                    "(SELECT id FROM roster WHERE facility_id = ?)",
                    (new_name, old_name, facility_id),
                )
    except sqlite3.IntegrityError as exc:
        raise ValueError(
            f"facility {facility_id} already has a nurse named {new_name!r}"
        ) from exc


def save_roster(
    conn: sqlite3.Connection, facility_id: int, output: RosterOutput
) -> int:
    """Persist a generated week for a facility; return the new roster id.

    Raises ``KeyError`` if the facility is unknown, or ``RosterExistsError`` if a
    roster for that week already exists — we never silently overwrite an approved
    week. The grid drives the write; ``weekly_hours`` and ``ending_streak`` are
    looked up per nurse, so any key mismatch surfaces immediately rather than
    persisting a half-populated week.
    """
    _require_facility(conn, facility_id)
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO roster (facility_id, week_start) VALUES (?, ?)",
                (facility_id, output.week_start.isoformat()),
            )
            roster_id = int(cursor.lastrowid or 0)
            conn.executemany(
                "INSERT INTO roster_nurse "
                "(roster_id, nurse_name, weekly_hours, ending_streak) "
                "VALUES (?, ?, ?, ?)",
                [
                    (
                        roster_id,
                        name,
                        output.weekly_hours[name],
                        output.ending_streak[name],
                    )
                    for name in output.grid
                ],
            )
            conn.executemany(
                "INSERT INTO roster_cell "
                "(roster_id, nurse_name, day_index, shift) VALUES (?, ?, ?, ?)",
                [
                    (roster_id, name, day_index, state.value)
                    for name, states in output.grid.items()
                    for day_index, state in enumerate(states)
                ],
            )
    except sqlite3.IntegrityError as exc:
        raise RosterExistsError(
            f"a roster for the week of {output.week_start.isoformat()} "
            f"already exists for facility {facility_id}"
        ) from exc
    return roster_id


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def load_facility(conn: sqlite3.Connection, facility_id: int) -> StoredFacility:
    """Load a facility and its team by id. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor "
        "FROM facility WHERE id = ?",
        (facility_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility with id {facility_id}")
    return _row_to_facility(conn, row)


def load_facility_by_name(conn: sqlite3.Connection, name: str) -> StoredFacility:
    """Load a facility and its team by name. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor "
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


def load_roster(
    conn: sqlite3.Connection, facility_id: int, week_start: datetime.date
) -> StoredRoster:
    """Load one stored week. Raises ``KeyError`` if that week was never saved."""
    row = conn.execute(
        "SELECT id FROM roster WHERE facility_id = ? AND week_start = ?",
        (facility_id, week_start.isoformat()),
    ).fetchone()
    if row is None:
        raise KeyError(
            f"no roster for facility {facility_id} "
            f"for the week of {week_start.isoformat()}"
        )
    return _build_stored_roster(conn, _as_int(row[0]), week_start)


def load_latest_roster_before(
    conn: sqlite3.Connection, facility_id: int, week_start: datetime.date
) -> StoredRoster | None:
    """Return the most recent stored week *strictly before* ``week_start``.

    This is the seam loader: generating week N feeds the returned week's
    ``ending_streak`` in as N's ``carry_over``. Returns ``None`` when there is no
    earlier week — a cold start, which is a normal state, not an error.
    """
    row = conn.execute(
        "SELECT id, week_start FROM roster "
        "WHERE facility_id = ? AND week_start < ? "
        "ORDER BY week_start DESC LIMIT 1",
        (facility_id, week_start.isoformat()),
    ).fetchone()
    if row is None:
        return None
    prior_week = datetime.date.fromisoformat(_as_str(row[1]))
    return _build_stored_roster(conn, _as_int(row[0]), prior_week)


def list_roster_weeks(
    conn: sqlite3.Connection, facility_id: int
) -> list[datetime.date]:
    """Return the start date of every stored week for a facility, newest first.

    A read-only listing for "which weeks does this facility have?" — the interface
    needs it to link from a facility to its saved rosters. Returns an empty list
    when the facility has no saved weeks (a normal cold-start state, not an error);
    an unknown facility likewise simply has none.
    """
    rows = conn.execute(
        "SELECT week_start FROM roster WHERE facility_id = ? ORDER BY week_start DESC",
        (facility_id,),
    ).fetchall()
    return [datetime.date.fromisoformat(_as_str(r[0])) for r in rows]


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


def _build_stored_roster(
    conn: sqlite3.Connection, roster_id: int, week_start: datetime.date
) -> StoredRoster:
    """Reassemble a StoredRoster from its summary and cell rows."""
    summary = conn.execute(
        "SELECT nurse_name, weekly_hours, ending_streak FROM roster_nurse "
        "WHERE roster_id = ? ORDER BY nurse_name",
        (roster_id,),
    ).fetchall()
    weekly_hours = {_as_str(r[0]): _as_int(r[1]) for r in summary}
    ending_streak = {_as_str(r[0]): _as_int(r[2]) for r in summary}

    # ORDER BY (name, day) means each nurse's cells arrive in Sun..Sat order,
    # so appending rebuilds the 7-element grid list without per-cell sorting.
    cells = conn.execute(
        "SELECT nurse_name, day_index, shift FROM roster_cell "
        "WHERE roster_id = ? ORDER BY nurse_name, day_index",
        (roster_id,),
    ).fetchall()
    grid: dict[str, list[ShiftState]] = {}
    for r in cells:
        grid.setdefault(_as_str(r[0]), []).append(ShiftState(_as_str(r[2])))

    return StoredRoster(
        week_start=week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        ending_streak=ending_streak,
    )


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
