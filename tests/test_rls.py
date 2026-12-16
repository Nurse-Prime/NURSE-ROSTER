"""Row-Level Security bites (architecture fix 6, decision 022).

The app connects as ``app_user``, a role the policies in supabase/migrations/
apply to, and every connection is scoped to one owner (``store.connect(...,
owner=)``). The rest of the suite relies on that silently; these tests state
it. A connection scoped to an owner *is* that owner to the database. An
unscoped connection sees nothing and writes nothing. A connection scoped to
one owner cannot reach another owner's rows even when handed their ids — the
backstop for a view that forgets its own ownership check.
"""

import datetime

import psycopg
import pytest
from flask.testing import FlaskClient

from app import store
from engine.model import Nurse, Rank
from tests.conftest import OTHER_OWNER, OWNER
from web.db import get_connection

_TEAM = [Nurse("A. Martin", Rank.RN), Nurse("B. Naris", Rank.EN)]


def test_a_scoped_connection_is_the_owner_to_the_database(
    conn: store.Connection,
) -> None:
    """``auth.uid()`` — what every policy compares against — is the scoped owner."""
    row = conn.execute("SELECT auth.uid()").fetchone()
    assert row is not None and row[0] == OWNER


def test_an_unscoped_connection_sees_nothing_and_writes_nothing(
    dsn: str, conn: store.Connection
) -> None:
    """Fail closed: with no owner on the connection there are no rows, either way."""
    facility_id, department_id = store.save_combined_facility(
        conn, OWNER, "Mine", _TEAM
    )

    unscoped = store.connect(dsn)
    try:
        assert store.list_facilities(unscoped, OWNER) == []
        with pytest.raises(KeyError):
            store.load_facility(unscoped, facility_id)
        with pytest.raises(KeyError):
            store.load_department(unscoped, department_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            store.save_facility(unscoped, OWNER, "Sneaky")
    finally:
        unscoped.close()

    # The refused write left nothing behind.
    assert [n for _i, n, _k in store.list_facilities(conn, OWNER)] == ["Mine"]


def test_another_owners_rows_are_unreachable_by_id(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """The bare-id store functions return nothing for another owner's ids."""
    facility_id, department_id = store.save_combined_facility(
        conn, OWNER, "Mine", _TEAM
    )

    with pytest.raises(KeyError):
        store.load_facility(other_conn, facility_id)
    with pytest.raises(KeyError):
        store.load_department(other_conn, department_id)
    assert store.list_departments(other_conn, facility_id) == []
    assert store.list_roster_weeks(other_conn, department_id) == []
    with pytest.raises(KeyError):  # the store's own existence check fires first
        store.add_nurses(other_conn, department_id, [Nurse("Intruder", Rank.RN)])

    # Even a raw insert that skips the store's check is refused by the policy.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        other_conn.execute(
            "INSERT INTO nurse (department_id, name, rank, is_midwife) "
            "VALUES (%s, 'Intruder', 'RN', true)",
            (department_id,),
        )
    assert {n.name for n in store.load_department(conn, department_id).nurses} == {
        "A. Martin",
        "B. Naris",
    }


def test_each_owner_still_sees_her_own_rows(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """The same ids resolve for the owner they belong to — RLS hides, it never
    breaks the owner's own view."""
    _fid, mine = store.save_combined_facility(conn, OWNER, "Mine", _TEAM)
    _fid, theirs = store.save_combined_facility(other_conn, OTHER_OWNER, "Theirs", [])

    assert store.load_department(conn, mine).name == "Mine"
    assert store.load_department(other_conn, theirs).name == "Theirs"
    assert [n for _i, n, _k in store.list_facilities(conn, OWNER)] == ["Mine"]
    assert [n for _i, n, _k in store.list_facilities(other_conn, OTHER_OWNER)] == [
        "Theirs"
    ]


def test_the_web_layer_refuses_a_connection_without_an_owner(
    client: FlaskClient,
) -> None:
    """A request with no signed-in owner must not reach the database at all: a
    public page reaching for data is a programming error and fails loudly,
    never silently sees nothing."""
    with client.application.test_request_context("/"):
        with pytest.raises(RuntimeError, match="owner"):
            get_connection()


def test_another_owners_holiday_marks_are_unreachable(
    conn: store.Connection, other_conn: store.Connection
) -> None:
    """Holiday marks are scoped through their facility's owner (decision 042)."""
    facility_id, _ = store.save_combined_facility(conn, OWNER, "Mine", _TEAM)
    day = datetime.date(2027, 5, 24)
    store.set_holiday_mark(conn, facility_id, day, True)

    assert store.load_holiday_marks(other_conn, facility_id) == {}
    with pytest.raises(KeyError):
        store.set_holiday_mark(other_conn, facility_id, day, False)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        other_conn.execute(
            "INSERT INTO facility_holiday (facility_id, day, is_holiday) "
            "VALUES (%s, %s, false)",
            (facility_id, datetime.date(2027, 5, 25)),
        )
    assert store.load_holiday_marks(conn, facility_id) == {day: True}
