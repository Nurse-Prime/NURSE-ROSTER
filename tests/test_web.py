"""Tests for the web interface (build-plan W1).

These drive the Flask app through its test client against a real database file,
seeded via the CLI exactly as tests/test_cli.py does. They prove each read-only
page renders the right data, and that bad input (unknown facility, unsaved week,
malformed date) is a clean 404 rather than a stack trace.
"""

import pytest
from flask.testing import FlaskClient

from app import cli
from web import create_app

_SUNDAY = "2026-05-31"  # matches conftest.TEST_WEEK_START
_TEAM = [
    ("SRN1", "SRN"),
    ("RN1", "RN"),
    ("RN2", "RN"),
    ("EN1", "EN"),
    ("EN2", "EN"),
    ("EN3", "EN"),
]


def _run(path: str, *args: str) -> int:
    """Invoke the CLI as the shell would; return the exit code."""
    return cli.main(["--db", path, *args])


@pytest.fixture
def db(tmp_path) -> str:  # type: ignore[no-untyped-def]
    """A throwaway database seeded with one facility, a team, and one week."""
    path = str(tmp_path / "roster.db")
    assert _run(path, "add-facility", "Aranos") == 0
    for name, rank in _TEAM:
        assert _run(path, "add-nurse", "Aranos", name, "--rank", rank) == 0
    assert _run(path, "generate", "Aranos", "--week", _SUNDAY) == 0
    return path


@pytest.fixture
def client(db: str) -> FlaskClient:
    """A Flask test client wired to the seeded database."""
    return create_app(db).test_client()


def test_home_lists_facilities(client: FlaskClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Aranos" in resp.data


def test_facility_page_shows_team_and_saved_week(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "6 staff" in body
    assert "SRN1" in body
    # The saved week links through to its own roster page.
    assert f"/facility/Aranos/week/{_SUNDAY}" in body


def test_roster_page_renders_visual_grid(client: FlaskClient) -> None:
    resp = client.get(f"/facility/Aranos/week/{_SUNDAY}")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "SRN1" in body  # a nurse row
    assert "Week of" in body
    assert "cell-" in body  # at least one colour-coded shift cell
    assert "Key" in body  # the legend is present


def test_unknown_facility_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Nope").status_code == 404


def test_unsaved_week_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/week/2099-01-04").status_code == 404


def test_bad_date_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/week/not-a-date").status_code == 404
