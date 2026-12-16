"""Shared pytest fixtures for the nurse-roster test suite."""

import contextlib
import datetime
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app import service, store
from engine.config import STATUTORY_LIMITS, LegalLimits
from engine.model import (
    DayOffRequest,
    DoublePayHistory,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    WeekHistory,
)
from tests import fakes
from tests.seed import SEED_TEAM, SEED_WEEK

if TYPE_CHECKING:
    from flask.testing import FlaskClient

# Solve on deterministic time so a result never depends on how fast or how many
# cores the machine has (docs/decisions/014-tests-solve-on-deterministic-time.md).
os.environ.setdefault("ROSTER_SOLVER_DETERMINISTIC", "1")

# Every test that asks for one of these fixtures reaches the database, and is
# marked ``db`` at collection so CI can run the rest — the engine suite — with
# no Supabase stack at all (decision 017). Derived from the fixtures, never
# listed by file, so a new test lands in the right job by construction.
_DB_FIXTURES = frozenset(
    {"dsn", "conn", "db", "client", "admin_dsn", "admin_conn", "other_conn"}
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark the tests that need the database (see ``_DB_FIXTURES``)."""
    for item in items:
        if _DB_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.db)


# ---------------------------------------------------------------------------
# Database fixtures (P2: Postgres, served by the local Supabase stack)
# ---------------------------------------------------------------------------

# The URL the application itself connects with: the application role, subject to
# Row-Level Security (decision 022). Override with ROSTER_TEST_DSN to point the
# suite at a different database.
TEST_DSN = os.environ.get("ROSTER_TEST_DSN", store.LOCAL_DSN)

# The stack's admin role, for the two things the application role may not do:
# rows in Supabase's ``auth.users`` (the dev owner, a second account) and the
# truncation between tests. Never handed to the code under test.
ADMIN_DSN = os.environ.get("ROSTER_TEST_ADMIN_DSN", store.LOCAL_ADMIN_DSN)

# The owner every test writes under (what the CLI and the web client act as).
OWNER = store.DEV_OWNER_ID

# A second account, for the tests that prove one owner cannot reach another's.
OTHER_OWNER = uuid.UUID("00000000-0000-0000-0000-000000000002")


@pytest.fixture(scope="session")
def _database() -> str:
    """Reach the test database once per run, failing with a friendly hint.

    The schema is owned by supabase/migrations/ and must already be applied —
    store.connect verifies that and refuses an unmigrated database. Both roles
    are tried: the admin one creates the dev owner, the application one is what
    every test then connects with (its local password comes from
    supabase/seed.sql, so a stack started before that file existed needs a
    ``supabase db reset``).
    """
    try:
        admin = store.connect(ADMIN_DSN)
    except psycopg.OperationalError:
        pytest.exit(
            "the test database is not reachable — start the local Supabase stack "
            "first:  colima start && supabase start",
            returncode=4,
        )
    store.ensure_dev_owner(admin)
    admin.close()
    try:
        store.connect(TEST_DSN).close()
    except psycopg.OperationalError:
        pytest.exit(
            "the application role cannot connect — the local stack predates "
            "supabase/seed.sql; run:  supabase db reset",
            returncode=4,
        )
    return TEST_DSN


@pytest.fixture
def dsn(_database: str) -> str:
    """A clean database per test: all app tables truncated, the dev owner kept."""
    admin = psycopg.connect(ADMIN_DSN, autocommit=True)
    # facility CASCADEs through department -> nurse/roster/roster_nurse/roster_cell
    # via FKs; truncating department too resets its identity so ids stay stable.
    admin.execute("TRUNCATE TABLE facility, department RESTART IDENTITY CASCADE")
    admin.close()
    return _database


@pytest.fixture
def admin_dsn(dsn: str) -> str:
    """The admin role's URL for the same clean database (scratch databases,
    rows in ``auth.users``) — for test plumbing only, never the code under test."""
    return ADMIN_DSN


@pytest.fixture
def conn(dsn: str) -> Iterator[store.Connection]:
    """An open store connection to the clean per-test database, as the dev owner."""
    connection = store.connect(dsn, owner=OWNER)
    yield connection
    connection.close()


@pytest.fixture
def other_conn(dsn: str) -> Iterator[store.Connection]:
    """A store connection scoped to a second account (``OTHER_OWNER``).

    Under Row-Level Security a facility can only be created by a connection
    scoped to its owner, so a test that needs "someone else's" data writes it
    through this connection and reads it back through the same one.
    """
    ensure_owner(OTHER_OWNER)
    connection = store.connect(dsn, owner=OTHER_OWNER)
    yield connection
    connection.close()


@pytest.fixture
def query_log(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement any connection runs during the test, in order.

    Counts statements at the driver's cursor, so the pool's liveness check,
    the owner scoping and its reset are in the list alongside the store's
    own queries: a ceiling asserted on it covers the whole request. Needs no
    database of its own, so it is not a ``db`` fixture.
    """
    seen: list[str] = []
    original = psycopg.Cursor.execute

    def execute(self: Any, query: Any, params: Any = None, **kwargs: Any) -> Any:
        seen.append(query if isinstance(query, str) else str(query))
        return original(self, query, params, **kwargs)

    monkeypatch.setattr(psycopg.Cursor, "execute", execute)
    return seen


@pytest.fixture
def admin_conn(dsn: str) -> Iterator[store.Connection]:
    """A connection as the stack's admin role — it bypasses RLS, so it is the
    one place a test may look at every owner's rows at once."""
    connection = psycopg.connect(ADMIN_DSN, autocommit=True)
    yield connection
    connection.close()


# The migrations as files, for the tests that replay them on a scratch database.
MIGRATIONS = Path(__file__).resolve().parent.parent / "supabase" / "migrations"


def apply_migration(conn: psycopg.Connection[Any], filename: str) -> None:
    """Run a whole migration file as one transaction, as Supabase does."""
    with conn.transaction():
        conn.execute((MIGRATIONS / filename).read_text())


@contextlib.contextmanager
def scratch_database(
    admin_dsn: str, name: str
) -> Iterator[tuple[psycopg.Connection[Any], str]]:
    """A fresh database with Supabase's auth scaffolding stubbed, dropped after.

    The migrations reference ``auth.users`` and ``auth.uid()``; a plain database
    has neither, so the minimum they touch is stood up. The ``authenticated``
    role is cluster-global (created by the local Supabase stack) and is reused.
    Yields an admin connection to the scratch database and its DSN.
    """
    admin = psycopg.connect(admin_dsn, autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {name}")
    admin.execute(f"CREATE DATABASE {name}")
    admin.close()
    scratch_dsn = make_conninfo(admin_dsn, dbname=name)
    conn = psycopg.connect(scratch_dsn, autocommit=True)
    try:
        conn.execute("CREATE SCHEMA auth")
        conn.execute("CREATE TABLE auth.users (id uuid PRIMARY KEY)")
        conn.execute(
            "CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql "
            "AS 'SELECT NULL::uuid'"
        )
        yield conn, scratch_dsn
    finally:
        conn.close()
        admin = psycopg.connect(admin_dsn, autocommit=True)
        admin.execute(f"DROP DATABASE IF EXISTS {name}")
        admin.close()


def ensure_owner(owner: uuid.UUID) -> None:
    """Give ``owner`` an ``auth.users`` row, through the admin role.

    That table is Supabase's — GoTrue fills it on sign-up — and the application
    role may not write it, so the tests that need a second account create it
    here, the same way :func:`app.store.ensure_dev_owner` creates the first.
    """
    admin = psycopg.connect(ADMIN_DSN, autocommit=True)
    try:
        admin.execute(
            "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
            (owner,),
        )
    finally:
        admin.close()


# ---------------------------------------------------------------------------
# Web fixtures (shared by tests/test_web.py and tests/test_sheet.py)
# ---------------------------------------------------------------------------

# The seeded team and week live in tests/seed.py, shared with the script that
# records the real engine's answer for them (tests/fixtures/seeded_week.json).
# The web and service tests replay that recording instead of solving
# (tests/fakes.py, decision 016), so the fixture's size no longer sets the
# suite's wall-clock; its shape is kept because the tests were written to it.
_SEEDED_WEEK = SEED_WEEK.isoformat()
_TEAM = list(SEED_TEAM)


def _run(path: str, *args: str) -> int:
    """Invoke the CLI as the shell would; return the exit code."""
    from app import cli

    return cli.main(["--db", path, *args])


@pytest.fixture
def db(dsn: str) -> str:
    """The per-test clean database, seeded with one facility, a team, one week.

    The team is entered through the CLI; the week is the real engine's recorded
    answer for it, replayed through the service (tests/fakes.py) rather than
    solved again for every test.
    """
    assert _run(dsn, "add-facility", "Aranos") == 0
    for name, rank in _TEAM:
        assert _run(dsn, "add-nurse", "Aranos", name, "--rank", rank) == 0
    conn = store.connect(dsn, owner=OWNER)
    try:
        facility = store.load_facility_by_name(conn, OWNER, "Aranos")
        [(department_id, _name)] = store.list_departments(conn, facility.id)
        result = service.generate_week(
            conn, department_id, SEED_WEEK, solve=fakes.replay_solver
        )
    finally:
        conn.close()
    assert isinstance(result, RosterOutput)
    return dsn


@pytest.fixture
def client(db: str) -> Iterator["FlaskClient"]:
    """A Flask test client wired to the seeded database.

    CSRF token enforcement is off here so tests can POST without first fetching a
    token; the token mechanism has its own dedicated tests. The Origin guard stays
    on (it does not depend on this flag). The app's connection pool is closed
    after the test, so its connections never outlive the test that opened them.
    """
    from web import create_app
    from web.db import close_pool

    app = create_app(db)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True  # the login wall has dedicated tests
    # No CP-SAT search behind the pages: the recorded seed week is replayed and
    # any other input gets the deterministic template (tests/fakes.py).
    app.config["SOLVE_WEEK"] = fakes.replay_solver
    yield app.test_client()
    close_pool(app)


# ---------------------------------------------------------------------------
# URL helpers: pages are addressed by id (decision 018); tests know names
# ---------------------------------------------------------------------------


def _dsn_of(where: "str | FlaskClient") -> str:
    """The database behind a test: a DSN, or the one a client's app was built on."""
    if isinstance(where, str):
        return where
    dsn: str = where.application.config["DATABASE_URL"]
    return dsn


def someone_elses_ward(
    where: "str | FlaskClient", team: list[Nurse] | None = None
) -> tuple[uuid.UUID, int]:
    """A facility belonging to a different account, for cross-tenant probes.

    Returns that owner's id and the department id. The facility is created
    through a connection scoped to *that* owner — under Row-Level Security no
    other connection could create it — so a test reading it back must do the
    same: ``store.connect(dsn, owner=other)``.
    """
    ensure_owner(OTHER_OWNER)
    conn = store.connect(_dsn_of(where), owner=OTHER_OWNER)
    try:
        _facility_id, department_id = store.save_combined_facility(
            conn, OTHER_OWNER, "Theirs", team or []
        )
    finally:
        conn.close()
    return OTHER_OWNER, department_id


def facility_path(where: "str | FlaskClient", facility: str) -> str:
    """``/f/<id>`` for one of the dev owner's facilities, looked up by name."""
    conn = store.connect(_dsn_of(where), owner=OWNER)
    try:
        return f"/f/{store.load_facility_by_name(conn, OWNER, facility).id}"
    finally:
        conn.close()


def unit_path(
    where: "str | FlaskClient", facility: str, department: str | None = None
) -> str:
    """``/d/<id>`` for a roster unit: a combined facility's sole department, or
    the named ward of a departmental one."""
    conn = store.connect(_dsn_of(where), owner=OWNER)
    try:
        facility_row = store.load_facility_by_name(conn, OWNER, facility)
        departments = store.list_departments(conn, facility_row.id)
    finally:
        conn.close()
    if department is None:
        [(department_id, _name)] = departments
    else:
        department_id = next(i for i, name in departments if name == department)
    return f"/d/{department_id}"


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

# A known Sunday for all weekly tests (2026-05-31 = Sunday).
TEST_WEEK_START = datetime.date(2026, 5, 31)


@pytest.fixture
def week_start() -> datetime.date:
    """The fixed Sunday every weekly test builds on (2026-05-31).

    A constant, never ``today()``: the engine rejects a week that does not
    start on a Sunday (validation), and a suite whose dates move would pass or
    fail depending on the day it was run.
    """
    return TEST_WEEK_START


# ---------------------------------------------------------------------------
# Nurse pools
# ---------------------------------------------------------------------------


@pytest.fixture
def base_nurses() -> list[Nurse]:
    """A representative pool: 1 SRN, 3 RNs, 4 ENs.

    Under hard H10 (spec H10, 2026-07-14) every floor nurse works a fixed
    2-full/3-half week, so total block-presence supply is fixed at 7 per
    nurse regardless of pins — a floor-3 week needs >=42 (3 * 14 blocks).
    5 non-SRN nurses (the pre-2026-07-14 pool) supply only 35 and is now
    structurally infeasible on its own; 7 supplies 49, giving headroom for
    the light pins/leave individual tests apply. 3 RNs (not 2) gives H9
    amendment slack too — phase A proves the RN-pair minimum is 0 (spec H9
    amendment), so tests asserting a blanket "no back-to-back fulls" still
    hold without carve-outs for RN vs EN.
    """
    return [
        Nurse(name="SRN_1", rank=Rank.SRN),
        Nurse(name="RN_1", rank=Rank.RN),
        Nurse(name="RN_2", rank=Rank.RN),
        Nurse(name="RN_3", rank=Rank.RN),
        Nurse(name="EN_1", rank=Rank.EN),
        Nurse(name="EN_2", rank=Rank.EN),
        Nurse(name="EN_3", rank=Rank.EN),
        Nurse(name="EN_4", rank=Rank.EN),
    ]


# ---------------------------------------------------------------------------
# RosterInput factory
# ---------------------------------------------------------------------------


def make_input(
    nurses: list[Nurse],
    week_start: datetime.date = TEST_WEEK_START,
    carry_over: dict[str, int] | None = None,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
    limits: LegalLimits | None = None,
    prev_saturday_full: dict[str, bool] | None = None,
    double_pay_history: dict[str, DoublePayHistory] | None = None,
    prev_weekend_rest: dict[str, bool] | None = None,
    weekend_off_history: dict[str, int] | None = None,
    sunday_cycle_weeks: int | None = None,
    weeks_since_full_sunday: dict[str, int] | None = None,
    weekend_off_cycle_weeks: int | None = None,
    weeks_since_weekend_off: dict[str, int] | None = None,
    holidays: frozenset[int] = frozenset(),
) -> RosterInput:
    """Construct a RosterInput with sensible defaults for tests.

    limits defaults to the statutory envelope; pass a custom LegalLimits only to
    exercise the legal rules (H5 hours cap, H7 consecutive days) or a lower
    ``coverage_floor`` for a small-team edge case — the documented test-only
    override path (2026-07-14 standard-week ruling: the floor is fixed law
    everywhere else, so this is the only place a test may relax it).
    """
    return RosterInput(
        week_start=week_start,
        nurses=nurses,
        requests=requests or [],
        leave=leave or [],
        limits=limits or STATUTORY_LIMITS,
        history=WeekHistory(
            carry_over=carry_over or {n.name: 0 for n in nurses},
            prev_saturday_full=prev_saturday_full or {},
            double_pay_history=double_pay_history or {},
            prev_weekend_rest=prev_weekend_rest or {},
            weekend_off_history=weekend_off_history or {},
            sunday_cycle_weeks=sunday_cycle_weeks,
            weeks_since_full_sunday=weeks_since_full_sunday or {},
            weekend_off_cycle_weeks=weekend_off_cycle_weeks,
            weeks_since_weekend_off=weeks_since_weekend_off or {},
        ),
        holidays=holidays,
    )


# ---------------------------------------------------------------------------
# Valid "baseline" input fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_input(base_nurses: list[Nurse]) -> RosterInput:
    """A clearly solvable input: full pool, no leave, no requests, zero carry-over."""
    return make_input(base_nurses)
