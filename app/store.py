"""PostgreSQL persistence for facilities, their departments, and teams (build-plan P2).

This is the lowest layer of the application package: it turns engine domain
objects (:class:`~engine.model.Nurse`) into rows and back, and knows nothing
about *how* a roster is generated. The engine never imports this module —
dependencies point one way only (data model -> engine -> application), so the
rules stay testable in isolation.

Storage is **Supabase Postgres** via psycopg. The schema is owned by the SQL
migrations in ``supabase/migrations/`` — :func:`connect` *verifies* the tables
exist and refuses an unmigrated database; it never creates schema itself (one
source of truth for the schema, and the store can't drift from the migration).

**The hierarchy (departments spec, 2026-07-09):** a **facility** is the
building/organisation an owner runs; it *contains* one or more **departments**,
and a department is the roster unit — one team, one stream of weeks (coverage
is fixed law since the 2026-07-14 standard-week ruling — nothing left to
configure per department). A ``combined`` facility (a clinic) has a single
implicit department;
a ``departmental`` facility (a hospital) has several the in-charge rosters
separately. Everything below the facility (nurses, rosters) hangs off a
**department**; the engine still receives just one department's team.

Multi-tenancy (P1 schema): every facility belongs to an **owner**
(``auth.users.id``) and facility names are unique *per owner*, so the
owner-aware functions take that id explicitly. A department's name is unique
*within its facility*, and its ownership derives through the facility. Until P3
wires Supabase Auth, callers pass :data:`DEV_OWNER_ID`. Row-Level Security is
enabled in the schema but only bites once P3 connects as an authenticated role —
a superuser/dev connection bypasses it, so app-level scoping here is the working
control.

Nurse identity is the name, unique within a department (the engine already keys
nurses by name), enforced by a UNIQUE constraint in the migration.
"""

import datetime
import uuid
from dataclasses import dataclass
from typing import Any, TypeAlias

import psycopg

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

# The two facility kinds (schema check constraint mirrors this). A clinic is
# 'combined' (one implicit department); a hospital is 'departmental'.
FACILITY_KIND_COMBINED = "combined"
FACILITY_KIND_DEPARTMENTAL = "departmental"

# The tables the migration creates; connect() refuses a database missing any.
_TABLES = ("facility", "department", "nurse", "roster", "roster_nurse", "roster_cell")


class RosterExistsError(ValueError):
    """Raised when saving a week a department already has — never overwrite silently.

    A subclass of ``ValueError`` so existing ``except ValueError`` callers still
    catch it, but a distinct type so a caller (e.g. the web layer) can tell "this
    week is already saved" apart from a malformed-input ``ValueError`` and show the
    right message instead of conflating the two.
    """


# ---------------------------------------------------------------------------
# Aggregates returned to callers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredDepartment:
    """A department (roster unit) as it lives in the database: name plus team.

    ``id`` is the database key; callers pass it back to load or extend the
    department. ``facility_id`` names the parent facility it belongs to.
    ``nurses`` is a plain engine type, so a caller can build a ``RosterInput``
    from a StoredDepartment without touching this module. There is no coverage
    config anymore (2026-07-14 standard-week ruling): the floor is fixed law,
    not a per-department setting.
    """

    id: int
    facility_id: int
    name: str
    nurses: list[Nurse]


@dataclass(frozen=True)
class TeamChangeSummary:
    """Counts of team edits actually persisted by :func:`save_team_changes`."""

    added: int
    updated: int
    removed: int


@dataclass(frozen=True)
class StoredFacility:
    """A facility (the building/organisation) as it lives in the database.

    A facility owns one or more :class:`StoredDepartment` roster units. ``kind``
    is ``'combined'`` (a clinic — one implicit department) or ``'departmental'``
    (a hospital — several departments rostered separately). The facility carries
    no coverage config or team of its own; those live on its departments.
    ``short_staffed`` is a standing facility-level declaration (rulings D2/D3,
    approved 2026-07-17, refined 2026-07-18) — never a per-week button (alarm
    fatigue). Default false.
    """

    id: int
    name: str
    kind: str
    short_staffed: bool = False


@dataclass(frozen=True)
class StoredRoster:
    """A generated week as persisted: the grid plus its per-nurse summary.

    Deliberately leaner than :class:`~engine.model.RosterOutput` — coverage and
    warnings are advisory/derivable and are not stored, so this type never
    pretends to carry data it doesn't have. ``ending_streak`` is the field the
    following week reads back as its ``carry_over``. ``planned_target`` is a
    legacy field: the per-week target choice was retired by the 2026-07-14
    standard-week ruling (the floor is fixed law now); it is kept only so old
    weeks' history export honestly, and every new week records the fixed floor.
    """

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]
    planned_target: int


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
    kind: str = FACILITY_KIND_COMBINED,
) -> int:
    """Insert a new (empty) facility for ``owner_id``; return its id.

    Names are unique per owner (two owners may each run an "Aranos"). ``kind`` is
    ``'combined'`` or ``'departmental'``. This creates the *building* only — a
    combined facility's single department is created alongside it by
    :func:`save_combined_facility`; a departmental facility's departments are
    added later. Raises ``ValueError`` if this owner already has a facility by
    that name, or if the owner id is unknown.
    """
    try:
        cursor = conn.execute(
            "INSERT INTO facility (owner_id, name, kind) VALUES (%s, %s, %s) "
            "RETURNING id",
            (owner_id, name, kind),
        )
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(_unique_message(name, exc)) from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise ValueError(
            f"owner {owner_id} does not exist in this database — for local "
            "development create it first:  python -m app init-dev-owner"
        ) from exc
    return _returned_id(cursor)


def save_department(
    conn: Connection,
    facility_id: int,
    name: str,
    nurses: list[Nurse],
) -> int:
    """Insert a department and its whole team under a facility, in one transaction.

    Returns the new department id. Raises ``ValueError`` if the facility already
    has a department by that name, if two nurses share a name, or if the facility
    id is unknown. The transaction means a duplicate nurse halfway through leaves
    *no* partial department behind.
    """
    try:
        with conn.transaction():
            cursor = conn.execute(
                # coverage_target/coverage_floor are legacy columns — unread
                # since the 2026-07-14 standard-week ruling (floor is law:
                # LegalLimits.coverage_floor). Kept with their old defaults
                # until a later housekeeping migration drops them.
                "INSERT INTO department (facility_id, name, coverage_target, "
                "coverage_floor) VALUES (%s, %s, 4, 3) RETURNING id",
                (facility_id, name),
            )
            department_id = _returned_id(cursor)
            _insert_nurses(conn, department_id, nurses)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(_unique_message(name, exc)) from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise ValueError(f"no facility with id {facility_id}") from exc
    return department_id


def save_combined_facility(
    conn: Connection,
    owner_id: uuid.UUID,
    name: str,
    nurses: list[Nurse],
) -> tuple[int, int]:
    """Create a clinic: a ``combined`` facility plus its single department, atomically.

    Returns ``(facility_id, department_id)``. The lone department takes the
    facility's own name (so a clinic reads as one thing everywhere). This is the
    signup path for a small facility — the whole "add a facility + its team" flow
    of the pre-hierarchy app, preserved. Raises ``ValueError`` on a duplicate
    facility name, a duplicate nurse name, or an unknown owner. One transaction:
    a failure part-way leaves neither the facility nor the department behind.
    """
    try:
        with conn.transaction():
            facility_id = save_facility(
                conn, owner_id, name, kind=FACILITY_KIND_COMBINED
            )
            department_id = save_department(conn, facility_id, name, nurses)
    except psycopg.errors.UniqueViolation as exc:  # pragma: no cover - inner maps it
        raise ValueError(_unique_message(name, exc)) from exc
    return facility_id, department_id


def delete_facility(conn: Connection, owner_id: uuid.UUID, facility_id: int) -> None:
    """Delete one of ``owner_id``'s facilities — its departments, teams, and rosters
    cascade with it.

    Owner-scoped in the SQL itself — ``WHERE id = %s AND owner_id = %s`` — so a
    facility can never be deleted across accounts even if a caller passes an id it
    does not own; this mirrors :func:`delete_all_owner_data`, the account-wide
    erasure. Deleting the facility row CASCADEs through department -> nurse /
    roster / roster_nurse / roster_cell (the migration's ``on delete cascade``
    FKs), so one DELETE removes the whole facility and every week saved under it.
    Raises ``KeyError`` if no such facility exists for this owner — never a silent
    no-op.
    """
    cursor = conn.execute(
        "DELETE FROM facility WHERE id = %s AND owner_id = %s",
        (facility_id, owner_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"owner {owner_id} has no facility with id {facility_id}")


def delete_department(conn: Connection, department_id: int) -> None:
    """Delete one department — its team and rosters cascade with it.

    Ownership is enforced upstream: a caller reaches a ``department_id`` only by
    resolving it through an owner-scoped facility, so this takes the id directly.
    Deleting the row CASCADEs through nurse / roster / roster_nurse / roster_cell.
    Raises ``KeyError`` if no such department exists — never a silent no-op.
    """
    cursor = conn.execute(
        "DELETE FROM department WHERE id = %s",
        (department_id,),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"no department with id {department_id}")


def add_nurse(conn: Connection, department_id: int, nurse: Nurse) -> None:
    """Add one nurse to an existing department (how a team is built incrementally).

    Raises ``ValueError`` if the department does not exist or the name is already
    taken within it.
    """
    _require_department(conn, department_id)
    try:
        with conn.transaction():
            _insert_nurses(conn, department_id, [nurse])
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"department {department_id} already has a nurse named {nurse.name!r}"
        ) from exc


def add_nurses(conn: Connection, department_id: int, nurses: list[Nurse]) -> None:
    """Add a whole team to a department in one transaction (the sheet's single submit).

    All-or-nothing on purpose: a partially-saved team leaves the in-charge unsure
    who actually landed, and she cannot tell from a list she has not seen yet.
    Raises ``KeyError`` if the department is unknown (like :func:`add_nurse`) and
    ``ValueError`` naming the offending nurse if a name is repeated within the
    batch or already taken in the department; nothing is inserted when it raises.
    """
    _require_department(conn, department_id)
    seen: set[str] = set()
    for nurse in nurses:
        if nurse.name in seen:
            raise ValueError(f"{nurse.name!r} appears twice in this team")
        seen.add(nurse.name)
    try:
        with conn.transaction():
            _insert_nurses(conn, department_id, nurses)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"this department already has a nurse named "
            f"{_duplicate_name(conn, department_id, nurses)!r}"
        ) from exc


def _duplicate_name(conn: Connection, department_id: int, nurses: list[Nurse]) -> str:
    """The batch name Postgres rejected, recovered by asking which one exists.

    The unique-violation detail is not guaranteed to carry the value, so the
    already-stored team is consulted instead — the transaction has rolled back
    by now, so this reads the department as it was before the failed insert.
    Falls back to the first name in the batch if nothing matches, keeping the
    message useful rather than empty.
    """
    existing = {n.name for n in _load_nurses(conn, department_id)}
    for nurse in nurses:
        if nurse.name in existing:
            return nurse.name
    return nurses[0].name if nurses else ""


def remove_nurse(conn: Connection, department_id: int, name: str) -> None:
    """Remove one nurse from a department's current team.

    Raises ``KeyError`` if the department or the nurse does not exist — never a
    silent no-op. Past rosters are untouched: roster rows store the nurse's name
    as a snapshot with no foreign key back to this table, so historical weeks
    stay an accurate record of who was actually scheduled.
    """
    _require_department(conn, department_id)
    cursor = conn.execute(
        "DELETE FROM nurse WHERE department_id = %s AND name = %s",
        (department_id, name),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"department {department_id} has no nurse named {name!r}")


def remove_nurses(conn: Connection, department_id: int, names: list[str]) -> list[str]:
    """Remove several nurses from a department's team at once; return who went.

    The bulk sibling of :func:`remove_nurse`, shaped exactly like
    :func:`delete_rosters`: one transaction, one statement, and ``RETURNING``
    makes it self-reporting so the caller's flash count and audit trail reflect
    what the database did rather than what a form claimed — a double submit
    yields a shorter list, never an error. Names not on the team are simply
    absent from the result (they may have been removed in another tab), and an
    empty input touches nothing.

    Unlike the single-nurse version this does NOT raise for an unknown name:
    the caller is a multi-select whose selection can legitimately go stale. An
    unknown *department* still raises ``KeyError`` — that is a routing bug, not
    a stale selection. Past rosters keep their name snapshots either way (see
    :func:`remove_nurse`).
    """
    _require_department(conn, department_id)
    if not names:
        return []
    with conn.transaction():
        rows = conn.execute(
            "DELETE FROM nurse "
            "WHERE department_id = %s AND name = ANY(%s) "
            "RETURNING name",
            (department_id, names),
        ).fetchall()
    return sorted(str(row[0]) for row in rows)


def update_nurse(
    conn: Connection,
    department_id: int,
    name: str,
    *,
    rank: Rank | None = None,
    is_midwife: bool | None = None,
) -> None:
    """Change a nurse's rank and/or midwife flag in place.

    Only the fields supplied are changed. Raises ``ValueError`` if neither is
    given (nothing to do), and ``KeyError`` if the department or nurse is unknown.

    The name is the identity key and is *not* changeable here: renaming must also
    migrate stored rosters (the week seam matches nurses by name), so it is a
    separate operation, not a field update.
    """
    _require_department(conn, department_id)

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

    values.extend([department_id, name])
    cursor = conn.execute(
        f"UPDATE nurse SET {', '.join(assignments)} "  # noqa: S608 — fixed literals
        "WHERE department_id = %s AND name = %s",
        values,
    )
    if cursor.rowcount == 0:
        raise KeyError(f"department {department_id} has no nurse named {name!r}")


def save_team_changes(
    conn: Connection,
    department_id: int,
    updates: list[tuple[str, Nurse]],
    additions: list[Nurse],
    removals: list[str],
) -> TeamChangeSummary:
    """Apply a bulk team edit as one transaction, preserving renamed history.

    Renames are staged through unique temporary names so swaps and longer rename
    cycles do not collide with the department's unique-name constraint. The same
    staging names are carried through stored roster rows, keeping the week seam
    matched to the right nurse. Removed nurses leave historical roster snapshots
    untouched.
    """
    _require_department(conn, department_id)
    current = {n.name: n for n in _load_nurses(conn, department_id)}
    update_names = [old_name for old_name, _ in updates]
    remove_names = set(removals)

    if len(update_names) != len(set(update_names)):
        raise ValueError("a team member was submitted more than once")
    if len(removals) != len(remove_names):
        raise ValueError("a team member was selected for removal more than once")
    if not set(update_names) <= current.keys():
        raise KeyError("the team changed while it was being edited; reload the page")
    if not remove_names <= current.keys():
        raise KeyError("the team changed while it was being edited; reload the page")
    if remove_names & set(update_names):
        raise ValueError("a team member cannot be edited and removed at the same time")

    update_by_name = dict(updates)
    if any(not nurse.name.strip() for nurse in [*update_by_name.values(), *additions]):
        raise ValueError("every team member needs a name")

    # A removed nurse's old name cannot be reused in the same save: their
    # historical row may share a week with the nurse being renamed to that name.
    if any(
        nurse.name in remove_names for nurse in [*update_by_name.values(), *additions]
    ):
        raise ValueError("a removed name cannot be reused in the same save")

    unchanged_names = set(current) - set(update_names) - remove_names
    final_names = [
        *unchanged_names,
        *(nurse.name for nurse in update_by_name.values()),
        *(nurse.name for nurse in additions),
    ]
    if len(final_names) != len(set(final_names)):
        raise ValueError("each team member must have a different name")

    updated_count = sum(current[old_name] != nurse for old_name, nurse in updates)
    try:
        with conn.transaction():
            live_names = {
                _as_str(row[0])
                for row in conn.execute(
                    "SELECT name FROM nurse WHERE department_id = %s FOR UPDATE",
                    (department_id,),
                ).fetchall()
            }
            if not set(update_names) <= live_names or not remove_names <= live_names:
                raise KeyError(
                    "the team changed while it was being edited; reload the page"
                )

            removed_rows = []
            if remove_names:
                removed_rows = conn.execute(
                    "DELETE FROM nurse "
                    "WHERE department_id = %s AND name = ANY(%s) "
                    "RETURNING name",
                    (department_id, list(remove_names)),
                ).fetchall()

            occupied_names = set(current) | set(final_names)
            staged: list[tuple[str, str, Nurse]] = []
            for old_name, nurse in updates:
                if old_name == nurse.name:
                    continue
                temporary_name = f"__team_edit_{uuid.uuid4().hex}"
                while temporary_name in occupied_names:
                    temporary_name = f"__team_edit_{uuid.uuid4().hex}"
                occupied_names.add(temporary_name)
                _rename_nurse_rows(conn, department_id, old_name, temporary_name)
                staged.append((temporary_name, nurse.name, nurse))

            for temporary_name, new_name, _nurse in staged:
                _rename_nurse_rows(conn, department_id, temporary_name, new_name)

            for old_name, nurse in updates:
                target_name = nurse.name
                cursor = conn.execute(
                    "UPDATE nurse SET rank = %s, is_midwife = %s "
                    "WHERE department_id = %s AND name = %s",
                    (nurse.rank.value, nurse.is_midwife, department_id, target_name),
                )
                if cursor.rowcount == 0:
                    raise KeyError(
                        "the team changed while it was being edited; reload the page"
                    )

            _insert_nurses(conn, department_id, additions)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            "A team member with one of these names was added in another tab. "
            "Reload the team and try again."
        ) from exc

    return TeamChangeSummary(
        added=len(additions),
        updated=updated_count,
        removed=len(removed_rows),
    )


def load_carry_over_streaks(conn: Connection, department_id: int) -> dict[str, int]:
    """The cold-start carry-over streak for each of a department's nurses.

    Maps nurse name → trailing consecutive-work days as of the Saturday before the
    department's first week (engine spec §10). Defaults to 0 for a nurse never given
    one. Read only for the very first generated week; afterwards the prior roster's
    ``ending_streak`` supersedes it (see :func:`app.service.generate_week`).
    """
    _require_department(conn, department_id)
    rows = conn.execute(
        "SELECT name, carry_over_streak FROM nurse WHERE department_id = %s",
        (department_id,),
    ).fetchall()
    return {_as_str(r[0]): _as_int(r[1]) for r in rows}


def names_ever_rostered(conn: Connection, department_id: int) -> set[str]:
    """Every nurse name that appears in any stored week for this department.

    "Has derived history": a name in here has been through the seam at least
    once, so her streak comes from a grid the tool itself produced. A name *not*
    in here has never been rostered, so the only record of the days she has
    already worked is the onboarding answer (engine spec §10, extended by the
    2026-08-20 ruling from "the first week" to "any nurse with no stored
    history" — a mid-run transfer is exactly the person who arrives partway
    through a run).
    """
    _require_department(conn, department_id)
    rows = conn.execute(
        "SELECT DISTINCT rn.nurse_name FROM roster_nurse rn "
        "JOIN roster r ON r.id = rn.roster_id "
        "WHERE r.department_id = %s",
        (department_id,),
    ).fetchall()
    return {_as_str(r[0]) for r in rows}


def set_carry_over_streaks(
    conn: Connection, department_id: int, streaks: dict[str, int]
) -> None:
    """Store the cold-start carry-over streak for the named nurses, in one
    transaction. Names not on the team are ignored (no row updated); the 0–6 legal
    bound is the caller's to enforce (the law lives in the engine, not the store).
    Raises ``KeyError`` if the department is unknown."""
    _require_department(conn, department_id)
    if not streaks:
        return
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "UPDATE nurse SET carry_over_streak = %s "
            "WHERE department_id = %s AND name = %s",
            [(streak, department_id, name) for name, streak in streaks.items()],
        )


def set_short_staffed(conn: Connection, facility_id: int, enabled: bool) -> None:
    """Flip the facility's standing short-staffed declaration (rulings D2/D3).

    Facility-level and standing by design — never per-week. Raises KeyError
    for an unknown facility so a stale id can never silently no-op.
    """
    cur = conn.execute(
        "UPDATE facility SET short_staffed = %s WHERE id = %s",
        (enabled, facility_id),
    )
    if cur.rowcount == 0:
        raise KeyError(f"no facility with id {facility_id}")


def rename_nurse(
    conn: Connection, department_id: int, old_name: str, new_name: str
) -> None:
    """Rename a nurse, migrating the name across this department's stored rosters.

    The week seam matches nurses by name and historical roster rows store the name as
    a snapshot, so a rename must update the team row AND every stored ``roster_nurse``
    / ``roster_cell`` row in one transaction — otherwise the renamed nurse's
    carry-over streak would silently reset to 0 (the >6-consecutive-day bug this
    product exists to prevent). This is why a rename is a dedicated operation, not a
    field update (build-plan B2).

    Raises ``ValueError`` if ``new_name`` is blank or already used by another nurse in
    the department, and ``KeyError`` if the department or ``old_name`` is unknown.
    """
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("the new name cannot be blank")
    _require_department(conn, department_id)

    if new_name == old_name:  # no-op, but still confirm the nurse exists
        if (
            conn.execute(
                "SELECT 1 FROM nurse WHERE department_id = %s AND name = %s",
                (department_id, old_name),
            ).fetchone()
            is None
        ):
            raise KeyError(
                f"department {department_id} has no nurse named {old_name!r}"
            )
        return

    try:
        with conn.transaction():
            _rename_nurse_rows(conn, department_id, old_name, new_name)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"department {department_id} already has a nurse named {new_name!r}"
        ) from exc


def _rename_nurse_rows(
    conn: Connection, department_id: int, old_name: str, new_name: str
) -> None:
    """Rename one nurse and her stored roster rows within the current transaction."""
    cursor = conn.execute(
        "UPDATE nurse SET name = %s WHERE department_id = %s AND name = %s",
        (new_name, department_id, old_name),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"department {department_id} has no nurse named {old_name!r}")
    # The week seam matches by name; migrate every stored snapshot with the team row.
    for table in ("roster_nurse", "roster_cell"):
        conn.execute(
            f"UPDATE {table} SET nurse_name = %s "  # noqa: S608
            "WHERE nurse_name = %s AND roster_id IN "
            "(SELECT id FROM roster WHERE department_id = %s)",
            (new_name, old_name, department_id),
        )


def save_roster(conn: Connection, department_id: int, output: RosterOutput) -> int:
    """Persist a generated week for a department; return the new roster id.

    Raises ``KeyError`` if the department is unknown, or ``RosterExistsError`` if a
    roster for that week already exists — we never silently overwrite an approved
    week. The grid drives the write; ``weekly_hours`` and ``ending_streak`` are
    looked up per nurse, so any key mismatch surfaces immediately rather than
    persisting a half-populated week.
    """
    _require_department(conn, department_id)
    try:
        with conn.transaction():
            cursor = conn.execute(
                # planned_target is a legacy column: the per-week target choice
                # was retired 2026-07-14 (standard-week ruling). New weeks
                # record the fixed floor so the NOT NULL history stays honest.
                "INSERT INTO roster (department_id, week_start, planned_target) "
                "VALUES (%s, %s, 3) RETURNING id",
                (department_id, output.week_start),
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
            f"already exists for department {department_id}"
        ) from exc
    return roster_id


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def load_facility(conn: Connection, facility_id: int) -> StoredFacility:
    """Load a facility (the building) by id. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, name, kind, short_staffed FROM facility WHERE id = %s",
        (facility_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility with id {facility_id}")
    return StoredFacility(
        id=_as_int(row[0]),
        name=_as_str(row[1]),
        kind=_as_str(row[2]),
        short_staffed=_as_bool(row[3]),
    )


def load_facility_by_name(
    conn: Connection, owner_id: uuid.UUID, name: str
) -> StoredFacility:
    """Load one of ``owner_id``'s facilities by name. Raises ``KeyError`` if absent.

    Owner-scoped because names are only unique per owner — another owner's
    "Aranos" must never be reachable through this lookup.
    """
    row = conn.execute(
        "SELECT id, name, kind, short_staffed FROM facility "
        "WHERE owner_id = %s AND name = %s",
        (owner_id, name),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility named {name!r}")
    return StoredFacility(
        id=_as_int(row[0]),
        name=_as_str(row[1]),
        kind=_as_str(row[2]),
        short_staffed=_as_bool(row[3]),
    )


def load_department(conn: Connection, department_id: int) -> StoredDepartment:
    """Load a department and its team by id. Raises ``KeyError`` if not found."""
    row = conn.execute(
        "SELECT id, facility_id, name FROM department WHERE id = %s",
        (department_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no department with id {department_id}")
    return _row_to_department(conn, row)


def list_facilities(
    conn: Connection, owner_id: uuid.UUID
) -> list[tuple[int, str, str]]:
    """Return ``(id, name, kind)`` for every facility ``owner_id`` owns.

    Ordered by name.
    """
    rows = conn.execute(
        "SELECT id, name, kind FROM facility WHERE owner_id = %s ORDER BY name",
        (owner_id,),
    ).fetchall()
    return [(_as_int(r[0]), _as_str(r[1]), _as_str(r[2])) for r in rows]


def list_departments(conn: Connection, facility_id: int) -> list[tuple[int, str]]:
    """Return ``(id, name)`` for every department under a facility, name-ordered.

    A ``combined`` facility has exactly one; a ``departmental`` facility has the
    departments the in-charge added. An unknown facility simply has none.
    """
    rows = conn.execute(
        "SELECT id, name FROM department WHERE facility_id = %s ORDER BY name",
        (facility_id,),
    ).fetchall()
    return [(_as_int(r[0]), _as_str(r[1])) for r in rows]


def load_roster(
    conn: Connection, department_id: int, week_start: datetime.date
) -> StoredRoster:
    """Load one stored week. Raises ``KeyError`` if that week was never saved."""
    row = conn.execute(
        "SELECT id, planned_target FROM roster "
        "WHERE department_id = %s AND week_start = %s",
        (department_id, week_start),
    ).fetchone()
    if row is None:
        raise KeyError(
            f"no roster for department {department_id} "
            f"for the week of {week_start.isoformat()}"
        )
    return _build_stored_roster(conn, _as_int(row[0]), week_start, _as_int(row[1]))


def delete_roster(
    conn: Connection, department_id: int, week_start: datetime.date
) -> None:
    """Delete one saved week so the in-charge can generate it again.

    A thin wrapper over :func:`delete_rosters` — one DELETE statement in the
    codebase (the one-source-of-truth rule applied to SQL). The nurse rows'
    cold-start ``carry_over_streak`` values are untouched: if the deleted week
    was the department's only one, the next generate falls back to the streaks
    entered at team setup, exactly as before the first generate (see
    :func:`app.service._seam_inputs_for`). Raises ``KeyError`` if that week was
    never saved — never a silent no-op.
    """
    if not delete_rosters(conn, department_id, [week_start]):
        raise KeyError(
            f"no roster for department {department_id} "
            f"for the week of {week_start.isoformat()}"
        )


def delete_rosters(
    conn: Connection, department_id: int, week_starts: list[datetime.date]
) -> list[datetime.date]:
    """Delete several saved weeks at once; return the weeks actually deleted.

    One transaction, one statement — the per-nurse summary and grid rows
    CASCADE with each roster row (the migration's ``on delete cascade`` FKs).
    ``RETURNING`` makes the operation self-reporting: the caller's flash count
    and audit trail reflect what the database did, not what a form claimed, so
    a double submit yields a smaller list, never an error (spec 2026-07-16).
    Weeks never saved are simply absent from the result; an empty input
    returns ``[]`` without touching the database.
    """
    if not week_starts:
        return []
    with conn.transaction():
        rows = conn.execute(
            "DELETE FROM roster "
            "WHERE department_id = %s AND week_start = ANY(%s) "
            "RETURNING week_start",
            (department_id, week_starts),
        ).fetchall()
    return sorted(_as_date(row[0]) for row in rows)


def delete_rosters_from(
    conn: Connection, department_id: int, week_start: datetime.date
) -> list[datetime.date]:
    """Delete a department's stored weeks from ``week_start`` onward; return them.

    Same shape as :func:`delete_rosters` — one transaction, one statement,
    ``RETURNING`` so the caller reports what the database actually removed.
    """
    with conn.transaction():
        rows = conn.execute(
            "DELETE FROM roster "
            "WHERE department_id = %s AND week_start >= %s "
            "RETURNING week_start",
            (department_id, week_start),
        ).fetchall()
    return sorted(_as_date(row[0]) for row in rows)


def load_latest_roster_before(
    conn: Connection, department_id: int, week_start: datetime.date
) -> StoredRoster | None:
    """Return the most recent stored week *strictly before* ``week_start``.

    This is the seam loader: generating week N feeds the returned week's
    ``ending_streak`` in as N's ``carry_over``. Returns ``None`` when there is no
    earlier week — a cold start, which is a normal state, not an error.
    """
    row = conn.execute(
        "SELECT id, week_start, planned_target FROM roster "
        "WHERE department_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT 1",
        (department_id, week_start),
    ).fetchone()
    if row is None:
        return None
    return _build_stored_roster(
        conn, _as_int(row[0]), _as_date(row[1]), _as_int(row[2])
    )


def load_recent_rosters_before(
    conn: Connection, department_id: int, week_start: datetime.date, limit: int
) -> list[StoredRoster]:
    """Return up to ``limit`` stored weeks *strictly before* ``week_start``,
    newest first.

    The S16 Sunday-history loader (engine spec §1): the service reads each
    week's Sunday column to count recent full/half Sundays per nurse. The
    newest entry doubles as the seam week (same week ``load_latest_roster_before``
    returns). An empty list is the cold-start state, not an error.
    """
    rows = conn.execute(
        "SELECT id, week_start, planned_target FROM roster "
        "WHERE department_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT %s",
        (department_id, week_start, limit),
    ).fetchall()
    return [
        _build_stored_roster(conn, _as_int(row[0]), _as_date(row[1]), _as_int(row[2]))
        for row in rows
    ]


def list_roster_weeks(conn: Connection, department_id: int) -> list[datetime.date]:
    """Return the start date of every stored week for a department, newest first.

    A read-only listing for "which weeks does this department have?" — the interface
    needs it to link from a department to its saved rosters. Returns an empty list
    when the department has no saved weeks (a normal cold-start state, not an error);
    an unknown department likewise simply has none.
    """
    rows = conn.execute(
        "SELECT week_start FROM roster "
        "WHERE department_id = %s ORDER BY week_start DESC",
        (department_id,),
    ).fetchall()
    return [_as_date(r[0]) for r in rows]


# ---------------------------------------------------------------------------
# Account-level data rights (export + delete — checklist §6 / §13)
# ---------------------------------------------------------------------------


def export_owner_data(conn: Connection, owner_id: uuid.UUID) -> dict[str, Any]:
    """Return everything ``owner_id`` owns as a plain, JSON-serialisable dict.

    The data-portability half of the user's data rights (§6): one owner's
    facilities, each facility's departments, their coverage settings, their whole
    team, and every saved week — and *only* that owner's, since every read is
    scoped by ``owner_id`` (the facility list) and then by the ids those lists
    returned. It deliberately re-uses :func:`load_department` and
    :func:`load_roster`, so the export carries exactly the data the app itself
    stores — one source of truth, no parallel SQL that could drift. Dates become
    ISO strings and enums their string values, so :func:`json.dumps` needs no
    custom encoder.
    """
    facilities: list[dict[str, Any]] = []
    for facility_id, facility_name, kind in list_facilities(conn, owner_id):
        departments: list[dict[str, Any]] = []
        for department_id, _dept_name in list_departments(conn, facility_id):
            department = load_department(conn, department_id)
            rosters = [
                _roster_to_dict(load_roster(conn, department_id, week))
                for week in list_roster_weeks(conn, department_id)
            ]
            departments.append(
                {
                    "name": department.name,
                    "nurses": [
                        {
                            "name": nurse.name,
                            "rank": nurse.rank.value,
                            "is_midwife": nurse.is_midwife,
                        }
                        for nurse in department.nurses
                    ],
                    "carry_over_streaks": load_carry_over_streaks(conn, department_id),
                    "rosters": rosters,
                }
            )
        facilities.append(
            {"name": facility_name, "kind": kind, "departments": departments}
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
        "planned_target": roster.planned_target,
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
    CASCADEs through department -> nurse / roster / roster_nurse / roster_cell (the
    migration's ``on delete cascade`` FKs), so one DELETE per owner clears all of an
    owner's app data. This is belt-and-braces: deleting the Supabase Auth user *also*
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


def _insert_nurses(conn: Connection, department_id: int, nurses: list[Nurse]) -> None:
    """Insert nurse rows. The Rank enum stores its value; booleans are native."""
    if not nurses:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO nurse (department_id, name, rank, is_midwife) "
            "VALUES (%s, %s, %s, %s)",
            [(department_id, n.name, n.rank.value, n.is_midwife) for n in nurses],
        )


def _row_to_department(conn: Connection, row: tuple[Any, ...]) -> StoredDepartment:
    """Build a StoredDepartment from a department row, fetching its nurses."""
    department_id = _as_int(row[0])
    return StoredDepartment(
        id=department_id,
        facility_id=_as_int(row[1]),
        name=_as_str(row[2]),
        nurses=_load_nurses(conn, department_id),
    )


def _load_nurses(conn: Connection, department_id: int) -> list[Nurse]:
    """Load a department's nurses, ordered by name for a stable, readable result."""
    rows = conn.execute(
        "SELECT name, rank, is_midwife FROM nurse "
        "WHERE department_id = %s ORDER BY name",
        (department_id,),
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
    conn: Connection, roster_id: int, week_start: datetime.date, planned_target: int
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
        planned_target=planned_target,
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


def _require_department(conn: Connection, department_id: int) -> None:
    """Raise ``KeyError`` unless the department exists (clearer than a FK error)."""
    exists = conn.execute(
        "SELECT 1 FROM department WHERE id = %s", (department_id,)
    ).fetchone()
    if exists is None:
        raise KeyError(f"no department with id {department_id}")


def _unique_message(name: str, exc: psycopg.errors.UniqueViolation) -> str:
    """Turn a unique violation into a message naming the actual problem.

    Postgres reports the violated constraint by name (SQLite made us parse
    message text), so the mapping is exact.
    """
    constraint = exc.diag.constraint_name or ""
    if constraint == "facility_owner_id_name_key":
        return f"a facility named {name!r} already exists"
    if constraint == "department_facility_id_name_key":
        return f"a department named {name!r} already exists in this facility"
    if constraint == "nurse_department_id_name_key":
        return "two nurses share a name (names must be unique within a department)"
    return f"could not save {name!r}: {exc}"
