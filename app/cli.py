"""Command-line interface for the nurse-roster tool.

The thinnest possible layer over :mod:`app.service` and :mod:`app.store`: it
parses arguments, calls one function, and prints the result. No scheduling logic
and no SQL live here. Run it with ``python -m app`` (see ``app/__main__.py``).

Commands::

    init-dev-owner
    add-facility NAME
    add-nurse FACILITY NAME --rank {SRN,RN,EN} [--no-midwife]
    remove-nurse FACILITY NAME
    rename-nurse FACILITY OLD_NAME NEW_NAME
    update-nurse FACILITY NAME [--rank {SRN,RN,EN}] [--midwife | --no-midwife]
    list-facilities
    team FACILITY
    generate FACILITY --week YYYY-MM-DD [--off "NAME:DATE" ...]
                                        [--leave "NAME:START:END[:TYPE]" ...]
    show FACILITY --week YYYY-MM-DD

A facility is referred to by name. The database is Postgres (build-plan P2):
``--db`` takes a connection URL, defaulting to ``$DATABASE_URL`` and then to the
local Supabase stack. The CLI has no login of its own: it acts as the fixed
dev owner (``store.DEV_OWNER_ID``) — create it once with ``init-dev-owner`` —
or as whatever ``--owner UUID`` names (e.g. a real signed-up user, for admin
or test seeding). The connection is scoped to that owner, so the database's
Row-Level Security shows the CLI her rows and nobody else's (decision 022).
``init-dev-owner`` alone defaults to the local stack's admin connection: it
writes ``auth.users``, Supabase's table, which the application role may not.

Exit codes: 0 success; 1 the week is infeasible (a valid answer, no roster
produced); 2 a usage/data error the user can fix; 3 the solver timed out (the
week may still be solvable — retry); 4 an unexpected internal or database error.
A nurse never sees a Python traceback.
"""

import argparse
import datetime
import os
import sys
import uuid

import psycopg

from app import service, store
from engine import (
    DayOffRequest,
    InvalidRosterInput,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
    SolverTimedOut,
    render_roster,
)

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_CELL: int = 5

# Exit codes
_OK = 0
_INFEASIBLE = 1  # a valid answer: the week cannot be staffed legally
_USER_ERROR = 2  # bad usage or data the user can fix
_TIMEOUT = 3  # the solver ran out of time (the week may still be solvable)
_INTERNAL = 4  # an unexpected internal/database error — never a stack trace


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run one command, and return a process exit code."""
    args = _build_parser().parse_args(argv)
    try:
        conn = store.connect(_dsn_for(args), owner=args.owner)
    except (psycopg.OperationalError, RuntimeError) as exc:
        # OperationalError: the server is unreachable / refused the connection.
        # RuntimeError: the database was never migrated (store._verify_schema).
        # Both are clean messages, not tracebacks.
        print(f"Error: could not open the database ({exc}).", file=sys.stderr)
        return _INTERNAL
    try:
        return _dispatch(conn, args)
    except (KeyError, ValueError, InvalidRosterInput) as exc:
        # Bad input or unknown data — the user's to fix. Never a stack trace.
        print(f"Error: {_message(exc)}", file=sys.stderr)
        return _USER_ERROR
    except SolverTimedOut as exc:
        # Distinct from a user error: the week may be solvable; the solver simply ran
        # out of time, so a caller/script can retry rather than treat it as bad input.
        print(f"Error: {exc}", file=sys.stderr)
        return _TIMEOUT
    except psycopg.OperationalError as exc:
        # e.g. the connection dropped mid-command. Plain hint, not a traceback.
        print(
            f"Error: could not access the database ({exc}). "
            "Check the connection and retry.",
            file=sys.stderr,
        )
        return _INTERNAL
    except Exception as exc:
        # Last-resort guard so a nurse never sees a Python traceback.
        print(f"Error: unexpected internal error: {exc}", file=sys.stderr)
        return _INTERNAL
    finally:
        conn.close()


def _dsn_for(args: argparse.Namespace) -> str:
    """The database URL a command runs against.

    ``--db`` wins, then ``$DATABASE_URL``, then the local stack as the
    application role. ``init-dev-owner`` is the one exception: it writes
    ``auth.users``, which only the stack's admin role may, so with no ``--db``
    it goes straight to :data:`store.LOCAL_ADMIN_DSN` — local scaffolding never
    needs a production URL from the environment.
    """
    if args.db:
        return str(args.db)
    if args.command == "init-dev-owner":
        return store.LOCAL_ADMIN_DSN
    return os.environ.get("DATABASE_URL", store.LOCAL_DSN)


def _dispatch(conn: store.Connection, args: argparse.Namespace) -> int:
    """Route the parsed command to its handler and return that handler's exit code.

    A plain if-chain rather than a lookup table: argparse has already rejected
    any unknown command, so the chain is exhaustive by construction and reads
    as the command list itself. The trailing ``raise`` is unreachable in
    practice and exists so a subcommand added to the parser but not wired here
    fails loudly instead of silently returning success.
    """
    command: str = args.command
    if command == "init-dev-owner":
        return _cmd_init_dev_owner(conn)
    if command == "add-facility":
        return _cmd_add_facility(conn, args)
    if command == "add-nurse":
        return _cmd_add_nurse(conn, args)
    if command == "remove-nurse":
        return _cmd_remove_nurse(conn, args)
    if command == "rename-nurse":
        return _cmd_rename_nurse(conn, args)
    if command == "update-nurse":
        return _cmd_update_nurse(conn, args)
    if command == "list-facilities":
        return _cmd_list_facilities(conn, args)
    if command == "team":
        return _cmd_team(conn, args)
    if command == "generate":
        return _cmd_generate(conn, args)
    if command == "show":
        return _cmd_show(conn, args)
    raise ValueError(f"unknown command {command!r}")  # unreachable via argparse


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _cmd_init_dev_owner(conn: store.Connection) -> int:
    """``init-dev-owner`` — create the local dev account all CLI data belongs to.

    Local development only. Real users get a Supabase Auth account through the
    web sign-up; the CLI is a dev/admin tool with no login of its own, so it
    acts as one fixed owner id unless ``--owner`` names another. Idempotent —
    safe to re-run against an already-seeded database. Runs on the stack's
    admin connection by default (see :func:`_dsn_for`).
    """
    try:
        store.ensure_dev_owner(conn)
    except psycopg.errors.InsufficientPrivilege:
        print(
            "Error: init-dev-owner writes auth.users, which the application role "
            "may not; run it on the local stack's admin connection "
            f"(--db {store.LOCAL_ADMIN_DSN}).",
            file=sys.stderr,
        )
        return _USER_ERROR
    print(f"Dev owner {store.DEV_OWNER_ID} is ready.")
    return _OK


def _cmd_add_facility(conn: store.Connection, args: argparse.Namespace) -> int:
    """``add-facility NAME`` — create a facility and its single roster unit.

    A CLI-created facility is always a *clinic* (kind ``combined``): the
    facility and its one department are created together, which is what
    ``_resolve_department`` expects everywhere below. Hospitals that roster
    several wards separately are a web-only feature — the CLI has no way to
    say which ward a later command means.
    """
    name: str = args.name
    # There is nothing to configure here anymore (2026-07-14 standard-week
    # ruling): the legal envelope, including the staffing floor, is fixed law
    # supplied by the engine's STATUTORY_LIMITS — not a flag a user can set
    # (build-plan B1).
    # A CLI-created facility is a clinic (combined): the facility and its single
    # department are created together. Departmental facilities are a web feature.
    facility_id, _department_id = store.save_combined_facility(
        conn, args.owner, name, []
    )
    print(
        f"Created facility {name!r} (id {facility_id}). "
        f"Add nurses with:  add-nurse {name!r} <NAME> --rank EN"
    )
    return _OK


def _resolve_department(
    conn: store.Connection, owner_id: uuid.UUID, facility_name: str
) -> store.StoredDepartment:
    """Resolve a facility name to its roster unit (department).

    The CLI works on single-department (combined) facilities: it loads the named
    facility and returns its sole department. A departmental facility — several
    departments the in-charge rosters separately — is a web feature; here it
    raises a clear ``ValueError`` rather than guess which department is meant.
    Raises ``KeyError`` if the facility is unknown.
    """
    facility = store.load_facility_by_name(conn, owner_id, facility_name)
    departments = store.list_departments(conn, facility.id)
    if len(departments) != 1:
        raise ValueError(
            f"facility {facility_name!r} has {len(departments)} departments; "
            "the CLI supports single-department (combined) facilities for now"
        )
    return store.load_department(conn, departments[0][0])


def _cmd_add_nurse(conn: store.Connection, args: argparse.Namespace) -> int:
    """``add-nurse FACILITY NAME --rank {SRN,RN,EN}`` — add one nurse to the team.

    Rank is required because it is the only field a hard rule reads: an RN
    satisfies the per-block Registered-Nurse floor (H3) and an EN cannot, and
    the single SRN is rostered on a fixed 4-7 outside the floor count entirely.
    Midwife status defaults on (spec §1) and is carried for a future maternity
    rule; ``--no-midwife`` clears it.
    """
    department = _resolve_department(conn, args.owner, args.facility)
    nurse = Nurse(
        name=args.name,
        rank=Rank(args.rank),
        is_midwife=not args.no_midwife,
    )
    store.add_nurse(conn, department.id, nurse)
    print(f"Added {nurse.rank.value} {nurse.name} to {department.name!r}.")
    return _OK


def _cmd_remove_nurse(conn: store.Connection, args: argparse.Namespace) -> int:
    """``remove-nurse FACILITY NAME`` — take a nurse off the current team.

    Past rosters keep her row: stored weeks hold the name as a snapshot, so
    removing someone who has left never rewrites history the matron already
    signed. To *rename* rather than replace someone, use ``rename-nurse`` —
    a remove + re-add would silently reset her carry-over streak to zero.
    """
    department = _resolve_department(conn, args.owner, args.facility)
    store.remove_nurse(conn, department.id, args.name)
    print(f"Removed {args.name} from {department.name!r}.")
    return _OK


def _cmd_rename_nurse(conn: store.Connection, args: argparse.Namespace) -> int:
    """``rename-nurse FACILITY OLD NEW`` — rename a nurse, keeping her history.

    Names are the identity that ties a nurse to her stored weeks, so the store
    migrates the new name across past rosters and her carry-over streak. That
    matters for correctness, not tidiness: the week seam is matched by name, so
    a rename that lost it would reset her consecutive-day count to zero and
    could put her past the legal 6 days in a row (H7) — the exact bug this
    product exists to prevent.
    """
    department = _resolve_department(conn, args.owner, args.facility)
    store.rename_nurse(conn, department.id, args.old_name, args.new_name)
    print(
        f"Renamed {args.old_name} to {args.new_name} in {department.name!r} "
        "(carry-over and past rosters migrated)."
    )
    return _OK


def _cmd_update_nurse(conn: store.Connection, args: argparse.Namespace) -> int:
    """``update-nurse FACILITY NAME [--rank R] [--midwife|--no-midwife]``.

    Fixes a mistyped rank or midwife flag in place, keeping the nurse's
    identity (and therefore her streak and stored weeks) untouched. Both flags
    are optional and ``None`` means "leave as is", so a rank-only edit cannot
    accidentally clear the midwife flag. Changing a rank changes what the
    solver may do with her from the *next* generated week onward — an EN
    promoted to RN starts counting toward the H3 floor; already-stored weeks
    are not re-solved.
    """
    department = _resolve_department(conn, args.owner, args.facility)
    rank = Rank(args.rank) if args.rank else None
    store.update_nurse(
        conn, department.id, args.name, rank=rank, is_midwife=args.midwife
    )

    changes = []
    if rank is not None:
        changes.append(f"rank={rank.value}")
    if args.midwife is not None:
        changes.append(f"midwife={args.midwife}")
    print(f"Updated {args.name} in {department.name!r} ({', '.join(changes)}).")
    return _OK


def _cmd_list_facilities(conn: store.Connection, args: argparse.Namespace) -> int:
    """``list-facilities`` — every facility this owner has, as ``id<TAB>name``.

    Tab-separated so the output pipes into ``cut``/``awk`` cleanly. An empty
    list is a normal state (a fresh database), not an error, so it prints the
    next step and still exits 0.
    """
    facilities = store.list_facilities(conn, args.owner)
    if not facilities:
        print("No facilities yet. Create one with:  add-facility <NAME>")
        return _OK
    for facility_id, name, _kind in facilities:
        print(f"{facility_id}\t{name}")
    return _OK


def _cmd_team(conn: store.Connection, args: argparse.Namespace) -> int:
    """``team FACILITY`` — print the current team with ranks and midwife flags.

    The quick way to check what the solver will be given before generating:
    team size and RN count are what decide whether a week can be staffed at
    all (see ``engine.capacity.precheck_week``). Nurses come back name-ordered
    from the store, not rank-grouped — rank grouping is a presentation choice
    the web grid makes (``web.display.group_by_rank``).
    """
    department = _resolve_department(conn, args.owner, args.facility)
    print(f"{department.name} — {len(department.nurses)} staff")
    for nurse in department.nurses:
        midwife = "  (midwife)" if nurse.is_midwife else ""
        print(f"  {nurse.rank.value:<3}  {nurse.name}{midwife}")
    return _OK


def _cmd_generate(conn: store.Connection, args: argparse.Namespace) -> int:
    """``generate FACILITY --week SUNDAY [--off ...] [--leave ...]`` — the main job.

    Runs the engine through :func:`app.service.generate_week`, which also
    closes the week seam (last week's ending streaks become this week's
    carry-over) and persists a legal result. A refused week is a *valid
    answer*, not a failure: it prints the plain-language reason and exits
    ``1`` so a script can tell "cannot be staffed legally" apart from a
    usage error (``2``) or a timeout (``3``).
    """
    department = _resolve_department(conn, args.owner, args.facility)
    requests = [_parse_off(spec) for spec in args.off or []]
    leave = [_parse_leave(spec) for spec in args.leave or []]

    try:
        result = service.generate_week(conn, department.id, args.week, requests, leave)
    except service.LaterWeekStoredError as exc:
        # Weeks are planned strictly forward (decision 013).
        plannable = exc.latest_stored_week + datetime.timedelta(days=7)
        print(
            f"Error: the week of {exc.latest_stored_week.isoformat()} is already "
            f"saved; weeks are planned in order. The next week you can generate "
            f"is {plannable.isoformat()}.",
            file=sys.stderr,
        )
        return _USER_ERROR
    except service.CarryOverGapError as exc:
        # A skipped week would leave the stored streak stale (spec H7).
        contiguous = exc.last_stored_week + datetime.timedelta(days=7)
        print(
            f"Error: the last saved week is {exc.last_stored_week.isoformat()}; "
            f"weeks are generated in order, so generate {contiguous.isoformat()} "
            "next.",
            file=sys.stderr,
        )
        return _USER_ERROR
    print(render_roster(result))
    return _OK if isinstance(result, RosterOutput) else _INFEASIBLE


def _cmd_show(conn: store.Connection, args: argparse.Namespace) -> int:
    """``show FACILITY --week SUNDAY`` — reprint a week that was already saved.

    Reads the stored grid only; it never re-solves, so the printout is exactly
    the roster that was approved. That also means it shows less than
    ``generate`` did: coverage and warnings are derived facts recomputed at
    display time (spec §7) and are not persisted, so this uses the leaner
    :func:`_render_stored_roster`. Raises ``KeyError`` — a clean "no such
    week" message and exit ``2`` — if that week was never generated.
    """
    department = _resolve_department(conn, args.owner, args.facility)
    roster = store.load_roster(conn, department.id, args.week)
    print(_render_stored_roster(department.name, roster))
    return _OK


# ---------------------------------------------------------------------------
# Input parsing helpers
# ---------------------------------------------------------------------------


def _date_arg(value: str) -> datetime.date:
    """argparse type for an ISO date, with a friendly error on bad input."""
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a valid date — use YYYY-MM-DD"
        ) from None


def _parse_off(spec: str) -> DayOffRequest:
    """Parse a ``NAME:DATE`` day-off request (the date is the last colon field)."""
    name, _, date_text = spec.rpartition(":")
    if not name:
        raise ValueError(f"day-off request {spec!r} must be in the form NAME:DATE")
    return DayOffRequest(nurse_name=name, date=_iso_date(date_text, spec))


def _parse_leave(spec: str) -> LeaveEntry:
    """Parse ``NAME:START:END[:TYPE]`` into a LeaveEntry (TYPE defaults to annual)."""
    parts = spec.split(":")
    if len(parts) < 3:
        raise ValueError(f"leave {spec!r} must be in the form NAME:START:END[:TYPE]")
    name, start_text, end_text = parts[0], parts[1], parts[2]
    leave_type = _leave_type(parts[3]) if len(parts) > 3 else LeaveType.ANNUAL
    return LeaveEntry(
        nurse_name=name,
        start=_iso_date(start_text, spec),
        end=_iso_date(end_text, spec),
        leave_type=leave_type,
    )


def _iso_date(text: str, spec: str) -> datetime.date:
    """Parse one date out of an ``--off``/``--leave`` spec, quoting the whole spec.

    Separate from :func:`_date_arg` (which argparse calls for ``--week``)
    because the error has to name the field the date came from: "'2026-13-01'
    in 'A. Martin:2026-13-01:2026-06-05' is not a valid date" tells the user
    which of three dates to fix, where a bare date would not.
    """
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError(
            f"{text!r} in {spec!r} is not a valid date (YYYY-MM-DD)"
        ) from None


def _leave_type(text: str) -> LeaveType:
    """Parse a leave type, listing the valid ones when it is unrecognised.

    The allowed set is generated from :class:`engine.LeaveType` rather than
    written out, so adding a leave kind to the engine updates this message
    automatically instead of leaving the CLI quietly behind.
    """
    try:
        return LeaveType(text)
    except ValueError:
        allowed = ", ".join(t.value for t in LeaveType)
        raise ValueError(
            f"unknown leave type {text!r} (use one of: {allowed})"
        ) from None


def _message(exc: Exception) -> str:
    """The human part of an exception, without KeyError's quote-wrapping."""
    if exc.args:
        return str(exc.args[0])
    return str(exc)


# ---------------------------------------------------------------------------
# Rendering a stored roster (leaner than the engine's live render: a saved
# roster has no coverage/warnings, so this shows only what was persisted).
# ---------------------------------------------------------------------------


def _render_stored_roster(facility_name: str, roster: store.StoredRoster) -> str:
    """Lay a *stored* week out as text: the grid, paid hours, ending streak.

    Deliberately leaner than :func:`engine.render_roster`, and not a
    duplicate of it. That renderer takes a fresh ``RosterOutput``, which
    carries coverage and warnings; a stored week has neither, because both are
    derivable from the grid and so are recomputed at display time rather than
    persisted (spec §7). Rendering only what was actually saved keeps this
    printout unable to disagree with the database.
    """
    name_w = max(len("Nurse"), *(len(name) for name in roster.grid))
    days = " ".join(d.center(_CELL) for d in _DAY_NAMES)
    header = f"{'Nurse':<{name_w}}  {days}  {'Hrs':>4}  {'Streak':>6}"

    lines = [
        f"{facility_name} — saved roster for week of {roster.week_start:%a %d %b %Y}",
        "=" * len(header),
        header,
        "-" * len(header),
    ]
    for name, schedule in roster.grid.items():
        cells = " ".join(s.value.center(_CELL) for s in schedule)
        lines.append(
            f"{name:<{name_w}}  {cells}  "
            f"{roster.weekly_hours[name]:>4}  {roster.ending_streak[name]:>6}"
        )
    lines.append("-" * len(header))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    """Define every command, flag, and default — the CLI's contract in one place.

    Two global options apply to all subcommands: ``--db`` (Postgres URL,
    defaulting to ``$DATABASE_URL`` then the local Supabase stack) and
    ``--owner`` (the account data belongs to, defaulting to the dev owner).

    Note what is *absent*: there is no flag for the staffing floor, coverage
    target, or hours cap. Those are fixed law supplied by the engine's
    ``STATUTORY_LIMITS`` (the 2026-07-14 standard-week ruling removed the last
    configurable one), so making them settable here would create a second
    source of truth for a rule that must have exactly one.

    Rank choices are generated from :class:`engine.Rank`, so the accepted
    values can never drift from the enum the solver reads.
    """
    parser = argparse.ArgumentParser(
        prog="roster", description="Generate and store weekly nurse rosters."
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Postgres connection URL (default: $DATABASE_URL, else the local "
        "Supabase stack as the app role; init-dev-owner defaults to its admin "
        "connection)",
    )
    parser.add_argument(
        "--owner",
        type=uuid.UUID,
        default=store.DEV_OWNER_ID,
        help="the account data belongs to (default: the local dev owner)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "init-dev-owner",
        help="create the local dev owner all data belongs to until P3 logins",
    )

    p_facility = sub.add_parser("add-facility", help="create a facility")
    p_facility.add_argument("name")

    p_nurse = sub.add_parser("add-nurse", help="add a nurse to a facility")
    p_nurse.add_argument("facility")
    p_nurse.add_argument("name")
    p_nurse.add_argument("--rank", required=True, choices=[r.value for r in Rank])
    p_nurse.add_argument(
        "--no-midwife", action="store_true", help="mark the nurse as not a midwife"
    )

    p_remove = sub.add_parser("remove-nurse", help="remove a nurse from a facility")
    p_remove.add_argument("facility")
    p_remove.add_argument("name")

    p_rename = sub.add_parser(
        "rename-nurse", help="rename a nurse (migrates carry-over and past rosters)"
    )
    p_rename.add_argument("facility")
    p_rename.add_argument("old_name")
    p_rename.add_argument("new_name")

    p_update = sub.add_parser(
        "update-nurse", help="change a nurse's rank and/or midwife flag"
    )
    p_update.add_argument("facility")
    p_update.add_argument("name")
    p_update.add_argument("--rank", choices=[r.value for r in Rank])
    p_update.add_argument(
        "--midwife",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="set or clear the midwife flag (--midwife / --no-midwife)",
    )

    sub.add_parser("list-facilities", help="list all facilities")

    p_team = sub.add_parser("team", help="show a facility's team")
    p_team.add_argument("facility")

    p_gen = sub.add_parser("generate", help="generate and store a week")
    p_gen.add_argument("facility")
    p_gen.add_argument(
        "--week", required=True, type=_date_arg, help="Sunday, YYYY-MM-DD"
    )
    p_gen.add_argument(
        "--off", action="append", metavar="NAME:DATE", help="a day-off request"
    )
    p_gen.add_argument(
        "--leave",
        action="append",
        metavar="NAME:START:END[:TYPE]",
        help="a leave entry",
    )

    p_show = sub.add_parser("show", help="show a stored week")
    p_show.add_argument("facility")
    p_show.add_argument("--week", required=True, type=_date_arg, help="YYYY-MM-DD")

    return parser


if __name__ == "__main__":
    raise SystemExit(main())
