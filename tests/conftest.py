"""Shared pytest fixtures for the nurse-roster test suite."""

import datetime
import os
from collections.abc import Iterator

import psycopg
import pytest

from app import store
from engine.config import STATUTORY_LIMITS, FacilityConfig, LegalLimits
from engine.model import (
    DayOffRequest,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    SundayHistory,
)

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
# Date helpers
# ---------------------------------------------------------------------------

# A known Sunday for all weekly tests (2026-05-31 = Sunday).
TEST_WEEK_START = datetime.date(2026, 5, 31)


@pytest.fixture
def week_start() -> datetime.date:
    return TEST_WEEK_START


# ---------------------------------------------------------------------------
# Nurse pools
# ---------------------------------------------------------------------------


@pytest.fixture
def base_nurses() -> list[Nurse]:
    """A representative pool: 1 SRN, 2 RNs, 3 ENs.

    Five non-SRN nurses with floor=3 gives comfortable coverage headroom for tests.
    """
    return [
        Nurse(name="SRN_1", rank=Rank.SRN),
        Nurse(name="RN_1", rank=Rank.RN),
        Nurse(name="RN_2", rank=Rank.RN),
        Nurse(name="EN_1", rank=Rank.EN),
        Nurse(name="EN_2", rank=Rank.EN),
        Nurse(name="EN_3", rank=Rank.EN),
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
    config: FacilityConfig | None = None,
    limits: LegalLimits | None = None,
    prev_saturday_full: dict[str, bool] | None = None,
    sunday_history: dict[str, SundayHistory] | None = None,
    prev_weekend_rest: dict[str, bool] | None = None,
    weekend_off_history: dict[str, int] | None = None,
) -> RosterInput:
    """Construct a RosterInput with sensible defaults for tests.

    limits defaults to the statutory envelope; pass a custom LegalLimits only to
    exercise the legal rules (H5 hours cap, H7 consecutive days).
    """
    return RosterInput(
        week_start=week_start,
        nurses=nurses,
        carry_over=carry_over or {n.name: 0 for n in nurses},
        requests=requests or [],
        leave=leave or [],
        config=config or FacilityConfig(),
        limits=limits or STATUTORY_LIMITS,
        prev_saturday_full=prev_saturday_full or {},
        sunday_history=sunday_history or {},
        prev_weekend_rest=prev_weekend_rest or {},
        weekend_off_history=weekend_off_history or {},
    )


# ---------------------------------------------------------------------------
# Valid "baseline" input fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_input(base_nurses: list[Nurse]) -> RosterInput:
    """A clearly solvable input: full pool, no leave, no requests, zero carry-over."""
    return make_input(base_nurses)
