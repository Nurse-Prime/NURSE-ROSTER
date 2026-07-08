"""PostgreSQL persistence for facilities and their teams (build-plan P2).

This is the lowest layer of the application package: it turns engine domain
objects (:class:`~engine.model.Nurse`, :class:`~engine.config.FacilityConfig`)
into rows and back, and knows nothing about *how* a roster is generated. The
engine never imports this module — dependencies point one way only (data model
-> engine -> application), so the rules stay testable in isolation.

Storage is **Supabase Postgres** via psycopg. The schema is owned by the SQL
migrations in ``supabase/migrations/`` — :func:`connect` *verifies* the tables
exist and refuses an unmigrated database; it never creates schema itself (one
source of truth for the schema, and the store can't drift from the migration).

Multi-tenancy (P1 schema): every facility belongs to an **owner**
(``auth.users.id``) and facility names are unique *per owner*, so the
owner-aware functions take that id explicitly. Until P3 wires Supabase Auth,
callers pass :data:`DEV_OWNER_ID`. Row-Level Security is enabled in the schema
but only bites once P3 connects as an authenticated role — a superuser/dev
connection bypasses it, so app-level scoping here is the working control.

Nurse identity is the name, unique within a facility (the engine already keys
nurses by name), enforced by a UNIQUE constraint in the migration.
"""

import datetime
import uuid
from dataclasses import dataclass
from typing import Any, TypeAlias

import psycopg

from engine.config import FacilityConfig
from engine.model import Nurse, Rank, RosterOutput, ShiftState

# The connection type every layer above annotates with. Aliased here so the
# service/CLI/web layers depend on the *store's* idea of a connection, not on
# psycopg directly — if the driver ever changes, this is the only line that
# names it.
Connection: TypeAlias = psycopg.Connection[tuple[Any, ...]]

# P2 scaffolding: the single owner all data belongs to until P3 wires real
# Supabase Auth logins. Local development only — production data must never be
# created under this id; P3 replaces every use with the logged-in user's id.
DEV_OWNER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

# The DSN used when no DATABASE_URL is configured: the local Supabase stack
# (`supabase start`). Production always supplies DATABASE_URL explicitly (P4).
LOCAL_DSN = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"

# The tables the migration creates; connect() refuses a database missing any.
_TABLES = ("facility", "nurse", "roster", "roster_nurse", "roster_cell")


class RosterExistsError(ValueError):
    """Raised when saving a week a facility already has — never overwrite silently.

    A subclass of ``ValueError`` so existing ``except ValueError`` callers still
    catch it, but a distinct type so a caller (e.g. the web layer) can tell "this
    week is already saved" apart from a malformed-input ``ValueError`` and show the
    right message instead of conflating the two.
    """


# ---------------------------------------------------------------------------
# Aggregates returned to callers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredFacility:
    """A facility as it lives in the database: its config plus its team.

    ``id`` is the database key; callers pass it back to load or extend the
    facility. ``config`` and ``nurses`` are plain engine types, so a caller can
    build a ``RosterInput`` from a StoredFacility without touching this module.
    ``facility_group`` optionally names the larger facility this roster unit
    belongs to — display metadata only, never identity (departments spec,
    2026-07-08). ``None`` = a standalone facility.
    """

    id: int
    name: str
    config: FacilityConfig
    nurses: list[Nurse]
    facility_group: str | None = None

    @property
    def display_name(self) -> str:
        """Full context for headers and print: "Group — Name", else the name."""
        if self.facility_group:
            return f"{self.facility_group} — {self.name}"
        return self.name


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


def connect(dsn: str) -> Connection:
    """Open a connection to the Postgres database at ``dsn`` and verify its schema.

    ``autocommit=True`` means a plain read never holds a transaction open (no
    idle-in-transaction sessions from the web layer); the multi-statement writes
    below open explicit ``conn.transaction()`` blocks where atomicity matters.

    Raises ``RuntimeError`` if the database has not been migrated — the schema
    is owned by ``supabase/migrations/``, never created here.
    """
    conn = psycopg.connect(dsn, autocommit=True)
    try:
        _verify_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def ensure_dev_owner(conn: Connection) -> None:
    """Create the :data:`DEV_OWNER_ID` row in ``auth.users`` if absent.

    **Local development only** (P2 scaffolding): ``facility.owner_id`` references
    ``auth.users``, so the dev owner must exist before any facility can be saved.
    In production the app's role cannot write the ``auth`` schema, so a misuse
    fails loudly instead of fabricating users. Removed when P3 brings real logins.
    """
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
        (DEV_OWNER_ID,),
    )


def _verify_schema(conn: Connection) -> None:
    """Refuse to run against a database the migration never reached."""
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public'"
    ).fetchall()
    present = {_as_str(r[0]) for r in rows}
    missing = [t for t in _TABLES if t not in present]
    if missing:
        raise RuntimeError(
            f"this database is missing the tables {missing} — it has not been "
            "migrated. Apply supabase/migrations/ first (locally: supabase start, "
            "then supabase db reset)"
        )


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def save_facility(
    conn: Connection,
    owner_id: uuid.UUID,
    name: str,
    config: FacilityConfig,
    nurses: list[Nurse],
    *,
    facility_group: str | None = None,
) -> int:
    """Insert a new facility and its whole team in one transaction; return its id.

    The facility belongs to ``owner_id`` (names are unique per owner, not
    globally — two owners may each run an "Aranos"). Raises ``ValueError`` if
    this owner already has a facility by that name, if two nurses share a name,
    or if the owner id is unknown. The transaction means a duplicate nurse
    halfway through leaves *no* partial facility behind. ``facility_group``
    optionally names the larger facility this unit belongs to.
    """
    try:
        with conn.transaction():
            cursor = conn.execute(
                "INSERT INTO facility (owner_id, name, coverage_target, "
                "coverage_floor, facility_group) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING id",
                (
                    owner_id,
                    name,
                    config.coverage_target,
                    config.coverage_floor,
                    facility_group,
                ),
            )
            facility_id = _returned_id(cursor)
            _insert_nurses(conn, facility_id, nurses)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(_unique_message(name, exc)) from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise ValueError(
            f"owner {owner_id} does not exist in this database — for local "
            "development create it first:  python -m app init-dev-owner"
        ) from exc
    return facility_id


def update_facility_config(
    conn: Connection, facility_id: int, config: FacilityConfig
) -> None:
    """Update a facility's editable coverage settings (target + floor).

    Only the two coverage columns exist to change — the legal envelope is never a
    facility column (see the migration's B1 note), so there is structurally no way
    for this (or any settings screen) to weaken the law. Raises ``KeyError`` if the
    facility is unknown.
    """
    cursor = conn.execute(
        "UPDATE facility SET coverage_target = %s, coverage_floor = %s WHERE id = %s",
        (config.coverage_target, config.coverage_floor, facility_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"no facility with id {facility_id}")


def update_facility_group(
    conn: Connection, facility_id: int, group: str | None
) -> None:
    """Set or clear the larger-facility label (display metadata; departments spec).

    ``update_facility_config`` stays coverage-only on purpose — the label is a
    separate, independently editable fact. Raises ``KeyError`` if the facility
    is unknown — never a silent no-op.
    """
    cursor = conn.execute(
        "UPDATE facility SET facility_group = %s WHERE id = %s",
        (group, facility_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"no facility with id {facility_id}")


def delete_facility(conn: Connection, owner_id: uuid.UUID, facility_id: int) -> None:
    """Delete one of ``owner_id``'s facilities (its team + rosters cascade with it).

    Owner-scoped in the SQL itself — ``WHERE id = %s AND owner_id = %s`` — so a
    facility can never be deleted across accounts even if a caller passes an id it
    does not own; this mirrors :func:`delete_all_owner_data`, the account-wide
    erasure. Deleting the facility row CASCADEs through nurse / roster /
    roster_nurse / roster_cell (the migration's ``on delete cascade`` FKs), so one
    DELETE removes the whole facility and every week saved under it. Raises
    ``KeyError`` if no such facility exists for this owner — never a silent no-op.
    """
    cursor = conn.execute(
        "DELETE FROM facility WHERE id = %s AND owner_id = %s",
        (facility_id, owner_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"owner {owner_id} has no facility with id {facility_id}")


def add_nurse(conn: Connection, facility_id: int, nurse: Nurse) -> None:
    """Add one nurse to an existing facility (how a team is built incrementally).

    Raises ``ValueError`` if the facility does not exist or the name is already
    taken within it.
    """
    _require_facility(conn, facility_id)
    try:
        with conn.transaction():
            _insert_nurses(conn, facility_id, [nurse])
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"facility {facility_id} already has a nurse named {nurse.name!r}"
        ) from exc


def remove_nurse(conn: Connection, facility_id: int, name: str) -> None:
    """Remove one nurse from a facility's current team.

    Raises ``KeyError`` if the facility or the nurse does not exist — never a
    silent no-op. Past rosters are untouched: roster rows store the nurse's name
    as a snapshot with no foreign key back to this table, so historical weeks
    stay an accurate record of who was actually scheduled.
    """
    _require_facility(conn, facility_id)
    cursor = conn.execute(
        "DELETE FROM nurse WHERE facility_id = %s AND name = %s",
        (facility_id, name),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"facility {facility_id} has no nurse named {name!r}")


def update_nurse(
    conn: Connection,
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
        assignments.append("rank = %s")
        values.append(rank.value)
    if is_midwife is not None:
        assignments.append("is_midwife = %s")
        values.append(is_midwife)
    if not assignments:
        raise ValueError("nothing to update: pass a new rank and/or midwife flag")

    values.extend([facility_id, name])
    cursor = conn.execute(
        f"UPDATE nurse SET {', '.join(assignments)} "  # noqa: S608 — fixed literals
        "WHERE facility_id = %s AND name = %s",
        values,
    )
    if cursor.rowcount == 0:
        raise KeyError(f"facility {facility_id} has no nurse named {name!r}")


def load_carry_over_streaks(conn: Connection, facility_id: int) -> dict[str, int]:
    """The cold-start carry-over streak for each of a facility's nurses.

    Maps nurse name → trailing consecutive-work days as of the Saturday before the
    facility's first week (engine spec §10). Defaults to 0 for a nurse never given
    one. Read only for the very first generated week; afterwards the prior roster's
    ``ending_streak`` supersedes it (see :func:`app.service.generate_week`).
    """
    _require_facility(conn, facility_id)
    rows = conn.execute(
        "SELECT name, carry_over_streak FROM nurse WHERE facility_id = %s",
        (facility_id,),
    ).fetchall()
    return {_as_str(r[0]): _as_int(r[1]) for r in rows}


def set_carry_over_streaks(
    conn: Connection, facility_id: int, streaks: dict[str, int]
) -> None:
    """Store the cold-start carry-over streak for the named nurses, in one
    transaction. Names not on the team are ignored (no row updated); the 0–6 legal
    bound is the caller's to enforce (the law lives in the engine, not the store).
    Raises ``KeyError`` if the facility is unknown."""
    _require_facility(conn, facility_id)
    if not streaks:
        return
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "UPDATE nurse SET carry_over_streak = %s "
            "WHERE facility_id = %s AND name = %s",
            [(streak, facility_id, name) for name, streak in streaks.items()],
        )


def rename_nurse(
    conn: Connection, facility_id: int, old_name: str, new_name: str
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
                "SELECT 1 FROM nurse WHERE facility_id = %s AND name = %s",
                (facility_id, old_name),
            ).fetchone()
            is None
        ):
            raise KeyError(f"facility {facility_id} has no nurse named {old_name!r}")
        return

    try:
        with conn.transaction():
            cursor = conn.execute(
                "UPDATE nurse SET name = %s WHERE facility_id = %s AND name = %s",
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
                    f"UPDATE {table} SET nurse_name = %s "  # noqa: S608
                    "WHERE nurse_name = %s AND roster_id IN "
                    "(SELECT id FROM roster WHERE facility_id = %s)",
                    (new_name, old_name, facility_id),
                )
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"facility {facility_id} already has a nurse named {new_name!r}"
        ) from exc


def save_roster(conn: Connection, facility_id: int, output: RosterOutput) -> int:
    """Persist a generated week for a facility; return the new roster id.

    Raises ``KeyError`` if the facility is unknown, or ``RosterExistsError`` if a
    roster for that week already exists — we never silently overwrite an approved
    week. The grid drives the write; ``weekly_hours`` and ``ending_streak`` are
    looked up per nurse, so any key mismatch surfaces immediately rather than
    persisting a half-populated week.
    """
    _require_facility(conn, facility_id)
    try:
        with conn.transaction():
            cursor = conn.execute(
                "INSERT INTO roster (facility_id, week_start) "
                "VALUES (%s, %s) RETURNING id",
                (facility_id, output.week_start),
            )
            roster_id = _returned_id(cursor)
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO roster_nurse "
                    "(roster_id, nurse_name, weekly_hours, ending_streak) "
                    "VALUES (%s, %s, %s, %s)",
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
                cur.executemany(
                    "INSERT INTO roster_cell "
                    "(roster_id, nurse_name, day_index, shift) "
                    "VALUES (%s, %s, %s, %s)",
                    [
                        (roster_id, name, day_index, state.value)
                        for name, states in output.grid.items()
                        for day_index, state in enumerate(states)
                    ],
                )
    except psycopg.errors.UniqueViolation as exc:
        raise RosterExistsError(
            f"a roster for the week of {output.week_start.isoformat()} "
            f"already exists for facility {facility_id}"
        ) from exc
    return roster_id


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def load_facility(conn: Connection, facility_id: int) -> StoredFacility:
    """Load a facility and its team by id. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor, facility_group "
        "FROM facility WHERE id = %s",
        (facility_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility with id {facility_id}")
    return _row_to_facility(conn, row)


def load_facility_by_name(
    conn: Connection, owner_id: uuid.UUID, name: str
) -> StoredFacility:
    """Load one of ``owner_id``'s facilities by name. Raises ``KeyError`` if absent.

    Owner-scoped because names are only unique per owner — another owner's
    "Aranos" must never be reachable through this lookup.
    """
    row = conn.execute(
        "SELECT id, name, coverage_target, coverage_floor, facility_group "
        "FROM facility WHERE owner_id = %s AND name = %s",
        (owner_id, name),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility named {name!r}")
    return _row_to_facility(conn, row)


def list_facilities(
    conn: Connection, owner_id: uuid.UUID
) -> list[tuple[int, str, str | None]]:
    """Return ``(id, name, facility_group)`` for every facility ``owner_id`` owns.

    Ordered for the facilities page: standalone units first in name order
    (unchanged from before groups existed), then grouped units clustered by
    group — the template renders this list top-to-bottom with no re-sorting.
    """
    rows = conn.execute(
        "SELECT id, name, facility_group FROM facility "
        "WHERE owner_id = %s ORDER BY facility_group NULLS FIRST, name",
        (owner_id,),
    ).fetchall()
    return [(_as_int(r[0]), _as_str(r[1]), _as_opt_str(r[2])) for r in rows]


def load_roster(
    conn: Connection, facility_id: int, week_start: datetime.date
) -> StoredRoster:
    """Load one stored week. Raises ``KeyError`` if that week was never saved."""
    row = conn.execute(
        "SELECT id FROM roster WHERE facility_id = %s AND week_start = %s",
        (facility_id, week_start),
    ).fetchone()
    if row is None:
        raise KeyError(
            f"no roster for facility {facility_id} "
            f"for the week of {week_start.isoformat()}"
        )
    return _build_stored_roster(conn, _as_int(row[0]), week_start)


def delete_roster(
    conn: Connection, facility_id: int, week_start: datetime.date
) -> None:
    """Delete one saved week so the in-charge can generate it again.

    The per-nurse summary and grid rows CASCADE with the roster row (the
    migration's ``on delete cascade`` FKs), so one DELETE removes the whole
    week. The nurse rows' cold-start ``carry_over_streak`` values are untouched:
    if the deleted week was the facility's only one, the next generate falls
    back to the streaks entered at team setup, exactly as before the first
    generate (see :func:`app.service._seam_inputs_for`). Raises ``KeyError`` if
    that week was never saved — never a silent no-op.
    """
    cursor = conn.execute(
        "DELETE FROM roster WHERE facility_id = %s AND week_start = %s",
        (facility_id, week_start),
    )
    if cursor.rowcount == 0:
        raise KeyError(
            f"no roster for facility {facility_id} "
            f"for the week of {week_start.isoformat()}"
        )


def load_latest_roster_before(
    conn: Connection, facility_id: int, week_start: datetime.date
) -> StoredRoster | None:
    """Return the most recent stored week *strictly before* ``week_start``.

    This is the seam loader: generating week N feeds the returned week's
    ``ending_streak`` in as N's ``carry_over``. Returns ``None`` when there is no
    earlier week — a cold start, which is a normal state, not an error.
    """
    row = conn.execute(
        "SELECT id, week_start FROM roster "
        "WHERE facility_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT 1",
        (facility_id, week_start),
    ).fetchone()
    if row is None:
        return None
    return _build_stored_roster(conn, _as_int(row[0]), _as_date(row[1]))


def load_recent_rosters_before(
    conn: Connection, facility_id: int, week_start: datetime.date, limit: int
) -> list[StoredRoster]:
    """Return up to ``limit`` stored weeks *strictly before* ``week_start``,
    newest first.

    The S16 Sunday-history loader (engine spec §1): the service reads each
    week's Sunday column to count recent full/half Sundays per nurse. The
    newest entry doubles as the seam week (same week ``load_latest_roster_before``
    returns). An empty list is the cold-start state, not an error.
    """
    rows = conn.execute(
        "SELECT id, week_start FROM roster "
        "WHERE facility_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT %s",
        (facility_id, week_start, limit),
    ).fetchall()
    return [
        _build_stored_roster(conn, _as_int(row[0]), _as_date(row[1])) for row in rows
    ]


def list_roster_weeks(conn: Connection, facility_id: int) -> list[datetime.date]:
    """Return the start date of every stored week for a facility, newest first.

    A read-only listing for "which weeks does this facility have?" — the interface
    needs it to link from a facility to its saved rosters. Returns an empty list
    when the facility has no saved weeks (a normal cold-start state, not an error);
    an unknown facility likewise simply has none.
    """
    rows = conn.execute(
        "SELECT week_start FROM roster "
        "WHERE facility_id = %s ORDER BY week_start DESC",
        (facility_id,),
    ).fetchall()
    return [_as_date(r[0]) for r in rows]


# ---------------------------------------------------------------------------
# Account-level data rights (export + delete — checklist §6 / §13)
# ---------------------------------------------------------------------------


def export_owner_data(conn: Connection, owner_id: uuid.UUID) -> dict[str, Any]:
    """Return everything ``owner_id`` owns as a plain, JSON-serialisable dict.

    The data-portability half of the user's data rights (§6): one owner's
    facilities, their coverage settings, their whole team, and every saved week
    — and *only* that owner's, since every read is scoped by ``owner_id`` (the
    facility list) and then by the facility ids that list returned. It deliberately
    re-uses :func:`load_facility` and :func:`load_roster`, so the export carries
    exactly the data the app itself stores — one source of truth, no parallel
    SQL that could drift. Dates become ISO strings and enums their string values,
    so :func:`json.dumps` needs no custom encoder.
    """
    facilities: list[dict[str, Any]] = []
    for facility_id, _name, _group in list_facilities(conn, owner_id):
        facility = load_facility(conn, facility_id)
        rosters = [
            _roster_to_dict(load_roster(conn, facility_id, week))
            for week in list_roster_weeks(conn, facility_id)
        ]
        facilities.append(
            {
                "name": facility.name,
                "facility_group": facility.facility_group,
                "coverage_target": facility.config.coverage_target,
                "coverage_floor": facility.config.coverage_floor,
                "nurses": [
                    {
                        "name": nurse.name,
                        "rank": nurse.rank.value,
                        "is_midwife": nurse.is_midwife,
                    }
                    for nurse in facility.nurses
                ],
                "carry_over_streaks": load_carry_over_streaks(conn, facility_id),
                "rosters": rosters,
            }
        )
    return {
        "owner_id": str(owner_id),
        "exported_at": datetime.datetime.now(datetime.UTC).isoformat(),
        "facilities": facilities,
    }


def _roster_to_dict(roster: StoredRoster) -> dict[str, Any]:
    """One stored week as plain JSON: the grid keyed by nurse, plus its summary."""
    return {
        "week_start": roster.week_start.isoformat(),
        "grid": {
            name: [state.value for state in states]
            for name, states in roster.grid.items()
        },
        "weekly_hours": roster.weekly_hours,
        "ending_streak": roster.ending_streak,
    }


def delete_all_owner_data(conn: Connection, owner_id: uuid.UUID) -> int:
    """Delete every facility ``owner_id`` owns; return how many were removed.

    The erasure half of the user's data rights (§6 / §13). Deleting each facility
    CASCADEs through nurse / roster / roster_nurse / roster_cell (the migration's
    ``on delete cascade`` FKs), so one DELETE per facility clears all of an owner's
    app data. This is belt-and-braces: deleting the Supabase Auth user *also*
    cascades the facilities (``facility.owner_id ... on delete cascade``), but the
    web layer calls this first so the data is gone even if the later auth-user
    delete fails. Returns 0 for an owner with nothing stored — a clean no-op, not
    an error. It does NOT touch ``auth.users``: that row is Supabase's to delete
    (the web layer does so via the GoTrue admin API).
    """
    cursor = conn.execute("DELETE FROM facility WHERE owner_id = %s", (owner_id,))
    return cursor.rowcount


# ---------------------------------------------------------------------------
# Internal helpers (one source of truth for row <-> object mapping)
# ---------------------------------------------------------------------------


def _insert_nurses(conn: Connection, facility_id: int, nurses: list[Nurse]) -> None:
    """Insert nurse rows. The Rank enum stores its value; booleans are native."""
    if not nurses:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO nurse (facility_id, name, rank, is_midwife) "
            "VALUES (%s, %s, %s, %s)",
            [(facility_id, n.name, n.rank.value, n.is_midwife) for n in nurses],
        )


def _row_to_facility(conn: Connection, row: tuple[Any, ...]) -> StoredFacility:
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
        facility_group=_as_opt_str(row[4]),
    )


def _load_nurses(conn: Connection, facility_id: int) -> list[Nurse]:
    """Load a facility's nurses, ordered by name for a stable, readable result."""
    rows = conn.execute(
        "SELECT name, rank, is_midwife FROM nurse "
        "WHERE facility_id = %s ORDER BY name",
        (facility_id,),
    ).fetchall()
    return [
        Nurse(
            name=_as_str(r[0]),
            rank=Rank(_as_str(r[1])),
            is_midwife=_as_bool(r[2]),
        )
        for r in rows
    ]


def _build_stored_roster(
    conn: Connection, roster_id: int, week_start: datetime.date
) -> StoredRoster:
    """Reassemble a StoredRoster from its summary and cell rows."""
    summary = conn.execute(
        "SELECT nurse_name, weekly_hours, ending_streak FROM roster_nurse "
        "WHERE roster_id = %s ORDER BY nurse_name",
        (roster_id,),
    ).fetchall()
    weekly_hours = {_as_str(r[0]): _as_int(r[1]) for r in summary}
    ending_streak = {_as_str(r[0]): _as_int(r[2]) for r in summary}

    # ORDER BY (name, day) means each nurse's cells arrive in Sun..Sat order,
    # so appending rebuilds the 7-element grid list without per-cell sorting.
    cells = conn.execute(
        "SELECT nurse_name, day_index, shift FROM roster_cell "
        "WHERE roster_id = %s ORDER BY nurse_name, day_index",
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


def _returned_id(cursor: psycopg.Cursor[tuple[Any, ...]]) -> int:
    """The id from an ``INSERT ... RETURNING id`` (which always yields one row)."""
    row = cursor.fetchone()
    if row is None:  # unreachable for RETURNING; guards the type, not a real path
        raise RuntimeError("INSERT ... RETURNING produced no row")
    return _as_int(row[0])


def _as_int(value: Any) -> int:
    """Narrow an opaque database cell to int (integer/bigint columns)."""
    if not isinstance(value, int):
        raise TypeError(f"expected an integer from the database, got {value!r}")
    return value


def _as_str(value: Any) -> str:
    """Narrow an opaque database cell to str (text columns)."""
    if not isinstance(value, str):
        raise TypeError(f"expected a string from the database, got {value!r}")
    return value


def _as_opt_str(value: Any) -> str | None:
    """Narrow a nullable text column: None stays None, anything else must be str."""
    return None if value is None else _as_str(value)


def _as_bool(value: Any) -> bool:
    """Narrow an opaque database cell to bool (boolean columns)."""
    if not isinstance(value, bool):
        raise TypeError(f"expected a boolean from the database, got {value!r}")
    return value


def _as_date(value: Any) -> datetime.date:
    """Narrow an opaque database cell to a date (date columns)."""
    if not isinstance(value, datetime.date):
        raise TypeError(f"expected a date from the database, got {value!r}")
    return value


def _require_facility(conn: Connection, facility_id: int) -> None:
    """Raise ``KeyError`` unless the facility exists (clearer than a FK error)."""
    exists = conn.execute(
        "SELECT 1 FROM facility WHERE id = %s", (facility_id,)
    ).fetchone()
    if exists is None:
        raise KeyError(f"no facility with id {facility_id}")


def _unique_message(name: str, exc: psycopg.errors.UniqueViolation) -> str:
    """Turn a unique violation into a message naming the actual problem.

    Postgres reports the violated constraint by name (SQLite made us parse
    message text), so the mapping is exact.
    """
    constraint = exc.diag.constraint_name or ""
    if constraint == "facility_owner_id_name_key":
        return f"a facility named {name!r} already exists"
    if constraint == "nurse_facility_id_name_key":
        return "two nurses share a name (names must be unique within a facility)"
    return f"could not save facility {name!r}: {exc}"
