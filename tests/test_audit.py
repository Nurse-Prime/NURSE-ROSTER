"""Tests for the durable audit trail — checklist §8 [T2], and the funnel with it.

``web._audit`` has always emitted a structured log line; these tests cover the
row it now also writes, so the team -> carry-over -> generate steps survive the
host's log retention and can be counted. See docs/decisions/009-*.md.

Drives the Flask test client against the real local Supabase Postgres and reuses
tests/test_web.py's `db`/`client` fixtures, exactly as tests/test_sheet.py does.
"""

import datetime
import uuid
from typing import Any

import psycopg
import pytest
from flask.testing import FlaskClient

from app import store
from engine import Nurse, Rank
from tests.conftest import OWNER

_SUNDAY2 = "2026-06-07"  # the Sunday after the seeded week


def _events(db: str, owner: uuid.UUID = OWNER) -> list[tuple[Any, ...]]:
    """Every audit row for one owner, oldest first: (action, facility_id, week)."""
    conn = store.connect(db)
    rows = conn.execute(
        "SELECT action, facility_id, week FROM audit_event "
        "WHERE owner_id = %s ORDER BY at, id",
        (owner,),
    ).fetchall()
    conn.close()
    return list(rows)


def _department_id(db: str, name: str) -> int:
    """The department id the sheet routes resolve ``name`` to (never hard-coded:
    identities are reset per test, so a literal would encode fixture order)."""
    conn = store.connect(db)
    facility = store.load_facility_by_name(conn, OWNER, name)
    department_id = store.list_departments(conn, facility.id)[0][0]
    conn.close()
    return department_id


def _cold_facility(db: str, name: str = "Gobabis") -> int:
    """A second facility with no team and no roster; returns its department id."""
    conn = store.connect(db)
    _, department_id = store.save_combined_facility(conn, OWNER, name, [])
    conn.close()
    return department_id


def _someone_elses_ward(db: str, name: str = "Theirs") -> tuple[uuid.UUID, int]:
    """A ward owned by a different account; returns (owner_id, department_id)."""
    conn = store.connect(db)
    other = uuid.UUID("00000000-0000-0000-0000-000000000002")
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
        (other,),
    )
    _, dept_id = store.save_combined_facility(conn, other, name, [])
    conn.close()
    return other, dept_id


# ---------------------------------------------------------------------------
# The three funnel steps
# ---------------------------------------------------------------------------


def test_saving_a_team_from_the_sheet_is_recorded(client: FlaskClient, db: str) -> None:
    """The sheet's bulk save gets its own verb, distinct from the one-at-a-time
    route, so a sheet cohort can be told apart from a legacy one."""
    dept_id = _cold_facility(db, "Gobabis")

    response = client.post(
        "/facility/Gobabis/sheet", data={"name-0": "New RN", "rank-0": "RN"}
    )

    assert response.status_code == 302
    assert _events(db) == [("team.add", dept_id, None)]


def test_answering_the_carry_over_cards_is_recorded(
    client: FlaskClient, db: str
) -> None:
    """The step between a saved team and a generated week recorded nothing at
    all before this change — precisely the gap the funnel needed to see."""
    dept_id = _cold_facility(db, "Gobabis")
    conn = store.connect(db)
    store.add_nurses(conn, dept_id, [Nurse(name="New RN", rank=Rank.RN)])
    conn.close()

    response = client.post(
        "/facility/Gobabis/sheet/carry-over", data={"last_off:New RN": "5"}
    )

    assert response.status_code == 302
    assert _events(db) == [("carry_over.answer", dept_id, None)]


def test_generating_from_the_sheet_records_the_week(
    client: FlaskClient, db: str
) -> None:
    response = client.post("/facility/Aranos/sheet/generate", data={"week": _SUNDAY2})

    assert response.status_code == 302
    assert _events(db) == [
        (
            "roster.generate",
            _department_id(db, "Aranos"),
            datetime.date.fromisoformat(_SUNDAY2),
        )
    ]


def test_the_funnel_counts_a_team_that_never_generated(
    client: FlaskClient, db: str
) -> None:
    """The question the table exists to answer: of the owners who saved a team,
    how many ever generated? A stalled owner simply has no generate row."""
    _cold_facility(db, "Gobabis")
    client.post("/facility/Gobabis/sheet", data={"name-0": "New RN", "rank-0": "RN"})

    actions = {action for action, _, _ in _events(db)}

    assert "team.add" in actions
    assert "roster.generate" not in actions


# ---------------------------------------------------------------------------
# What must never happen
# ---------------------------------------------------------------------------


def test_a_cross_tenant_post_records_nothing(client: FlaskClient, db: str) -> None:
    """A refused write must not leave a row behind — an audit trail that logs
    attempts nobody made is worse than none."""
    other, _ = _someone_elses_ward(db)

    assert (
        client.post(
            "/facility/Theirs/sheet", data={"name-0": "Intruder", "rank-0": "RN"}
        ).status_code
        == 404
    )

    assert _events(db) == []
    assert _events(db, other) == []


def test_a_failed_audit_write_never_breaks_the_save(
    client: FlaskClient, db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By the time _audit runs the nurse's work has already committed in its own
    transaction. A bookkeeping insert must never turn a save she completed into
    an error she has to make sense of."""
    dept_id = _cold_facility(db, "Gobabis")

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise psycopg.OperationalError("audit table unreachable")

    monkeypatch.setattr(store, "record_audit", _boom)

    response = client.post(
        "/facility/Gobabis/sheet", data={"name-0": "New RN", "rank-0": "RN"}
    )

    assert response.status_code == 302
    conn = store.connect(db)
    assert [n.name for n in store.load_department(conn, dept_id).nurses] == ["New RN"]
    conn.close()


def test_erasing_an_account_takes_its_audit_trail_with_it(
    client: FlaskClient, db: str
) -> None:
    """§6 [T2]: delete the account and *all* associated data. owner_id cascades
    when Supabase deletes the auth user, but delete_all_owner_data runs first and
    must not leave the trail standing if that later call fails."""
    _cold_facility(db, "Gobabis")
    client.post("/facility/Gobabis/sheet", data={"name-0": "New RN", "rank-0": "RN"})
    assert _events(db) != []

    conn = store.connect(db)
    store.delete_all_owner_data(conn, OWNER)
    conn.close()

    assert _events(db) == []
