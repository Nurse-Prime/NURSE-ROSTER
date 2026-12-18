"""Tests for the web interface around the register.

These drive the Flask app through its test client against the real (local
Supabase) Postgres database, truncated per test and seeded through the service
with a replayed solve (tests/conftest.py). They cover the pages around the sheet
— the facilities list, facility and department forms, team, saved weeks,
settings, account, auth and the PWA shell — and that bad input (unknown
facility, malformed date) is a clean 404 rather than a stack trace. The sheet
itself is tested in tests/test_sheet.py.
"""

import datetime
import json
import logging
import re
import time
import uuid
from pathlib import Path

import pytest
from flask import Flask, render_template
from flask.testing import FlaskClient
from werkzeug.exceptions import HTTPException

import web
from app import cli, service, store
from app.last_off import LastOff
from engine import (
    DayOffRequest,
    DoublePayHistory,
    InfeasibleResult,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
    SolverTimedOut,
    SolveStats,
)
from tests.conftest import (
    _TEAM,
    OWNER,
    _run,
    facility_path,
    someone_elses_ward,
    unit_path,
)
from web import auth, create_app, i18n, logging_config
from web.db import close_pool
from web.views import (
    ResolvedUnit,
    _last_off_chips,
    _last_off_from_form,
    _off_map,
    _parse_off_entries,
    _week_range,
)

_STATIC = Path(web.__file__).resolve().parent / "static"

_SUNDAY = "2026-05-31"  # matches conftest.TEST_WEEK_START
_SUNDAY2 = "2026-06-07"  # the Sundays after _SUNDAY, for multi-week tests
_SUNDAY3 = "2026-06-14"


def _save_extra_week(db: str, week: str) -> None:
    """Store another week directly — no solve, so multi-week tests stay fast.

    Roster rows are snapshots with no FK to the team (see
    test_removing_a_nurse_leaves_past_rosters_intact in test_roster_store), so
    a minimal one-nurse grid is enough for list/delete flows.
    """
    conn = store.connect(db, owner=OWNER)
    store.save_roster(
        conn,
        1,  # the seeded facility's department id (TRUNCATE ... RESTART IDENTITY)
        RosterOutput(
            week_start=datetime.date.fromisoformat(week),
            grid={"RN1": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"RN1": 55},
            ending_streak={"RN1": 0},
            coverage=[],
            warnings=[],
        ),
    )
    conn.close()


def test_canonical_host_redirect(db: str) -> None:
    """Non-canonical hosts route to the one canonical apex (custom-domain task).

    www → apex is a permanent 301 preserving path + query over https; the apex
    serves normally; the *.onrender.com platform host is never redirected (its
    health check rides on it) but is kept out of search results with noindex.
    """
    app = create_app(db)
    app.config["LOGIN_DISABLED"] = True
    app.config["CANONICAL_HOST"] = "off-on-duty.com"
    client = app.test_client()

    moved = client.get("/login?x=1&y=2", base_url="http://www.off-on-duty.com/")
    assert moved.status_code == 301
    assert moved.headers["Location"] == "https://off-on-duty.com/login?x=1&y=2"

    served = client.get("/", base_url="http://off-on-duty.com/")
    assert served.status_code == 200
    assert "X-Robots-Tag" not in served.headers

    platform = client.get("/", base_url="http://nurse-roster.onrender.com/")
    assert platform.status_code == 200
    assert platform.headers.get("X-Robots-Tag") == "noindex"


def test_healthz_is_public_and_reports_ok(db: str) -> None:
    """The readiness probe must answer WITHOUT a session.

    Built with the login wall ON (LOGIN_DISABLED defaults to False) — the shared
    ``client`` fixture disables the wall, which would hide a missing allowlist
    entry and let a deploy/uptime monitor silently get a 302 to /login instead of
    the JSON. This asserts the endpoint is genuinely exempt.
    """
    resp = create_app(db).test_client().get("/healthz")
    assert resp.status_code == 200  # not a 302 to /login
    assert resp.get_json() == {"status": "ok"}


def test_db_health_is_public_and_reaches_the_database(db: str) -> None:
    """The keep-alive probe (decision 036) answers without a session — the
    scheduled job that calls it has none — after a real database round trip."""
    app = create_app(db)
    resp = app.test_client().get("/healthz/db")
    close_pool(app)
    assert resp.status_code == 200  # not a 302 to /login
    assert resp.get_json() == {"status": "ok"}


def test_db_health_says_unavailable_and_nothing_more(db: str) -> None:
    """A database it cannot reach is a 503 the scheduled job fails on, and the
    body names no host, user or error: the page is public."""
    app = create_app(db)
    client = app.test_client()
    client.get("/healthz/db")  # opens the pool
    close_pool(app)  # an opened pool, once closed, never reopens: every call fails
    resp = client.get("/healthz/db")
    assert resp.status_code == 503
    assert resp.get_json() == {"status": "unavailable"}


def test_login_google_redirects_to_supabase(client: FlaskClient) -> None:
    """Starting Google sign-in 302s to Supabase's authorize endpoint, carrying
    the PKCE challenge and our callback as the return URL."""
    resp = client.get("/login/google")
    assert resp.status_code == 302
    loc = resp.headers["Location"]
    assert "/auth/v1/authorize" in loc
    assert "provider=google" in loc
    assert "code_challenge=" in loc
    assert "code_challenge_method=s256" in loc
    assert "%2Fauth%2Fcallback" in loc  # redirect_to back to our callback path


def test_oauth_routes_are_public(db: str) -> None:
    """With the login wall ON, a signed-out user can still start *and* return
    from Google sign-in — both routes are exempt, and the callback shows a
    friendly page on failure rather than bouncing to the wall or a stack trace."""
    app = create_app(db)  # LOGIN_DISABLED defaults to False → wall on
    c = app.test_client()

    start = c.get("/login/google")
    assert start.status_code == 302
    assert "/auth/v1/authorize" in start.headers["Location"]

    back = c.get("/auth/callback?error=access_denied")
    assert back.status_code == 200  # not a 302 to /login
    # The apostrophe in "didn't" is HTML-escaped in the page, so match up to it.
    assert b"Google sign-in didn" in back.data


def test_auth_callback_signs_in(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid callback exchanges the code for a session and lands the nurse home."""
    fake = auth.AuthSession(
        user_id=uuid.UUID("00000000-0000-0000-0000-0000000000aa"),
        email="nurse@example.com",
        access_token="at",
        refresh_token="rt",
        expires_at=int(time.time()) + 3600,
    )
    monkeypatch.setattr(
        auth.AuthClient, "exchange_code", lambda self, code, verifier: fake
    )
    client.get("/login/google")  # seed the session's PKCE verifier
    resp = client.get("/auth/callback?code=abc123")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")
    with client.session_transaction() as sess:
        assert sess["auth"]["email"] == "nurse@example.com"


def test_auth_callback_rechecks_a_stored_next(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``next`` already sitting in a session (stored before the stricter check
    shipped) is re-validated on the way out, never followed off-site."""
    fake = auth.AuthSession(
        user_id=uuid.UUID("00000000-0000-0000-0000-0000000000aa"),
        email="nurse@example.com",
        access_token="at",
        refresh_token="rt",
        expires_at=int(time.time()) + 3600,
    )
    monkeypatch.setattr(
        auth.AuthClient, "exchange_code", lambda self, code, verifier: fake
    )
    client.get("/login/google")
    with client.session_transaction() as sess:
        # Reassign the top-level key: a nested edit doesn't mark the session
        # modified, so it would silently never be saved.
        sess[auth._OAUTH_KEY] = {**sess[auth._OAUTH_KEY], "next": "/\t/evil.example"}
    resp = client.get("/auth/callback?code=abc123")
    assert resp.status_code == 302
    assert "evil.example" not in resp.headers["Location"]


def test_auth_callback_without_handshake_is_friendly(client: FlaskClient) -> None:
    """A callback with a code but no stored verifier (stale/forged) fails safe."""
    resp = client.get("/auth/callback?code=abc123")
    assert resp.status_code == 200
    # The apostrophe in "didn't" is HTML-escaped in the page, so match up to it.
    assert b"Google sign-in didn" in resp.data


def test_robots_txt(client: FlaskClient) -> None:
    """robots.txt is public, plain-text, shields the private app, points at the map."""
    resp = client.get("/robots.txt")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"
    body = resp.get_data(as_text=True)
    assert "Disallow: /facility/" in body
    assert "/sitemap.xml" in body


def test_sitemap_xml(client: FlaskClient) -> None:
    """sitemap.xml is public, well-formed, and lists the homepage."""
    resp = client.get("/sitemap.xml")
    assert resp.status_code == 200
    assert resp.mimetype == "application/xml"
    body = resp.get_data(as_text=True)
    assert "<urlset" in body
    assert "<loc>" in body


def test_seo_head_tags(client: FlaskClient) -> None:
    """Every page carries the SEO essentials; thin auth pages opt out of indexing."""
    home = client.get("/", base_url="http://off-on-duty.com/")
    body = home.get_data(as_text=True)
    assert '<html lang="en"' in body
    assert '<link rel="canonical" href="http://off-on-duty.com/"' in body
    assert 'property="og:title"' in body
    assert 'property="og:image"' in body

    login = client.get("/login").get_data(as_text=True)
    assert '<meta name="robots" content="noindex, follow"' in login


def test_landing_page_for_logged_out_visitor(db: str) -> None:
    """A logged-out visitor gets the public, indexable landing page at / —
    not a bounce to login. (LOGIN_DISABLED left at its real default here.)"""
    app = create_app(db)
    resp = app.test_client().get("/")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    # The hook (English default) — the headline renders as two .line spans,
    # so assert the two halves rather than the joined sentence.
    assert "The weekend arguments" in body and "end here." in body
    assert "Create your free account" in body  # signup CTA, not a quiz
    assert "application/ld+json" in body  # structured data for search engines
    assert '<meta name="robots" content="index, follow"' in body


def test_home_lists_facilities(client: FlaskClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Aranos" in resp.data


def _home_on(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, today: datetime.date
) -> str:
    """The facility list as it renders on ``today``."""
    monkeypatch.setattr("web.views._today", lambda: today)
    return client.get("/").get_data(as_text=True)


def test_home_card_shows_team_size_and_ready_when_the_coming_week_is_stored(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seeded week starts Sunday 31 May: on the Wednesday before, it is the
    coming week, so the card says the roster is ready (decision 041)."""
    body = _home_on(client, monkeypatch, datetime.date(2026, 5, 27))
    assert "Welcome back." in body
    assert "Team of 7" in body
    assert "status-ready" in body and "Roster ready" in body
    assert "Needs planning" not in body


def test_home_card_needs_planning_once_the_coming_week_is_not_stored(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From Monday 1 June the coming week is 7 June, which nobody has planned."""
    body = _home_on(client, monkeypatch, datetime.date(2026, 6, 1))
    assert "status-needs_planning" in body and "Needs planning" in body
    assert "Roster ready" not in body


def test_home_card_asks_for_a_team_before_planning(client: FlaskClient) -> None:
    """A facility with nobody on it says so, not "needs planning"."""
    _make_departmental(client, "KH", "ICU")
    body = client.get("/").get_data(as_text=True)
    kh_card = body.split(">KH<")[1].split("</li>")[0]
    assert "Team of 0" in kh_card and "Departments: 1" in kh_card
    assert "Add your team" in kh_card


def test_home_cards_speak_afrikaans(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.get("/language/af")
    body = _home_on(client, monkeypatch, datetime.date(2026, 5, 27))
    assert "Welkom terug." in body
    assert "Span van 7" in body and "Rooster gereed" in body


def test_home_without_facilities_keeps_the_empty_state(
    client: FlaskClient,
) -> None:
    """A brand-new account sees no welcome-back, just how to start."""
    client.post("/f/1/delete", data={"confirm_name": "Aranos"})
    body = client.get("/").get_data(as_text=True)
    assert "Welcome back." not in body
    assert "No facilities yet." in body


def test_team_page_lists_the_team(client: FlaskClient) -> None:
    resp = client.get("/d/1/team")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "SRN1" in body and "RN1" in body
    assert "/d/1/team/edit" in body  # the one place to change the team


def test_weeks_page_lists_saved_weeks(client: FlaskClient) -> None:
    resp = client.get("/d/1/weeks")
    assert resp.status_code == 200
    assert f"/d/1/sheet?week={_SUNDAY}" in resp.data.decode()


def test_unknown_facility_is_404(client: FlaskClient) -> None:
    assert client.get("/f/999999").status_code == 404


def test_bad_date_is_404(client: FlaskClient) -> None:
    assert client.get("/d/1/week/not-a-date").status_code == 404


# --- view-time seam facts (what the sheet's warnings re-derive) ------------


def test_week_history_for_reads_the_prior_week(db: str) -> None:
    """The view-time history (spec §1) is the same derivation generation used:
    the H9 seam flag comes from the immediately prior stored week's Saturday
    column, and reads empty — never raises — when there is none.

    Engineering a real chained seam *pair* through this fixture is
    impractical at zero slack (see _TEAM's docstring above), so this tests
    the derivation directly; the seam warning path itself is asserted against
    a real solved grid in tests/test_forced_pairs.py::test_seam_pair_is_warned_by_name.
    """
    conn = store.connect(db, owner=OWNER)
    dept_id = _department_id(conn, "Aranos")
    department = store.load_department(conn, dept_id)
    sunday = datetime.date.fromisoformat(_SUNDAY)

    # No week stored before _SUNDAY (the fixture's only saved week) -> the
    # flag reads empty rather than raising (cold start / a gap).
    assert service.week_history_for(conn, department, sunday).prev_saturday_full == {}

    # _SUNDAY is the immediately-prior week for the following Sunday -> its
    # Saturday column (grid index 6) becomes the seam flag, True entries only.
    prior = store.load_roster(conn, dept_id, sunday)
    expected = {
        name: True for name, sched in prior.grid.items() if sched[6] is ShiftState.FULL
    }
    next_week = sunday + datetime.timedelta(days=7)
    assert service.week_history_for(conn, department, next_week).prev_saturday_full == (
        expected
    )
    assert expected  # sanity: the fixture's team actually produced grid data


def _sunday_week(
    week_start: datetime.date, sundays: dict[str, ShiftState]
) -> RosterOutput:
    """A canned stored week whose Sunday column is chosen exactly.

    Mon–Thu are worked halves and Fri+Sat rest, so the only fact these weeks
    carry is who took Sunday — the input the overdue-rotation cadence reads.
    """
    return RosterOutput(
        week_start=week_start,
        grid={
            name: [state] + [ShiftState.PM] * 4 + [ShiftState.REST] * 2
            for name, state in sundays.items()
        },
        weekly_hours=dict.fromkeys(sundays, 40),
        ending_streak=dict.fromkeys(sundays, 0),
        coverage=[],
        warnings=[],
    )


_CADENCE_TEAM = [Nurse("A", Rank.RN), Nurse("B", Rank.EN), Nurse("C", Rank.EN)]
# A takes every full Sunday; B and C never do.
_CADENCE_SUNDAYS = {
    "A": ShiftState.FULL,
    "B": ShiftState.REST,
    "C": ShiftState.REST,
}


def _seed_cadence_facility(conn: store.Connection, weeks: int) -> int:
    """A second facility with ``weeks`` stored weeks of lopsided Sunday duty.

    Returns its department id. The seeded ``Aranos`` fixture holds exactly one
    week, which is too little history to calibrate a cadence from — these
    tests need several.
    """
    _facility_id, dept_id = store.save_combined_facility(
        conn, OWNER, "Cadence", _CADENCE_TEAM
    )
    first = datetime.date.fromisoformat(_SUNDAY)
    for n in range(weeks):
        store.save_roster(
            conn,
            dept_id,
            _sunday_week(first + datetime.timedelta(days=7 * n), _CADENCE_SUNDAYS),
        )
    return dept_id


def test_week_history_for_reads_the_cadence_facts(db: str) -> None:
    """The view-time overdue-rotation facts (design 2026-09-09-rotation-
    fairness-design.md §3-§4) ride the same history as the seam flag: no
    more derivable from one stored grid than the H9 flag is.

    Tolerant of no history at all (cold start → nothing to calibrate against,
    so no nurse is judged overdue), and calibrated from the team's own
    observed rate once weeks accumulate.
    """
    conn = store.connect(db, owner=OWNER)
    dept_id = _seed_cadence_facility(conn, weeks=0)
    department = store.load_department(conn, dept_id)
    first = datetime.date.fromisoformat(_SUNDAY)

    cold = service.week_history_for(conn, department, first)
    assert cold.weekend_off_cycle_weeks is None
    assert cold.weeks_since_weekend_off == {}

    for n in range(5):
        store.save_roster(
            conn,
            dept_id,
            _sunday_week(first + datetime.timedelta(days=7 * n), _CADENCE_SUNDAYS),
        )
    facts = service.week_history_for(
        conn, department, first + datetime.timedelta(days=35)
    )
    # Five stored weeks; A took every Sunday 7-7.
    assert facts.double_pay_history == {
        "A": DoublePayHistory(hours=55, weeks=5),
        "B": DoublePayHistory(hours=0, weeks=5),
        "C": DoublePayHistory(hours=0, weeks=5),
    }
    conn.close()


# ---------------------------------------------------------------------------
# Team-page rotation summary (brainstormed 2026-09-10 — plain-English
# Sunday/weekend-off fairness lines, a display feature, not a spec warning)
# ---------------------------------------------------------------------------


def test_the_behind_on_double_pay_warning_reaches_the_sheet(
    db: str, client: FlaskClient
) -> None:
    """View-time warnings re-derive the double-pay history (decision 042).

    Five lopsided weeks before the viewed one: A 55h, B and C none, so each
    of B and C sits 18h behind a fair share of 55/15 per week.
    """
    conn = store.connect(db, owner=OWNER)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()

    last = datetime.date.fromisoformat(_SUNDAY) + datetime.timedelta(days=35)
    resp = client.get(f"{unit_path(db, 'Cadence')}/sheet?week={last.isoformat()}")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "B: 18h behind on double-pay hours" in body, body
    assert "C: 18h behind on double-pay hours" in body, body


def test_the_handover_warning_reaches_the_sheet(db: str, client: FlaskClient) -> None:
    """A unit's first week shows each inherited run it continued (decision
    040), re-derived at view time like every other warning. The printed sheet
    is this same page (print CSS hides navigation only), so this covers both.
    """
    conn = store.connect(db, owner=OWNER)
    _facility_id, dept_id = store.save_combined_facility(
        conn, OWNER, "Handover", _CADENCE_TEAM
    )
    first = datetime.date.fromisoformat(_SUNDAY)
    seam = first - datetime.timedelta(days=1)
    store.set_last_off(conn, dept_id, {"B": LastOff(as_of=seam, day=None)})
    rest, work = ShiftState.REST, ShiftState.AM
    store.save_roster(
        conn,
        dept_id,
        _grid_week(
            first,
            {
                "A": [rest, rest, work, work, work, work, work],
                "B": [work, rest, rest, work, work, work, work],
                "C": [rest, rest, work, work, work, work, work],
            },
        ),
    )
    conn.close()

    resp = client.get(f"{unit_path(db, 'Handover')}/sheet?week={_SUNDAY}")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "B: works Sun past the legal 6 days in a row" in body, body
    assert "first day off: Mon" in body


def _grid_week(
    week_start: datetime.date, grid: dict[str, list[ShiftState]]
) -> RosterOutput:
    """A canned stored week with every cell chosen exactly (7 per nurse)."""
    return RosterOutput(
        week_start=week_start,
        grid=grid,
        weekly_hours=dict.fromkeys(grid, 40),
        ending_streak=dict.fromkeys(grid, 0),
        coverage=[],
        warnings=[],
    )


def test_rotation_summary_empty_when_no_weeks_stored(db: str) -> None:
    """Cold start: nothing generated yet, nothing to summarize."""
    conn = store.connect(db, owner=OWNER)
    dept_id = _seed_cadence_facility(conn, weeks=0)
    assert (
        service.rotation_summary_for(conn, store.load_department(conn, dept_id), None)
        == {}
    )
    conn.close()


def test_rotation_summary_shows_raw_counts_when_on_track(db: str) -> None:
    """One stored week isn't enough elapsed time to flag anyone overdue on
    either axis — but the raw counts still show.

    Structural facts only: rendering them into a sentence is web.i18n's job
    (see tests/test_i18n.py), so the strings live and stay correct in both
    languages instead of only English."""
    conn = store.connect(db, owner=OWNER)
    dept_id = _seed_cadence_facility(conn, weeks=1)
    latest = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY))

    summaries = service.rotation_summary_for(
        conn, store.load_department(conn, dept_id), latest
    )

    assert summaries["A"].double_pay_weeks == 1
    assert summaries["A"].double_pay_hours == 11
    assert summaries["A"].double_pay_behind_hours is None
    assert summaries["B"].double_pay_hours == 0
    # One week: B is 3.67h behind, under a full shift, so not flagged.
    assert summaries["B"].double_pay_behind_hours is None
    assert summaries["B"].weekend_count == 0
    assert summaries["B"].weekend_overdue_weeks is None
    conn.close()


_W = ShiftState.PM  # a worked day, standing in for any working shift
_R = ShiftState.REST  # an engine-chosen rest day


def _weekend_grid(sun_mon_off: bool, fri_sat_off: bool) -> list[ShiftState]:
    """One nurse's week: Tue-Thu always worked; Sun/Mon and Fri/Sat off or
    worked per the flags — the only days S17 completion/tee-up cares about."""
    sun = _R if sun_mon_off else _W
    mon = _R if sun_mon_off else _W
    fri = _R if fri_sat_off else _W
    sat = _R if fri_sat_off else _W
    return [sun, mon, _W, _W, _W, fri, sat]


def test_rotation_summary_flags_weekend_off_overdue_not_teed_up(db: str) -> None:
    """A completes a weekend-off block every single seam across 5 weeks
    (avg 1/week -> 3-week cadence for 3 floor nurses); B never rests a
    weekend day at all, including the latest week, so she's overdue and not
    mid-block."""
    conn = store.connect(db, owner=OWNER)
    first = datetime.date.fromisoformat(_SUNDAY)
    _facility_id, dept_id = store.save_combined_facility(
        conn, OWNER, "WeekendOverdue", _CADENCE_TEAM
    )
    for n in range(5):
        store.save_roster(
            conn,
            dept_id,
            _grid_week(
                first + datetime.timedelta(days=7 * n),
                {
                    "A": _weekend_grid(sun_mon_off=True, fri_sat_off=True),
                    "B": _weekend_grid(sun_mon_off=False, fri_sat_off=False),
                    "C": _weekend_grid(sun_mon_off=False, fri_sat_off=False),
                },
            ),
        )
    latest = store.load_roster(conn, dept_id, first + datetime.timedelta(days=28))

    summaries = service.rotation_summary_for(
        conn, store.load_department(conn, dept_id), latest
    )

    assert summaries["B"].weekend_overdue_weeks == 5
    assert summaries["B"].weekend_cycle_weeks == 3
    assert summaries["B"].weekend_teed_up is False
    conn.close()


def test_rotation_summary_names_the_open_block_when_teed_up(db: str) -> None:
    """B never rests a weekend day for 4 weeks, then rests Fri+Sat in the
    latest week — overdue, but mid-block, so the wording names the open
    block instead of just the gap."""
    conn = store.connect(db, owner=OWNER)
    first = datetime.date.fromisoformat(_SUNDAY)
    _facility_id, dept_id = store.save_combined_facility(
        conn, OWNER, "WeekendTeedUp", _CADENCE_TEAM
    )
    for n in range(4):
        store.save_roster(
            conn,
            dept_id,
            _grid_week(
                first + datetime.timedelta(days=7 * n),
                {
                    "A": _weekend_grid(sun_mon_off=True, fri_sat_off=True),
                    "B": _weekend_grid(sun_mon_off=False, fri_sat_off=False),
                    "C": _weekend_grid(sun_mon_off=False, fri_sat_off=False),
                },
            ),
        )
    store.save_roster(
        conn,
        dept_id,
        _grid_week(
            first + datetime.timedelta(days=28),
            {
                "A": _weekend_grid(sun_mon_off=True, fri_sat_off=True),
                "B": _weekend_grid(sun_mon_off=False, fri_sat_off=True),
                "C": _weekend_grid(sun_mon_off=False, fri_sat_off=False),
            },
        ),
    )
    latest = store.load_roster(conn, dept_id, first + datetime.timedelta(days=28))

    summaries = service.rotation_summary_for(
        conn, store.load_department(conn, dept_id), latest
    )

    assert summaries["B"].weekend_teed_up is True
    assert summaries["B"].weekend_overdue_weeks is not None
    conn.close()


def test_rotation_summary_excludes_the_srn(db: str) -> None:
    """The SRN's schedule is fixed (4-7, off weekends) and outside S16/S17 —
    she never appears in the rotation summary."""
    conn = store.connect(db, owner=OWNER)
    team = _CADENCE_TEAM + [Nurse("Chief", Rank.SRN)]
    dept_id = _seed_cadence_facility_with_team(conn, weeks=1, team=team)
    latest = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY))

    summaries = service.rotation_summary_for(
        conn, store.load_department(conn, dept_id), latest
    )

    assert "Chief" not in summaries
    conn.close()


def test_rotation_summary_flags_a_nurse_behind_on_double_pay(db: str) -> None:
    """Six weeks with A on every Sunday 7-7: B and C each sit 22h behind a fair
    share of 66/18 hours per week (decision 042)."""
    conn = store.connect(db, owner=OWNER)
    dept_id = _seed_cadence_facility(conn, weeks=6)
    last = datetime.date.fromisoformat(_SUNDAY) + datetime.timedelta(days=35)
    latest = store.load_roster(conn, dept_id, last)

    summaries = service.rotation_summary_for(
        conn, store.load_department(conn, dept_id), latest
    )

    assert summaries["A"].double_pay_hours == 66
    assert summaries["A"].double_pay_behind_hours is None
    assert summaries["B"].double_pay_behind_hours == 22
    conn.close()


def test_team_page_shows_double_pay_hours(db: str, client: FlaskClient) -> None:
    conn = store.connect(db, owner=OWNER)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()

    resp = client.get(f"{unit_path(db, 'Cadence')}/team")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sunday and public-holiday hours (6 weeks on the team): 66h" in body, body
    assert "22h behind this team&#39;s fair share" in body, body


def test_team_page_shows_rotation_summary_in_afrikaans(
    db: str, client: FlaskClient
) -> None:
    """The rotation summary is a display feature like any other page text —
    switching to Afrikaans must translate it too, not just the page chrome
    around it (the 2026-09-10 feature shipped this English-only; see
    tests/test_i18n.py for the rendering unit tests this gap prompted)."""
    conn = store.connect(db, owner=OWNER)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()
    client.set_cookie("lang", "af")

    resp = client.get(f"{unit_path(db, 'Cadence')}/team")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sunday and public-holiday hours" not in body, body
    assert "behind this team's fair share" not in body, body
    assert "22" in body and "66" in body, body


def test_team_page_has_no_rotation_summary_before_any_week_is_generated(
    db: str, client: FlaskClient
) -> None:
    """Cold start: a team with no stored weeks yet renders cleanly, with
    nothing to summarize — no crash, no fabricated badge."""
    conn = store.connect(db, owner=OWNER)
    store.save_combined_facility(conn, OWNER, "NoWeeksYet", _CADENCE_TEAM)
    conn.close()

    resp = client.get(f"{unit_path(db, 'NoWeeksYet')}/team")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sunday shifts" not in body


def _seed_cadence_facility_with_team(
    conn: store.Connection, weeks: int, team: list[Nurse]
) -> int:
    """Like ``_seed_cadence_facility`` but for a caller-supplied team."""
    _facility_id, dept_id = store.save_combined_facility(conn, OWNER, "Team", team)
    first = datetime.date.fromisoformat(_SUNDAY)
    for n in range(weeks):
        store.save_roster(
            conn,
            dept_id,
            _sunday_week(first + datetime.timedelta(days=7 * n), _CADENCE_SUNDAYS),
        )
    return dept_id


# --- W2b: parsing the "who's off" grid into engine pins -------------------
# Unit tests of the parsing logic — deterministic and solve-free. The
# POST -> generate -> persist path is covered in tests/test_sheet.py, and the
# engine's own tests prove a D(r)/leave pin is honoured (H2).


def test_parse_off_entries_maps_requested_and_leave() -> None:
    requests, leave = _parse_off_entries(
        ["RN1|2026-06-07|requested", "EN2|2026-06-09|leave:sick"]
    )
    assert requests == [DayOffRequest(nurse_name="RN1", date=datetime.date(2026, 6, 7))]
    assert len(leave) == 1
    entry = leave[0]
    assert entry.nurse_name == "EN2"
    assert entry.start == entry.end == datetime.date(2026, 6, 9)
    assert entry.leave_type == LeaveType.SICK


def test_parse_off_entries_rejects_malformed_input() -> None:
    # Values come from the page's own grid, so a malformed one is tampering — a
    # clean 400 (HTTPException), never a crash.
    with pytest.raises(HTTPException):
        _parse_off_entries(["not-a-valid-entry"])


def test_off_entry_helpers_handle_pipe_in_nurse_name() -> None:
    values = ["Sr. A|B|2026-06-07|requested", "Sr. A|B|2026-06-09|leave:sick"]
    requests, leave = _parse_off_entries(values)
    assert requests == [
        DayOffRequest(nurse_name="Sr. A|B", date=datetime.date(2026, 6, 7))
    ]
    assert len(leave) == 1
    assert leave[0].nurse_name == "Sr. A|B"
    assert leave[0].leave_type == LeaveType.SICK

    rehydrated = _off_map(values)
    assert rehydrated == {
        "Sr. A|B|2026-06-07": ("requested", ""),
        "Sr. A|B|2026-06-09": ("leave", "sick"),
    }

    app = create_app("postgresql://nobody@127.0.0.1:1/none", verify_database=False)
    app.config["LOGIN_DISABLED"] = True
    unit = ResolvedUnit(
        department=store.StoredDepartment(
            id=1,
            facility_id=1,
            name="Ward",
            members=[store.StoredNurse(1, "Sr. A|B", Rank.RN, True, True)],
        ),
        parent=store.StoredFacility(
            id=1, owner_id=OWNER, name="Clinic", kind=store.FACILITY_KIND_COMBINED
        ),
    )
    with app.test_request_context("/d/1/sheet"):
        app.preprocess_request()
        rendered = render_template(
            "sheet.html",
            facility=unit,
            state="team",
            ranks=tuple(Rank),
            bands=[("RN", ["Sr. A|B"])],
            days=[("Sun", 7, "2026-06-07")],
            holiday_days=frozenset(),
            week=datetime.date(2026, 6, 7),
            week_end=datetime.date(2026, 6, 13),
            blank_lines=1,
            add_lines=1,
            floor=3,
            bar_message="",
            more_needed=False,
            before_first_roster=True,
            planning_heading="Plan",
            change_answers=False,
            asked=[],
            carry_warning=None,
            prev_week=None,
            next_week=None,
            error=None,
            entered=[],
            off_map=rehydrated,
            already_exists=False,
            failing_day_text=None,
            show_short_staffed_hint=False,
            show_monthly_nudge=False,
            cells_for=None,
            hours_for=None,
            warnings=[],
            leave_key=[],
        )
    assert 'value="Sr. A|B|2026-06-07|requested"' in rendered
    assert 'value="Sr. A|B|2026-06-09|leave:sick"' in rendered


# --- W3: creating a facility ------------------------------------------------


def test_create_facility_redirects_and_lists_it(client: FlaskClient) -> None:
    resp = client.post("/facility/new", data={"name": "Outapi"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"{unit_path(client, 'Outapi')}/sheet")
    # A new clinic opens on its register — the one screen where the work starts.
    page = client.get(f"{facility_path(client, 'Outapi')}", follow_redirects=True)
    assert page.status_code == 200
    assert "Off Duty Register" in page.get_data(as_text=True)
    assert "No nurses yet" in client.get(
        f"{unit_path(client, 'Outapi')}/team"
    ).get_data(as_text=True)
    assert b"Outapi" in client.get("/").data


def test_new_facility_page_offers_directory_suggestions(client: FlaskClient) -> None:
    # Batch D: the name field is backed by a datalist of real MoHSS facilities,
    # so the nurse can pick hers instead of typing it blind. Free text still
    # works — the list only suggests.
    body = client.get("/facility/new").get_data(as_text=True)
    assert 'list="facility-directory"' in body
    assert '<datalist id="facility-directory">' in body
    assert "Aranos Health Centre" in body


def test_create_facility_duplicate_name_is_friendly(client: FlaskClient) -> None:
    # "Aranos" already exists (the fixture) — a plain message, no 500/stack trace.
    resp = client.post("/facility/new", data={"name": "Aranos"})
    assert resp.status_code == 200
    assert b"already exists" in resp.data


def test_create_facility_blank_name_is_rejected(client: FlaskClient) -> None:
    resp = client.post("/facility/new", data={"name": "  "})
    assert resp.status_code == 200
    assert b"enter a facility name" in resp.data.lower()


# --- Phase 2: combined vs departmental facility type -------------------------


def test_new_facility_form_offers_the_type_choice(client: FlaskClient) -> None:
    """The new-facility form lets the user pick combined vs departmental."""
    body = client.get("/facility/new").get_data(as_text=True)
    assert 'name="kind"' in body
    assert 'value="combined"' in body
    assert 'value="departmental"' in body


def test_create_combined_facility_lands_on_its_register(
    client: FlaskClient,
) -> None:
    """Combined → the roster unit's own register; departmental → the departments
    landing. The distinction is what's tested."""
    resp = client.post(
        "/facility/new",
        data={"name": "Outapi", "kind": "combined"},
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"{unit_path(client, 'Outapi')}/sheet")
    page = client.get(
        f"{facility_path(client, 'Outapi')}", follow_redirects=True
    ).get_data(as_text=True)
    assert (
        f"{facility_path(client, 'Outapi')}/departments/new" not in page
    )  # not the landing
    assert "Off Duty Register" in page  # the roster unit's own screen


def test_create_departmental_facility_lands_on_departments_landing(
    client: FlaskClient, conn: store.Connection
) -> None:
    """A departmental facility is created empty and lands on its departments list."""
    resp = client.post(
        "/facility/new", data={"name": "KatuturaH", "kind": "departmental"}
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "KatuturaH")
    assert fac.kind == "departmental"
    landing = client.get(f"{facility_path(client, 'KatuturaH')}").get_data(as_text=True)
    assert (
        f"{facility_path(client, 'KatuturaH')}/departments/new" in landing
    )  # the add-department link


def test_add_department_form_renders(client: FlaskClient) -> None:
    """The add-department form (GET) renders its name field."""
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    body = client.get(f"{facility_path(client, 'KH')}/departments/new").get_data(
        as_text=True
    )
    assert (
        f"{facility_path(client, 'KH')}/departments/new" in body
    )  # the form posts to itself
    assert 'name="name"' in body


def test_add_department_creates_it_and_shows_it_on_the_landing(
    client: FlaskClient, conn: store.Connection
) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    resp = client.post(
        f"{facility_path(client, 'KH')}/departments/new",
        data={"name": "ICU"},
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["ICU"]
    assert "ICU" in client.get(f"{facility_path(client, 'KH')}").get_data(as_text=True)


def test_add_department_blank_name_is_rejected(client: FlaskClient) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    resp = client.post(
        f"{facility_path(client, 'KH')}/departments/new",
        data={"name": "  "},
    )
    assert resp.status_code == 200
    assert b"enter a department name" in resp.data.lower()


def test_add_department_on_a_combined_facility_is_404(client: FlaskClient) -> None:
    """A combined facility *is* its single department — nothing to add to."""
    assert client.get("/f/1/departments/new").status_code == 404
    assert (
        client.post(
            "/f/1/departments/new",
            data={"name": "ICU"},
        ).status_code
        == 404
    )


def test_departments_landing_lists_several_departments(client: FlaskClient) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    for dept in ("ICU", "Maternity"):
        client.post(
            f"{facility_path(client, 'KH')}/departments/new",
            data={"name": dept},
        )
    landing = client.get(f"{facility_path(client, 'KH')}").get_data(as_text=True)
    assert "ICU" in landing and "Maternity" in landing


# --- Phase 3: departments section + nested per-department URLs ----------------


def _make_departmental(client: FlaskClient, facility: str, *departments: str) -> None:
    """Create a departmental facility and add the named wards."""
    client.post("/facility/new", data={"name": facility, "kind": "departmental"})
    for dept in departments:
        client.post(
            f"{facility_path(client, facility)}/departments/new",
            data={"name": dept},
        )


def _post_team(client: FlaskClient, base: str, team: list[tuple[str, str]]) -> None:
    """Enter a whole team through the register's one submit (name + rank lines)."""
    data: dict[str, str] = {}
    for i, (name, rank) in enumerate(team):
        data[f"name-{i}"] = name
        data[f"rank-{i}"] = rank
    assert client.post(base + "/sheet", data=data).status_code == 302


def _answer_last_off(client: FlaskClient, base: str, names: list[str]) -> None:
    """Answer 'Longer ago' for ``names``, so the register opens (spec §5)."""
    data = {f"last_off:{name}": "longer" for name in names}
    assert client.post(base + "/last-off", data=data).status_code == 302


def _saved_weeks(client: FlaskClient) -> list[str]:
    """The seeded facility's stored weeks, newest first, as ISO dates."""
    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    weeks = store.list_roster_weeks(conn, _department_id(conn, "Aranos"))
    conn.close()
    return [week.isoformat() for week in weeks]


def test_nested_url_resolves_the_named_department_not_the_first(
    client: FlaskClient, conn: store.Connection
) -> None:
    """/facility/<f>/d/<department>/ resolves the *named* ward, not merely the first.

    Guards against Phase 1's stopgap, which resolved every facility to
    ``departments[0]``: seed a nurse into the *second* department and prove the
    nested URL reaches exactly that unit and not its sibling.
    """
    _make_departmental(client, "KH", "ICU", "Maternity")
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    depts = {name: dept_id for dept_id, name in store.list_departments(conn, fac.id)}
    store.add_nurse(conn, depts["Maternity"], Nurse(name="MidwifeM", rank=Rank.RN))

    maternity = client.get(f"{unit_path(client, 'KH', 'Maternity')}/team").get_data(
        as_text=True
    )
    assert "MidwifeM" in maternity  # the nurse we put in Maternity

    icu = client.get(f"{unit_path(client, 'KH', 'ICU')}/team").get_data(as_text=True)
    assert "MidwifeM" not in icu  # ICU is a different, disjoint unit


def test_every_unit_view_nests_for_a_departmental_ward(
    client: FlaskClient, conn: store.Connection
) -> None:
    """The whole per-department surface — not just team — resolves under
    ``/d/<department>/``, and a nested POST writes to that ward and returns nested."""
    _make_departmental(client, "KH", "ICU")
    base = f"{unit_path(client, 'KH', 'ICU')}"
    for path in ("/sheet", "/team", "/weeks", "/settings", "/team/edit"):
        assert client.get(base + path).status_code == 200, path

    resp = client.post(base + "/sheet", data={"name-0": "RN_A", "rank-0": "RN"})
    assert resp.status_code == 302
    # nested redirect — back to this ward's own register
    assert resp.headers["Location"].endswith(f"{unit_path(client, 'KH', 'ICU')}/sheet")

    fac = store.load_facility_by_name(conn, OWNER, "KH")
    dept = store.load_department(conn, store.list_departments(conn, fac.id)[0][0])
    assert [n.name for n in dept.nurses] == ["RN_A"]  # written into ICU


def test_departments_landing_links_each_ward_to_its_nested_register(
    client: FlaskClient,
) -> None:
    """Each ward on the landing is a link straight into its own register."""
    _make_departmental(client, "KH", "ICU", "Maternity")
    landing = client.get(f"{facility_path(client, 'KH')}").get_data(as_text=True)
    assert f"{unit_path(client, 'KH', 'ICU')}/sheet" in landing
    assert f"{unit_path(client, 'KH', 'Maternity')}/sheet" in landing


def test_a_departmental_ward_can_be_rostered_end_to_end(
    client: FlaskClient,
) -> None:
    """The headline Phase 3 behaviour: a departmental ward generates, shows, and
    deletes a week entirely through its nested URLs."""
    _make_departmental(client, "KH", "ICU")
    base = f"{unit_path(client, 'KH', 'ICU')}"
    _post_team(client, base, _TEAM)

    gen = client.post(base + "/sheet/generate", data={"week": _SUNDAY})
    assert gen.status_code == 302
    assert gen.headers["Location"].endswith(f"{base}/sheet?week={_SUNDAY}")

    shown = client.get(f"{base}/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert "cell-full" in shown  # the nested register shows the generated week

    deleted = client.post(f"{base}/week/{_SUNDAY}/delete")
    assert deleted.status_code == 302
    shown = client.get(f"{base}/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert "cell-full" not in shown  # gone


def test_nested_pages_emit_nested_links_never_broken_flat_ones(
    client: FlaskClient,
) -> None:
    """Links rendered on a nested ward page carry the ``/d/<department>/`` prefix.

    Before the ``url_kwargs`` switch, a ward page built links from the department's
    *own* name (``/facility/ICU/team``) — a facility named "ICU" that does not
    exist. Prove every emitted unit link is the real nested one instead.
    """
    _make_departmental(client, "KH", "ICU")
    _post_team(client, f"{unit_path(client, 'KH', 'ICU')}", [("RN1", "RN")])
    _answer_last_off(client, unit_path(client, "KH", "ICU"), ["RN1"])

    sheet = client.get(f"{unit_path(client, 'KH', 'ICU')}/sheet").get_data(as_text=True)
    # The register's always-present links carry the nested prefix.
    assert f"{unit_path(client, 'KH', 'ICU')}/team" in sheet
    assert f"{unit_path(client, 'KH', 'ICU')}/weeks" in sheet
    assert f"{unit_path(client, 'KH', 'ICU')}/menu" in sheet
    assert "/facility/" not in sheet  # never a name-keyed link, broken or not

    team = client.get(f"{unit_path(client, 'KH', 'ICU')}/team").get_data(as_text=True)
    assert f"{unit_path(client, 'KH', 'ICU')}/team/edit" in team
    assert "/facility/" not in team


def test_combined_facility_links_stay_flat(client: FlaskClient) -> None:
    """The combined path is untouched: its pages still link with flat URLs."""
    sheet = client.get("/d/1/sheet").get_data(as_text=True)
    assert "/d/1/team" in sheet
    assert "/d/1/d/" not in sheet  # combined never nests


def test_deleting_a_combined_facility_uses_the_facility_id_not_the_department_id(
    client: FlaskClient, conn: store.Connection
) -> None:
    """A combined facility deletes by its *own* id, never its department's.

    A departmental facility with two wards pushes the department id sequence ahead
    of the facility id sequence, so the combined facility created next has
    ``facility.id != its sole department.id`` — the exact divergence that hid the
    Phase-1 bug (delete keyed on the department id) behind aligned single-facility
    ids. Prove the right building is deleted and the neighbour is untouched.
    """
    _make_departmental(client, "KH", "ICU", "Maternity")
    client.post(
        "/facility/new",
        data={"name": "Clinic", "kind": "combined"},
    )
    clinic = store.load_facility_by_name(conn, OWNER, "Clinic")
    sole_dept_id = store.list_departments(conn, clinic.id)[0][0]
    assert clinic.id != sole_dept_id  # the ids genuinely diverge here

    resp = client.post(
        f"{facility_path(client, 'Clinic')}/delete", data={"confirm_name": "Clinic"}
    )
    assert resp.status_code == 302
    with pytest.raises(KeyError):
        store.load_facility_by_name(conn, OWNER, "Clinic")  # gone
    store.load_facility_by_name(conn, OWNER, "KH")  # neighbour untouched (no raise)


def test_deleting_a_department_removes_only_that_ward(
    client: FlaskClient, conn: store.Connection
) -> None:
    """Deleting one ward leaves the facility and its other wards intact."""
    _make_departmental(client, "KH", "ICU", "Maternity")
    resp = client.post(
        f"{unit_path(client, 'KH', 'ICU')}/delete", data={"confirm_name": "ICU"}
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["Maternity"]


def test_department_delete_requires_the_typed_name(
    client: FlaskClient, conn: store.Connection
) -> None:
    """A confirmation that doesn't match the department name deletes nothing."""
    _make_departmental(client, "KH", "ICU")
    resp = client.post(
        f"{unit_path(client, 'KH', 'ICU')}/delete", data={"confirm_name": "nope"}
    )
    assert resp.status_code == 200  # re-shown with an error
    assert "match" in resp.get_data(as_text=True).lower()
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["ICU"]  # kept


def test_department_delete_confirm_page_renders(client: FlaskClient) -> None:
    """GET shows the ward's confirm page: names it, warns, asks it be typed back."""
    _make_departmental(client, "KH", "ICU")
    body = client.get(f"{unit_path(client, 'KH', 'ICU')}/delete").get_data(as_text=True)
    assert "cannot be undone" in body.lower()
    assert 'name="confirm_name"' in body
    assert "ICU" in body


def test_department_delete_is_404_on_a_combined_facility(client: FlaskClient) -> None:
    """A combined facility has no departments to delete individually."""
    assert client.get("/d/1/delete").status_code == 404


def test_ward_settings_offers_department_delete_and_landing_offers_facility_delete(
    client: FlaskClient,
) -> None:
    """The danger zone matches the level: a ward deletes itself; the building is
    deleted from the departments landing; a combined facility deletes itself."""
    _make_departmental(client, "KH", "ICU")

    ward_settings = client.get(f"{unit_path(client, 'KH', 'ICU')}/settings").get_data(
        as_text=True
    )
    assert (
        f'href="{unit_path(client, 'KH', 'ICU')}/delete"' in ward_settings
    )  # delete this ward
    assert (
        f'href="{facility_path(client, 'KH')}/delete"' not in ward_settings
    )  # not the whole building

    landing = client.get(f"{facility_path(client, 'KH')}").get_data(as_text=True)
    assert (
        f'href="{facility_path(client, 'KH')}/delete"' in landing
    )  # building delete lives here

    combined = client.get("/d/1/settings").get_data(as_text=True)
    assert 'href="/f/1/delete"' in combined  # unchanged for combined


def test_settings_legal_limits_say_set_by_law(client: FlaskClient) -> None:
    """The legal limits name the law, not "most hours" (critique P3): the
    facts list says hours and days in a row are set by law."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    assert "<dd>Set by law</dd>" in body
    assert "most hours" not in body


# --- Phase 4: unit header — facility/department breadcrumb ---------------------

# Every roster-unit page (the register, team and its editor, weeks, settings)
# identifies its unit through one shared header partial. The ``unit-crumb``
# class is that partial's stable hook: present exactly when the unit is a ward
# of a departmental facility, never for a combined one.
_UNIT_PAGES = ("/sheet", "/team", "/weeks", "/settings", "/team/edit")


def test_departmental_pages_carry_a_facility_breadcrumb(client: FlaskClient) -> None:
    """Every ward page names both levels — 'KH / ICU' — with the facility name
    linking back up to the departments landing (spec: header consistency)."""
    _make_departmental(client, "KH", "ICU")
    _post_team(client, f"{unit_path(client, 'KH', 'ICU')}", [("RN1", "RN")])
    last_off = client.get(f"{unit_path(client, 'KH', 'ICU')}/last-off")
    assert 'class="unit-crumb"' in last_off.get_data(as_text=True)
    _answer_last_off(client, unit_path(client, "KH", "ICU"), ["RN1"])
    for path in _UNIT_PAGES:
        body = client.get(f"{unit_path(client, 'KH', 'ICU')}{path}").get_data(
            as_text=True
        )
        assert 'class="unit-crumb"' in body, path
        assert (
            f'href="{facility_path(client, 'KH')}"' in body
        ), path  # facility → departments landing
        assert "ICU" in body, path


def test_combined_pages_keep_the_bare_facility_name(client: FlaskClient) -> None:
    """A combined facility keeps today's look: plain name, no breadcrumb."""
    for path in _UNIT_PAGES:
        body = client.get(f"/d/1{path}").get_data(as_text=True)
        assert "unit-crumb" not in body, path
        assert "Aranos" in body, path


def test_roster_sheet_names_both_facility_and_department(client: FlaskClient) -> None:
    """The stored week on the register — the sheet handed to the matron — is
    unambiguous: it carries the facility *and* the ward, in the page and in the
    tab title."""
    _make_departmental(client, "KH", "ICU")
    base = f"{unit_path(client, 'KH', 'ICU')}"
    _post_team(client, base, _TEAM)
    gen = client.post(base + "/sheet/generate", data={"week": _SUNDAY})
    assert gen.status_code == 302

    body = client.get(f"{base}/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert 'class="unit-crumb"' in body
    assert (
        f'href="{facility_path(client, 'KH')}"' in body
    )  # printed page still links back up
    title = re.search(r"<title>(.*?)</title>", body, re.S)
    assert title is not None
    assert "KH" in title.group(1) and "ICU" in title.group(1)  # tab disambiguates


def test_forms_offer_an_exit(client: FlaskClient) -> None:
    # User Control: every form has an obvious way out, not just a submit button.
    for path in (
        "/facility/new",
        "/d/1/team/edit",
        "/d/1/settings",
    ):
        body = client.get(path).get_data(as_text=True)
        assert (
            "Cancel" in body
            or "Done" in body
            or "back-link" in body
            or "unit-up" in body
        ), f"no exit on {path}"


def test_initial_sheet_explains_bulk_entry_and_confirms_saved_members(
    dsn: str,
) -> None:
    assert _run(dsn, "add-facility", "Fresh") == 0
    client = _client_for(dsn)
    instructions = client.get(f"{unit_path(dsn, 'Fresh')}/sheet").get_data(as_text=True)
    assert "Who works on your ward?" in instructions
    assert "A new line opens as you type." in instructions
    assert 'class="sheet-grid' in instructions
    assert "Full name, e.g. N. Shikongo…" in instructions

    resp = client.post(
        f"{unit_path(dsn, 'Fresh')}/sheet",
        data={
            "name-0": "Another RN",
            "rank-0": "RN",
            "name-1": "",
            "rank-1": "",
        },
        follow_redirects=True,
    )
    body = resp.get_data(as_text=True)

    assert "Team saved — 1 on the register." in body
    assert "Edit team" in body


def test_empty_initial_team_submit_explains_what_to_enter(dsn: str) -> None:
    assert _run(dsn, "add-facility", "Fresh") == 0
    client = _client_for(dsn)
    resp = client.post(
        f"{unit_path(dsn, 'Fresh')}/sheet",
        data={"name-0": "", "rank-0": ""},
    )

    assert resp.status_code == 200
    # The apostrophe is HTML-escaped in the page, so match around it.
    body = resp.get_data(as_text=True)
    assert "Enter at least one team member" in body
    assert "s name and rank before saving" in body


def test_bulk_team_editor_reviews_and_saves_changes_without_erasing_history(
    client: FlaskClient,
) -> None:
    base = "/d/1/team/edit"
    data = {
        "phase": "review",
        "edit-original-0": "SRN1",
        "edit-name-0": "SRN1",
        "edit-rank-0": "SRN",
        "edit-midwife-0": "on",
        "edit-original-1": "RN1",
        "edit-name-1": "RN1 Renamed",
        "edit-rank-1": "RN",
        "edit-midwife-1": "on",
        "edit-original-2": "RN2",
        "edit-name-2": "RN2",
        "edit-rank-2": "RN",
        "edit-midwife-2": "on",
        "edit-original-3": "EN1",
        "edit-name-3": "EN1",
        "edit-rank-3": "EN",
        "edit-midwife-3": "on",
        "edit-remove-3": "on",
        "edit-original-4": "EN2",
        "edit-name-4": "EN2",
        "edit-rank-4": "EN",
        "edit-midwife-4": "on",
        "edit-original-5": "EN3",
        "edit-name-5": "EN3",
        "edit-rank-5": "EN",
        "edit-midwife-5": "on",
        "edit-original-6": "EN4",
        "edit-name-6": "EN4",
        "edit-rank-6": "EN",
        "edit-midwife-6": "on",
        "edit-name-7": "Late RN",
        "edit-rank-7": "RN",
        "edit-midwife-7": "on",
    }

    review = client.post(base, data=data)
    review_body = review.get_data(as_text=True)
    assert review.status_code == 200
    # The template writes the arrow as an HTML entity.
    assert "RN1 &rarr; RN1 Renamed" in review_body
    assert "EN1" in review_body
    assert "Late RN" in review_body

    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    department_id = _department_id(conn, "Aranos")
    before_names = {n.name for n in store.load_department(conn, department_id).nurses}
    conn.close()
    assert "RN1" in before_names
    assert "RN1 Renamed" not in before_names

    data["phase"] = "save"
    saved = client.post(base, data=data, follow_redirects=True)
    saved_body = saved.get_data(as_text=True)
    assert saved.status_code == 200
    assert "Team updated: 1 added, 1 changed, 1 removed." in saved_body
    # The joiner is asked her last day off before the register opens; the
    # renamed nurse keeps her derived history and is never asked.
    assert 'name="last_off:Late RN"' in saved_body
    assert "last_off:RN1 Renamed" not in saved_body
    _answer_last_off(client, "/d/1", ["Late RN"])
    sheet = client.get("/d/1/sheet").get_data(as_text=True)
    assert "RN1 Renamed" in sheet
    assert "Late RN" in sheet
    assert "EN1" not in sheet

    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    department_id = _department_id(conn, "Aranos")
    current_names = {n.name for n in store.load_department(conn, department_id).nurses}
    historical_names = set(
        store.load_roster(
            conn, department_id, datetime.date.fromisoformat(_SUNDAY)
        ).grid
    )
    conn.close()
    assert "RN1 Renamed" in current_names
    assert "EN1" not in current_names
    assert "RN1 Renamed" in historical_names
    assert "EN1" in historical_names


def test_bulk_team_editor_rejects_duplicate_names_without_saving(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/d/1/team/edit",
        data={
            "phase": "review",
            "edit-original-0": "SRN1",
            "edit-name-0": "RN1",
            "edit-rank-0": "SRN",
            "edit-midwife-0": "on",
        },
    )
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Each team member must have a different name" in body
    assert 'value="RN1"' in body


def test_bulk_team_editor_can_replace_a_nurse_with_a_namesake_in_one_save(
    client: FlaskClient,
) -> None:
    """Removing EN1 and adding a new EN1 in the same save yields a distinct
    nurse (decision 020): the stored week stays the old EN1's, and the new
    one is asked her carry-over like any newcomer."""
    data = {"phase": "save"}
    for i, (name, rank) in enumerate(_TEAM):
        data[f"edit-original-{i}"] = name
        data[f"edit-name-{i}"] = name
        data[f"edit-rank-{i}"] = rank
        data[f"edit-midwife-{i}"] = "on"
    data["edit-remove-3"] = "on"  # EN1
    data["edit-name-7"] = "EN1"
    data["edit-rank-7"] = "EN"

    saved = client.post("/d/1/team/edit", data=data, follow_redirects=True)
    assert saved.status_code == 200
    assert "Team updated: 1 added, 0 changed, 1 removed." in saved.get_data(
        as_text=True
    )

    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    members = [m for m in store.load_department(conn, 1).members if m.name == "EN1"]
    stored = store.load_roster(conn, 1, datetime.date.fromisoformat(_SUNDAY))
    rostered = store.names_ever_rostered(conn, 1)
    conn.close()
    assert [m.active for m in members] == [False, True]
    assert stored.nurse_ids["EN1"] == members[0].id  # the week is the old EN1's
    assert "EN1" not in rostered  # the new EN1 has no history of her own


# --- the team page ---------------------------------------------------------


def test_team_list_shows_no_gendered_title(client: FlaskClient) -> None:
    # "Midwife" is a female title (a male is an accoucheur), and we don't collect
    # gender yet — so the team list shows no gendered marker at all. The flag is
    # captured neutrally in the team editor only.
    body = client.get("/d/1/team").get_data(as_text=True)
    assert "Midwife" not in body
    assert "🤱" not in body
    # The neutral data-entry wording still lives on the editor.
    edit = client.get("/d/1/team/edit").get_data(as_text=True)
    assert "Practises midwifery" in edit


# --- where a facility opens -------------------------------------------------


def test_a_brand_new_facility_goes_straight_to_the_register(dsn: str) -> None:
    """Replaces test_hub_shows_onboarding_guide_when_no_roster_yet: the
    three-step checklist it asserted was retired by the 2026-08-20 rebuild —
    "three walls before value" is exactly what the register removes. What is
    still worth guarding is that a brand-new facility lands somewhere she can
    work, not on an empty hub."""
    assert _run(dsn, "add-facility", "Fresh") == 0
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    resp = app.test_client().get(f"{facility_path(dsn, 'Fresh')}")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"{unit_path(dsn, 'Fresh')}/sheet")


# --- W4: PWA (installable to a phone home screen) -------------------------


@pytest.fixture
def bare_client(dsn: str) -> FlaskClient:
    """A client with no seeded data — the PWA assets depend on no facility."""
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    return app.test_client()


def test_design_mockups_are_not_served(bare_client: FlaskClient) -> None:
    """The June mockups carried real staff names and sat under the public
    /static/ tree; they were removed 2026-09-30 and must stay unreachable."""
    assert bare_client.get("/static/mockups/result.html").status_code == 404


def test_manifest_served_at_root_with_correct_type(bare_client: FlaskClient) -> None:
    resp = bare_client.get("/manifest.webmanifest")
    assert resp.status_code == 200
    assert resp.mimetype == "application/manifest+json"
    data = json.loads(resp.get_data())
    assert data["name"]
    assert data["start_url"] == "/"
    assert data["display"] == "standalone"
    assert data["icons"]  # at least one icon declared


def test_service_worker_served_at_root_scope(bare_client: FlaskClient) -> None:
    # The worker must be reachable at "/sw.js" (not under /static/) so its scope
    # covers the whole app; a fetch handler is what makes the app installable.
    resp = bare_client.get("/sw.js")
    assert resp.status_code == 200
    assert resp.mimetype == "text/javascript"
    body = resp.get_data(as_text=True)
    assert "addEventListener" in body
    assert "fetch" in body


def test_service_worker_is_served_no_cache(bare_client: FlaskClient) -> None:
    # A pinned (cached) worker would stop shell updates reaching the browser.
    resp = bare_client.get("/sw.js")
    assert resp.status_code == 200
    assert "no-cache" in resp.headers.get("Cache-Control", "")


def test_offline_page_renders(bare_client: FlaskClient) -> None:
    resp = bare_client.get("/offline")
    assert resp.status_code == 200
    assert "offline" in resp.get_data(as_text=True).lower()


def test_pages_wire_pwa_in_head(bare_client: FlaskClient) -> None:
    body = bare_client.get("/").get_data(as_text=True)
    assert '<link rel="manifest" href="/manifest.webmanifest"' in body
    assert 'name="theme-color"' in body
    assert "apple-touch-icon" in body
    # The service worker is registered from every page (base template).
    assert "serviceWorker" in body
    assert "/sw.js" in body


def test_pages_wire_favicon_in_head(bare_client: FlaskClient) -> None:
    # Without an explicit rel="icon" the browser requests /favicon.ico, 404s,
    # and shows a generic globe in the tab — manifest icons don't cover tabs.
    body = bare_client.get("/").get_data(as_text=True)
    assert 'rel="icon"' in body
    assert "icons/favicon.svg" in body  # crisp SVG for Chrome/Firefox/Edge
    assert "icons/icon-192.png" in body  # PNG fallback for Safari


def test_icon_assets_exist() -> None:
    icons = _STATIC / "icons"
    for name in (
        "icon.svg",
        "favicon.svg",
        "icon-192.png",
        "icon-512.png",
        "apple-touch-icon.png",
    ):
        assert (icons / name).is_file(), f"missing icon asset: {name}"


# --- Form correctness: validation errors, the floor guard, no 500 on splat ---


def test_security_headers_on_every_response(bare_client: FlaskClient) -> None:
    resp = bare_client.get("/")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert "default-src 'self'" in resp.headers.get("Content-Security-Policy", "")


def _production_app(monkeypatch: pytest.MonkeyPatch, dsn: str) -> Flask:
    """A production-mode app (every secret set), as a Render deploy boots it."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "a-real-production-key")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "a-real-anon-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "a-real-service-role-key")
    app = create_app()
    app.config["LOGIN_DISABLED"] = True
    return app


# --- cookie transport hardening (security audit 2026-07-13) -----------------
# Render redirects http:// to https://, but the browser attaches cookies to the
# plain-http request BEFORE that redirect — only the Secure flag stops a network
# attacker from reading them there. Production must therefore mark every cookie
# Secure and send HSTS; local dev runs on http://127.0.0.1 and must NOT, or the
# browser would drop the session cookie and sign-in would silently break.


def test_production_session_cookie_is_secure_and_lax(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    app = _production_app(monkeypatch, dsn)
    assert app.config["SESSION_COOKIE_SECURE"] is True
    # Lax, not Strict: the OAuth callback is a cross-site top-level GET and must
    # still carry the session cookie holding the PKCE verifier.
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_production_csrf_cookie_is_secure(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    resp = _production_app(monkeypatch, dsn).test_client().get("/healthz")
    csrf = next(
        h for h in resp.headers.getlist("Set-Cookie") if h.startswith("csrf_token=")
    )
    assert "Secure" in csrf


def test_production_language_cookie_is_secure(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    resp = _production_app(monkeypatch, dsn).test_client().get("/language/af")
    lang = next(h for h in resp.headers.getlist("Set-Cookie") if h.startswith("lang="))
    assert "Secure" in lang


def test_production_sends_hsts(monkeypatch: pytest.MonkeyPatch, dsn: str) -> None:
    resp = _production_app(monkeypatch, dsn).test_client().get("/healthz")
    assert "max-age=" in resp.headers.get("Strict-Transport-Security", "")


def test_local_run_stays_plain_http_friendly(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    monkeypatch.delenv("ENV", raising=False)
    app = create_app(dsn)
    assert app.config["SESSION_COOKIE_SECURE"] is False
    resp = app.test_client().get("/healthz")
    assert "Strict-Transport-Security" not in resp.headers


def test_cross_origin_write_is_rejected(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/new",
        data={"name": "Evil"},
        headers={"Origin": "http://evil.example"},
    )
    assert resp.status_code == 403
    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    with pytest.raises(KeyError):
        store.load_facility_by_name(conn, OWNER, "Evil")  # not created


def test_same_origin_write_is_allowed(client: FlaskClient) -> None:
    # The test client sends no Origin header — treated as same-origin, so allowed.
    resp = client.post("/facility/new", data={"name": "OkFac"})
    assert resp.status_code in (200, 302)


def test_csrf_rejects_a_post_without_a_token(dsn: str) -> None:
    # CSRF_PROTECT defaults on; a POST with no issued token must be refused.
    app = create_app(dsn)
    app.config["LOGIN_DISABLED"] = True
    client = app.test_client()
    resp = client.post("/facility/new", data={"name": "X"})
    assert resp.status_code == 403


def test_csrf_accepts_a_post_with_the_issued_token(dsn: str) -> None:
    app = create_app(dsn)
    app.config["LOGIN_DISABLED"] = True
    client = app.test_client()
    # The GET issues the cookie and embeds the matching token in the form.
    html = client.get("/facility/new").get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None
    resp = client.post(
        "/facility/new",
        data={"name": "Ok", "csrf_token": match.group(1)},
    )
    assert resp.status_code in (200, 302)


# --- i18n (the brief: nurses "read little English") -----------------------


def test_default_language_is_english(bare_client: FlaskClient) -> None:
    assert "Facilities" in bare_client.get("/").get_data(as_text=True)


def test_language_toggle_switches_to_afrikaans(bare_client: FlaskClient) -> None:
    bare_client.get("/language/af")  # sets the cookie (a 302 we don't need to follow)
    body = bare_client.get("/").get_data(as_text=True)
    assert "Fasiliteite" in body  # "Facilities", translated
    assert "Facilities" not in body


def test_unknown_language_code_falls_back_to_english(bare_client: FlaskClient) -> None:
    bare_client.get("/language/zz")
    assert "Facilities" in bare_client.get("/").get_data(as_text=True)


def test_facility_new_survives_colliding_form_field(client: FlaskClient) -> None:
    """A form field named like a template kwarg must not 500 the handler.

    Regression: render_template(..., error=..., **request.form) raised TypeError
    ('multiple values for keyword') when the POST carried a field named 'error'.
    """
    resp = client.post(
        "/facility/new",
        data={"name": "SplatTest", "error": "boom"},
    )
    assert resp.status_code != 500
    assert (  # created cleanly (a teamless facility opens on the register)
        client.get(
            f"{facility_path(client, 'SplatTest')}", follow_redirects=True
        ).status_code
        == 200
    )


# --- B1: cold-start carry-over -----------------------------------------------


def _client_for(dsn: str) -> FlaskClient:
    """A test client with the login wall and CSRF off, for direct POSTs.

    ``LOGIN_DISABLED`` makes every request act as the fixed dev owner, so
    these tests exercise the pages rather than re-testing sign-in — that is
    ``test_auth.py``'s job, and it runs with the wall ON.
    """
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    return app.test_client()


def _seed_teamed_facility(dsn: str, name: str) -> int:
    """A combined facility with a two-nurse team and NO roster yet.

    Returns the department id (the roster unit) — carry-over lives there.
    """
    conn = store.connect(dsn, owner=OWNER)
    _facility_id, department_id = store.save_combined_facility(
        conn,
        OWNER,
        name,
        [Nurse("RN1", Rank.RN), Nurse("EN1", Rank.EN)],
    )
    return department_id


def _department_id(conn: store.Connection, name: str) -> int:
    """The sole department id of a (combined) facility, by name — the roster unit."""
    facility = store.load_facility_by_name(conn, OWNER, name)
    return store.list_departments(conn, facility.id)[0][0]


_CHIP_SEAM = datetime.date(2026, 7, 18)  # a Saturday


def test_last_off_chips_offer_longer_ago_then_the_seam_week() -> None:
    """Oldest first, toward the new week: a chip's value is what it stores."""
    chips = _last_off_chips(_CHIP_SEAM, None, lang="en")
    assert [c["value"] for c in chips] == ["longer"] + [
        f"2026-07-{d}" for d in range(12, 19)
    ]
    assert chips[0]["day"] == "Longer ago" and chips[0]["date"] == ""
    assert chips[1]["day"] == "Sun" and chips[1]["date"] == "12 Jul"
    assert chips[7]["day"] == "Sat" and chips[7]["date"] == "18 Jul"
    assert not any(c["selected"] for c in chips)


def test_last_off_chips_pre_tick_her_current_answer() -> None:
    wednesday = _last_off_chips(
        _CHIP_SEAM, LastOff(_CHIP_SEAM, datetime.date(2026, 7, 15)), lang="en"
    )
    assert [c["value"] for c in wednesday if c["selected"]] == ["2026-07-15"]
    longer = _last_off_chips(_CHIP_SEAM, LastOff(_CHIP_SEAM, None), lang="en")
    assert [c["value"] for c in longer if c["selected"]] == ["longer"]


def test_last_off_chips_never_pre_tick_an_answer_about_another_saturday() -> None:
    """An answer about last week's seam says nothing about this one (spec §6)."""
    stale = LastOff(datetime.date(2026, 7, 11), None)
    assert not any(c["selected"] for c in _last_off_chips(_CHIP_SEAM, stale, "en"))


def test_week_range_names_the_first_month_only_when_it_differs() -> None:
    assert _week_range(datetime.date(2026, 12, 6), "en") == "Sun 6 – Sat 12 Dec"
    assert _week_range(datetime.date(2026, 11, 29), "en") == "Sun 29 Nov – Sat 5 Dec"
    assert _week_range(datetime.date(2026, 12, 6), "af") == "Son 6 – Sat 12 Dec"


def _unit(*names: str) -> ResolvedUnit:
    """A roster unit with an RN team of ``names``, built without a database."""
    members = [
        store.StoredNurse(id=i, name=n, rank=Rank.RN, is_midwife=True, active=True)
        for i, n in enumerate(names, start=1)
    ]
    return ResolvedUnit(
        store.StoredDepartment(id=1, facility_id=1, name="Ward", members=members),
        store.StoredFacility(
            id=1, owner_id=OWNER, name="Clinic", kind=store.FACILITY_KIND_COMBINED
        ),
    )


def test_last_off_from_form_reads_dates_and_longer_ago() -> None:
    form = {
        "last_off:A": "2026-07-15",
        "last_off:B": "longer",
        "last_off:C": "2026-07-12",  # the seam week's Sunday, its oldest chip
        "last_off:D": "2026-07-18",  # the Saturday itself, or "New here"
    }
    assert _last_off_from_form(_unit("A", "B", "C", "D"), form, _CHIP_SEAM) == {
        "A": LastOff(_CHIP_SEAM, datetime.date(2026, 7, 15)),
        "B": LastOff(_CHIP_SEAM, None),
        "C": LastOff(_CHIP_SEAM, datetime.date(2026, 7, 12)),
        "D": LastOff(_CHIP_SEAM, _CHIP_SEAM),
    }


def test_last_off_from_form_drops_what_is_not_an_answer() -> None:
    """Only the server's own seam week is an answer: a day after the Saturday
    would read as "worked 0 days", a day before its week as a count the chips
    never offered. Junk, a blank and an untouched card post nothing."""
    form = {
        "last_off:A": "2026-07-19",  # after the seam
        "last_off:B": "2026-07-11",  # before the seam week
        "last_off:C": "3",  # the retired streak value
        "last_off:D": "",
        "last_off:Gone": "2026-07-15",  # not on this team
    }
    assert _last_off_from_form(_unit("A", "B", "C", "D", "E"), form, _CHIP_SEAM) == {}


# --- C2: facility settings ---------------------------------------------------


def test_settings_get_shows_the_team_fact(dsn: str) -> None:
    # 2026-07-14 standard-week ruling: settings is read-only now — a plain
    # team-facts card (design §6), no editable coverage numbers.
    _seed_teamed_facility(dsn, "Fresh")
    body = (
        _client_for(dsn)
        .get(f"{unit_path(dsn, 'Fresh')}/settings")
        .get_data(as_text=True)
    )
    assert "<dt>Staff per shift</dt>" in body  # the team facts list


def test_settings_post_is_not_allowed(dsn: str) -> None:
    # There is nothing left to edit here — POST is no longer a route method.
    _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(f"{unit_path(dsn, 'Fresh')}/settings", data={})
    assert resp.status_code == 405


# --- D2/D3: short-staffed settings toggle (quiet card, targeted nudge) -------


def test_settings_toggle_flips_short_staffed(client: FlaskClient) -> None:
    """The card is on the settings page (never a default, never a per-week
    button — rulings D2/D3), and POSTing it flips the standing declaration,
    persists it, and shows the verbatim ON/OFF state + flash copy."""
    page = client.get("/d/1/settings")
    assert b"short-staffed" in page.data.lower()

    resp = client.post(
        "/d/1/settings/short-staffed",
        data={"enabled": "1"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert 'aria-checked="true" aria-labelledby="short-staffed-label"' in " ".join(
        body.split()
    )
    assert i18n._CATALOG["flash.short_staffed_on"]["en"] in body

    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    assert store.load_facility_by_name(conn, OWNER, "Aranos").short_staffed is True

    resp2 = client.post(
        "/d/1/settings/short-staffed",
        data={"enabled": "0"},
        follow_redirects=True,
    )
    assert resp2.status_code == 200
    assert i18n._CATALOG["flash.short_staffed_off"]["en"] in resp2.get_data(
        as_text=True
    )
    assert store.load_facility_by_name(conn, OWNER, "Aranos").short_staffed is False


def test_short_staffed_toggle_works_on_the_departmental_url(
    client: FlaskClient,
) -> None:
    """The POST route is registered on both URL patterns (flat + nested), like
    every other unit-scoped mutation."""
    _make_departmental(client, "KH", "ICU")
    resp = client.post(
        f"{unit_path(client, 'KH', 'ICU')}/settings/short-staffed",
        data={"enabled": "1"},
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(
        f"{unit_path(client, 'KH', 'ICU')}/settings"
    )

    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    assert store.load_facility_by_name(conn, OWNER, "KH").short_staffed is True


def test_short_staffed_toggle_is_owner_scoped(client: FlaskClient) -> None:
    """POSTing the toggle for a facility owned by someone else 404s through the
    resolver — the same tenant-isolation pattern every other unit route relies
    on (security audit 2026-07-13), never a leaked or accidental write."""
    other, dept_id = someone_elses_ward(client)

    resp = client.post(f"/d/{dept_id}/settings/short-staffed", data={"enabled": "1"})
    assert resp.status_code == 404
    # Read it back as its real owner — the only connection RLS shows it to.
    conn = store.connect(client.application.config["DATABASE_URL"], owner=other)
    assert store.load_facility_by_name(conn, other, "Theirs").short_staffed is False
    conn.close()


def test_short_staffed_nudge_appears_only_for_teams_that_need_it(
    client: FlaskClient,
) -> None:
    """The nudge is a subtle, single line inside the card — shown only when the
    team's own arithmetic (team_size < min_team or rn_count < 2) cannot meet
    the legal floor; never a banner, never shown to a healthily-staffed ward."""
    nudge_snippet = i18n._CATALOG["short_staffed.nudge"]["en"][:30]

    aranos = client.get("/d/1/settings").get_data(as_text=True)
    assert nudge_snippet not in aranos  # fixture team: 6 floor nurses, 2 RNs

    dsn = client.application.config["DATABASE_URL"]
    _seed_teamed_facility(dsn, "Fresh")  # 2 nurses, 1 RN — below the legal floor
    small = client.get(f"{unit_path(client, 'Fresh')}/settings").get_data(as_text=True)
    assert nudge_snippet in small


def test_nudge_disappears_once_short_staffed_mode_is_already_on(
    client: FlaskClient,
) -> None:
    """The nudge suggests turning the mode on — once it's already on, showing
    it again is noise, not a subtle suggestion."""
    dsn = client.application.config["DATABASE_URL"]
    _seed_teamed_facility(dsn, "Fresh")
    conn = store.connect(dsn, owner=OWNER)
    facility = store.load_facility_by_name(conn, OWNER, "Fresh")
    store.set_short_staffed(conn, facility.id, True)

    body = (
        _client_for(dsn)
        .get(f"{unit_path(client, 'Fresh')}/settings")
        .get_data(as_text=True)
    )
    nudge_snippet = i18n._CATALOG["short_staffed.nudge"]["en"][:30]
    assert nudge_snippet not in body


# --- Task 8: refusal-time discovery hint + declared weeks render marks ------


def _add_tiny_team(db: str, facility: str) -> None:
    """The 4-nurse/1-RN team from tests/test_short_staffed.py's ``_tiny_team``:
    too small for the legal floor undeclared (H4, ``team_too_small``), but
    generates once declared (RN-less blocks warned, never refused)."""
    assert _run(db, "add-facility", facility) == 0
    assert _run(db, "add-nurse", facility, "RN1", "--rank", "RN") == 0
    for name in ("EN1", "EN2", "EN3"):
        assert _run(db, "add-nurse", facility, name, "--rank", "EN") == 0


def _declare_short_staffed(db: str, facility: str) -> None:
    """Turn on the facility's standing short-staffed declaration, via the store.

    Set directly rather than through the settings form: these tests are about
    what the *refusal page* does once a facility has declared, and the toggle
    itself is covered by its own test.
    """
    conn = store.connect(db, owner=OWNER)
    fac = store.load_facility_by_name(conn, OWNER, facility)
    store.set_short_staffed(conn, fac.id, True)


def test_refusal_hints_short_staffed_mode_for_undeclared_h4(
    db: str, client: FlaskClient
) -> None:
    # Undeclared 4-nurse/1-RN team: precheck's team_too_small trips first
    # (failing_constraint H4) — the exact moment the hint should appear.
    _add_tiny_team(db, "Tiny")
    resp = client.post(
        f"{unit_path(db, 'Tiny')}/sheet/generate", data={"week": _SUNDAY}
    )
    assert resp.status_code == 200
    page_text = resp.get_data(as_text=True)
    assert "short-staffed mode" in page_text.lower()
    assert "/settings" in page_text


def test_refusal_shows_no_hint_when_already_declared(
    db: str, client: FlaskClient
) -> None:
    # Declared facility, zero RNs on the team: the declared branch of
    # precheck refuses this unconditionally (no_rn_on_team, H3 — "law tier,
    # never bends"). Even though H3 is in the hint's constraint set, the
    # facility having ALREADY declared must suppress it.
    assert _run(db, "add-facility", "Bare") == 0
    assert _run(db, "add-nurse", "Bare", "EN1", "--rank", "EN") == 0
    _declare_short_staffed(db, "Bare")

    resp = client.post(
        f"{unit_path(db, 'Bare')}/sheet/generate", data={"week": _SUNDAY}
    )
    assert resp.status_code == 200
    page_text = resp.get_data(as_text=True)
    assert i18n._CATALOG["infeasible.short_staffed_hint"]["en"][:30] not in page_text


def test_refusal_shows_no_hint_for_undeclared_zero_rn_team(
    db: str, client: FlaskClient
) -> None:
    # Undeclared all-EN unit: precheck's team_too_small trips first
    # (failing_constraint H4, team of 4 < min_team of 6) — but declared mode
    # refuses a zero-RN team unconditionally too (no_rn_on_team, H3 — "always
    # refused"). The hint must not dangle a mode that cannot help this team.
    assert _run(db, "add-facility", "AllEN") == 0
    for name in ("EN1", "EN2", "EN3", "EN4"):
        assert _run(db, "add-nurse", "AllEN", name, "--rank", "EN") == 0

    resp = client.post(
        f"{unit_path(db, 'AllEN')}/sheet/generate", data={"week": _SUNDAY}
    )
    assert resp.status_code == 200
    page_text = resp.get_data(as_text=True)
    assert i18n._CATALOG["infeasible.short_staffed_hint"]["en"][:30] not in page_text


def test_declared_roster_page_shows_the_block_marks(
    db: str, client: FlaskClient
) -> None:
    # Declared 4-nurse/1-RN team: H3/H4 relax and the week generates, with
    # RN-less blocks warned — proves the warnings module's output flows
    # through the sheet's warnings section unchanged.
    _add_tiny_team(db, "Thin")
    _declare_short_staffed(db, "Thin")

    resp = client.post(
        f"{unit_path(db, 'Thin')}/sheet/generate",
        data={"week": _SUNDAY},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    page_text = resp.get_data(as_text=True)
    assert "indirect supervision" in page_text.lower()


# --- Legal pages + account data rights (checklist §6 / §13 / §14) ------------


def _public_client(dsn: str) -> FlaskClient:
    """A client with the login wall ON (its real default) — to prove a page is
    reachable WITHOUT signing in, not merely reachable when the wall is disabled."""
    app = create_app(dsn)
    return app.test_client()


@pytest.mark.parametrize("path", ["/privacy", "/terms", "/account/delete-info"])
def test_legal_pages_are_reachable_without_login(dsn: str, path: str) -> None:
    """Privacy, Terms, and the deletion-info page load for anonymous visitors
    (§13 requires the deletion URL reachable without login; §6/§14 the others)."""
    resp = _public_client(dsn).get(path)
    assert resp.status_code == 200, path


def test_legal_pages_are_published_not_draft(dsn: str) -> None:
    """Privacy and Terms are published policy (owner-reviewed 2026-07-09): the old
    'draft — pending legal review' banner is gone, and each page carries the real
    last-updated date its own change clause (terms §8) leans on."""
    client = _public_client(dsn)
    for path in ("/privacy", "/terms"):
        body = client.get(path).get_data(as_text=True)
        assert "pending legal review" not in body, path
        assert "Last updated 9 July 2026" in body, path


def test_terms_states_the_scheduling_aid_disclaimer(dsn: str) -> None:
    """§14: the ToS must say the roster is a suggestion and the in-charge + matron
    remain responsible for the final approved schedule."""
    body = _public_client(dsn).get("/terms").get_data(as_text=True)
    assert "suggestion" in body.lower()
    assert "matron" in body.lower()
    assert "responsible" in body.lower()


def test_delete_info_explains_and_links_to_deletion(dsn: str) -> None:
    """§13: the public page states what is deleted/retained and links to start it."""
    body = _public_client(dsn).get("/account/delete-info").get_data(as_text=True)
    assert "What is deleted" in body
    assert "What is kept" in body
    # It links to sign in and continue to the in-app delete flow.
    assert "/login" in body and "account/delete" in body


def test_footer_links_privacy_and_terms_everywhere(client: FlaskClient) -> None:
    """Every standard page footer links the Privacy Policy and Terms (§6/§14)."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    assert 'href="/privacy"' in body and 'href="/terms"' in body


def test_export_downloads_only_the_owners_data(client: FlaskClient) -> None:
    """The export endpoint returns a JSON attachment of just this owner's data.

    The seeded ``client`` runs as the dev owner with one facility (Aranos) and a
    team; a second owner's facility must never appear in the download.
    """
    someone_elses_ward(client)

    resp = client.get("/account/export")
    assert resp.status_code == 200
    assert resp.mimetype == "application/json"
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    data = json.loads(resp.get_data())
    names = {f["name"] for f in data["facilities"]}
    assert names == {"Aranos"}  # mine only
    assert "Theirs" not in resp.get_data(as_text=True)  # never the other owner's


def test_export_is_walled_for_anonymous_users(dsn: str) -> None:
    """Without a session the export bounces to login — never a leak."""
    resp = _public_client(dsn).get("/account/export")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_delete_confirm_page_renders(client: FlaskClient) -> None:
    """The in-app delete page shows the warning and the typed-confirm field."""
    body = client.get("/account/delete").get_data(as_text=True)
    assert "cannot be undone" in body.lower()
    assert 'name="confirm_email"' in body


def test_delete_rejects_a_wrong_typed_email(client: FlaskClient) -> None:
    """A confirmation that doesn't match the account email deletes nothing.

    Under LOGIN_DISABLED the session has no email, so any typed value mismatches —
    which is exactly the safe outcome: the destructive path needs a real match.
    """
    resp = client.post("/account/delete", data={"confirm_email": "not-mine@x.com"})
    assert resp.status_code == 200  # the confirm page is re-shown, with an error
    assert "match" in resp.get_data(as_text=True).lower()
    # The owner's facility is untouched.
    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    assert [n for _i, n, _g in store.list_facilities(conn, OWNER)] == ["Aranos"]


def test_delete_post_requires_a_csrf_token(dsn: str) -> None:
    """The destructive POST is refused without the CSRF token (defence in depth).

    CSRF_PROTECT defaults on here; a POST with no issued token is a 403 before any
    deletion logic runs.
    """
    app = create_app(dsn)
    app.config["LOGIN_DISABLED"] = True  # isolate the CSRF guard from the login wall
    resp = app.test_client().post(
        "/account/delete", data={"confirm_email": "x@example.com"}
    )
    assert resp.status_code == 403


def test_account_deleted_page_renders_logged_out_chrome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After account deletion, the confirmation page shows logged-out chrome."""
    app = create_app("postgresql://nobody@127.0.0.1:1/none", verify_database=False)
    app.config["LOGIN_DISABLED"] = True
    app.config["CSRF_PROTECT"] = False

    class _FakeAdmin:
        def delete_user(self, _user_id: uuid.UUID) -> None:
            return None

    monkeypatch.setattr(auth, "current_email", lambda: "nurse@example.com")
    monkeypatch.setattr(auth, "admin_client_from_config", lambda: _FakeAdmin())
    monkeypatch.setattr(auth, "logout_session", lambda: None)
    monkeypatch.setattr("web.views.get_connection", lambda: None)
    monkeypatch.setattr(store, "delete_all_owner_data", lambda _conn, _owner: 0)

    resp = app.test_client().post(
        "/account/delete", data={"confirm_email": "nurse@example.com"}
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "deleted" in body.lower()
    assert "btn-account" not in body


# --- Delete one facility + the account page (menu / IA rework) ---------------


def test_facility_delete_confirm_page_renders(client: FlaskClient) -> None:
    """The confirm page warns, names the facility, and asks it be typed back."""
    body = client.get("/f/1/delete").get_data(as_text=True)
    assert "cannot be undone" in body.lower()
    assert 'name="confirm_name"' in body
    assert "Aranos" in body  # the name to type is shown to copy


def test_facility_delete_removes_it_and_redirects(client: FlaskClient) -> None:
    """Typing the facility's name deletes it, then returns to the facilities list."""
    resp = client.post("/f/1/delete", data={"confirm_name": "Aranos"})
    assert resp.status_code == 302
    assert resp.headers["Location"] in ("/", "http://localhost/")
    # It's gone: its pages 404 and it no longer appears on the home list.
    assert client.get("/f/1").status_code == 404
    assert b"Aranos" not in client.get("/").data


def test_facility_delete_shows_success_flash(client: FlaskClient) -> None:
    """Following the redirect renders the flashed confirmation (visible feedback)."""
    resp = client.post(
        "/f/1/delete",
        data={"confirm_name": "Aranos"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Facility deleted" in resp.get_data(as_text=True)


def test_facility_delete_rejects_a_wrong_name(client: FlaskClient) -> None:
    """A confirmation that doesn't match the facility name deletes nothing."""
    resp = client.post("/f/1/delete", data={"confirm_name": "Wrong"})
    assert resp.status_code == 200  # the confirm page is re-shown, with an error
    assert "match" in resp.get_data(as_text=True).lower()
    # The facility is untouched.
    assert client.get("/d/1/sheet").status_code == 200


def test_facility_delete_is_walled_for_anonymous_users(dsn: str) -> None:
    """Without a session the destructive route bounces to login — never reachable."""
    resp = _public_client(dsn).get("/f/1/delete")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_settings_links_to_facility_delete_not_account_actions(
    client: FlaskClient,
) -> None:
    """Facility Settings holds the facility danger zone; account-wide data rights
    have moved off it onto the Account page."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    assert 'href="/f/1/delete"' in body  # the danger zone is here
    assert "/account/export" not in body  # moved to the Account page
    assert 'href="/account/delete"' not in body  # (the account-wide delete)


def test_account_page_shows_data_rights_and_sign_out(client: FlaskClient) -> None:
    """The Account page gathers sign out, data export, and account deletion."""
    body = client.get("/account").get_data(as_text=True)
    assert 'action="/logout"' in body  # sign out moved here
    assert "/account/export" in body  # download my data
    assert 'href="/account/delete"' in body  # delete my account


def test_account_page_is_walled_for_anonymous_users(dsn: str) -> None:
    """The Account page is private — an anonymous visit bounces to login."""
    resp = _public_client(dsn).get("/account")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_topbar_links_to_account_when_signed_in(client: FlaskClient) -> None:
    """A signed-in page shows the Account link: in the top bar at Home, in the
    Menu inside a unit (decision 044)."""
    assert 'href="/account"' in client.get("/").get_data(as_text=True)
    body = client.get("/d/1/menu").get_data(as_text=True)
    assert 'href="/account"' in body


def test_public_landing_has_no_account_link(dsn: str) -> None:
    """The logged-out landing page shows no account link (nothing to account for)."""
    body = _public_client(dsn).get("/").get_data(as_text=True)
    assert 'href="/account"' not in body


# --- deleting a saved week through the web (redo a roster) ------------------


def test_week_delete_confirm_then_post_then_redo(client: FlaskClient) -> None:
    """The full redo loop: confirm page → delete → week gone → regenerate."""
    confirm = client.get(f"/d/1/week/{_SUNDAY}/delete")
    assert confirm.status_code == 200
    body = confirm.get_data(as_text=True)
    assert "cannot be undone" in body  # the warning is on the page
    assert "carry-over" in body  # and the seam consequence is explained

    resp = client.post(f"/d/1/week/{_SUNDAY}/delete")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/d/1/sheet")

    # The week is gone…
    assert _saved_weeks(client) == []
    # …and can be generated again into the same slot.
    redo = client.post("/d/1/sheet/generate", data={"week": _SUNDAY})
    assert redo.status_code == 302
    assert f"/d/1/sheet?week={_SUNDAY}" in redo.headers["Location"]


def test_week_delete_unknown_week_is_404(client: FlaskClient) -> None:
    assert client.get("/d/1/week/2030-01-06/delete").status_code == 404
    assert client.post("/d/1/week/2030-01-06/delete").status_code == 404


def test_a_stored_week_on_the_sheet_offers_its_delete(client: FlaskClient) -> None:
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert f"/d/1/week/{_SUNDAY}/delete" in body


# --- bulk-deleting saved weeks (selection mode, spec 2026-07-16) ------------


def test_weeks_delete_confirm_lists_only_existing_selected_weeks(
    client: FlaskClient, db: str
) -> None:
    """The confirm page shows exactly the selected weeks that exist; a week
    never saved is dropped, not an error (it may have raced away)."""
    _save_extra_week(db, _SUNDAY2)
    resp = client.get(
        "/d/1/weeks/delete" f"?weeks={_SUNDAY}&weeks={_SUNDAY2}&weeks=2030-01-05"
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sun 31 May 2026" in body
    assert "Sun 07 Jun 2026" in body
    assert "2030" not in body
    # The POST form re-carries exactly the confirmed set as hidden inputs.
    assert body.count('name="weeks"') == 2
    assert "Delete 2 weeks" in body
    # The warning and the seam consequence are on the page.
    assert "cannot be undone" in body
    assert "carry-over" in body


def test_weeks_delete_confirm_lists_newest_first(client: FlaskClient, db: str) -> None:
    """The confirm page must agree with the selection page it was reached
    from: ``list_roster_weeks`` (and so the weeks-list page) orders newest
    first, so the confirm page's order must match, not the ascending order
    the delete itself happens to return."""
    _save_extra_week(db, _SUNDAY2)
    body = client.get(f"/d/1/weeks/delete?weeks={_SUNDAY}&weeks={_SUNDAY2}").get_data(
        as_text=True
    )
    assert body.index("Sun 07 Jun 2026") < body.index("Sun 31 May 2026")


def test_weeks_delete_confirm_single_week_uses_singular_copy(
    client: FlaskClient,
) -> None:
    body = client.get(f"/d/1/weeks/delete?weeks={_SUNDAY}").get_data(as_text=True)
    assert "Delete 1 week" in body
    assert "Delete 1 weeks" not in body


def test_weeks_delete_confirm_malformed_date_is_404(client: FlaskClient) -> None:
    resp = client.get("/d/1/weeks/delete?weeks=not-a-date")
    assert resp.status_code == 404


def test_weeks_delete_confirm_empty_selection_bounces_back(
    client: FlaskClient,
) -> None:
    """Nothing selected (or everything already gone) returns to selection
    mode with a flash — never an error page or an empty confirm."""
    resp = client.get("/d/1/weeks/delete")
    assert resp.status_code == 302
    assert "/d/1/weeks?select=1" in resp.headers["Location"]


def test_weeks_delete_unknown_facility_is_404(client: FlaskClient) -> None:
    resp = client.get(f"/d/999999/weeks/delete?weeks={_SUNDAY}")
    assert resp.status_code == 404


def test_weeks_bulk_delete_post_deletes_from_the_earliest_pick_onward(
    client: FlaskClient, db: str
) -> None:
    """The full bulk round trip (decision 013): picking the middle week deletes
    it and the week after it; the week before it survives."""
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    resp = client.post(
        "/d/1/weeks/delete",
        data={"weeks": [_SUNDAY2]},
        follow_redirects=True,
    )

    assert resp.status_code == 200
    assert "2 weeks deleted" in resp.get_data(as_text=True)
    assert _saved_weeks(client) == [_SUNDAY]


def test_weeks_bulk_delete_never_leaves_a_later_week_behind(
    client: FlaskClient, db: str
) -> None:
    """Picking weeks 1 and 3 used to leave week 2 planned against a deleted
    week 1 — the seam hazard decision 013 closes. Every later week goes."""
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    client.post("/d/1/weeks/delete", data={"weeks": [_SUNDAY, _SUNDAY3]})

    assert _saved_weeks(client) == []


def test_weeks_delete_confirm_marks_the_later_weeks_it_adds(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    body = client.get(f"/d/1/weeks/delete?weeks={_SUNDAY2}").get_data(as_text=True)

    assert "Sun 07 Jun 2026" in body and "Sun 14 Jun 2026" in body
    assert "Sun 31 May 2026" not in body
    assert body.count("comes after a week you picked") == 1
    assert body.count('name="weeks"') == 2
    assert "Delete 2 weeks" in body


def test_week_delete_confirm_lists_the_later_weeks_that_go_too(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    body = client.get(f"/d/1/week/{_SUNDAY2}/delete").get_data(as_text=True)
    assert "These later weeks will be deleted too" in body
    assert "Sun 14 Jun 2026" in body

    resp = client.post(f"/d/1/week/{_SUNDAY2}/delete", follow_redirects=True)
    assert "2 weeks deleted" in resp.get_data(as_text=True)
    assert _saved_weeks(client) == [_SUNDAY]


def test_week_delete_confirm_for_the_latest_week_lists_nothing_else(
    client: FlaskClient,
) -> None:
    body = client.get(f"/d/1/week/{_SUNDAY}/delete").get_data(as_text=True)
    assert "These later weeks will be deleted too" not in body


def test_weeks_bulk_delete_post_single_week_uses_singular_flash(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/d/1/weeks/delete",
        data={"weeks": [_SUNDAY]},
        follow_redirects=True,
    )
    assert "1 week deleted" in resp.get_data(as_text=True)


def test_weeks_bulk_delete_post_stale_selection_is_graceful(
    client: FlaskClient,
) -> None:
    """A double submit (weeks already gone) flashes, never errors (spec)."""
    first = client.post("/d/1/weeks/delete", data={"weeks": [_SUNDAY]})
    assert first.status_code == 302

    resp = client.post(
        "/d/1/weeks/delete",
        data={"weeks": [_SUNDAY]},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "No weeks selected" in resp.get_data(as_text=True)


def test_weeks_bulk_delete_audits_each_deleted_week(client: FlaskClient) -> None:
    """One audit event per deleted week — same verb as the single delete, so
    the trail stays uniformly per-week (checklist §8)."""
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        """Collect the app's own log records — ``caplog`` cannot see them.

        The structured ``web`` logger does not propagate to root (so JSON
        lines are not double-printed), and pytest's ``caplog`` hooks root.
        """

        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Capture()
    logging_config.logger.addHandler(handler)
    try:
        resp = client.post("/d/1/weeks/delete", data={"weeks": [_SUNDAY]})
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 302
    audits = [r for r in records if getattr(r, "action", None) == "roster.delete"]
    assert [getattr(r, "week", None) for r in audits] == [_SUNDAY]


def test_weeks_bulk_delete_requires_a_csrf_token(db: str) -> None:
    """The app-wide CSRF guard covers the new POST (it is not exempt)."""
    app = create_app(db)
    app.config["LOGIN_DISABLED"] = True  # wall off; CSRF stays ON
    resp = app.test_client().post("/d/1/weeks/delete", data={"weeks": [_SUNDAY]})
    assert resp.status_code == 403


def test_weeks_page_offers_select_and_keeps_links_in_normal_mode(
    client: FlaskClient,
) -> None:
    body = client.get("/d/1/weeks").get_data(as_text=True)
    assert "weeks?select=1" in body  # the Select toggle
    assert f'href="/d/1/sheet?week={_SUNDAY}"' in body  # cards still links
    assert 'type="checkbox"' not in body


def test_weeks_selection_mode_swaps_links_for_checkboxes(
    client: FlaskClient,
) -> None:
    body = client.get("/d/1/weeks?select=1").get_data(as_text=True)
    assert f'value="{_SUNDAY}"' in body
    assert 'type="checkbox"' in body
    assert "checked" not in body  # nothing preselected without &all=1
    assert f'href="/d/1/sheet?week={_SUNDAY}"' not in body  # not links now
    assert "/d/1/weeks/delete" in body  # the form target
    assert "Select all" in body
    assert "Cancel" in body


def test_weeks_select_all_prechecks_every_box_and_offers_clear(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    body = client.get("/d/1/weeks?select=1&all=1").get_data(as_text=True)
    assert body.count("checked") == 2
    assert "Clear all" in body
    assert "Select all" not in body


def test_weeks_page_without_weeks_offers_no_select(client: FlaskClient) -> None:
    """An empty list has nothing to select — the toggle would be noise."""
    assert (
        cli.main(
            ["--db", client.application.config["DATABASE_URL"], "add-facility", "Empty"]
        )
        == 0
    )
    body = client.get(f"{unit_path(client, 'Empty')}/weeks").get_data(as_text=True)
    assert "select=1" not in body


def test_weeks_page_select_mode_with_zero_weeks_shows_empty_state(
    client: FlaskClient,
) -> None:
    """``?select=1`` forced on a facility with nothing saved still renders the
    empty state, not a selection form with nothing to select."""
    assert (
        cli.main(
            ["--db", client.application.config["DATABASE_URL"], "add-facility", "Empty"]
        )
        == 0
    )
    body = client.get(f"{unit_path(client, 'Empty')}/weeks?select=1").get_data(
        as_text=True
    )
    assert 'type="checkbox"' not in body
    assert "<form" not in body
    assert "No rosters saved yet." in body  # saved_weeks.empty copy


def test_weeks_delete_confirm_nested_departmental_route_responds(
    client: FlaskClient,
) -> None:
    """The department-nested variant of the confirm route resolves and
    behaves the same as the flat facility route (spec 2026-07-16)."""
    _make_departmental(client, "KH", "ICU")
    base = f"{unit_path(client, 'KH', 'ICU')}"
    _post_team(client, base, _TEAM)
    gen = client.post(base + "/sheet/generate", data={"week": _SUNDAY})
    assert gen.status_code == 302

    resp = client.get(f"{base}/weeks/delete?weeks={_SUNDAY}")
    assert resp.status_code == 200
    assert "Sun 31 May 2026" in resp.get_data(as_text=True)


# --- bulk remove staff (selection mode on the team page) --------------------


def test_team_page_offers_select_when_there_is_a_team(client: FlaskClient) -> None:
    body = client.get("/d/1/team").get_data(as_text=True)
    assert "team?select=1" in body


def test_team_select_mode_renders_checkboxes_and_form(client: FlaskClient) -> None:
    """Selection mode swaps the edit links for checkboxes, as the weeks page
    does — server-rendered, so it works with no JavaScript (checklist §11)."""
    body = client.get("/d/1/team?select=1").get_data(as_text=True)
    assert body.count('type="checkbox"') == 7  # the seeded team
    assert "/d/1/team/delete" in body  # the form target
    assert "Select all" in body
    assert "Cancel" in body


def test_team_select_all_prechecks_every_box_and_offers_clear(
    client: FlaskClient,
) -> None:
    body = client.get("/d/1/team?select=1&all=1").get_data(as_text=True)
    assert body.count("checked") == 7
    assert "Clear all" in body
    assert "Select all" not in body


def test_team_page_without_team_offers_no_select(client: FlaskClient) -> None:
    """An empty team has nothing to select — the toggle would be noise."""
    assert _run(client.application.config["DATABASE_URL"], "add-facility", "Empty") == 0
    body = client.get(f"{unit_path(client, 'Empty')}/team").get_data(as_text=True)
    assert "select=1" not in body


def test_team_select_mode_with_zero_nurses_shows_empty_state(
    client: FlaskClient,
) -> None:
    """``?select=1`` forced on an empty team renders the empty state, not a
    selection form with nothing to select."""
    assert _run(client.application.config["DATABASE_URL"], "add-facility", "Empty") == 0
    body = client.get(f"{unit_path(client, 'Empty')}/team?select=1").get_data(
        as_text=True
    )
    assert 'type="checkbox"' not in body


def test_team_delete_confirm_lists_only_nurses_still_on_the_team(
    client: FlaskClient,
) -> None:
    """A name that raced away is dropped, not an error."""
    resp = client.get("/d/1/team/delete?nurses=RN1&nurses=EN1&nurses=Ghost")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "RN1" in body
    assert "EN1" in body
    assert "Ghost" not in body
    # The POST form re-carries exactly the confirmed set as hidden inputs.
    assert body.count('name="nurses"') == 2
    assert "Remove 2 people" in body


def test_team_delete_confirm_single_nurse_uses_singular_copy(
    client: FlaskClient,
) -> None:
    body = client.get("/d/1/team/delete?nurses=RN1").get_data(as_text=True)
    assert "Remove 1 person" in body
    assert "Remove 1 people" not in body


def test_team_delete_confirm_warns_about_the_carry_over_reset(
    client: FlaskClient,
) -> None:
    """Remove + re-add resets the consecutive-days streak the seam check needs
    (the reason store.rename_nurse exists) — she must be told before, not after."""
    body = client.get("/d/1/team/delete?nurses=RN1").get_data(as_text=True)
    assert "carry-over" in body
    assert "cannot be undone" in body
    # The precise claim matters: once weeks are stored the streak is recovered
    # from the prior roster BY NAME (app/service._seam_inputs), so the hazard is
    # a changed spelling, not re-adding as such. Copy that says "starts at zero"
    # flatly is wrong for every facility past its first week.
    assert "same spelling" in body


def test_team_delete_confirm_warns_when_no_registered_nurse_would_remain(
    client: FlaskClient,
) -> None:
    """Removing every RN leaves a team the engine must refuse (spec H3's hard
    remnant: at least one RN on the team, checked at precheck). Say so here,
    not at generate time. The SRN does not count — she sits outside the floor."""
    body = client.get("/d/1/team/delete?nurses=RN1&nurses=RN2").get_data(as_text=True)
    assert "Registered Nurse" in body


def test_team_delete_confirm_no_rn_warning_absent_when_an_rn_survives(
    client: FlaskClient,
) -> None:
    body = client.get("/d/1/team/delete?nurses=RN1").get_data(as_text=True)
    assert "Registered Nurse" not in body


def test_team_delete_confirm_empty_selection_bounces_back(
    client: FlaskClient,
) -> None:
    """Nothing selected returns to selection mode with a flash — never an
    error page or an empty confirm."""
    resp = client.get("/d/1/team/delete")
    assert resp.status_code == 302
    assert "/d/1/team?select=1" in resp.headers["Location"]


def test_team_delete_unknown_facility_is_404(client: FlaskClient) -> None:
    resp = client.get("/d/999999/team/delete?nurses=RN1")
    assert resp.status_code == 404


def test_team_bulk_delete_post_removes_selected_and_flashes_count(
    client: FlaskClient,
) -> None:
    """The full round trip: two of seven go, the rest of the team survives."""
    resp = client.post(
        "/d/1/team/delete",
        data={"nurses": ["EN1", "EN4"]},
        follow_redirects=True,
    )

    assert resp.status_code == 200
    assert "2 people removed" in resp.get_data(as_text=True)
    body = client.get("/d/1/team").get_data(as_text=True)
    assert "EN1" not in body
    assert "EN4" not in body
    assert "EN2" in body


def test_team_bulk_delete_post_single_nurse_uses_singular_flash(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/d/1/team/delete",
        data={"nurses": ["EN1"]},
        follow_redirects=True,
    )
    assert "1 person removed" in resp.get_data(as_text=True)


def test_team_bulk_delete_post_with_nothing_selected_bounces_back(
    client: FlaskClient,
) -> None:
    resp = client.post("/d/1/team/delete", data={})
    assert resp.status_code == 302


def test_team_bulk_delete_leaves_past_rosters_intact(client: FlaskClient) -> None:
    """Roster rows are name snapshots with no FK to the team — a removed
    nurse must not erase the week she actually worked, and the stored week
    still shows her row."""
    client.post("/d/1/team/delete", data={"nurses": ["RN1"]})
    assert _saved_weeks(client) == [_SUNDAY]
    body = client.get(f"/d/1/sheet?week={_SUNDAY}").get_data(as_text=True)
    assert 'data-row="RN1"' in body


def test_team_delete_confirm_nested_departmental_route_responds(
    client: FlaskClient,
) -> None:
    """The department-nested variant of the confirm route resolves the same."""
    _make_departmental(client, "KH", "ICU")
    base = f"{unit_path(client, 'KH', 'ICU')}"
    _post_team(client, base, _TEAM)

    resp = client.get(f"{base}/team/delete?nurses=RN1")
    assert resp.status_code == 200
    assert "RN1" in resp.get_data(as_text=True)


def test_home_lists_facilities_flat(client: FlaskClient) -> None:
    # The facilities list renders each facility as a flat card (Phase 1: no
    # grouping — that returns with the departments UI in a later phase).
    body = client.get("/").get_data(as_text=True)
    assert "Aranos" in body


def test_generate_logs_the_solve_stats(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persisted roster leaves one structured "solve" line (§8): phase
    statuses, objective and proven bound — the permanent record that shows
    whether production searches actually run to optimal, which the transient
    quality-note flash cannot (2026-07-16 decay finding)."""
    canned = RosterOutput(
        week_start=datetime.date.fromisoformat(_SUNDAY),
        grid={"RN1": [ShiftState.REST] * 7},
        weekly_hours={"RN1": 0},
        ending_streak={"RN1": 0},
        coverage=[],
        warnings=[],
        solve_stats=SolveStats(
            phase_a_status="OPTIMAL",
            phase_b_status="FEASIBLE",
            wall_time_s=12.3,
            objective=1936,
            best_bound=1395,
        ),
    )
    monkeypatch.setattr(service, "generate_week", lambda *a, **k: canned)

    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[assignment]
    logging_config.logger.addHandler(handler)
    try:
        client.post("/d/1/sheet/generate", data={"week": _SUNDAY})
    finally:
        logging_config.logger.removeHandler(handler)

    [solve] = [r for r in records if r.getMessage() == "solve"]
    line = json.loads(logging_config.JsonFormatter().format(solve))
    assert line["phase_b_status"] == "FEASIBLE"
    assert line["objective"] == 1936
    assert line["best_bound"] == 1395
    assert line["team_size"] == 1
    assert line["week"] == _SUNDAY


def test_generate_logs_a_refused_week(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal leaves one structured "infeasible" line (§8): the first
    external refusal (2026-07-16) arrived as a screenshot because only
    successful solves were logged. Rule codes and identifiers only — never
    the reason text, which names nurses."""
    canned = InfeasibleResult(
        reason="No Registered Nurse can work on Monday: RN_1 …",
        failing_constraint="H3",
        failing_day=datetime.date.fromisoformat(_SUNDAY) + datetime.timedelta(days=1),
        reason_key="no_rn_on_day_carry",
        reason_params={"nurses": ["RN_1"]},
    )
    monkeypatch.setattr(service, "generate_week", lambda *a, **k: canned)

    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[assignment]
    logging_config.logger.addHandler(handler)
    try:
        resp = client.post("/d/1/sheet/generate", data={"week": _SUNDAY})
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 200
    [refusal] = [r for r in records if r.getMessage() == "infeasible"]
    line = json.loads(logging_config.JsonFormatter().format(refusal))
    assert line["failing_constraint"] == "H3"
    assert line["reason_key"] == "no_rn_on_day_carry"
    assert line["week"] == _SUNDAY
    assert "RN_1" not in json.dumps(line)  # identifiers, never names


def test_generate_logs_a_solver_timeout(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout re-shows the form (not a refusal) AND leaves a structured
    line — a host that times out repeatedly is decaying and must be visible
    without a user report (§8)."""

    def _boom(*a: object, **k: object) -> RosterOutput:
        raise SolverTimedOut("ran out of time")

    monkeypatch.setattr(service, "generate_week", _boom)

    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[assignment]
    logging_config.logger.addHandler(handler)
    try:
        resp = client.post("/d/1/sheet/generate", data={"week": _SUNDAY})
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 200
    assert b"ran out of time" in resp.data  # the nurse still sees the message
    [timeout] = [r for r in records if r.getMessage() == "solve_timeout"]
    line = json.loads(logging_config.JsonFormatter().format(timeout))
    assert line["event"] == "solve_timeout"
    assert line["week"] == _SUNDAY


# ---------------------------------------------------------------------------
# Public holidays on the register (decision 042)
# ---------------------------------------------------------------------------

_NEW_YEAR_WEEK = "2026-12-27"  # New Year's Day is its Friday


def test_register_tags_a_built_in_holiday(client: FlaskClient) -> None:
    body = client.get(f"/d/1/sheet?week={_NEW_YEAR_WEEK}").get_data(as_text=True)
    assert 'data-holiday="2027-01-01"' in body, body
    assert 'data-holiday="2026-12-31"' not in body


def test_register_offers_a_toggle_per_day(client: FlaskClient) -> None:
    body = client.get(f"/d/1/sheet?week={_NEW_YEAR_WEEK}").get_data(as_text=True)
    assert body.count('name="day"') == 7
    assert 'value="2027-01-01" aria-pressed="true"' in body
    assert 'value="2026-12-31" aria-pressed="false"' in body


def test_marking_a_plain_day_makes_it_a_holiday(client: FlaskClient) -> None:
    resp = client.post("/d/1/sheet/holiday", data={"day": "2026-12-31"})
    assert resp.status_code == 302
    assert f"week={_NEW_YEAR_WEEK}" in resp.headers["Location"]
    body = client.get(resp.headers["Location"]).get_data(as_text=True)
    assert 'data-holiday="2026-12-31"' in body


def test_unmarking_a_built_in_holiday_removes_it(client: FlaskClient) -> None:
    client.post("/d/1/sheet/holiday", data={"day": "2027-01-01"})
    body = client.get(f"/d/1/sheet?week={_NEW_YEAR_WEEK}").get_data(as_text=True)
    assert 'data-holiday="2027-01-01"' not in body


def test_marking_twice_returns_a_day_to_the_calendar(client: FlaskClient) -> None:
    client.post("/d/1/sheet/holiday", data={"day": "2026-12-31"})
    client.post("/d/1/sheet/holiday", data={"day": "2026-12-31"})
    body = client.get(f"/d/1/sheet?week={_NEW_YEAR_WEEK}").get_data(as_text=True)
    assert 'data-holiday="2026-12-31"' not in body


def test_holiday_hint_on_a_planned_week_says_past_totals_are_recounted(
    client: FlaskClient,
) -> None:
    # A mark re-derives everyone's double-pay history, past weeks included;
    # only the saved shifts stay put — "from now on" would mislead her.
    body = client.get("/d/1/sheet?week=2026-05-31").get_data(as_text=True)
    assert "Shifts already planned stay as they are" in body
    assert "recounted" in body


def test_holiday_toggle_refuses_a_bad_day_or_unit(client: FlaskClient) -> None:
    assert client.post("/d/1/sheet/holiday", data={"day": "nope"}).status_code == 404
    assert (
        client.post("/d/999999/sheet/holiday", data={"day": "2026-12-31"}).status_code
        == 404
    )


def test_holiday_toggle_requires_a_csrf_token(db: str) -> None:
    app = create_app(db)
    app.config["LOGIN_DISABLED"] = True  # wall off; CSRF stays ON
    resp = app.test_client().post("/d/1/sheet/holiday", data={"day": "2026-12-31"})
    assert resp.status_code == 403


# --- monthly view setting (decision 043) -----------------------------------


def test_settings_shows_monthly_view_card(client: FlaskClient) -> None:
    """Off by default: the row explains it and its switch posts to turn it on."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    assert i18n._CATALOG["monthly_view.title"]["en"] in body
    assert "/d/1/settings/monthly-view" in body
    flat = " ".join(body.split())
    assert 'aria-checked="false" aria-labelledby="monthly-view-label"' in flat
    assert 'name="enabled" value="1"' in flat


def test_monthly_view_toggle_on_and_off(client: FlaskClient) -> None:
    """The POST flips the standing setting and says so."""
    resp = client.post("/d/1/settings/monthly-view", data={"enabled": "1"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/d/1/settings")
    conn = store.connect(client.application.config["DATABASE_URL"], owner=OWNER)
    assert store.load_facility_by_name(conn, OWNER, "Aranos").monthly_view is True

    page = client.get("/d/1/settings").get_data(as_text=True)
    assert 'aria-checked="true" aria-labelledby="monthly-view-label"' in " ".join(
        page.split()
    )
    assert i18n._CATALOG["flash.monthly_view_on"]["en"] in page

    client.post("/d/1/settings/monthly-view", data={"enabled": "0"})
    assert store.load_facility_by_name(conn, OWNER, "Aranos").monthly_view is False
    conn.close()


def test_monthly_view_toggle_is_owner_scoped(client: FlaskClient) -> None:
    """Another account's ward 404s and stays untouched."""
    other, dept_id = someone_elses_ward(client)

    resp = client.post(f"/d/{dept_id}/settings/monthly-view", data={"enabled": "1"})

    assert resp.status_code == 404
    conn = store.connect(client.application.config["DATABASE_URL"], owner=other)
    assert store.load_facility_by_name(conn, other, "Theirs").monthly_view is False
    conn.close()


# --- the Month page (decision 043) ------------------------------------------


def _save_rn1_week(db: str, week: str, states: list[ShiftState]) -> None:
    """Store a one-nurse week with a chosen grid, no solve."""
    conn = store.connect(db, owner=OWNER)
    store.save_roster(
        conn,
        1,
        RosterOutput(
            week_start=datetime.date.fromisoformat(week),
            grid={"RN1": states},
            weekly_hours={"RN1": sum(s.paid_hours for s in states)},
            ending_streak={"RN1": 0},
            coverage=[],
            warnings=[],
        ),
    )
    conn.close()


def test_month_page_joins_weeks(client: FlaskClient, db: str) -> None:
    """Every week of June 2026 on one page, each band linking to its week."""
    for week in ("2026-06-07", "2026-06-14", "2026-06-21", "2026-06-28"):
        _save_extra_week(db, week)

    resp = client.get("/d/1/month/2026-06")

    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "June 2026" in body
    for week in ("2026-05-31", "2026-06-07", "2026-06-14", "2026-06-21", "2026-06-28"):
        assert f"week={week}" in body
    assert i18n._CATALOG["month.so_far"]["en"] not in body


def test_month_page_partial_month_says_so_far(client: FlaskClient, db: str) -> None:
    """Weeks not yet planned show as such, and the totals are 'so far'."""
    _save_extra_week(db, "2026-06-07")

    body = client.get("/d/1/month/2026-06").get_data(as_text=True)

    assert i18n._CATALOG["month.so_far"]["en"] in body
    assert i18n._CATALOG["month.not_planned"]["en"] in body


def test_month_page_default_is_newest_weeks_month(client: FlaskClient, db: str) -> None:
    """With no month given, the month the newest stored week mostly falls in."""
    _save_extra_week(db, "2026-06-07")
    _save_extra_week(db, "2026-06-14")

    body = client.get("/d/1/month").get_data(as_text=True)

    assert "June 2026" in body


def test_month_page_empty_month(client: FlaskClient) -> None:
    body = client.get("/d/1/month/2027-03").get_data(as_text=True)
    assert i18n._CATALOG["month.empty"]["en"].format(month="March 2027") in body


@pytest.mark.parametrize("month", ["2026-13", "abc", "0001-01", "9999-12", "2026-6"])
def test_month_page_rejects_bad_month(client: FlaskClient, month: str) -> None:
    assert client.get(f"/d/1/month/{month}").status_code == 404


def test_month_page_is_owner_scoped(client: FlaskClient) -> None:
    _other, dept_id = someone_elses_ward(client)
    assert client.get(f"/d/{dept_id}/month").status_code == 404
    assert client.get(f"/d/{dept_id}/month/2026-06").status_code == 404


def test_month_link_shown_only_when_on(client: FlaskClient) -> None:
    """The register links to the month only for a facility that turned it on."""
    assert 'href="/d/1/month"' not in client.get("/d/1/sheet").get_data(as_text=True)

    client.post("/d/1/settings/monthly-view", data={"enabled": "1"})

    assert 'href="/d/1/month"' in client.get("/d/1/sheet").get_data(as_text=True)


def test_turn_on_with_next_month_lands_on_month_page(client: FlaskClient) -> None:
    resp = client.post(
        "/d/1/settings/monthly-view", data={"enabled": "1", "next": "month"}
    )
    assert resp.headers["Location"].endswith("/d/1/month")

    resp = client.post(
        "/d/1/settings/monthly-view", data={"enabled": "1", "next": "elsewhere"}
    )
    assert resp.headers["Location"].endswith("/d/1/settings")


def test_month_page_totals_worked_hours(client: FlaskClient, db: str) -> None:
    """A worked Sunday full counts 11; a Sunday on leave claims nothing."""
    _save_rn1_week(db, "2026-06-07", [ShiftState.FULL] + [ShiftState.REST] * 6)
    _save_rn1_week(db, "2026-06-14", [ShiftState.LEAVE] + [ShiftState.REST] * 6)

    body = client.get("/d/1/month/2026-06").get_data(as_text=True)

    row = re.search(r'<tr data-nurse="RN1">(.*?)</tr>', body, re.S)
    assert row is not None
    premium = re.search(r'data-total="premium"[^>]*>\s*(\d+)', row.group(1))
    assert premium is not None and premium.group(1) == "11"


def test_month_page_shades_a_weekend_off_crossing_the_months_end(
    client: FlaskClient, db: str
) -> None:
    """Feb 2026 ends Sat 28; with March's first week stored, Fri+Sat shade."""
    rest_end = [ShiftState.AM] * 5 + [ShiftState.REST] * 2
    rest_start = [ShiftState.REST] * 2 + [ShiftState.AM] * 5
    _save_rn1_week(db, "2026-02-22", rest_end)
    _save_rn1_week(db, "2026-03-01", rest_start)

    body = client.get("/d/1/month/2026-02").get_data(as_text=True)

    row = re.search(r'<tr data-nurse="RN1">(.*?)</tr>', body, re.S)
    assert row is not None and row.group(1).count("is-weekend-off") == 2


# What one month view of five stored weeks runs today, counted at the driver:
# resolving the unit (3), the month's weeks (3), the holiday marks (1), the
# lookback before the oldest week (3), the carry-over count, the last-off
# answers and the ever-rostered names (2 + 2 + 2), and the pool's per-request
# plumbing (liveness check, owner scope, reset: 3). 19 in all, however many
# weeks the month shows. The ceiling leaves a little room; reading each
# week's history on its own would add about ten per week and fail it.
_MONTH_QUERY_CEILING = 22


def test_month_page_reads_month_in_a_bounded_number_of_queries(
    client: FlaskClient, db: str, query_log: list[str]
) -> None:
    """Month warnings batch one history/holiday pass across all shown weeks."""
    for week in (
        "2026-08-02",
        "2026-08-09",
        "2026-08-16",
        "2026-08-23",
        "2026-08-30",
    ):
        _save_extra_week(db, week)

    query_log.clear()
    page = client.get("/d/1/month/2026-08")

    assert page.status_code == 200
    assert len(query_log) <= _MONTH_QUERY_CEILING, "\n".join(query_log)
