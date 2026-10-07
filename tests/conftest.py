"""Shared pytest fixtures for the nurse-roster test suite."""

import datetime
import os
from collections.abc import Iterator
from typing import TYPE_CHECKING

import psycopg
import pytest

from app import service, store
from engine.config import STATUTORY_LIMITS, LegalLimits
from engine.model import (
    DayOffRequest,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    SundayHistory,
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
_DB_FIXTURES = frozenset({"dsn", "conn", "db", "client"})


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark the tests that need the database (see ``_DB_FIXTURES``)."""
    for item in items:
        if _DB_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.db)


# ---------------------------------------------------------------------------
# Database fixtures (P2: Postgres, served by the local Supabase stack)
# ---------------------------------------------------------------------------

# Override with ROSTER_TEST_DSN to point the suite at a different database.
TEST_DSN = os.environ.get("ROSTER_TEST_DSN", store.LOCAL_DSN)

# The owner every test writes under (matches what the CLI and web use until P3).
OWNER = store.DEV_OWNER_ID


@pytest.fixture(scope="session")
def _database() -> str:
    """Reach the test database once per run, failing with a friendly hint.

    The schema is owned by supabase/migrations/ and must already be applied —
    store.connect verifies that and refuses an unmigrated database.
    """
    try:
        conn = store.connect(TEST_DSN)
    except psycopg.OperationalError:
        pytest.exit(
            "the test database is not reachable — start the local Supabase stack "
            "first:  colima start && supabase start",
            returncode=4,
        )
    store.ensure_dev_owner(conn)
    conn.close()
    return TEST_DSN


@pytest.fixture
def dsn(_database: str) -> str:
    """A clean database per test: all app tables truncated, the dev owner kept."""
    conn = psycopg.connect(_database, autocommit=True)
    # facility CASCADEs through department -> nurse/roster/roster_nurse/roster_cell
    # via FKs; truncating department too resets its identity so ids stay stable.
    conn.execute("TRUNCATE TABLE facility, department RESTART IDENTITY CASCADE")
    conn.close()
    return _database


@pytest.fixture
def conn(dsn: str) -> Iterator[store.Connection]:
    """An open store connection to the clean per-test database."""
    connection = store.connect(dsn)
    yield connection
    connection.close()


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
    conn = store.connect(dsn)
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
def client(db: str) -> "FlaskClient":
    """A Flask test client wired to the seeded database.

    CSRF token enforcement is off here so tests can POST without first fetching a
    token; the token mechanism has its own dedicated tests. The Origin guard stays
    on (it does not depend on this flag).
    """
    from web import create_app

    app = create_app(db)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True  # the login wall has dedicated tests
    # No CP-SAT search behind the pages: the recorded seed week is replayed and
    # any other input gets the deterministic template (tests/fakes.py).
    app.config["SOLVE_WEEK"] = fakes.replay_solver
    return app.test_client()


# ---------------------------------------------------------------------------
# URL helpers: pages are addressed by id (decision 018); tests know names
# ---------------------------------------------------------------------------


def _dsn_of(where: "str | FlaskClient") -> str:
    """The database behind a test: a DSN, or the one a client's app was built on."""
    if isinstance(where, str):
        return where
    dsn: str = where.application.config["DATABASE_URL"]
    return dsn


def facility_path(where: "str | FlaskClient", facility: str) -> str:
    """``/f/<id>`` for one of the dev owner's facilities, looked up by name."""
    conn = store.connect(_dsn_of(where))
    try:
        return f"/f/{store.load_facility_by_name(conn, OWNER, facility).id}"
    finally:
        conn.close()


def unit_path(
    where: "str | FlaskClient", facility: str, department: str | None = None
) -> str:
    """``/d/<id>`` for a roster unit: a combined facility's sole department, or
    the named ward of a departmental one."""
    conn = store.connect(_dsn_of(where))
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
    sunday_history: dict[str, SundayHistory] | None = None,
    prev_weekend_rest: dict[str, bool] | None = None,
    weekend_off_history: dict[str, int] | None = None,
    sunday_cycle_weeks: int | None = None,
    weeks_since_full_sunday: dict[str, int] | None = None,
    weekend_off_cycle_weeks: int | None = None,
    weeks_since_weekend_off: dict[str, int] | None = None,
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
            sunday_history=sunday_history or {},
            prev_weekend_rest=prev_weekend_rest or {},
            weekend_off_history=weekend_off_history or {},
            sunday_cycle_weeks=sunday_cycle_weeks,
            weeks_since_full_sunday=weeks_since_full_sunday or {},
            weekend_off_cycle_weeks=weekend_off_cycle_weeks,
            weeks_since_weekend_off=weeks_since_weekend_off or {},
        ),
    )


# ---------------------------------------------------------------------------
# Valid "baseline" input fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_input(base_nurses: list[Nurse]) -> RosterInput:
    """A clearly solvable input: full pool, no leave, no requests, zero carry-over."""
    return make_input(base_nurses)
