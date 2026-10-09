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
*within its facility*, and its ownership derives through the facility. The web
layer passes the signed-in account; the CLI passes :data:`DEV_OWNER_ID` unless
told otherwise.

Two layers enforce that boundary (architecture fix 6, decision 022). The
application layer scopes every query by owner id, as above. Beneath it, the
database's Row-Level Security policies compare each row's owner with the owner
a **connection** is scoped to: :func:`connect` takes the owner and hands it to
the policies through :func:`scope_to_owner`, and the app connects as a role
that cannot bypass them. A function here that takes a bare id — a department,
a roster — therefore returns nothing for another owner's row even if a bug
above it forgot to check; an unscoped connection returns nothing at all.

Nurse identity is the ``nurse.id`` row (architecture fix 4, decision 020). A
stored week references the id, so a rename is one UPDATE and a departed nurse is
*deactivated*, never deleted, because her row is the key her weeks hold. Names
are unique only among a department's **active** members (a partial unique index
in the migration), so a new hire may reuse a departed nurse's name without
inheriting a row of her history. The engine still keys one week's solve by name,
which stays sound because it only ever sees the active team.
"""

import datetime
import json
import uuid
from dataclasses import dataclass
from typing import Any, TypeAlias

import psycopg
from psycopg_pool import ConnectionPool

from engine.model import Nurse, Rank, RosterOutput, ShiftState

# The connection type every layer above annotates with. Aliased here so the
# service/CLI/web layers depend on the *store's* idea of a connection, not on
# psycopg directly — if the driver ever changes, this is the only line that
# names it.
Connection: TypeAlias = psycopg.Connection[tuple[Any, ...]]

# A pool of those connections, for a long-running process (the web app). Built
# by :func:`open_pool`, the one place its driver-specific settings live.
Pool: TypeAlias = ConnectionPool[Connection]

# P2 scaffolding: the single owner all data belongs to until P3 wires real
# Supabase Auth logins. Local development only — production data must never be
# created under this id; P3 replaces every use with the logged-in user's id.
DEV_OWNER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

# The DSN used when no DATABASE_URL is configured: the local Supabase stack
# (`supabase start`), as the application role — subject to Row-Level Security
# exactly as in production. Its local password is set by supabase/seed.sql.
# Production always supplies DATABASE_URL explicitly (P4).
LOCAL_DSN = "postgresql://app_user:app_user@127.0.0.1:54322/postgres"

# The local stack's superuser, for the few things the application role may
# not do: creating the dev owner in ``auth.users`` (:func:`ensure_dev_owner`)
# and the test suite's truncation between tests. Never the app's own
# connection — it bypasses Row-Level Security.
LOCAL_ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"

# The two facility kinds (schema check constraint mirrors this). A clinic is
# 'combined' (one implicit department); a hospital is 'departmental'.
FACILITY_KIND_COMBINED = "combined"
FACILITY_KIND_DEPARTMENTAL = "departmental"

# Every table and column the queries in this module touch — the shape of the
# database this code was written against. connect() refuses a database missing
# any of it, so a migration the code needs but the database never received
# fails at the first connection, and at boot (web.create_app), instead of on
# every request (decision 023). Declared once, here, so a new column is added
# in the same change as the query that reads it.
_SCHEMA: dict[str, frozenset[str]] = {
    "facility": frozenset({"id", "owner_id", "name", "kind", "short_staffed"}),
    "department": frozenset({"id", "facility_id", "name"}),
    "nurse": frozenset(
        {
            "id",
            "department_id",
            "name",
            "rank",
            "is_midwife",
            "carry_over_streak",
            "active",
        }
    ),
    "roster": frozenset({"id", "department_id", "week_start"}),
    "roster_nurse": frozenset(
        {"roster_id", "nurse_id", "weekly_hours", "ending_streak"}
    ),
    "roster_cell": frozenset({"roster_id", "nurse_id", "day_index", "shift"}),
}

# The shape of export_owner_data()'s result; bumped when a field is added,
# dropped or re-keyed, so a reader of an old file knows what it is looking at.
EXPORT_FORMAT = 2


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
class StoredNurse:
    """One ``nurse`` row: the identity a stored week references (decision 020).

    ``id`` is the key ``roster_nurse`` / ``roster_cell`` hold. ``active`` is
    whether she is on the team now; a nurse who left stays as an inactive row
    for as long as a stored week references her. ``rank`` and ``is_midwife``
    are ``None`` only on a departed nurse the migration reconstructed from a
    stored name — facts the tool no longer knows and does not invent. An
    active nurse always has both (a check constraint in the schema).
    """

    id: int
    name: str
    rank: Rank | None
    is_midwife: bool | None
    active: bool

    def as_nurse(self) -> Nurse:
        """This row as the engine's :class:`~engine.model.Nurse`.

        Only an active member can be rostered, and only an active member is
        guaranteed to carry the rank and midwife flag the engine needs.
        """
        if self.rank is None or self.is_midwife is None:
            raise ValueError(
                f"{self.name!r} is no longer on the team and her rank is unknown"
            )
        return Nurse(name=self.name, rank=self.rank, is_midwife=self.is_midwife)


@dataclass(frozen=True)
class StoredDepartment:
    """A department (roster unit) as it lives in the database: name plus team.

    ``id`` is the database key; callers pass it back to load or extend the
    department. ``facility_id`` names the parent facility it belongs to.
    ``members`` is every nurse row the department holds, active or not, in
    name order; ``nurses`` is the active team as plain engine types, so a
    caller can build a ``RosterInput`` from a StoredDepartment without touching
    this module. There is no coverage config anymore (2026-07-14 standard-week
    ruling): the floor is fixed law, not a per-department setting.
    """

    id: int
    facility_id: int
    name: str
    members: list[StoredNurse]

    @property
    def nurses(self) -> list[Nurse]:
        """The active team — the only nurses the engine is ever handed."""
        return [m.as_nurse() for m in self.members if m.active]

    @property
    def active_ids(self) -> set[int]:
        """The row ids of the active team (what a stored week is matched on)."""
        return {m.id for m in self.members if m.active}


@dataclass(frozen=True)
class TeamChangeSummary:
    """Counts of team edits actually persisted by :func:`save_team_changes`."""

    added: int
    updated: int
    removed: int


@dataclass(frozen=True)
class StoredFacility:
    """A facility (the building/organisation) as it lives in the database.

    ``owner_id`` is the account the facility belongs to — the fact every view
    checks before serving an id-keyed URL (decision 018). A facility owns one or
    more :class:`StoredDepartment` roster units. ``kind``
    is ``'combined'`` (a clinic — one implicit department) or ``'departmental'``
    (a hospital — several departments rostered separately). The facility carries
    no coverage config or team of its own; those live on its departments.
    ``short_staffed`` is a standing facility-level declaration (rulings D2/D3,
    approved 2026-07-17, refined 2026-07-18) — never a per-week button (alarm
    fatigue). Default false.
    """

    id: int
    owner_id: uuid.UUID
    name: str
    kind: str
    short_staffed: bool = False


@dataclass(frozen=True)
class StoredRoster:
    """A generated week as persisted: the grid plus its per-nurse summary.

    Deliberately leaner than :class:`~engine.model.RosterOutput` — coverage and
    warnings are advisory/derivable and are not stored, so this type never
    pretends to carry data it doesn't have. ``ending_streak`` is the field the
    following week reads back as its ``carry_over``.

    The grid, hours and streaks are keyed by the nurse's *current* name (the
    week references her row, and the row carries the name — so a rename shows
    everywhere at once). ``nurse_ids`` maps each of those names to the row id
    the week actually holds, so a caller can tell a departed nurse's week from
    a namesake's: see :meth:`for_members`.
    """

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]
    nurse_ids: dict[str, int]

    def for_members(self, member_ids: set[int]) -> "StoredRoster":
        """This week restricted to the nurses whose row id is in ``member_ids``.

        How the service reads history for the *current* team (decision 020):
        a departed nurse and a new hire who reuses her name are different rows,
        so matching on the id, not the name, keeps the departed nurse's streak
        and rotation facts from being handed to the newcomer.
        """
        keep = {
            name for name, nurse_id in self.nurse_ids.items() if nurse_id in member_ids
        }
        return StoredRoster(
            week_start=self.week_start,
            grid={n: s for n, s in self.grid.items() if n in keep},
            weekly_hours={n: h for n, h in self.weekly_hours.items() if n in keep},
            ending_streak={n: s for n, s in self.ending_streak.items() if n in keep},
            nurse_ids={n: i for n, i in self.nurse_ids.items() if n in keep},
        )


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------


def connect(dsn: str, *, owner: uuid.UUID | None = None) -> Connection:
    """Open a connection to ``dsn``, verify its schema, and scope it to ``owner``.

    ``owner`` is the account every query on this connection acts for. It is
    handed to the database's Row-Level Security (:func:`scope_to_owner`), so
    the connection can see and change that owner's rows and nobody else's.
    Left out, the connection is unscoped: under the application role that
    means no rows at all — fail closed — and only the admin role, which
    bypasses RLS, has a use for one (the dev-owner row, test truncation).

    ``autocommit=True`` means a plain read never holds a transaction open (no
    idle-in-transaction sessions from the web layer); the multi-statement writes
    below open explicit ``conn.transaction()`` blocks where atomicity matters.

    Raises ``RuntimeError`` if the database has not been migrated — the schema
    is owned by ``supabase/migrations/``, never created here.
    """
    conn = psycopg.connect(dsn, autocommit=True)
    try:
        _verify_schema(conn)
        if owner is not None:
            scope_to_owner(conn, owner)
    except BaseException:
        conn.close()
        raise
    return conn


def scope_to_owner(conn: Connection, owner: uuid.UUID) -> None:
    """Make Row-Level Security treat ``owner`` as the caller on this connection.

    The policies in ``supabase/migrations/`` compare a row's owner with
    ``auth.uid()``, which reads the ``sub`` claim of the ``request.jwt.claims``
    setting — the same channel Supabase's own API fills from a user's token.
    The claim is set for the connection's lifetime. A connection opened for
    one owner and closed after her (the CLI) can never act for another; a
    pooled one is unscoped again on return (:func:`clear_scope`, decision 022).
    """
    claims = json.dumps({"sub": str(owner), "role": "authenticated"})
    conn.execute("SELECT set_config('request.jwt.claims', %s, false)", (claims,))


def clear_scope(conn: Connection) -> None:
    """Undo :func:`scope_to_owner`: the connection acts for nobody again.

    ``RESET ALL`` returns every session setting to its default, the owner
    claim included, so ``auth.uid()`` is null and the connection sees and
    writes nothing — fail closed, exactly like one opened without an owner.
    The web layer runs this on every return to the pool, before the
    connection can serve another owner (decision 024).
    """
    conn.execute("RESET ALL")


def open_pool(dsn: str, *, min_size: int = 1, max_size: int = 4) -> Pool:
    """Build the connection pool a long-running process draws on (decision 024).

    The pool is returned **closed**: nothing connects until its first
    ``open()``. The web app builds it in the factory, which under gunicorn's
    ``--preload`` runs in the master before the workers fork; a socket opened
    there would be shared by every worker. Each worker opens the pool on its
    first request instead (:func:`web.db.get_connection`).

    Every pooled connection is autocommit, as :func:`connect` opens one, and
    is checked before it is handed out, so one the server dropped while idle
    is replaced rather than failing a request. Unscoping on return is the
    caller's step (:func:`clear_scope`), not the pool's ``reset`` hook: with
    a hook the pool hands every return to a worker thread, so a request
    arriving right behind another finds the pool empty and opens a second
    connection instead of reusing the first. The schema is not re-verified
    per connection: the boot check (:func:`verify_database`) did that once
    for the process.
    """
    pool: Pool = ConnectionPool(
        dsn,
        kwargs={"autocommit": True},
        min_size=min_size,
        max_size=max_size,
        open=False,
        check=ConnectionPool.check_connection,
        name="roster",
    )
    return pool


def ensure_dev_owner(conn: Connection) -> None:
    """Create the :data:`DEV_OWNER_ID` row in ``auth.users`` if absent.

    **Local development only** (P2 scaffolding): ``facility.owner_id`` references
    ``auth.users``, so the dev owner must exist before any facility can be saved.
    ``auth.users`` is Supabase's table, which the application role may not
    write, so this needs the stack's admin connection (:data:`LOCAL_ADMIN_DSN`);
    in production the same refusal means a misuse fails loudly instead of
    fabricating users.
    """
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
        (DEV_OWNER_ID,),
    )


def verify_database(dsn: str) -> None:
    """Open a connection to ``dsn``, verify its schema, and close it again.

    The boot check: :func:`web.create_app` calls this once, so a deploy whose
    code is ahead of its database fails to start — under gunicorn's preload
    the host marks the deploy failed and keeps the previous version serving —
    instead of every signed-in request failing (decision 023).
    """
    connect(dsn).close()


def _verify_schema(conn: Connection) -> None:
    """Refuse a database that lacks a table or column this code reads.

    The schema is owned by ``supabase/migrations/``; this only checks that every
    migration the code depends on (:data:`_SCHEMA`) has reached this database,
    naming what is missing so the fix — push the migration — is obvious.
    """
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    ).fetchall()
    present: dict[str, set[str]] = {}
    for table, column in rows:
        present.setdefault(_as_str(table), set()).add(_as_str(column))
    missing: list[str] = []
    for table, columns in _SCHEMA.items():
        if table not in present:
            missing.append(f"table {table}")
        else:
            missing.extend(f"{table}.{c}" for c in sorted(columns - present[table]))
    if missing:
        raise RuntimeError(
            f"this database is missing {', '.join(missing)} — it has not been "
            "migrated as far as this code needs: a file in supabase/migrations/ "
            "never reached it. Production: supabase db push from main "
            "(docs/runbook.md, Deploy). Locally: supabase db reset"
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
                "INSERT INTO department (facility_id, name) VALUES (%s, %s) "
                "RETURNING id",
                (facility_id, name),
            )
            department_id = _returned_id(cursor)
            _insert_nurses(conn, department_id, nurses)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(_unique_message(name, exc)) from exc
    except (
        psycopg.errors.ForeignKeyViolation,
        # Row-Level Security runs before the foreign key is checked: a facility
        # outside this connection's owner is refused by the policy whether it
        # exists or not. Same answer either way — an id-keyed message must never
        # confirm that another owner's row exists.
        psycopg.errors.InsufficientPrivilege,
    ) as exc:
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
    """Take one nurse off a department's current team.

    Raises ``KeyError`` if the department or the nurse does not exist — never a
    silent no-op. Past rosters are untouched: a nurse a stored week references
    is *deactivated* (her row is the key those weeks hold — decision 020), so
    historical weeks stay an accurate record of who was actually scheduled;
    only a nurse no week ever held is deleted outright.
    """
    _require_department(conn, department_id)
    with conn.transaction():
        gone = _retire_nurses(conn, department_id, [name])
    if not gone:
        raise KeyError(f"department {department_id} has no nurse named {name!r}")


def remove_nurses(conn: Connection, department_id: int, names: list[str]) -> list[str]:
    """Take several nurses off a department's team at once; return who went.

    The bulk sibling of :func:`remove_nurse`, shaped exactly like
    :func:`delete_rosters_from`: one transaction, one statement, and ``RETURNING``
    makes it self-reporting so the caller's flash count and audit trail reflect
    what the database did rather than what a form claimed — a double submit
    yields a shorter list, never an error. Names not on the team are simply
    absent from the result (they may have been removed in another tab), and an
    empty input touches nothing.

    Unlike the single-nurse version this does NOT raise for an unknown name:
    the caller is a multi-select whose selection can legitimately go stale. An
    unknown *department* still raises ``KeyError`` — that is a routing bug, not
    a stale selection. Past rosters keep their rows either way (see
    :func:`remove_nurse`).
    """
    _require_department(conn, department_id)
    if not names:
        return []
    with conn.transaction():
        return sorted(_retire_nurses(conn, department_id, names))


def _retire_nurses(conn: Connection, department_id: int, names: list[str]) -> list[str]:
    """Take the named active nurses off the team, inside the caller's transaction.

    Every match is deactivated first; a row no stored week references is then
    deleted, since nothing holds its id. Returns the names actually taken off
    (unknown or already-inactive names are skipped). Deactivating frees the
    name — the unique index covers active rows only — so a namesake may be
    added afterwards, or in the same save, as a distinct nurse.
    """
    rows = conn.execute(
        "UPDATE nurse SET active = false "
        "WHERE department_id = %s AND active AND name = ANY(%s) "
        "RETURNING id, name",
        (department_id, names),
    ).fetchall()
    retired_ids = [_as_int(row[0]) for row in rows]
    if retired_ids:
        conn.execute(
            "DELETE FROM nurse WHERE id = ANY(%s) "
            "AND NOT EXISTS "
            "(SELECT 1 FROM roster_nurse rn WHERE rn.nurse_id = nurse.id) "
            "AND NOT EXISTS "
            "(SELECT 1 FROM roster_cell rc WHERE rc.nurse_id = nurse.id)",
            (retired_ids,),
        )
    return [_as_str(row[1]) for row in rows]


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

    The name is *not* changeable here: a rename is a deliberate, separate
    operation (:func:`rename_nurse`), not a field edit that could happen by
    accident.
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
        "WHERE department_id = %s AND name = %s AND active",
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

    A rename is one UPDATE on the nurse row — the stored weeks reference her
    id, so they follow automatically (decision 020). Renames are still staged
    through unique temporary names so a swap or a longer rename cycle never
    collides with the active-name unique index part-way through. Removed
    nurses are deactivated (or deleted when no week holds them), which frees
    their names: a removal and a same-named addition in one save yields a
    distinct new nurse with no history of her own.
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
                    "SELECT name FROM nurse WHERE department_id = %s AND active "
                    "FOR UPDATE",
                    (department_id,),
                ).fetchall()
            }
            if not set(update_names) <= live_names or not remove_names <= live_names:
                raise KeyError(
                    "the team changed while it was being edited; reload the page"
                )

            removed = _retire_nurses(conn, department_id, list(remove_names))

            occupied_names = set(current) | set(final_names)
            staged: list[tuple[str, str]] = []
            for old_name, nurse in updates:
                if old_name == nurse.name:
                    continue
                temporary_name = f"__team_edit_{uuid.uuid4().hex}"
                while temporary_name in occupied_names:
                    temporary_name = f"__team_edit_{uuid.uuid4().hex}"
                occupied_names.add(temporary_name)
                _rename_active_nurse(conn, department_id, old_name, temporary_name)
                staged.append((temporary_name, nurse.name))

            for temporary_name, new_name in staged:
                _rename_active_nurse(conn, department_id, temporary_name, new_name)

            for _old_name, nurse in updates:
                cursor = conn.execute(
                    "UPDATE nurse SET rank = %s, is_midwife = %s "
                    "WHERE department_id = %s AND name = %s AND active",
                    (nurse.rank.value, nurse.is_midwife, department_id, nurse.name),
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
        removed=len(removed),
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
        "SELECT name, carry_over_streak FROM nurse "
        "WHERE department_id = %s AND active",
        (department_id,),
    ).fetchall()
    return {_as_str(r[0]): _as_int(r[1]) for r in rows}


def names_ever_rostered(conn: Connection, department_id: int) -> set[str]:
    """The names of the department's active nurses that any stored week holds.

    "Has derived history": a name in here has been through the seam at least
    once, so her streak comes from a grid the tool itself produced. A name *not*
    in here has never been rostered, so the only record of the days she has
    already worked is the onboarding answer (engine spec §10, extended by the
    2026-08-20 ruling from "the first week" to "any nurse with no stored
    history" — a mid-run transfer is exactly the person who arrives partway
    through a run). Matched on the nurse's row id (decision 020): a new hire
    who reuses a departed nurse's name has no history of her own, so she is
    *not* in here and is asked like any other newcomer.
    """
    _require_department(conn, department_id)
    rows = conn.execute(
        "SELECT n.name FROM nurse n "
        "WHERE n.department_id = %s AND n.active "
        "AND EXISTS (SELECT 1 FROM roster_nurse rn WHERE rn.nurse_id = n.id)",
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
            "WHERE department_id = %s AND name = %s AND active",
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
    """Rename a nurse. Her stored weeks follow, since they reference her row.

    One UPDATE on the nurse row (decision 020). The week seam reads a nurse's
    carry-over streak from the stored week by her row id, so a rename can never
    reset it — the >6-consecutive-day bug this product exists to prevent. This
    is still a dedicated operation rather than a field edit so a rename is a
    deliberate act, never a typo in a rank form.

    Raises ``ValueError`` if ``new_name`` is blank or already used by another
    active nurse in the department, and ``KeyError`` if the department or
    ``old_name`` is unknown.
    """
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("the new name cannot be blank")
    _require_department(conn, department_id)

    if new_name == old_name:  # no-op, but still confirm the nurse exists
        if (
            conn.execute(
                "SELECT 1 FROM nurse WHERE department_id = %s AND name = %s AND active",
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
            _rename_active_nurse(conn, department_id, old_name, new_name)
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError(
            f"department {department_id} already has a nurse named {new_name!r}"
        ) from exc


def _rename_active_nurse(
    conn: Connection, department_id: int, old_name: str, new_name: str
) -> None:
    """Rename one active nurse within the current transaction.

    One name per nurse per stored week: a departed nurse keeps her name on
    the weeks she worked, so an active colleague may not take that name while
    the two share a stored week — the week would then show two rows under one
    name. (A new hire may still be *added* under a departed nurse's name: she
    shares no week with her.) Raises ``ValueError`` in that case and
    ``KeyError`` if ``old_name`` is not on the active team.
    """
    cursor = conn.execute(
        "UPDATE nurse SET name = %s WHERE department_id = %s AND name = %s AND active "
        "RETURNING id",
        (new_name, department_id, old_name),
    )
    row = cursor.fetchone()
    if row is None:
        raise KeyError(f"department {department_id} has no nurse named {old_name!r}")
    clash = conn.execute(
        "SELECT 1 FROM nurse former "
        "WHERE former.department_id = %s AND NOT former.active AND former.name = %s "
        "AND EXISTS (SELECT 1 FROM roster_nurse a JOIN roster_nurse b "
        "            ON a.roster_id = b.roster_id "
        "            WHERE a.nurse_id = former.id AND b.nurse_id = %s)",
        (department_id, new_name, _as_int(row[0])),
    ).fetchone()
    if clash is not None:
        raise ValueError(
            f"{new_name!r} is the name of a former team member who shares a "
            f"stored week with {old_name!r}; the week would show two rows under "
            "one name"
        )


def save_roster(conn: Connection, department_id: int, output: RosterOutput) -> int:
    """Persist a generated week for a department; return the new roster id.

    Raises ``KeyError`` if the department is unknown, ``RosterExistsError`` if a
    roster for that week already exists (we never silently overwrite an approved
    week), and ``ValueError`` if the grid names a nurse who is not on the active
    team — a stored week references nurse rows, so there is nothing to key such
    a row on. The grid drives the write; ``weekly_hours`` and ``ending_streak``
    are looked up per nurse, so any key mismatch surfaces immediately rather
    than persisting a half-populated week.
    """
    _require_department(conn, department_id)
    id_of = {m.name: m.id for m in _load_members(conn, department_id) if m.active}
    unknown = sorted(name for name in output.grid if name not in id_of)
    if unknown:
        raise ValueError(
            f"the roster names {unknown} but department {department_id} has no "
            "such nurse on its team"
        )
    try:
        with conn.transaction():
            cursor = conn.execute(
                "INSERT INTO roster (department_id, week_start) "
                "VALUES (%s, %s) RETURNING id",
                (department_id, output.week_start),
            )
            roster_id = _returned_id(cursor)
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO roster_nurse "
                    "(roster_id, nurse_id, weekly_hours, ending_streak) "
                    "VALUES (%s, %s, %s, %s)",
                    [
                        (
                            roster_id,
                            id_of[name],
                            output.weekly_hours[name],
                            output.ending_streak[name],
                        )
                        for name in output.grid
                    ],
                )
                cur.executemany(
                    "INSERT INTO roster_cell "
                    "(roster_id, nurse_id, day_index, shift) "
                    "VALUES (%s, %s, %s, %s)",
                    [
                        (roster_id, id_of[name], day_index, state.value)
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
        "SELECT id, owner_id, name, kind, short_staffed FROM facility WHERE id = %s",
        (facility_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility with id {facility_id}")
    return _row_to_facility(row)


def load_facility_by_name(
    conn: Connection, owner_id: uuid.UUID, name: str
) -> StoredFacility:
    """Load one of ``owner_id``'s facilities by name. Raises ``KeyError`` if absent.

    Owner-scoped because names are only unique per owner — another owner's
    "Aranos" must never be reachable through this lookup.
    """
    row = conn.execute(
        "SELECT id, owner_id, name, kind, short_staffed FROM facility "
        "WHERE owner_id = %s AND name = %s",
        (owner_id, name),
    ).fetchone()
    if row is None:
        raise KeyError(f"no facility named {name!r}")
    return _row_to_facility(row)


def _row_to_facility(row: tuple[object, ...]) -> StoredFacility:
    """One ``facility`` row, in the column order the two loaders select."""
    return StoredFacility(
        id=_as_int(row[0]),
        owner_id=_as_uuid(row[1]),
        name=_as_str(row[2]),
        kind=_as_str(row[3]),
        short_staffed=_as_bool(row[4]),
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
        "SELECT id FROM roster WHERE department_id = %s AND week_start = %s",
        (department_id, week_start),
    ).fetchone()
    if row is None:
        raise KeyError(
            f"no roster for department {department_id} "
            f"for the week of {week_start.isoformat()}"
        )
    return _build_stored_roster(conn, _as_int(row[0]), week_start)


def delete_rosters_from(
    conn: Connection, department_id: int, week_start: datetime.date
) -> list[datetime.date]:
    """Delete a department's stored weeks from ``week_start`` onward; return them.

    The only way a stored week is deleted: weeks are planned strictly forward,
    so a week never outlives the one it was planned from (decision 013). One
    transaction, one statement — the per-nurse summary and grid rows CASCADE
    with each roster row. ``RETURNING`` makes it self-reporting, so the
    caller's flash count and audit trail reflect what the database did, and a
    double submit yields an empty list, never an error. The nurse rows'
    cold-start ``carry_over_streak`` values are untouched: deleting every week
    makes the next generate fall back to the streaks entered at team setup.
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
        "SELECT id, week_start FROM roster "
        "WHERE department_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT 1",
        (department_id, week_start),
    ).fetchone()
    if row is None:
        return None
    return _build_stored_roster(conn, _as_int(row[0]), _as_date(row[1]))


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
        "SELECT id, week_start FROM roster "
        "WHERE department_id = %s AND week_start < %s "
        "ORDER BY week_start DESC LIMIT %s",
        (department_id, week_start, limit),
    ).fetchall()
    return _build_stored_rosters(
        conn, [(_as_int(row[0]), _as_date(row[1])) for row in rows]
    )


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
    facilities, each facility's departments, their whole team (departed nurses
    included, marked inactive, since the saved weeks name them), and every
    saved week — and *only* that owner's, since every read is scoped by
    ``owner_id`` (the facility list) and then by the ids those lists returned.
    ``format`` names the export's shape so a reader can tell a file from before
    a change apart: 1 carried a ``planned_target`` per week and no ``active``
    flag; 2 (decision 020) is this. It deliberately re-uses :func:`load_department` and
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
                            "name": member.name,
                            "rank": member.rank.value if member.rank else None,
                            "is_midwife": member.is_midwife,
                            "active": member.active,
                        }
                        for member in department.members
                    ],
                    "carry_over_streaks": load_carry_over_streaks(conn, department_id),
                    "rosters": rosters,
                }
            )
        facilities.append(
            {"name": facility_name, "kind": kind, "departments": departments}
        )
    return {
        "format": EXPORT_FORMAT,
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
    """Build a StoredDepartment from a department row, fetching its members."""
    department_id = _as_int(row[0])
    return StoredDepartment(
        id=department_id,
        facility_id=_as_int(row[1]),
        name=_as_str(row[2]),
        members=_load_members(conn, department_id),
    )


def _load_members(conn: Connection, department_id: int) -> list[StoredNurse]:
    """Every nurse row of a department, active or not, name-ordered."""
    rows = conn.execute(
        "SELECT id, name, rank, is_midwife, active FROM nurse "
        "WHERE department_id = %s ORDER BY name, id",
        (department_id,),
    ).fetchall()
    return [
        StoredNurse(
            id=_as_int(r[0]),
            name=_as_str(r[1]),
            rank=Rank(_as_str(r[2])) if r[2] is not None else None,
            is_midwife=_as_bool(r[3]) if r[3] is not None else None,
            active=_as_bool(r[4]),
        )
        for r in rows
    ]


def _load_nurses(conn: Connection, department_id: int) -> list[Nurse]:
    """A department's active team as engine nurses, ordered by name."""
    return [m.as_nurse() for m in _load_members(conn, department_id) if m.active]


def _build_stored_roster(
    conn: Connection, roster_id: int, week_start: datetime.date
) -> StoredRoster:
    """Reassemble one StoredRoster from its summary and cell rows."""
    return _build_stored_rosters(conn, [(roster_id, week_start)])[0]


def _build_stored_rosters(
    conn: Connection, weeks: list[tuple[int, datetime.date]]
) -> list[StoredRoster]:
    """Reassemble several stored weeks, in the order given, in two queries.

    The summaries of every week come in one query and the cells in another
    (``roster_id = ANY(...)``), so reading a 26-week history costs the same
    two round trips as reading one week, not two per week. Names come from
    the nurse rows the weeks reference, so a renamed nurse reads back under
    her current name in every week she appears in.
    """
    if not weeks:
        return []
    ids = [roster_id for roster_id, _week in weeks]
    summaries: dict[int, list[tuple[Any, ...]]] = {}
    for r in conn.execute(
        "SELECT rn.roster_id, n.name, n.id, rn.weekly_hours, rn.ending_streak "
        "FROM roster_nurse rn JOIN nurse n ON n.id = rn.nurse_id "
        "WHERE rn.roster_id = ANY(%s) ORDER BY rn.roster_id, n.name, n.id",
        (ids,),
    ).fetchall():
        summaries.setdefault(_as_int(r[0]), []).append(r[1:])
    # ORDER BY (name, day) means each nurse's cells arrive in Sun..Sat order,
    # so appending rebuilds the 7-element grid list without per-cell sorting.
    cells: dict[int, list[tuple[Any, ...]]] = {}
    for r in conn.execute(
        "SELECT rc.roster_id, n.name, rc.day_index, rc.shift "
        "FROM roster_cell rc JOIN nurse n ON n.id = rc.nurse_id "
        "WHERE rc.roster_id = ANY(%s) "
        "ORDER BY rc.roster_id, n.name, n.id, rc.day_index",
        (ids,),
    ).fetchall():
        cells.setdefault(_as_int(r[0]), []).append(r[1:])
    return [
        _assemble_stored_roster(
            week_start, summaries.get(roster_id, []), cells.get(roster_id, [])
        )
        for roster_id, week_start in weeks
    ]


def _assemble_stored_roster(
    week_start: datetime.date,
    summary: list[tuple[Any, ...]],
    cells: list[tuple[Any, ...]],
) -> StoredRoster:
    """One week from its ``(name, id, hours, streak)`` summary rows and its
    ``(name, day, shift)`` cell rows."""
    grid: dict[str, list[ShiftState]] = {}
    for r in cells:
        grid.setdefault(_as_str(r[0]), []).append(ShiftState(_as_str(r[2])))
    return StoredRoster(
        week_start=week_start,
        grid=grid,
        weekly_hours={_as_str(r[0]): _as_int(r[2]) for r in summary},
        ending_streak={_as_str(r[0]): _as_int(r[3]) for r in summary},
        nurse_ids={_as_str(r[0]): _as_int(r[1]) for r in summary},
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


def _as_uuid(value: Any) -> uuid.UUID:
    """A ``uuid`` column as ``uuid.UUID`` (psycopg already decodes it; be sure)."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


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
    if constraint == "nurse_active_name_key":
        return "two nurses share a name (names must be unique within a department)"
    return f"could not save {name!r}: {exc}"
