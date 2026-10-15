"""Tests for the sheet — the single-screen register that replaced the setup cycle.

Drives the Flask test client against the real local Supabase Postgres, exactly as
tests/test_web.py does, and reuses its `db`/`client` fixtures. The `db` fixture
seeds "Aranos" with a team and one generated week; tests that need a *cold* ward
create their own facility alongside it.
"""

import datetime
import re

import pytest
from flask.testing import FlaskClient

from app import service, store
from engine import Nurse, Rank, RosterOutput, ShiftState
from tests.conftest import OWNER, facility_path, someone_elses_ward, unit_path

_SUNDAY2 = "2026-06-07"  # the Sunday after the seeded week


def _cold_facility(db: str, name: str = "Gobabis") -> int:
    """A second facility with no team and no roster; returns its department id."""
    conn = store.connect(db, owner=OWNER)
    _, department_id = store.save_combined_facility(conn, OWNER, name, [])
    conn.close()
    return department_id


def test_empty_department_shows_blank_register_with_greyed_days(
    client: FlaskClient, db: str
) -> None:
    _cold_facility(db)

    page = client.get(f"{unit_path(db, 'Gobabis')}/sheet")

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
        f"{unit_path(db, 'Gobabis')}/sheet",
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
    conn = store.connect(db, owner=OWNER)
    names = [n.name for n in store.load_department(conn, dept_id).nurses]
    conn.close()
    assert names == ["A. Eiman", "C. Saul"]


def test_a_line_with_a_name_but_no_rank_is_reshown_not_dropped(
    client: FlaskClient, db: str
) -> None:
    """Silently discarding a typed name is the worst possible failure here."""
    dept_id = _cold_facility(db)

    response = client.post(
        f"{unit_path(db, 'Gobabis')}/sheet",
        data={"name-0": "A. Eiman", "rank-0": ""},
    )

    body = response.get_data(as_text=True)
    assert "A. Eiman" in body  # her typing survived
    conn = store.connect(db, owner=OWNER)
    assert store.load_department(conn, dept_id).nurses == []  # nothing saved
    conn.close()


def test_a_duplicate_name_is_reported_and_nothing_is_saved(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet",
        data={"name-0": "A. Eiman", "rank-0": "RN"},
        follow_redirects=True,
    )

    response = client.post(
        f"{unit_path(db, 'Gobabis')}/sheet",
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
    conn = store.connect(db, owner=OWNER)
    names = [n.name for n in store.load_department(conn, dept_id).nurses]
    conn.close()
    assert names == ["A. Eiman"]  # C. Saul rolled back with the failure


# ---------------------------------------------------------------------------
# The carry-over card stack (design 2026-08-20 §3)
# ---------------------------------------------------------------------------


def _save_team(db: str, dept_id: int, *nurses: tuple[str, Rank]) -> None:
    conn = store.connect(db, owner=OWNER)
    store.add_nurses(conn, dept_id, [Nurse(name=n, rank=r) for n, r in nurses])
    conn.close()


def test_carry_cards_appear_once_the_team_is_saved(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)

    assert "When was she last off?" in body
    assert 'name="last_off:A. Eiman"' in body


def test_a_tapped_chip_stores_the_documented_streak(
    client: FlaskClient, db: str
) -> None:
    """A chip's value IS the stored streak: Wednesday → 3 (spec §10)."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/carry-over",
        data={"last_off:A. Eiman": "3"},
        follow_redirects=True,
    )

    conn = store.connect(db, owner=OWNER)
    assert store.load_carry_over_streaks(conn, dept_id)["A. Eiman"] == 3
    conn.close()


def test_carry_cards_never_appear_once_a_roster_exists(client: FlaskClient) -> None:
    """The seeded `db` fixture already generated a week — streaks now carry forward."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert "When was she last off?" not in body


def test_a_late_carry_over_post_cannot_overwrite_derived_history(
    client: FlaskClient, db: str
) -> None:
    """Once a week is stored the streak is derived; a stale POST must not win."""
    conn = store.connect(db, owner=OWNER)
    before = store.load_carry_over_streaks(conn, 1)
    conn.close()

    client.post(
        "/d/1/sheet/carry-over",
        data={"last_off:RN1": "6"},
        follow_redirects=True,
    )

    conn = store.connect(db, owner=OWNER)
    assert store.load_carry_over_streaks(conn, 1) == before
    conn.close()


def _fresh_warning(body: str) -> str:
    """The "Not answered yet" line under the register, or "" when it is absent."""
    if "Not answered yet:" not in body:
        return ""
    return body.split("Not answered yet:")[1].split("</li>")[0]


def test_skipped_nurses_are_named_in_the_warnings_on_the_sheet(
    client: FlaskClient, db: str
) -> None:
    """An unanswered nurse stores 0 — "starts fresh" — the most permissive
    assumption available, and the exact door back to an 11-day run (design §3)."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/carry-over",
        data={"last_off:A. Eiman": "3"},  # C. Saul deliberately skipped
        follow_redirects=True,
    )

    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)

    warning = _fresh_warning(body)
    assert "C. Saul" in warning
    assert "A. Eiman" not in warning  # she was answered, so she is not named


def test_no_fresh_warning_once_every_nurse_is_answered(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/carry-over",
        data={"last_off:A. Eiman": "3", "last_off:C. Saul": "2"},
        follow_redirects=True,
    )

    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)

    assert "Not answered yet:" not in body


# ---------------------------------------------------------------------------
# Marking and generating, in place (design 2026-08-20 §2, States 2 → 4)
# ---------------------------------------------------------------------------

_SUNDAY = "2026-05-31"  # == conftest.TEST_WEEK_START


def test_generating_from_the_sheet_fills_the_same_screen(
    client: FlaskClient, db: str
) -> None:
    """The seeded Aranos ward generates its second week without leaving the sheet."""
    response = client.post(
        "/d/1/sheet/generate",
        data={"week": _SUNDAY2},
        follow_redirects=True,
    )

    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Off Duty Register" in body  # on the same screen
    assert "cell-full" in body  # and the grid filled with the engine's answer


def test_the_engines_warnings_are_shown_on_the_sheet(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page that says "legal" while the engine flagged a problem is a silent
    failure (engine spec §7, checklist §7) — this is the regression guard.

    Warnings are recomputed from the stored grid at view time, exactly as the
    roster page does, so this asserts against a real solved week rather than a
    stubbed warning list.
    """
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)

    assert "Sunday duty" in body  # every real week raises this one


def test_the_solve_quality_note_rides_the_redirect(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The note is about the solve run, not the grid — flash or it is lost."""
    note = "The solver ran out of time arranging the shifts for this week."
    canned = RosterOutput(
        week_start=datetime.date.fromisoformat(_SUNDAY2),
        grid={"RN1": [ShiftState.REST] * 7},
        weekly_hours={"RN1": 0},
        ending_streak={"RN1": 0},
        coverage=[],
        warnings=[],
        quality_note=note,
    )
    monkeypatch.setattr(service, "generate_week", lambda *a, **k: canned)

    response = client.post(
        "/d/1/sheet/generate",
        data={"week": _SUNDAY2},
        follow_redirects=True,
    )

    assert note in response.get_data(as_text=True)


def test_an_already_generated_week_is_never_overwritten(
    client: FlaskClient, db: str
) -> None:
    response = client.post("/d/1/sheet/generate", data={"week": _SUNDAY})

    assert response.status_code == 200
    assert "already made" in response.get_data(as_text=True)


def test_an_infeasible_week_refuses_on_the_sheet(client: FlaskClient, db: str) -> None:
    """The honest refusal renders on the register, not on a separate screen."""
    dept_id = _cold_facility(db, "Tiny")
    _save_team(db, dept_id, ("Solo", Rank.EN))  # one nurse cannot staff a week

    response = client.post(
        f"{unit_path(db, 'Tiny')}/sheet/generate", data={"week": _SUNDAY2}
    )

    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Off Duty Register" in body  # refused on the register, not elsewhere
    assert "escalate to your matron" in body  # the honest reason, in her language
    assert "cell-full" not in body  # and emphatically no roster


def test_marks_survive_a_refused_generate(client: FlaskClient, db: str) -> None:
    """Adjusting one mark must never mean re-entering the whole grid."""
    dept_id = _cold_facility(db, "Tiny")
    _save_team(db, dept_id, ("Solo", Rank.EN))

    response = client.post(
        f"{unit_path(db, 'Tiny')}/sheet/generate",
        data={"week": _SUNDAY2, "off": [f"Solo|{_SUNDAY2}|requested"]},
    )

    assert 'data-state="requested"' in response.get_data(as_text=True)


def test_a_malformed_off_value_is_a_clean_400(client: FlaskClient) -> None:
    response = client.post(
        "/d/1/sheet/generate",
        data={"week": _SUNDAY2, "off": ["nonsense"]},
    )
    assert response.status_code == 400


def test_the_whole_flow_works_without_javascript(client: FlaskClient, db: str) -> None:
    """Empty → team → carry-over → generate, with plain form posts only
    (design §7: she loses convenience, never capability)."""
    dept_id = _cold_facility(db, "Karasburg")

    # 1. the blank register
    assert client.get(f"{unit_path(db, 'Karasburg')}/sheet").status_code == 200

    # 2. the whole team in one submit
    team = [("SRN1", "SRN"), ("RN1", "RN"), ("RN2", "RN")] + [
        (f"EN{i}", "EN") for i in range(1, 5)
    ]
    client.post(
        f"{unit_path(db, 'Karasburg')}/sheet",
        data={
            key: value
            for i, (name, rank) in enumerate(team)
            for key, value in ((f"name-{i}", name), (f"rank-{i}", rank))
        },
        follow_redirects=True,
    )
    conn = store.connect(db, owner=OWNER)
    assert len(store.load_department(conn, dept_id).nurses) == len(team)
    conn.close()

    # 3. the carry-over cards, posted all at once (the no-JS fallback)
    client.post(
        f"{unit_path(db, 'Karasburg')}/sheet/carry-over",
        data={f"last_off:{name}": "2" for name, _ in team},
        follow_redirects=True,
    )
    conn = store.connect(db, owner=OWNER)
    assert store.load_carry_over_streaks(conn, dept_id)["RN1"] == 2
    conn.close()

    # 4. generate, landing back on the same sheet with the grid filled
    body = client.post(
        f"{unit_path(db, 'Karasburg')}/sheet/generate",
        data={"week": _SUNDAY2},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Off Duty Register" in body
    assert "cell-full" in body


# ---------------------------------------------------------------------------
# The one live control: a sentence about her ward, never a verb (design §6)
# ---------------------------------------------------------------------------


def test_a_thin_team_is_told_how_many_more_are_needed(
    client: FlaskClient, db: str
) -> None:
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)

    # One floor nurse of the six the floor needs; the bar asks for the rest by
    # number and offers the button that adds them, not a generate it would refuse.
    assert "Add 5 more — every shift needs 3 on duty" in body
    assert "data-add-nurse-bar" in body
    assert "data-generate" not in body


def test_an_empty_sheet_says_what_to_type(client: FlaskClient, db: str) -> None:
    _cold_facility(db)
    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)
    assert "Type each name and tap her rank." in body


def test_a_ready_team_is_offered_the_week_by_name(client: FlaskClient) -> None:
    """The seeded ward: enough staff, next week unrostered — the bar names it."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert "make the roster for the week ending Sat 13 Jun" in body


def test_a_finished_week_says_share_it(client: FlaskClient) -> None:
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert "print it for the matron to sign" in body


def test_a_declared_facility_is_never_told_it_is_too_thin(
    client: FlaskClient, db: str
) -> None:
    """The whole point of the declaration is that a 1-RN + 3-EN ward may try
    (spec H4's declared-facility exemption) — the bar must not withhold it."""
    conn = store.connect(db, owner=OWNER)
    facility_id, dept_id = store.save_combined_facility(conn, OWNER, "Bethanie", [])
    store.set_short_staffed(conn, facility_id, True)
    conn.close()
    _save_team(
        db,
        dept_id,
        ("A. Eiman", Rank.RN),
        ("C. Saul", Rank.EN),
        ("D. Nangolo", Rank.EN),
        ("E. Shikongo", Rank.EN),
    )

    body = client.get(f"{unit_path(db, 'Bethanie')}/sheet").get_data(as_text=True)

    assert "Add " not in body.split("data-bar-say>")[1][:40]
    assert "make the roster for the week ending" in body


# ---------------------------------------------------------------------------
# The sheet becomes the hub (design 2026-08-20 §8)
# ---------------------------------------------------------------------------


def test_a_teamless_facility_opens_straight_on_the_sheet(
    client: FlaskClient, db: str
) -> None:
    """Three walls before any value is the framing this rebuild removes."""
    _cold_facility(db)

    response = client.get(f"{facility_path(db, 'Gobabis')}")

    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"{unit_path(db, 'Gobabis')}/sheet")


def test_a_facility_with_a_team_opens_on_its_register_too(
    client: FlaskClient,
) -> None:
    """The old hub is gone: the facility URL only survives for bookmarks."""
    response = client.get("/f/1")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/d/1/sheet")


def test_the_name_keyed_urls_of_earlier_releases_redirect(
    client: FlaskClient, db: str
) -> None:
    """A bookmark from before decision 018 still lands on the unit's register,
    whatever page within the unit it named; a hospital's lands on its
    departments landing. Another owner's name is a 404, never a redirect."""
    for old in ("/facility/Aranos", "/facility/Aranos/weeks", "/facility/Aranos/team"):
        response = client.get(old)
        assert response.status_code == 301, old
        assert response.headers["Location"].endswith("/d/1/sheet"), old

    conn = store.connect(db, owner=OWNER)
    facility_id = store.save_facility(conn, OWNER, "KH", kind="departmental")
    icu = store.save_department(conn, facility_id, "ICU", [])
    conn.close()
    landing = client.get("/facility/KH")
    assert landing.status_code == 301
    assert landing.headers["Location"].endswith(f"/f/{facility_id}")
    ward = client.get("/facility/KH/d/ICU/settings")
    assert ward.status_code == 301
    assert ward.headers["Location"].endswith(f"/d/{icu}/sheet")

    someone_elses_ward(db)
    assert client.get("/facility/Theirs").status_code == 404
    assert client.get("/facility/Nope/team").status_code == 404


def test_the_old_week_url_redirects_to_the_sheet_on_that_week(
    client: FlaskClient,
) -> None:
    """A printed or bookmarked roster link still lands on its week — permanently."""
    response = client.get(f"/d/1/week/{_SUNDAY}")

    assert response.status_code == 301
    assert response.headers["Location"].endswith(f"/d/1/sheet?week={_SUNDAY}")


def test_the_sheet_links_to_everything_around_it(client: FlaskClient, db: str) -> None:
    """Team, saved weeks and settings are one tap from the register; the team
    editor only once there is a team. Settings stays reachable on an empty
    ward — that is where the facility is deleted from."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    for path in ("/team", "/weeks", "/settings", "/team/edit"):
        assert f'href="/d/1{path}"' in body, path

    _cold_facility(db)
    empty = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)
    assert f'href="{unit_path(db, 'Gobabis')}/settings"' in empty
    assert f'href="{unit_path(db, 'Gobabis')}/team/edit"' not in empty


def test_the_sheet_says_it_builds_the_day_roster(client: FlaskClient) -> None:
    """v1 rosters the day shift only (night duty is v2) — the page must SAY so.

    Found live 2026-07-13: the first external user marked up her NIGHT team's
    week and read the refusal as nonsense, because nothing on the page said
    the tool builds the 07:00–19:00 day roster.
    """
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert "07:00" in body and "19:00" in body
    assert "Night duty" in body

    client.get("/language/af")  # sets the language cookie
    assert "dagdiens" in client.get("/d/1/sheet").get_data(as_text=True)


def test_a_finished_week_offers_print_and_delete(client: FlaskClient) -> None:
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert "window.print()" in body
    assert f"/d/1/week/{_SUNDAY}/delete" in body


# ---------------------------------------------------------------------------
# The stored week's grid (State 4)
# ---------------------------------------------------------------------------


def test_a_stored_week_labels_every_rank_band(client: FlaskClient) -> None:
    """Each rank band is named — including the first (topmost) one. The
    separator used to skip the first group, so the highest rank sat unlabeled
    (2026-07-14 onboarding critique)."""
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert body.count('class="rank-sep"') == 3  # one label per band: SRN, RN, EN
    assert '<span role="rowheader" aria-colspan="9">SRN</span>' in body  # the top band


def test_a_departed_nurse_keeps_her_row_on_the_stored_week(
    client: FlaskClient, db: str
) -> None:
    """Roster rows are snapshots: the week RN1 worked is a record, shown with
    her row after the current ranks even once she has left the team."""
    conn = store.connect(db, owner=OWNER)
    store.remove_nurse(conn, 1, "RN1")
    conn.close()

    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)

    assert 'data-row="RN1"' in body
    assert body.count('class="rank-sep"') == 4  # SRN, RN, EN, and her band
    assert 'data-row="RN1"' not in client.get("/d/1/sheet").get_data(
        as_text=True
    )  # but she is not on next week's register


def test_a_namesake_does_not_claim_a_departed_nurses_stored_week(
    client: FlaskClient, db: str
) -> None:
    """RN1 leaves and a new RN1 joins: the stored week is still the old RN1's
    record, so her row stays in the label-less departed band rather than
    moving under the newcomer's rank (decision 020)."""
    conn = store.connect(db, owner=OWNER)
    store.remove_nurse(conn, 1, "RN1")
    store.add_nurse(conn, 1, Nurse("RN1", Rank.RN))
    conn.close()

    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)

    assert 'data-row="RN1"' in body
    assert body.count('class="rank-sep"') == 4  # SRN, RN, EN, and her band


def test_each_nurse_has_a_row_select_and_the_marks_offer_requested_off(
    client: FlaskClient,
) -> None:
    """A nurse's name selects her whole week (a week of leave is two taps),
    keyed by the same name the cells carry; the mark menu offers requested
    days off alongside the leave types."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert body.count('class="row-select"') == 7  # the seeded team
    for name in ("SRN1", "RN1", "RN2", "EN1", "EN2", "EN3", "EN4"):
        assert f'data-row="{name}"' in body
    assert 'data-type="requested"' in body


# ---------------------------------------------------------------------------
# Every outcome of generating lands back on the sheet (ported from the
# retired generate page)
# ---------------------------------------------------------------------------


def _saved_weeks(db: str, dept_id: int = 1) -> list[str]:
    conn = store.connect(db, owner=OWNER)
    weeks = store.list_roster_weeks(conn, dept_id)
    conn.close()
    return [week.isoformat() for week in weeks]


def test_generating_across_a_gap_explains_instead_of_crashing(
    client: FlaskClient, db: str
) -> None:
    """Only the seeded week is stored. Asking for the week after next skips the
    contiguous one, so the carried streak would be stale: the service refuses
    (CarryOverGapError) and the sheet says so and moves to the week to do."""
    response = client.post("/d/1/sheet/generate", data={"week": "2026-06-14"})

    body = response.get_data(as_text=True)
    assert response.status_code == 200  # nothing saved, no crash
    assert "week by week" in body  # the honest carry-over-gap explanation
    assert 'value="2026-06-07"' in body  # the form moved to the contiguous week
    assert _saved_weeks(db) == [_SUNDAY]


def test_generating_before_a_stored_week_explains_and_moves_forward(
    client: FlaskClient, db: str
) -> None:
    """Weeks are planned strictly forward (decision 013)."""
    response = client.post("/d/1/sheet/generate", data={"week": "2026-05-24"})

    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "weeks are planned in order" in body
    assert 'value="2026-06-07"' in body
    assert _saved_weeks(db) == [_SUNDAY]


def test_the_seam_holds_across_two_weeks_generated_from_the_sheet(
    client: FlaskClient,
) -> None:
    """Two consecutive weeks both generate through the web layer (the seam
    loads week N-1's ending streak as week N's carry-over inside the service)."""
    first = client.post("/d/1/sheet/generate", data={"week": _SUNDAY2})
    assert first.status_code == 302
    second = client.post("/d/1/sheet/generate", data={"week": "2026-06-14"})
    assert second.status_code == 302
    assert "/d/1/sheet?week=2026-06-14" in second.headers["Location"]


def test_a_real_validation_error_is_never_masked_as_already_done(
    client: FlaskClient, db: str
) -> None:
    """InvalidRosterInput is a ValueError; the already-generated branch must not
    catch it first and tell her the week was done when her input was invalid.
    A non-Sunday week on a cold ward (no stored week to be contiguous with)
    reaches the engine's own validation."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN))

    body = client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/generate", data={"week": "2026-06-01"}
    ).get_data(as_text=True)

    assert "already done" not in body
    assert "must be a Sunday" in body  # the actual validation message reached her


def test_an_unknown_name_in_the_marks_is_reported_and_the_rest_survive(
    client: FlaskClient,
) -> None:
    """A request naming an unknown nurse is a real InvalidRosterInput: the
    sheet shows the error — and every valid mark intact."""
    body = client.post(
        "/d/1/sheet/generate",
        data={
            "week": _SUNDAY2,
            "off": ["Ghost|2026-06-08|requested", "RN1|2026-06-08|requested"],
        },
    ).get_data(as_text=True)
    assert "Ghost" in body  # the validation error is shown
    assert re.search(
        r'data-nurse="RN1"\s+data-date="2026-06-08"[^>]*data-state="requested"', body
    )


def test_the_refusal_reason_is_translated(client: FlaskClient, db: str) -> None:
    """An AF reader must not get the engine's English paragraph
    (first-external-user finding, 2026-07-16)."""
    dept_id = _cold_facility(db, "Tiny")
    _save_team(db, dept_id, ("Solo", Rank.EN))
    client.get("/language/af")  # sets the language cookie

    body = client.post(
        f"{unit_path(db, 'Tiny')}/sheet/generate", data={"week": _SUNDAY2}
    ).get_data(as_text=True)

    # A 1-nurse team trips precheck's team_too_small; AF copy from the catalog:
    assert "Onderbemanning" in body
    assert "Understaffing" not in body  # the engine's English is gone


def test_generating_on_an_empty_team_shows_the_engines_own_error(
    client: FlaskClient, db: str
) -> None:
    """A POST on a teamless ward must reach the engine and show its own
    validation error, never crash."""
    _cold_facility(db)

    response = client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/generate", data={"week": _SUNDAY2}
    )

    assert response.status_code == 200
    assert "nurse pool is empty" in response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# The carry-over cards' write path (ported from the retired carry-over page)
# ---------------------------------------------------------------------------


def test_longer_ago_clamps_to_the_legal_maximum(client: FlaskClient, db: str) -> None:
    """'Longer ago' (value 7) means at/past the H7 limit — stored as 6."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))

    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/carry-over",
        data={"last_off:A. Eiman": "7", "last_off:C. Saul": "4"},
    )

    conn = store.connect(db, owner=OWNER)
    assert store.load_carry_over_streaks(conn, dept_id) == {"A. Eiman": 6, "C. Saul": 4}
    conn.close()


def test_an_untouched_card_never_overwrites_a_stored_answer(
    client: FlaskClient, db: str
) -> None:
    """An untouched radio group posts nothing, so answering one nurse never
    silently zeroes another's stored streak."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    conn = store.connect(db, owner=OWNER)
    store.set_carry_over_streaks(conn, dept_id, {"C. Saul": 5})
    conn.close()

    client.post(
        f"{unit_path(db, 'Gobabis')}/sheet/carry-over", data={"last_off:A. Eiman": "3"}
    )

    conn = store.connect(db, owner=OWNER)
    stored = store.load_carry_over_streaks(conn, dept_id)
    conn.close()
    assert stored["A. Eiman"] == 3
    assert stored["C. Saul"] == 5  # untouched group never overwrites her value


# ---------------------------------------------------------------------------
# Tenant isolation on every new endpoint (design §10, security audit 2026-07-13)
# ---------------------------------------------------------------------------


def test_the_sheet_never_renders_another_owners_ward(
    client: FlaskClient, db: str
) -> None:
    _, dept_id = someone_elses_ward(db)
    assert client.get(f"/d/{dept_id}/sheet").status_code == 404


def test_a_cross_tenant_team_post_writes_nothing(client: FlaskClient, db: str) -> None:
    other, dept_id = someone_elses_ward(db)

    response = client.post(
        f"/d/{dept_id}/sheet", data={"name-0": "Intruder", "rank-0": "RN"}
    )

    assert response.status_code == 404
    # Read it back as its real owner — the only connection RLS shows it to.
    conn = store.connect(db, owner=other)
    assert store.load_department(conn, dept_id).nurses == []
    conn.close()


def test_a_cross_tenant_carry_over_post_writes_nothing(
    client: FlaskClient, db: str
) -> None:
    other, dept_id = someone_elses_ward(db, team=[Nurse(name="Their RN", rank=Rank.RN)])

    response = client.post(
        f"/d/{dept_id}/sheet/carry-over", data={"last_off:Their RN": "5"}
    )

    assert response.status_code == 404
    conn = store.connect(db, owner=other)
    assert not store.load_carry_over_streaks(conn, dept_id).get("Their RN")
    conn.close()


def test_a_cross_tenant_generate_post_solves_nothing(
    client: FlaskClient, db: str
) -> None:
    other, dept_id = someone_elses_ward(db)

    response = client.post(f"/d/{dept_id}/sheet/generate", data={"week": _SUNDAY2})

    assert response.status_code == 404
    conn = store.connect(db, owner=other)
    assert store.list_roster_weeks(conn, dept_id) == []
    conn.close()


def test_marks_ride_a_second_no_js_submit_into_the_engine(
    client: FlaskClient, db: str
) -> None:
    """Without JS the marks cannot be read off the grid, so a refused render
    re-emits them as hidden fields. Prove the round trip actually reaches the
    engine as a pin rather than merely repainting (design §7)."""
    dept_id = _cold_facility(db, "Tsumeb")
    _save_team(
        db,
        dept_id,
        ("SRN1", Rank.SRN),
        ("RN1", Rank.RN),
        ("RN2", Rank.RN),
        *[(f"EN{i}", Rank.EN) for i in range(1, 5)],
    )
    off = f"RN1|{_SUNDAY2}|leave:annual"

    # First submit is refused (the week is fine, but we ask for a stale one) —
    # the point is the re-render, which must carry the mark forward verbatim.
    body = client.post(
        f"{unit_path(db, 'Tsumeb')}/sheet/generate",
        data={"week": "2026-06-01", "off": [off]},  # a Monday: not a roster week
    ).get_data(as_text=True)
    assert f'value="{off}"' in body  # re-emitted for the next plain submit

    # Second submit, exactly what that form would post, lands the pin.
    client.post(
        f"{unit_path(db, 'Tsumeb')}/sheet/generate",
        data={"week": _SUNDAY2, "off": [off]},
        follow_redirects=True,
    )

    conn = store.connect(db, owner=OWNER)
    stored = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY2))
    conn.close()
    assert stored.grid["RN1"][0] is ShiftState.LEAVE  # Sunday is her leave day


# ---------------------------------------------------------------------------
# The mid-run joiner's card (ruling 2026-08-20, extending engine spec §10)
# ---------------------------------------------------------------------------


def test_a_nurse_added_after_the_first_week_is_still_asked(
    client: FlaskClient, db: str
) -> None:
    """The seeded Aranos ward already has a week; a transfer-in has no history."""
    conn = store.connect(db, owner=OWNER)
    store.add_nurses(conn, 1, [Nurse(name="Late Joiner", rank=Rank.RN)])
    conn.close()

    body = client.get("/d/1/sheet").get_data(as_text=True)

    assert 'name="last_off:Late Joiner"' in body
    assert 'name="last_off:RN1"' not in body  # already rostered — never re-asked


def test_the_joiners_answer_is_stored_on_a_ward_that_has_weeks(
    client: FlaskClient, db: str
) -> None:
    conn = store.connect(db, owner=OWNER)
    store.add_nurses(conn, 1, [Nurse(name="Late Joiner", rank=Rank.RN)])
    conn.close()

    client.post(
        "/d/1/sheet/carry-over",
        data={"last_off:Late Joiner": "4"},
        follow_redirects=True,
    )

    conn = store.connect(db, owner=OWNER)
    assert store.load_carry_over_streaks(conn, 1)["Late Joiner"] == 4
    conn.close()


def test_a_rostered_nurses_streak_cannot_be_overwritten_by_the_card(
    client: FlaskClient, db: str
) -> None:
    """Derived history is the tool's own record — a hand answer never wins."""
    conn = store.connect(db, owner=OWNER)
    store.add_nurses(conn, 1, [Nurse(name="Late Joiner", rank=Rank.RN)])
    before = store.load_carry_over_streaks(conn, 1)["RN1"]
    conn.close()

    client.post(
        "/d/1/sheet/carry-over",
        data={"last_off:RN1": "6", "last_off:Late Joiner": "4"},
        follow_redirects=True,
    )

    conn = store.connect(db, owner=OWNER)
    after = store.load_carry_over_streaks(conn, 1)
    conn.close()
    assert after["RN1"] == before  # untouched
    assert after["Late Joiner"] == 4  # the joiner in the same POST still lands


def test_an_unanswered_joiner_is_named_in_the_warnings(
    client: FlaskClient, db: str
) -> None:
    """The 'assumed fresh' warning must reach warm wards too — before this it
    only ever rendered at cold start, so a skipped joiner was silent."""
    conn = store.connect(db, owner=OWNER)
    store.add_nurses(conn, 1, [Nurse(name="Late Joiner", rank=Rank.RN)])
    conn.close()

    body = client.get("/d/1/sheet").get_data(as_text=True)

    warning = _fresh_warning(body)
    assert "Late Joiner" in warning
    assert "RN1" not in warning  # she has real history; nothing is assumed


# ---------------------------------------------------------------------------
# A long history does not make the sheet slower to read (fix 7b)
# ---------------------------------------------------------------------------

# What one sheet view of a stored week runs today, counted at the driver:
# resolving the unit (3), the week itself (3), the carry-over answers and the
# ever-rostered names for the cards (2 + 2), the week's history for its
# warnings (3 for the 26-week lookback, plus 2 + 2 for the same two facts
# read by the service's own loader), and the pool's per-request plumbing
# (liveness check, owner scope, reset: 3). 20 in all; the ceiling leaves a
# little room, and a per-week read would add 26 and fail it at once.
_SHEET_QUERY_CEILING = 24


def test_the_sheet_reads_a_26_week_history_in_a_bounded_number_of_queries(
    client: FlaskClient, db: str, query_log: list[str]
) -> None:
    """Viewing a stored week re-derives its warnings from the 26 weeks before
    it (S17's lookback). Before fix 7b that cost two queries per stored week,
    about 70 for the page; now the history is three queries whatever its
    length, so the page's cost no longer grows with the ward's age."""
    conn = store.connect(db, owner=OWNER)
    try:
        seed = store.load_roster(conn, 1, datetime.date.fromisoformat(_SUNDAY))
        weeks = [seed.week_start + datetime.timedelta(days=7 * i) for i in range(1, 27)]
        for week in weeks:
            store.save_roster(
                conn,
                1,
                RosterOutput(
                    week_start=week,
                    grid=seed.grid,
                    weekly_hours=seed.weekly_hours,
                    ending_streak=seed.ending_streak,
                    coverage=[],
                    warnings=[],
                ),
            )
    finally:
        conn.close()

    query_log.clear()
    page = client.get(f"/d/1/sheet?week={weeks[-1].isoformat()}")

    assert page.status_code == 200
    assert len(query_log) <= _SHEET_QUERY_CEILING, "\n".join(query_log)


# ---------------------------------------------------------------------------
# The register on a phone: lines, adding, redo, answers, week links (decision 030)
# ---------------------------------------------------------------------------


def test_the_first_screen_never_runs_out_of_name_lines(
    client: FlaskClient, db: str
) -> None:
    """A ward needs seven people (six on the floor plus the SRN); six lines used
    to send every new in-charge to a second screen to finish her team."""
    _cold_facility(db)
    body = client.get(f"{unit_path(db, 'Gobabis')}/sheet").get_data(as_text=True)
    assert 'name="name-29"' in body


def test_a_nurse_can_join_a_team_from_the_register(
    client: FlaskClient, db: str
) -> None:
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert "data-add-nurse" in body and 'class="sheet-row is-entry is-adding"' in body

    response = client.post(
        "/d/1/sheet",
        data={"name-0": "New Joiner", "rank-0": "EN"},
        follow_redirects=True,
    )

    body = response.get_data(as_text=True)
    assert "Added to the team: 1." in body
    conn = store.connect(db, owner=OWNER)
    team = {n.name for n in store.load_department(conn, 1).nurses}
    conn.close()
    assert "New Joiner" in team


def test_a_made_roster_is_announced(client: FlaskClient) -> None:
    response = client.post(
        "/d/1/sheet/generate", data={"week": _SUNDAY2}, follow_redirects=True
    )
    assert "Roster made — week ending Sat 13 Jun." in response.get_data(as_text=True)


def test_a_made_week_offers_print_first_and_redo_quietly(client: FlaskClient) -> None:
    """Making the roster again would only answer "already made", so a made week
    offers what she does next, and the redo is not dressed as a danger."""
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert "data-generate" not in body
    assert "Print or save as PDF" in body
    assert f"/d/1/week/{_SUNDAY}/delete?redo=1" in body
    assert 'class="quiet-link redo-link"' in body


def test_redo_explains_itself_and_lands_back_on_the_week(
    client: FlaskClient, db: str
) -> None:
    page = client.get(f"/d/1/week/{_SUNDAY}/delete?redo=1").get_data(as_text=True)
    assert "come back on the register" in page
    assert 'class="btn btn-primary"' in page  # no later week, so nothing else goes

    response = client.post(f"/d/1/week/{_SUNDAY}/delete", data={"redo": "1"})

    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/d/1/sheet?week={_SUNDAY}")
    conn = store.connect(db, owner=OWNER)
    assert store.list_roster_weeks(conn, 1) == []
    conn.close()
    landed = client.get(response.headers["Location"]).get_data(as_text=True)
    assert "Change the days off below" in landed


def test_a_plain_delete_still_reads_as_a_delete(client: FlaskClient) -> None:
    page = client.get(f"/d/1/week/{_SUNDAY}/delete").get_data(as_text=True)
    assert "Redo this week" not in page.split("<main")[1]
    assert 'class="btn danger"' in page


def test_made_cells_name_their_nurse_day_and_meaning(client: FlaskClient) -> None:
    """Redo carries her days off back from these attributes, and a screen reader
    hears the shift's full meaning, not only its code."""
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert re.search(
        r'role="cell"[^>]*data-nurse="RN1"[^>]*data-date="2026-05-31"', body
    )
    assert '<span class="sr-only">' in body


def test_the_week_links_lead_forward_and_back(client: FlaskClient) -> None:
    made = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert f"/d/1/sheet?week={_SUNDAY2}" in made  # on to the week to plan
    assert "Previous week" not in made  # nothing stored before the first week

    next_one = client.get("/d/1/sheet").get_data(as_text=True)
    assert f"/d/1/sheet?week={_SUNDAY}" in next_one
    assert "Next week" not in next_one  # the week being planned is the newest


def test_last_off_answers_can_be_reopened_until_she_is_rostered(
    client: FlaskClient, db: str
) -> None:
    """The refusal tells her to correct a wrong answer, so the answer must be
    reachable — for nurses the tool has never rostered (decision 008)."""
    dept_id = _cold_facility(db)
    _save_team(db, dept_id, ("A. Eiman", Rank.RN), ("C. Saul", Rank.EN))
    path = unit_path(db, "Gobabis")
    client.post(
        f"{path}/sheet/carry-over",
        data={"last_off:A. Eiman": "3", "last_off:C. Saul": "2"},
    )

    body = client.get(f"{path}/sheet").get_data(as_text=True)
    assert "answers=1" in body
    assert 'class="carry-card"' not in body

    reopened = client.get(f"{path}/sheet?answers=1").get_data(as_text=True)
    assert reopened.count('class="carry-card"') == 2
    assert re.search(r'name="last_off:A\. Eiman"\s+value="3"\s+checked', reopened)


def test_a_rostered_nurse_is_never_offered_a_hand_answer(client: FlaskClient) -> None:
    """Everyone on the seeded ward appears in a stored week, so nothing reopens."""
    body = client.get("/d/1/sheet?answers=1").get_data(as_text=True)
    assert 'class="carry-card"' not in body
    assert "answers=1" not in body
