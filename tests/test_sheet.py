"""Tests for the sheet — the single-screen register that replaced the setup cycle.

Drives the Flask test client against the real local Supabase Postgres, exactly as
tests/test_web.py does, and reuses its `db`/`client` fixtures. The `db` fixture
seeds "Aranos" with a team and one generated week; tests that need a *cold* ward
create their own facility alongside it.
"""

from flask.testing import FlaskClient

from app import store
from tests.conftest import OWNER


def _cold_facility(db: str, name: str = "Gobabis") -> int:
    """A second facility with no team and no roster; returns its department id."""
    conn = store.connect(db)
    _, department_id = store.save_combined_facility(conn, OWNER, name, [])
    conn.close()
    return department_id


def test_empty_department_shows_blank_register_with_greyed_days(
    client: FlaskClient, db: str
) -> None:
    _cold_facility(db)

    page = client.get("/facility/Gobabis/sheet")

    assert page.status_code == 200
    body = page.get_data(as_text=True)
    assert "Sun" in body and "Sat" in body  # the seven columns are visible
    assert 'class="day-col is-locked"' in body  # and inert
    assert 'value="SRN"' in body and 'value="EN"' in body  # rank buttons
    assert "<select" not in body  # the dropdown is gone
