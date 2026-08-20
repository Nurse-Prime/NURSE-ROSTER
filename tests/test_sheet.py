"""Tests for the sheet — the single-screen register that replaced the setup cycle.

Drives the Flask test client against the real local Supabase Postgres, exactly as
tests/test_web.py does, and reuses its `db`/`client` fixtures. The `db` fixture
seeds "Aranos" with a team and one generated week; tests that need a *cold* ward
create their own facility alongside it.
"""

from flask.testing import FlaskClient

from app import store
from engine import Nurse, Rank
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


def test_posting_the_whole_team_saves_every_nurse_in_one_go(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)

    response = client.post(
        "/facility/Gobabis/sheet",
        data={
            "name-0": "A. Eiman",
            "rank-0": "RN",
            "name-1": "C. Saul",
            "rank-1": "EN",
            "name-2": "",  # untouched line — ignored, not an error
            "rank-2": "",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    conn = store.connect(db)
    names = [n.name for n in store.load_department(conn, dept_id).nurses]
    conn.close()
    assert names == ["A. Eiman", "C. Saul"]


def test_a_line_with_a_name_but_no_rank_is_reshown_not_dropped(
    client: FlaskClient, db: str
) -> None:
    """Silently discarding a typed name is the worst possible failure here."""
    dept_id = _cold_facility(db)

    response = client.post(
        "/facility/Gobabis/sheet",
        data={"name-0": "A. Eiman", "rank-0": ""},
    )

    body = response.get_data(as_text=True)
    assert "A. Eiman" in body  # her typing survived
    conn = store.connect(db)
    assert store.load_department(conn, dept_id).nurses == []  # nothing saved
    conn.close()


def test_a_duplicate_name_is_reported_and_nothing_is_saved(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    client.post(
        "/facility/Gobabis/sheet",
        data={"name-0": "A. Eiman", "rank-0": "RN"},
        follow_redirects=True,
    )

    response = client.post(
        "/facility/Gobabis/sheet",
        data={
            "name-0": "C. Saul",
            "rank-0": "EN",
            "name-1": "A. Eiman",
            "rank-1": "RN",
        },
    )

    body = response.get_data(as_text=True)
    assert "A. Eiman" in body  # the collision is named
    assert "C. Saul" in body  # and the line that was fine is still typed in
    conn = store.connect(db)
    names = [n.name for n in store.load_department(conn, dept_id).nurses]
    conn.close()
    assert names == ["A. Eiman"]  # C. Saul rolled back with the failure


# ---------------------------------------------------------------------------
# The carry-over card stack (design 2026-08-20 §3)
# ---------------------------------------------------------------------------


def _save_team(db: str, dept_id: int, *nurses: tuple[str, Rank]) -> None:
    conn = store.connect(db)
    store.add_nurses(conn, dept_id, [Nurse(name=n, rank=r) for n, r in nurses])
    conn.close()


def test_carry_cards_appear_once_the_team_is_saved(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    body = client.get("/facility/Gobabis/sheet").get_data(as_text=True)

    assert "When was she last off?" in body
    assert 'name="last_off:A. Eiman"' in body


def test_a_tapped_chip_stores_the_documented_streak(
    client: FlaskClient, db: str
) -> None:
    """A chip's value IS the stored streak: Wednesday → 3 (spec §10)."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    client.post(
        "/facility/Gobabis/sheet/carry-over",
        data={"last_off:A. Eiman": "3"},
        follow_redirects=True,
    )

    conn = store.connect(db)
    assert store.load_carry_over_streaks(conn, dept_id)["A. Eiman"] == 3
    conn.close()


def test_carry_cards_never_appear_once_a_roster_exists(client: FlaskClient) -> None:
    """The seeded `db` fixture already generated a week — streaks now carry forward."""
    body = client.get("/facility/Aranos/sheet").get_data(as_text=True)
    assert "When was she last off?" not in body


def test_a_late_carry_over_post_cannot_overwrite_derived_history(
    client: FlaskClient, db: str
) -> None:
    """Once a week is stored the streak is derived; a stale POST must not win."""
    conn = store.connect(db)
    before = store.load_carry_over_streaks(conn, 1)
    conn.close()

    client.post(
        "/facility/Aranos/sheet/carry-over",
        data={"last_off:RN1": "6"},
        follow_redirects=True,
    )

    conn = store.connect(db)
    assert store.load_carry_over_streaks(conn, 1) == before
    conn.close()


def test_skipped_nurses_are_named_in_the_warnings_on_the_sheet(
    client: FlaskClient, db: str
) -> None:
    """An unanswered nurse stores 0 — "starts fresh" — the most permissive
    assumption available, and the exact door back to an 11-day run (design §3)."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    client.post(
        "/facility/Gobabis/sheet/carry-over",
        data={"last_off:A. Eiman": "3"},  # C. Saul deliberately skipped
        follow_redirects=True,
    )

    body = client.get("/facility/Gobabis/sheet").get_data(as_text=True)

    warning = body.split("assumed to start fresh")[0][-200:]
    assert "C. Saul" in warning
    assert "A. Eiman" not in warning  # she was answered, so she is not named


def test_no_fresh_warning_once_every_nurse_is_answered(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    client.post(
        "/facility/Gobabis/sheet/carry-over",
        data={"last_off:A. Eiman": "3", "last_off:C. Saul": "2"},
        follow_redirects=True,
    )

    body = client.get("/facility/Gobabis/sheet").get_data(as_text=True)

    assert "assumed to start fresh" not in body
