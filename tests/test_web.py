"""Tests for the web interface (build-plan W1).

These drive the Flask app through its test client against the real (local
Supabase) Postgres database, truncated per test and seeded via the CLI exactly
as tests/test_cli.py does. They prove each read-only
page renders the right data, and that bad input (unknown facility, unsaved week,
malformed date) is a clean 404 rather than a stack trace.
"""

import datetime
import json
import logging
import re
import time
import uuid
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.exceptions import HTTPException

import web
from app import cli, service, store
from engine import (
    DayOffRequest,
    InfeasibleResult,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
    SolverTimedOut,
    SolveStats,
)
from tests.conftest import _TEAM, OWNER, _run
from web import auth, create_app, i18n, logging_config
from web.views import (
    _last_off_chips,
    _parse_carry_streak,
    _parse_off_entries,
    _prev_saturday_full_for,
    _seam_saturday,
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
    conn = store.connect(db)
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


def test_hub_links_to_team_and_weeks(client: FlaskClient) -> None:
    # The hub stays lean: it shows tile counts and links to the Team and Past
    # weeks pages, not the full team/list inline.
    resp = client.get("/facility/Aranos")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "7 staff" in body  # the Team tile's count
    assert "/facility/Aranos/team" in body
    assert "/facility/Aranos/weeks" in body
    # The latest week still links through to its own roster page.
    assert f"/facility/Aranos/week/{_SUNDAY}" in body


def test_team_page_lists_the_team(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/team")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "SRN1" in body and "RN1" in body
    assert "/facility/Aranos/team/SRN1/edit" in body  # each row links to edit


def test_weeks_page_lists_saved_weeks(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/weeks")
    assert resp.status_code == 200
    assert f"/facility/Aranos/week/{_SUNDAY}" in resp.data.decode()


def test_roster_page_renders_visual_grid(client: FlaskClient) -> None:
    resp = client.get(f"/facility/Aranos/week/{_SUNDAY}")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "SRN1" in body  # a nurse row
    assert "Week of" in body
    assert "cell-" in body  # at least one colour-coded shift cell
    assert "Key" in body  # the legend is present


def test_roster_grid_labels_every_rank_band(client: FlaskClient) -> None:
    """Each rank band is named — including the first (topmost) one.

    The separator row used to skip the first group, so the highest rank sat
    unlabeled while the bands below were named (2026-07-14 onboarding
    critique, P2).
    """
    body = client.get(f"/facility/Aranos/week/{_SUNDAY}").data.decode()
    assert body.count('class="rank-sep"') == 3  # one label per band: SRN, RN, EN
    assert ">SRN</td>" in body  # the top band, previously the unlabeled one


def test_unknown_facility_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Nope").status_code == 404


def test_unsaved_week_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/week/2099-01-04").status_code == 404


def test_bad_date_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/week/not-a-date").status_code == 404


# --- W2a: generate a week from the browser --------------------------------


def test_generate_form_shows_a_week(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/generate")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Generate roster" in body  # the submit button
    assert "Which week?" in body


def test_generate_page_states_day_shift_scope(client: FlaskClient) -> None:
    """v1 rosters the day shift only (night duty is v2) — the page must SAY so.

    Found live 2026-07-13: the first external user marked up her NIGHT team's
    week and read the capacity banner as nonsense, because nothing on the page
    says the tool builds the 07:00–19:00 day roster.
    """
    html = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert "07:00" in html and "19:00" in html
    assert "Night duty" in html


def test_generate_day_scope_note_is_translated(client: FlaskClient) -> None:
    client.get("/language/af")  # sets the language cookie
    html = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert "dagrooster" in html


def test_generate_creates_roster_and_redirects(client: FlaskClient) -> None:
    # The seeded week is _SUNDAY; generate the *next* Sunday, which is free.
    resp = client.post("/facility/Aranos/generate", data={"week": "2026-06-07"})
    assert resp.status_code == 302
    assert "/facility/Aranos/week/2026-06-07" in resp.headers["Location"]
    # Following the redirect renders the freshly saved roster grid.
    followed = client.get(resp.headers["Location"])
    assert followed.status_code == 200
    assert b"cell-" in followed.data


def test_generate_duplicate_week_is_friendly(client: FlaskClient) -> None:
    # _SUNDAY was already generated by the fixture — no silent overwrite, no crash.
    resp = client.post("/facility/Aranos/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    assert b"already done" in resp.data


def test_generate_page_renders_for_an_empty_team(dsn: str) -> None:
    # Zero-nurse department = normal onboarding state (created, team not added
    # yet) — the generate form must still render cleanly, not crash.
    assert _run(dsn, "add-facility", "Empty") == 0
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    resp = app.test_client().get("/facility/Empty/generate")
    assert resp.status_code == 200


def test_generate_post_on_an_empty_team_shows_the_engine_error(dsn: str) -> None:
    # A POST on an empty team must reach the engine and show its own
    # validation error, never a crash.
    assert _run(dsn, "add-facility", "Empty") == 0
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    resp = app.test_client().post("/facility/Empty/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "nurse pool is empty" in body  # engine's own InvalidRosterInput message


def test_roster_page_shows_engine_warnings(client: FlaskClient) -> None:
    """The saved-week page lists the engine's advisory warnings (spec §7).

    Warnings are derivable from the stored grid + team + config, so they are
    recomputed at view time — no schema change, and weeks saved before this
    feature existed get them too. "Sunday duty:" appears on every real week
    (the coverage floor guarantees Sunday workers), so it is the stable probe.
    """
    resp = client.get(f"/facility/Aranos/week/{_SUNDAY}")
    assert resp.status_code == 200
    assert b"Sunday duty" in resp.data


def test_prev_saturday_full_for_reads_prior_week(db: str) -> None:
    """The view-time H9 seam flag (spec H9 amendment): mirrors
    app.service._seam_inputs_for's prev_saturday_full derivation, but
    read-only, and tolerant of a missing prior week rather than raising.

    Engineering a real chained seam *pair* through this fixture is
    impractical at zero slack (see _TEAM's docstring above), so this tests
    the helper's derivation directly; the seam warning path itself is
    asserted against a real solved grid in
    tests/test_forced_pairs.py::test_seam_pair_is_warned_by_name.
    """
    conn = store.connect(db)
    dept_id = _department_id(conn, "Aranos")
    sunday = datetime.date.fromisoformat(_SUNDAY)

    # No week stored before _SUNDAY (the fixture's only saved week) -> the
    # flag reads empty rather than raising (cold start / a gap).
    assert _prev_saturday_full_for(conn, dept_id, sunday) == {}

    # _SUNDAY is the immediately-prior week for the following Sunday -> its
    # Saturday column (grid index 6) becomes the seam flag.
    prior = store.load_roster(conn, dept_id, sunday)
    expected = {name: sched[6] is ShiftState.FULL for name, sched in prior.grid.items()}
    next_week = sunday + datetime.timedelta(days=7)
    assert _prev_saturday_full_for(conn, dept_id, next_week) == expected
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


def test_cadence_facts_for_reads_stored_history(db: str) -> None:
    """The view-time overdue-rotation facts (design 2026-09-09-rotation-
    fairness-design.md §3-§4): the read-only twin of ``_prev_saturday_full_for``
    for the four cadence facts, which are no more derivable from one stored
    grid than the H9 seam flag is.

    Tolerant of no history at all (cold start → nothing to calibrate against,
    so no nurse is judged overdue), and calibrated from the team's own
    observed rate once weeks accumulate.
    """
    conn = store.connect(db)
    dept_id = _seed_cadence_facility(conn, weeks=0)
    first = datetime.date.fromisoformat(_SUNDAY)

    cold = service.cadence_facts_for(conn, dept_id, _CADENCE_TEAM, first)
    assert cold.sunday_cycle_weeks is None
    assert cold.weeks_since_full_sunday == {}

    for n in range(5):
        store.save_roster(
            conn,
            dept_id,
            _sunday_week(first + datetime.timedelta(days=7 * n), _CADENCE_SUNDAYS),
        )
    facts = service.cadence_facts_for(
        conn, dept_id, _CADENCE_TEAM, first + datetime.timedelta(days=35)
    )
    # 3 floor nurses, 1 full Sunday observed per week -> ceil(3 / 1.0) = 3.
    assert facts.sunday_cycle_weeks == 3
    # A took the newest week's full Sunday; B and C appear in all 5 read weeks
    # without one, so both sit at appearances + 1 = 6.
    assert facts.weeks_since_full_sunday == {"A": 1, "B": 6, "C": 6}
    conn.close()


def test_roster_page_shows_the_overdue_sunday_warning(
    db: str, client: FlaskClient
) -> None:
    """The overdue-rotation warnings actually reach the page (final-review gap).

    ``_week_warnings`` recomputes warnings at view time, so a fact it does not
    re-derive is a warning that silently never fires — which is exactly what
    happened to these two until the cadence facts were threaded through. Six
    lopsided weeks put B and C at 6 weeks without a full Sunday against a
    3-week observed cadence (past the 1.5x margin), so the last week's page
    must name them.
    """
    conn = store.connect(db)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()

    last = datetime.date.fromisoformat(_SUNDAY) + datetime.timedelta(days=35)
    resp = client.get(f"/facility/Cadence/week/{last.isoformat()}")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    # The apostrophe in "hasn't" is HTML-escaped by Jinja — probe the rest.
    assert "had a full Sunday in 6 weeks" in body, body
    assert "B: hasn" in body and "C: hasn" in body


# ---------------------------------------------------------------------------
# Team-page rotation summary (brainstormed 2026-09-10 — plain-English
# Sunday/weekend-off fairness lines, a display feature, not a spec warning)
# ---------------------------------------------------------------------------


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
    conn = store.connect(db)
    dept_id = _seed_cadence_facility(conn, weeks=0)
    assert service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, None) == {}
    conn.close()


def test_rotation_summary_shows_raw_counts_when_on_track(db: str) -> None:
    """One stored week isn't enough elapsed time to flag anyone overdue on
    either axis — but the raw counts still show.

    Structural facts only: rendering them into a sentence is web.i18n's job
    (see tests/test_i18n.py), so the strings live and stay correct in both
    languages instead of only English."""
    conn = store.connect(db)
    dept_id = _seed_cadence_facility(conn, weeks=1)
    latest = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY))

    summaries = service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, latest)

    assert summaries["A"].sunday_window_weeks == 4
    assert summaries["A"].sunday_fulls == 1
    assert summaries["A"].sunday_halves == 0
    assert summaries["A"].sunday_overdue_weeks is None
    assert summaries["A"].sunday_cycle_weeks is None
    assert summaries["B"].sunday_fulls == 0
    assert summaries["B"].sunday_halves == 0
    assert summaries["B"].sunday_overdue_weeks is None
    assert summaries["B"].weekend_count == 0
    assert summaries["B"].weekend_overdue_weeks is None
    conn.close()


def test_rotation_summary_flags_sunday_overdue_with_no_claimed_cause(
    db: str,
) -> None:
    """B and C never take a full Sunday across 6 lopsided weeks — overdue past
    the 3-week observed cadence — but every one of those Sundays was engine-
    chosen rest (never her own request), so no cause is claimed."""
    conn = store.connect(db)
    dept_id = _seed_cadence_facility(conn, weeks=6)
    last = datetime.date.fromisoformat(_SUNDAY) + datetime.timedelta(days=35)
    latest = store.load_roster(conn, dept_id, last)

    summaries = service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, latest)

    assert summaries["B"].sunday_overdue_weeks == 7
    assert summaries["B"].sunday_cycle_weeks == 3
    assert summaries["B"].sunday_self_requested_misses == 0
    conn.close()


def test_rotation_summary_flags_sunday_overdue_with_self_requested_cause(
    db: str,
) -> None:
    """B is overdue on full Sundays, and 3 of her last 4 Sundays were her own
    D(r)/leave pin, not the roster's doing — the note must say so."""
    conn = store.connect(db)
    first = datetime.date.fromisoformat(_SUNDAY)
    _facility_id, dept_id = store.save_combined_facility(
        conn, OWNER, "SelfCause", _CADENCE_TEAM
    )
    b_sundays = [
        ShiftState.REST,
        ShiftState.REST,
        ShiftState.REST_REQUESTED,
        ShiftState.REST_REQUESTED,
        ShiftState.REST_REQUESTED,
        ShiftState.REST,
    ]
    for n, b_state in enumerate(b_sundays):
        store.save_roster(
            conn,
            dept_id,
            _sunday_week(
                first + datetime.timedelta(days=7 * n),
                {"A": ShiftState.FULL, "B": b_state, "C": ShiftState.REST},
            ),
        )
    latest = store.load_roster(conn, dept_id, first + datetime.timedelta(days=35))

    summaries = service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, latest)

    assert summaries["B"].sunday_overdue_weeks == 7
    assert summaries["B"].sunday_cycle_weeks == 3
    assert summaries["B"].sunday_self_requested_misses == 3
    assert summaries["B"].sunday_window_weeks == 4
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
    conn = store.connect(db)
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

    summaries = service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, latest)

    assert summaries["B"].weekend_overdue_weeks == 5
    assert summaries["B"].weekend_cycle_weeks == 3
    assert summaries["B"].weekend_teed_up is False
    conn.close()


def test_rotation_summary_names_the_open_block_when_teed_up(db: str) -> None:
    """B never rests a weekend day for 4 weeks, then rests Fri+Sat in the
    latest week — overdue, but mid-block, so the wording names the open
    block instead of just the gap."""
    conn = store.connect(db)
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

    summaries = service.rotation_summary_for(conn, dept_id, _CADENCE_TEAM, latest)

    assert summaries["B"].weekend_teed_up is True
    assert summaries["B"].weekend_overdue_weeks is not None
    conn.close()


def test_rotation_summary_excludes_the_srn(db: str) -> None:
    """The SRN's schedule is fixed (4-7, off weekends) and outside S16/S17 —
    she never appears in the rotation summary."""
    conn = store.connect(db)
    team = _CADENCE_TEAM + [Nurse("Chief", Rank.SRN)]
    dept_id = _seed_cadence_facility_with_team(conn, weeks=1, team=team)
    latest = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY))

    summaries = service.rotation_summary_for(conn, dept_id, team, latest)

    assert "Chief" not in summaries
    conn.close()


def test_team_page_shows_rotation_summary_for_overdue_nurse(
    db: str, client: FlaskClient
) -> None:
    """The Team page surfaces the same fairness facts as the roster-page
    warning, but in plain English with the raw counts alongside."""
    conn = store.connect(db)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()

    resp = client.get("/facility/Cadence/team")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sunday shifts (last 4 weeks): 0 full day, 0 half day" in body, body
    assert "had a full-day Sunday in 7 weeks" in body, body
    assert "about every 3 weeks" in body, body


def test_team_page_shows_rotation_summary_in_afrikaans(
    db: str, client: FlaskClient
) -> None:
    """The rotation summary is a display feature like any other page text —
    switching to Afrikaans must translate it too, not just the page chrome
    around it (the 2026-09-10 feature shipped this English-only; see
    tests/test_i18n.py for the rendering unit tests this gap prompted)."""
    conn = store.connect(db)
    _seed_cadence_facility(conn, weeks=6)
    conn.close()
    client.set_cookie("lang", "af")

    resp = client.get("/facility/Cadence/team")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sunday shifts (last 4 weeks)" not in body, body
    assert "had a full-day Sunday in 7 weeks" not in body, body
    assert "7" in body and "3" in body, body


def test_team_page_has_no_rotation_summary_before_any_week_is_generated(
    db: str, client: FlaskClient
) -> None:
    """Cold start: a team with no stored weeks yet renders cleanly, with
    nothing to summarize — no crash, no fabricated badge."""
    conn = store.connect(db)
    store.save_combined_facility(conn, OWNER, "NoWeeksYet", _CADENCE_TEAM)
    conn.close()

    resp = client.get("/facility/NoWeeksYet/team")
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


def test_generate_flashes_the_quality_note(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cut-short solve's note is flashed once at generation time (spec §7).

    The note describes the solve run, not the roster — it is not derivable
    from the stored grid, so the redirect must carry it via flash or it is
    lost (exactly how the 2026-07-06 live decay went unnoticed). The service
    is stubbed: starving the real solver through three layers would make the
    test slow and flaky, and the flash plumbing is what's under test.
    """
    # No apostrophes: Jinja autoescape would render them as &#39; and the
    # byte-level assertion below would miss a real render.
    note = "The solver ran out of time arranging the shifts for this week."
    canned = RosterOutput(
        week_start=datetime.date.fromisoformat(_SUNDAY),
        grid={"RN1": [ShiftState.REST] * 7},
        weekly_hours={"RN1": 0},
        ending_streak={"RN1": 0},
        coverage=[],
        warnings=[],
        quality_note=note,
    )
    monkeypatch.setattr(service, "generate_week", lambda *a, **k: canned)
    # The redirect lands on _SUNDAY's page, which the fixture already saved —
    # the stub only supplies the note; the page renders the stored week.
    resp = client.post(
        "/facility/Aranos/generate", data={"week": _SUNDAY}, follow_redirects=True
    )
    assert resp.status_code == 200
    assert note.encode() in resp.data


def test_generate_infeasible_shows_honest_screen(db: str, client: FlaskClient) -> None:
    # One EN cannot satisfy the RN floor — an honest explanation, not a roster.
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    resp = client.post("/facility/Tiny/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    assert b"staffed legally" in resp.data


def test_infeasible_reason_is_translated(db: str, client: FlaskClient) -> None:
    """The refusal reason renders from the i18n catalog in the reader's
    language — an AF reader must not get the engine's English paragraph
    (first-external-user finding, 2026-07-16)."""
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    client.get("/language/af")  # sets the language cookie
    resp = client.post("/facility/Tiny/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    # A 1-nurse team trips precheck's team_too_small; AF copy from the catalog:
    assert "Onderbemanning".encode() in resp.data
    assert b"Understaffing" not in resp.data  # the engine's English is gone


# --- W2c: the off-grid marks survive every non-success outcome -------------
# The marks live only in the page's DOM until submit, so any server-rendered
# re-show starts blank unless the view stamps them back (data-state/data-leave
# rehydration, originally PR #48, removed with the target machinery in PR #52
# and reinstated here). A nurse who marked a full grid and hit a refusal or an
# error must never have to re-enter it (found live verifying PR #55).


def test_infeasible_go_back_carries_the_off_entries(
    db: str, client: FlaskClient
) -> None:
    # One EN cannot satisfy the RN floor, so this POST lands on the refusal
    # page. Its "Go back and adjust" link must carry the submitted off values
    # as query parameters (pipe URL-encodes to %7C) so the form can repaint.
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    resp = client.post(
        "/facility/Tiny/generate",
        data={"week": _SUNDAY, "off": ["Solo|2026-06-01|requested"]},
    )
    assert resp.status_code == 200
    assert b"staffed legally" in resp.data  # sanity: this IS the refusal page
    assert b"off=Solo%7C2026-06-01%7Crequested" in resp.data


def test_generate_get_rehydrates_off_marks_from_query(client: FlaskClient) -> None:
    # The refusal page's go-back link is a plain GET; the form must repaint
    # the marks it carries — a requested day and a typed leave day alike.
    resp = client.get(
        "/facility/Aranos/generate?week=2026-06-07"
        "&off=RN1|2026-06-08|requested&off=EN2|2026-06-09|leave:sick"
    )
    assert resp.status_code == 200
    page = resp.data.decode()
    assert re.search(
        r'data-nurse="RN1"\s+data-date="2026-06-08"[^>]*data-state="requested"', page
    )
    assert re.search(
        r'data-nurse="EN2"\s+data-date="2026-06-09"[^>]*'
        r'data-state="leave" data-leave="sick"',
        page,
    )


def test_generate_grid_offers_a_row_select_per_nurse(client: FlaskClient) -> None:
    """Each nurse's name in the off-grid is a control that selects her whole
    week, so a full week of leave is two taps instead of ~21."""
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert page.count('class="row-select"') == 7  # the seeded team
    assert re.search(r'<button[^>]*class="row-select"[^>]*data-row="RN1"', page)


def test_generate_grid_has_a_bulk_action_bar(client: FlaskClient) -> None:
    """The bar that appears once cells are selected is server-rendered and
    starts hidden — the JS only toggles it, so no-JS loses nothing it had."""
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert 'id="bulkBar"' in page
    assert re.search(r'<div[^>]*id="bulkBar"[^>]*hidden', page)


def test_generate_leave_sheet_offers_requested_off(client: FlaskClient) -> None:
    """Bulk-marking requested days off matters as much as leave, so the sheet
    offers it alongside the leave types (it was leave-only before)."""
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert 'data-type="requested"' in page
    assert "Requested day off" in page


def test_generate_row_select_carries_the_nurse_name_not_an_index(
    client: FlaskClient,
) -> None:
    """The row control keys off the name the cells already carry, so the two
    can never drift apart (the cells' data-nurse is the submit key)."""
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    for nurse_name, _rank in _TEAM:
        assert f'data-row="{nurse_name}"' in page


def test_generate_get_rejects_malformed_off_param(client: FlaskClient) -> None:
    # Off values only ever come from links this app built itself, so a
    # malformed one is tampering — the same clean 400 as the POST parser.
    resp = client.get("/facility/Aranos/generate?week=2026-06-07&off=garbage")
    assert resp.status_code == 400


def test_generate_error_reshow_keeps_the_off_marks(client: FlaskClient) -> None:
    # A request naming an unknown nurse is a real InvalidRosterInput: the view
    # re-shows the form with the error banner — and every valid mark intact.
    resp = client.post(
        "/facility/Aranos/generate",
        data={
            "week": "2026-06-07",
            "off": ["Ghost|2026-06-08|requested", "RN1|2026-06-08|requested"],
        },
    )
    assert resp.status_code == 200
    assert b"Ghost" in resp.data  # the validation error is shown
    assert re.search(
        r'data-nurse="RN1"\s+data-date="2026-06-08"[^>]*data-state="requested"',
        resp.data.decode(),
    )


def test_generate_already_done_reshow_keeps_the_off_marks(
    client: FlaskClient,
) -> None:
    # The fixture already stored _SUNDAY, so this POST re-shows the form with
    # the "already generated" note — the marks must survive that path too.
    resp = client.post(
        "/facility/Aranos/generate",
        data={"week": _SUNDAY, "off": ["EN1|2026-06-02|leave:annual"]},
    )
    assert resp.status_code == 200
    assert re.search(
        r'data-nurse="EN1"\s+data-date="2026-06-02"[^>]*'
        r'data-state="leave" data-leave="annual"',
        resp.data.decode(),
    )


def test_generate_across_a_gap_explains_instead_of_crashing(
    client: FlaskClient,
) -> None:
    # Only _SUNDAY (2026-05-31) is stored. Asking for 2026-06-14 skips the
    # contiguous week (06-07), so the streak carried from 05-31 would be stale.
    # The service refuses (CarryOverGapError); the web layer must turn that into a
    # plain-language nudge, not a 500 — and point the form at the week to do next.
    resp = client.post("/facility/Aranos/generate", data={"week": "2026-06-14"})
    assert resp.status_code == 200  # not a redirect (nothing was saved) and not a crash
    assert b"week by week" in resp.data  # the honest carry-over-gap explanation
    # The form has been switched to the contiguous week that must be rostered first.
    assert b'value="2026-06-07"' in resp.data
    # Nothing was persisted for the gap week — it is still un-rostered.
    assert client.get("/facility/Aranos/week/2026-06-14").status_code == 404


def test_generate_before_a_stored_week_explains_and_moves_forward(
    client: FlaskClient,
) -> None:
    """Weeks are planned strictly forward (decision 013). _SUNDAY is stored, so
    the week before it can't be planned: a plain-language nudge, the form moved
    to the one week that can be, and nothing saved — never a crash."""
    resp = client.post("/facility/Aranos/generate", data={"week": "2026-05-24"})
    assert resp.status_code == 200
    assert b"weeks are planned in order" in resp.data
    assert b'value="2026-06-07"' in resp.data
    assert client.get("/facility/Aranos/week/2026-05-24").status_code == 404


def test_sheet_generate_before_a_stored_week_explains(client: FlaskClient) -> None:
    resp = client.post("/facility/Aranos/sheet/generate", data={"week": "2026-05-24"})
    assert resp.status_code == 200
    assert b"weeks are planned in order" in resp.data
    assert client.get("/facility/Aranos/week/2026-05-24").status_code == 404


def test_generate_seam_holds_across_two_weeks(client: FlaskClient) -> None:
    # Two consecutive weeks both generate through the web layer (the seam loads
    # week N-1's ending streak as week N's carry-over inside the service).
    first = client.post("/facility/Aranos/generate", data={"week": "2026-06-07"})
    assert first.status_code == 302
    second = client.post("/facility/Aranos/generate", data={"week": "2026-06-14"})
    assert second.status_code == 302
    assert "/facility/Aranos/week/2026-06-14" in second.headers["Location"]


# --- W2b: parsing the "who's off" grid into engine pins -------------------
# Unit tests of the parsing logic — deterministic and solve-free. The
# POST -> generate -> persist path is covered by the W2a tests above, and the
# engine's own tests prove a D(r)/leave pin is honoured (H2); doing a full
# solve here too made these flaky under load (a slow solve hit the timeout
# guard and returned a clean 200 instead of a 302).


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


# --- W3: team management (create facility, add nurse) ----------------------


def test_create_facility_redirects_and_lists_it(client: FlaskClient) -> None:
    resp = client.post("/facility/new", data={"name": "Outapi"})
    assert resp.status_code == 302
    assert "/facility/Outapi" in resp.headers["Location"]
    # A brand-new facility has no team, so its hub sends her to the register —
    # the one screen where the work starts (design 2026-08-20 §8).
    page = client.get("/facility/Outapi", follow_redirects=True)
    assert page.status_code == 200
    assert "Off Duty Register" in page.get_data(as_text=True)
    assert "No nurses yet" in client.get("/facility/Outapi/team").get_data(as_text=True)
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


def test_create_combined_facility_lands_on_the_roster_hub(
    client: FlaskClient,
) -> None:
    """The combined path is unchanged: the hub is the roster hub, not the landing."""
    resp = client.post(
        "/facility/new",
        data={"name": "Outapi", "kind": "combined"},
    )
    assert resp.status_code == 302
    # Combined → the roster unit itself, which (teamless) opens on its register;
    # departmental → the departments landing. The distinction is what's tested.
    hub = client.get("/facility/Outapi", follow_redirects=True).get_data(as_text=True)
    assert "/facility/Outapi/departments/new" not in hub  # not the landing
    assert "Off Duty Register" in hub  # the roster unit's own screen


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
    landing = client.get("/facility/KatuturaH").get_data(as_text=True)
    assert "/facility/KatuturaH/departments/new" in landing  # the add-department link


def test_add_department_form_renders(client: FlaskClient) -> None:
    """The add-department form (GET) renders its name field."""
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    body = client.get("/facility/KH/departments/new").get_data(as_text=True)
    assert "/facility/KH/departments/new" in body  # the form posts to itself
    assert 'name="name"' in body


def test_add_department_creates_it_and_shows_it_on_the_landing(
    client: FlaskClient, conn: store.Connection
) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    resp = client.post(
        "/facility/KH/departments/new",
        data={"name": "ICU"},
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["ICU"]
    assert "ICU" in client.get("/facility/KH").get_data(as_text=True)


def test_add_department_blank_name_is_rejected(client: FlaskClient) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    resp = client.post(
        "/facility/KH/departments/new",
        data={"name": "  "},
    )
    assert resp.status_code == 200
    assert b"enter a department name" in resp.data.lower()


def test_add_department_on_a_combined_facility_is_404(client: FlaskClient) -> None:
    """A combined facility *is* its single department — nothing to add to."""
    assert client.get("/facility/Aranos/departments/new").status_code == 404
    assert (
        client.post(
            "/facility/Aranos/departments/new",
            data={"name": "ICU"},
        ).status_code
        == 404
    )


def test_departments_landing_lists_several_departments(client: FlaskClient) -> None:
    client.post("/facility/new", data={"name": "KH", "kind": "departmental"})
    for dept in ("ICU", "Maternity"):
        client.post(
            "/facility/KH/departments/new",
            data={"name": dept},
        )
    landing = client.get("/facility/KH").get_data(as_text=True)
    assert "ICU" in landing and "Maternity" in landing


# --- Phase 3: departments section + nested per-department URLs ----------------


def _make_departmental(client: FlaskClient, facility: str, *departments: str) -> None:
    """Create a departmental facility and add the named wards."""
    client.post("/facility/new", data={"name": facility, "kind": "departmental"})
    for dept in departments:
        client.post(
            f"/facility/{facility}/departments/new",
            data={"name": dept},
        )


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

    maternity = client.get("/facility/KH/d/Maternity/team").get_data(as_text=True)
    assert "MidwifeM" in maternity  # the nurse we put in Maternity

    icu = client.get("/facility/KH/d/ICU/team").get_data(as_text=True)
    assert "MidwifeM" not in icu  # ICU is a different, disjoint unit


def test_every_unit_view_nests_for_a_departmental_ward(
    client: FlaskClient, conn: store.Connection
) -> None:
    """The whole per-department surface — not just team — resolves under
    ``/d/<department>/``, and a nested POST writes to that ward and returns nested."""
    _make_departmental(client, "KH", "ICU")
    base = "/facility/KH/d/ICU"
    for path in (
        "/team",
        "/weeks",
        "/settings",
        "/generate",
        "/team/add",
        "/carry-over",
    ):
        assert client.get(base + path).status_code == 200, path

    resp = client.post(base + "/team/add", data={"nurse_name": "RN_A", "rank": "RN"})
    assert resp.status_code == 302
    # nested redirect — back to this ward's own fresh add form (save & add another)
    assert resp.headers["Location"].endswith("/facility/KH/d/ICU/team/add")

    fac = store.load_facility_by_name(conn, OWNER, "KH")
    dept = store.load_department(conn, store.list_departments(conn, fac.id)[0][0])
    assert [n.name for n in dept.nurses] == ["RN_A"]  # written into ICU

    assert client.get(base + "/team/RN_A/edit").status_code == 200  # nested edit


def test_departments_landing_links_each_ward_to_its_nested_hub(
    client: FlaskClient,
) -> None:
    """Each ward on the landing is a link into its own nested roster hub."""
    _make_departmental(client, "KH", "ICU", "Maternity")
    landing = client.get("/facility/KH").get_data(as_text=True)
    assert "/facility/KH/d/ICU" in landing
    assert "/facility/KH/d/Maternity" in landing


def test_a_departmental_ward_can_be_rostered_end_to_end(
    client: FlaskClient,
) -> None:
    """The headline Phase 3 behaviour: a departmental ward generates, shows, and
    deletes a week entirely through its nested URLs."""
    _make_departmental(client, "KH", "ICU")
    base = "/facility/KH/d/ICU"
    for nurse_name, rank in _TEAM:
        client.post(base + "/team/add", data={"nurse_name": nurse_name, "rank": rank})

    gen = client.post(base + "/generate", data={"week": _SUNDAY})
    assert gen.status_code == 302
    assert gen.headers["Location"].endswith(f"{base}/week/{_SUNDAY}")

    assert client.get(f"{base}/week/{_SUNDAY}").status_code == 200  # nested view

    deleted = client.post(f"{base}/week/{_SUNDAY}/delete")
    assert deleted.status_code == 302
    assert client.get(f"{base}/week/{_SUNDAY}").status_code == 404  # gone


def test_nested_pages_emit_nested_links_never_broken_flat_ones(
    client: FlaskClient,
) -> None:
    """Links rendered on a nested ward page carry the ``/d/<department>/`` prefix.

    Before the ``url_kwargs`` switch, a ward page built links from the department's
    *own* name (``/facility/ICU/team``) — a facility named "ICU" that does not
    exist. Prove every emitted unit link is the real nested one instead.
    """
    _make_departmental(client, "KH", "ICU")
    # A teamless ward opens on the register instead of the hub (design
    # 2026-08-20 §8); this test is about link *shape*, so give it a team.
    client.post(
        "/facility/KH/d/ICU/team/add",
        data={"nurse_name": "RN1", "rank": "RN"},
    )

    hub = client.get("/facility/KH/d/ICU").get_data(as_text=True)
    # The always-present hub tiles carry the nested prefix.
    assert "/facility/KH/d/ICU/team" in hub
    assert "/facility/KH/d/ICU/weeks" in hub
    assert "/facility/KH/d/ICU/settings" in hub
    assert 'href="/facility/ICU/' not in hub  # never the broken by-dept-name link

    team = client.get("/facility/KH/d/ICU/team").get_data(as_text=True)
    assert "/facility/KH/d/ICU/team/add" in team
    assert 'href="/facility/ICU/' not in team


def test_combined_facility_links_stay_flat(client: FlaskClient) -> None:
    """The combined path is untouched: its pages still link with flat URLs."""
    hub = client.get("/facility/Aranos").get_data(as_text=True)
    assert "/facility/Aranos/team" in hub
    assert "/facility/Aranos/d/" not in hub  # combined never nests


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

    resp = client.post("/facility/Clinic/delete", data={"confirm_name": "Clinic"})
    assert resp.status_code == 302
    with pytest.raises(KeyError):
        store.load_facility_by_name(conn, OWNER, "Clinic")  # gone
    store.load_facility_by_name(conn, OWNER, "KH")  # neighbour untouched (no raise)


def test_deleting_a_department_removes_only_that_ward(
    client: FlaskClient, conn: store.Connection
) -> None:
    """Deleting one ward leaves the facility and its other wards intact."""
    _make_departmental(client, "KH", "ICU", "Maternity")
    resp = client.post("/facility/KH/d/ICU/delete", data={"confirm_name": "ICU"})
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["Maternity"]


def test_department_delete_requires_the_typed_name(
    client: FlaskClient, conn: store.Connection
) -> None:
    """A confirmation that doesn't match the department name deletes nothing."""
    _make_departmental(client, "KH", "ICU")
    resp = client.post("/facility/KH/d/ICU/delete", data={"confirm_name": "nope"})
    assert resp.status_code == 200  # re-shown with an error
    assert "match" in resp.get_data(as_text=True).lower()
    fac = store.load_facility_by_name(conn, OWNER, "KH")
    assert [n for _i, n in store.list_departments(conn, fac.id)] == ["ICU"]  # kept


def test_department_delete_confirm_page_renders(client: FlaskClient) -> None:
    """GET shows the ward's confirm page: names it, warns, asks it be typed back."""
    _make_departmental(client, "KH", "ICU")
    body = client.get("/facility/KH/d/ICU/delete").get_data(as_text=True)
    assert "cannot be undone" in body.lower()
    assert 'name="confirm_name"' in body
    assert "ICU" in body


def test_department_delete_is_404_on_a_combined_facility(client: FlaskClient) -> None:
    """A combined facility has no departments to delete individually."""
    assert client.get("/facility/Aranos/d/Aranos/delete").status_code == 404


def test_ward_settings_offers_department_delete_and_landing_offers_facility_delete(
    client: FlaskClient,
) -> None:
    """The danger zone matches the level: a ward deletes itself; the building is
    deleted from the departments landing; a combined facility deletes itself."""
    _make_departmental(client, "KH", "ICU")

    ward_settings = client.get("/facility/KH/d/ICU/settings").get_data(as_text=True)
    assert 'href="/facility/KH/d/ICU/delete"' in ward_settings  # delete this ward
    assert 'href="/facility/KH/delete"' not in ward_settings  # not the whole building

    landing = client.get("/facility/KH").get_data(as_text=True)
    assert 'href="/facility/KH/delete"' in landing  # building delete lives here

    combined = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert 'href="/facility/Aranos/delete"' in combined  # unchanged for combined


def test_settings_legal_note_says_fixed_by_law(client: FlaskClient) -> None:
    """The legal-limits note names the law, not "most hours" (critique P3).

    "most hours and most days in a row" read as odd English and hid the *why*;
    the note now says the maximums are fixed by law — matching the Afrikaans,
    which already said "maksimum".
    """
    body = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert "fixed by law" in body
    assert "most hours" not in body


# --- Phase 4: unit header — facility/department breadcrumb ---------------------

# Every roster-unit page (hub, team, weeks, settings, generate, carry-over,
# nurse add/edit) identifies its unit through one shared header partial. The
# ``unit-crumb`` class is that partial's stable hook: present exactly when the
# unit is a ward of a departmental facility, never for a combined one.
_UNIT_PAGES = (
    "",
    "/sheet",
    "/team",
    "/weeks",
    "/settings",
    "/generate",
    "/carry-over",
    "/team/add",
)


def test_departmental_pages_carry_a_facility_breadcrumb(client: FlaskClient) -> None:
    """Every ward page names both levels — 'KH / ICU' — with the facility name
    linking back up to the departments landing (spec: header consistency)."""
    _make_departmental(client, "KH", "ICU")
    client.post(  # a teamless ward redirects off its hub — see _UNIT_PAGES
        "/facility/KH/d/ICU/team/add",
        data={"nurse_name": "RN1", "rank": "RN"},
    )
    for path in _UNIT_PAGES:
        body = client.get(f"/facility/KH/d/ICU{path}").get_data(as_text=True)
        assert 'class="unit-crumb"' in body, path
        assert 'href="/facility/KH"' in body, path  # facility → departments landing
        assert "ICU" in body, path


def test_combined_pages_keep_the_bare_facility_name(client: FlaskClient) -> None:
    """A combined facility keeps today's look: plain name, no breadcrumb."""
    for path in _UNIT_PAGES:
        body = client.get(f"/facility/Aranos{path}").get_data(as_text=True)
        assert "unit-crumb" not in body, path
        assert "Aranos" in body, path
    roster = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert "unit-crumb" not in roster


def test_roster_sheet_names_both_facility_and_department(client: FlaskClient) -> None:
    """The saved-week page — the sheet handed to the matron — is unambiguous:
    it carries the facility *and* the ward, in the page and in the tab title."""
    _make_departmental(client, "KH", "ICU")
    base = "/facility/KH/d/ICU"
    for nurse_name, rank in _TEAM:
        client.post(base + "/team/add", data={"nurse_name": nurse_name, "rank": rank})
    assert client.post(base + "/generate", data={"week": _SUNDAY}).status_code == 302

    body = client.get(f"{base}/week/{_SUNDAY}").get_data(as_text=True)
    assert 'class="unit-crumb"' in body
    assert 'href="/facility/KH"' in body  # printed page still links back up
    title = re.search(r"<title>(.*?)</title>", body, re.S)
    assert title is not None
    assert "KH" in title.group(1) and "ICU" in title.group(1)  # tab disambiguates


def test_add_nurse_appears_on_team(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "New Nurse", "rank": "EN", "midwife": "on"},
    )
    assert resp.status_code == 302
    assert "/facility/Aranos" in resp.headers["Location"]
    # The hub's Team tile reflects the new count; the nurse appears on the Team page.
    assert "8 staff" in client.get("/facility/Aranos").get_data(as_text=True)
    assert "New Nurse" in client.get("/facility/Aranos/team").get_data(as_text=True)


def test_add_nurse_shows_success_message(client: FlaskClient) -> None:
    # System Visibility / Feedback: a saved action confirms itself, it doesn't go
    # silent. Following the redirect renders the flashed success banner.
    resp = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "Flash Nurse", "rank": "EN"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Nurse added" in resp.get_data(as_text=True)


# --- Save & add another (ruling 2026-07-14): entering a team is repeat data
# entry, so a save re-offers a fresh form instead of bouncing to the facility
# hub — a 17-nurse team costs 17 saves, not 17 round-trips through the hub.


def test_add_nurse_returns_to_a_fresh_add_form(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/Aranos/team/add", data={"nurse_name": "New Nurse", "rank": "EN"}
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/facility/Aranos/team/add")


def test_add_nurse_confirms_by_name_on_a_blank_form(client: FlaskClient) -> None:
    # The flash names who was just saved; the re-offered form is blank, not
    # pre-filled with the saved nurse (that would invite a duplicate submit).
    resp = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "New Nurse", "rank": "EN"},
        follow_redirects=True,
    )
    body = resp.get_data(as_text=True)
    assert "Nurse added: New Nurse" in body
    assert 'value="New Nurse"' not in body


def test_add_nurse_form_shows_running_team_count(client: FlaskClient) -> None:
    # The running count is the "where am I?" anchor while entering a whole team.
    body = client.get("/facility/Aranos/team/add").get_data(as_text=True)
    assert "Team so far: 7" in body

    # After a save the re-offered form counts the nurse just added.
    after = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "Nurse Eight", "rank": "EN"},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "Team so far: 8" in after


def test_add_nurse_form_offers_done_exit(client: FlaskClient) -> None:
    # Leaving the add-loop is the user's explicit choice: a Done link to the
    # team page replaces Cancel (the saves already happened — nothing to cancel).
    body = client.get("/facility/Aranos/team/add").get_data(as_text=True)
    assert "Done" in body
    assert "/facility/Aranos/team" in body


def test_add_nurse_in_department_returns_to_its_nested_add_form(
    client: FlaskClient,
) -> None:
    # The save-and-add-another loop must stay inside the ward being staffed.
    _make_departmental(client, "KH", "ICU")
    resp = client.post(
        "/facility/KH/d/ICU/team/add", data={"nurse_name": "RN_A", "rank": "RN"}
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/facility/KH/d/ICU/team/add")


def test_forms_offer_an_exit(client: FlaskClient) -> None:
    # User Control: every form has an obvious way out, not just a submit button.
    # On the add-nurse form the exit is "Done" (saves already happened).
    for path in (
        "/facility/new",
        "/facility/Aranos/team/add",
        "/facility/Aranos/team/SRN1/edit",
        "/facility/Aranos/settings",
    ):
        body = client.get(path).get_data(as_text=True)
        assert (
            "Cancel" in body or "Done" in body or "back-link" in body
        ), f"no exit on {path}"


def test_add_nurse_duplicate_name_is_friendly(client: FlaskClient) -> None:
    # "SRN1" is already on the team — friendly message, no crash.
    resp = client.post(
        "/facility/Aranos/team/add", data={"nurse_name": "SRN1", "rank": "EN"}
    )
    assert resp.status_code == 200
    assert b"already has a nurse" in resp.data


def test_initial_sheet_explains_bulk_entry_and_confirms_saved_members(
    dsn: str,
) -> None:
    assert _run(dsn, "add-facility", "Fresh") == 0
    client = _client_for(dsn)
    instructions = client.get("/facility/Fresh/sheet").get_data(as_text=True)
    assert "Enter your whole team before saving" in instructions
    assert "tap Add staff once" in instructions
    assert 'class="sheet-scroll"' in instructions
    assert "Enter full name" in instructions

    resp = client.post(
        "/facility/Fresh/sheet",
        data={
            "name-0": "Another RN",
            "rank-0": "RN",
            "name-1": "",
            "rank-1": "",
        },
        follow_redirects=True,
    )
    body = resp.get_data(as_text=True)

    assert "Team entered (1 staff)." in body
    assert "Edit team" in body


def test_empty_initial_team_submit_explains_what_to_enter(dsn: str) -> None:
    assert _run(dsn, "add-facility", "Fresh") == 0
    client = _client_for(dsn)
    resp = client.post(
        "/facility/Fresh/sheet",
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
    base = "/facility/Aranos/team/edit"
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

    conn = store.connect(client.application.config["DATABASE_URL"])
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
    assert "RN1 Renamed" in saved_body
    assert "Late RN" in saved_body
    assert "EN1" not in saved_body

    conn = store.connect(client.application.config["DATABASE_URL"])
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
    sheet = client.get("/facility/Aranos/sheet").get_data(as_text=True)
    assert 'name="last_off:Late RN"' in sheet


def test_bulk_team_editor_rejects_duplicate_names_without_saving(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/facility/Aranos/team/edit",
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


def test_add_nurse_without_rank_is_rejected(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/Aranos/team/add", data={"nurse_name": "No Rank", "rank": ""}
    )
    assert resp.status_code == 200
    assert b"choose a rank" in resp.data


def test_add_nurse_to_unknown_facility_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Nope/team/add").status_code == 404


# --- W3: team management (edit / remove a nurse) ---------------------------


def test_edit_page_shows_current_rank_selected(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/team/RN1/edit")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "RN1" in body
    # The nurse's current rank (RN) is the pre-selected option.
    assert 'value="RN" selected' in body


def test_update_nurse_rank_persists(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/Aranos/team/EN1/edit", data={"rank": "RN", "midwife": "on"}
    )
    assert resp.status_code == 302
    assert "/facility/Aranos" in resp.headers["Location"]
    # The change shows on EN1's edit page: RN is now the selected rank, and the
    # "practises midwifery" box is ticked (the team list shows no gendered title).
    edit = client.get("/facility/Aranos/team/EN1/edit").get_data(as_text=True)
    assert 'value="RN" selected' in edit
    assert "checked" in edit


def test_remove_nurse_drops_from_team(client: FlaskClient) -> None:
    resp = client.post("/facility/Aranos/team/EN3/edit", data={"action": "remove"})
    assert resp.status_code == 302
    body = client.get("/facility/Aranos").get_data(as_text=True)
    # Gone from the TEAM list (no edit link). The hub's latest-week preview may
    # still show the name — past rosters are a snapshot of who was scheduled (B2).
    assert "/facility/Aranos/team/EN3/edit" not in body
    assert "6 staff" in body  # seven seeded, one removed


def test_remove_nurse_keeps_past_roster_intact(client: FlaskClient) -> None:
    # The seeded week _SUNDAY was rostered with the full team. Removing a nurse
    # must not rewrite history — the saved week still records them (B2 property).
    assert (
        client.post(
            "/facility/Aranos/team/SRN1/edit", data={"action": "remove"}
        ).status_code
        == 302
    )
    week = client.get(f"/facility/Aranos/week/{_SUNDAY}")
    assert week.status_code == 200
    assert "SRN1" in week.get_data(as_text=True)


def test_edit_unknown_nurse_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/team/Ghost/edit").status_code == 404


def test_edit_unknown_facility_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Nope/team/RN1/edit").status_code == 404


def test_team_list_shows_no_gendered_title(client: FlaskClient) -> None:
    # "Midwife" is a female title (a male is an accoucheur), and we don't collect
    # gender yet — so the team list shows no gendered marker at all. The flag is
    # captured neutrally on the add/edit forms only.
    body = client.get("/facility/Aranos").get_data(as_text=True)
    assert "Midwife" not in body
    assert "🤱" not in body
    # The neutral data-entry wording still lives on the edit form.
    edit = client.get("/facility/Aranos/team/RN1/edit").get_data(as_text=True)
    assert "Practises midwifery" in edit


def test_edit_can_rename_a_nurse(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/Aranos/team/RN1/edit",
        data={"nurse_name": "RN1 Renamed", "rank": "RN", "midwife": "on"},
    )
    assert resp.status_code in (200, 302)
    body = client.get("/facility/Aranos/team").get_data(as_text=True)
    assert "RN1 Renamed" in body


def test_rename_to_an_existing_name_shows_an_error(client: FlaskClient) -> None:
    # RN2 is already on the seeded team, so renaming RN1 -> RN2 must be refused.
    resp = client.post(
        "/facility/Aranos/team/RN1/edit", data={"nurse_name": "RN2", "rank": "RN"}
    )
    assert resp.status_code == 200
    assert "already has a nurse" in resp.get_data(as_text=True)


# --- UI elevation: the facility hub, coverage strip, print ----------------


def test_hub_shows_latest_week_coverage(client: FlaskClient) -> None:
    """The facility page is the hub: the latest saved week appears at a glance as a
    calm coverage strip (staff per block), not the dense grid (which is one tap
    away on the roster page)."""
    body = client.get("/facility/Aranos").get_data(as_text=True)
    assert "coverage-strip" in body  # the at-a-glance staffing strip
    assert "coverage-day" in body


def test_hub_primary_action_names_the_week(client: FlaskClient) -> None:
    """The one big button says WHICH week it will generate (brief 4.2)."""
    body = client.get("/facility/Aranos").get_data(as_text=True)
    # The seeded week is 2026-05-31, so the next free Sunday is 7 Jun.
    assert "btn-hero" in body
    assert "07 Jun" in body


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
    resp = app.test_client().get("/facility/Fresh")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/facility/Fresh/sheet")


def test_hub_offers_the_register_once_a_team_exists(dsn: str) -> None:
    # With a team but still no roster, the hub renders and its one hero action
    # opens the register (the checklist that used to sit here is gone).
    assert _run(dsn, "add-facility", "Fresh") == 0
    assert _run(dsn, "add-nurse", "Fresh", "RN1", "--rank", "RN") == 0
    app = create_app(dsn)
    app.config["CSRF_PROTECT"] = False
    app.config["LOGIN_DISABLED"] = True
    body = app.test_client().get("/facility/Fresh").get_data(as_text=True)
    assert "coverage-strip" not in body  # no week to preview yet
    assert "btn-hero" in body
    assert "/facility/Fresh/sheet" in body


def test_roster_page_shows_coverage_strip_and_print(client: FlaskClient) -> None:
    body = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert "coverage-strip" in body
    assert "coverage-day" in body
    assert "window.print()" in body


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


def test_generate_shows_real_validation_error_not_already_done(
    client: FlaskClient,
) -> None:
    """A genuine validation error must surface, not be masked as 'already done'.

    Regression: InvalidRosterInput is a ValueError, and the duplicate-week handler
    (`except ValueError`) used to catch it first, telling the nurse the week was
    already generated when really her input was invalid. There is no more
    per-facility config to break (2026-07-14 standard-week ruling), so this
    triggers the engine's own validation a different way: a non-Sunday week.
    """
    resp = client.post("/facility/Aranos/generate", data={"week": "2026-06-01"})
    body = resp.get_data(as_text=True)
    assert "already done" not in body
    assert "Sunday" in body  # the actual validation message reached the user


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
    assert client.get("/facility/Evil").status_code == 404  # not created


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


def test_roster_grid_headers_localise(client: FlaskClient) -> None:
    client.get("/language/af")
    body = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert "Verpleegkundige" in body  # the "Nurse" column header, translated
    assert "Sleutel" in body  # the legend "Key" heading, translated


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
        client.get("/facility/SplatTest", follow_redirects=True).status_code == 200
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
    conn = store.connect(dsn)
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


def test_parse_carry_streak_clamps_to_the_legal_range() -> None:
    """The 0–6 bound is enforced here: blank/junk → 0, over-6 clamps to 6."""
    assert _parse_carry_streak("3") == 3
    assert _parse_carry_streak("0") == 0
    assert _parse_carry_streak("6") == 6
    assert _parse_carry_streak("8") == 6  # cannot lawfully be past 6 in a row
    assert _parse_carry_streak("-2") == 0
    assert _parse_carry_streak("") == 0  # a nurse currently on days off
    assert _parse_carry_streak(None) == 0
    assert _parse_carry_streak("abc") == 0


def test_seam_saturday_is_the_day_before_the_upcoming_sunday() -> None:
    """The chips' anchor date (design 2026-07-18 §2): the week-one seam."""
    assert _seam_saturday(datetime.date(2026, 7, 15)) == datetime.date(
        2026, 7, 18
    )  # Wed
    assert _seam_saturday(datetime.date(2026, 7, 18)) == datetime.date(
        2026, 7, 18
    )  # Sat = itself
    assert _seam_saturday(datetime.date(2026, 7, 19)) == datetime.date(
        2026, 7, 18
    )  # Sun = yesterday
    assert _seam_saturday(datetime.date(2026, 7, 20)) == datetime.date(
        2026, 7, 25
    )  # Mon = this week's Sat


def test_last_off_chips_map_dates_to_streaks() -> None:
    """Chip value IS the derived streak: days between that day and the seam."""
    chips = _last_off_chips(datetime.date(2026, 7, 18), selected=3, lang="en")
    assert [c["value"] for c in chips] == [7, 6, 5, 4, 3, 2, 1, 0]
    assert chips[0]["day"] == "Longer ago" and chips[0]["date"] == ""
    assert chips[1]["day"] == "Sun" and chips[1]["date"] == "12 Jul"
    assert chips[7]["day"] == "Sat" and chips[7]["date"] == "18 Jul"
    assert [c["selected"] for c in chips] == [False] * 4 + [True] + [False] * 3


def test_last_off_chips_unanswered_selects_nothing() -> None:
    chips = _last_off_chips(datetime.date(2026, 7, 18), selected=None, lang="en")
    assert not any(c["selected"] for c in chips)


def test_carry_over_form_shows_last_off_chips(dsn: str) -> None:
    _seed_teamed_facility(dsn, "Fresh")
    body = _client_for(dsn).get("/facility/Fresh/carry-over").get_data(as_text=True)
    assert 'name="last_off:RN1"' in body  # a radio group per nurse
    assert 'name="last_off:EN1"' in body
    assert 'value="7"' in body  # the "longer ago" chip
    assert 'name="streak:' not in body  # the number inputs are gone


def test_carry_over_post_saves_derived_streaks(dsn: str) -> None:
    fid = _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(
        "/facility/Fresh/carry-over",
        data={"last_off:RN1": "2", "last_off:EN1": "0"},
    )
    assert resp.status_code == 302  # saved, back to the hub
    assert store.load_carry_over_streaks(store.connect(dsn), fid) == {
        "RN1": 2,
        "EN1": 0,
    }


def test_carry_over_longer_ago_clamps_to_the_legal_maximum(dsn: str) -> None:
    """'Longer ago' (value 7) means at/past the H7 limit — stored as 6."""
    fid = _seed_teamed_facility(dsn, "Fresh")
    _client_for(dsn).post(
        "/facility/Fresh/carry-over",
        data={"last_off:RN1": "7", "last_off:EN1": "4"},
    )
    assert store.load_carry_over_streaks(store.connect(dsn), fid) == {
        "RN1": 6,
        "EN1": 4,
    }


def test_carry_over_unanswered_nurse_is_never_overwritten(dsn: str) -> None:
    """An untouched radio group posts nothing: no UPDATE is issued for that
    nurse, so answering one nurse never silently zeroes another.

    Proves the write-path guarantee: a partial POST that names RN1 but not
    EN1 leaves EN1's stored value unchanged—never overwrites it to 0 or any
    other default. Before the POST, EN1 is seeded to 5; after the POST
    answering only RN1, EN1 must still be 5, proving she was never touched.
    """
    fid = _seed_teamed_facility(dsn, "Fresh")
    store.set_carry_over_streaks(store.connect(dsn), fid, {"EN1": 5})
    _client_for(dsn).post("/facility/Fresh/carry-over", data={"last_off:RN1": "3"})
    stored = store.load_carry_over_streaks(store.connect(dsn), fid)
    assert stored["RN1"] == 3
    assert stored["EN1"] == 5  # untouched group never overwrites her value


def test_carry_over_page_prefills_and_counts_answered(dsn: str) -> None:
    _seed_teamed_facility(dsn, "Fresh")
    client = _client_for(dsn)
    client.post("/facility/Fresh/carry-over", data={"last_off:RN1": "3"})
    body = client.get("/facility/Fresh/carry-over").get_data(as_text=True)
    assert 'value="3"\n            checked' in body or 'value="3" checked' in body
    assert "1 of 2" in body  # the Save button's progress count


def test_carry_over_locked_once_a_roster_exists(client: FlaskClient) -> None:
    # The `client` fixture's "Aranos" already has a generated week.
    resp = client.get("/facility/Aranos/carry-over")
    assert resp.status_code == 200
    assert 'name="last_off:' not in resp.get_data(as_text=True)


def test_carry_over_post_ignored_when_locked(client: FlaskClient) -> None:
    resp = client.post("/facility/Aranos/carry-over", data={"last_off:RN1": "5"})
    assert resp.status_code == 200


def test_add_nurse_form_shows_last_off_chips_on_cold_start(dsn: str) -> None:
    """Before the first roster, adding a nurse also asks her last day off."""
    _seed_teamed_facility(dsn, "Fresh")
    body = _client_for(dsn).get("/facility/Fresh/team/add").get_data(as_text=True)
    assert 'name="last_off"' in body
    assert 'name="carry_streak"' not in body  # the number input is gone


def test_add_nurse_stores_streak_when_answered(dsn: str) -> None:
    fid = _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(
        "/facility/Fresh/team/add",
        data={"nurse_name": "New RN", "rank": "RN", "last_off": "4"},
    )
    assert resp.status_code == 302
    assert store.load_carry_over_streaks(store.connect(dsn), fid)["New RN"] == 4


def test_add_nurse_left_unanswered_shows_as_unanswered(dsn: str) -> None:
    """No chip tapped -> she stays at the schema default (0) and the review
    page renders her group unanswered (no chip pre-checked): zero == unanswered,
    the project-wide convention (see Task 3 / app/service.py's zero-drop)."""
    fid = _seed_teamed_facility(dsn, "Fresh")
    client = _client_for(dsn)
    resp = client.post(
        "/facility/Fresh/team/add",
        data={"nurse_name": "New RN", "rank": "RN"},
    )
    assert resp.status_code == 302
    assert store.load_carry_over_streaks(store.connect(dsn), fid)["New RN"] == 0
    body = client.get("/facility/Fresh/carry-over").get_data(as_text=True)
    # Her radio group renders with nothing checked — the unanswered state.
    group = re.findall(r'name="last_off:New RN"[^>]*', body)
    assert group and not any("checked" in g for g in group)


def test_add_nurse_hides_and_ignores_last_off_after_first_roster(
    client: FlaskClient,
) -> None:
    """Once a roster exists the picker is gone and any posted value is ignored —
    carry-over is automatic from then on, so it is asked exactly once."""
    assert 'name="last_off"' not in client.get("/facility/Aranos/team/add").get_data(
        as_text=True
    )

    resp = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "Late Add", "rank": "EN", "last_off": "5"},
    )
    assert resp.status_code == 302
    conn = store.connect(client.application.config["DATABASE_URL"])
    fid = _department_id(conn, "Aranos")
    # The posted "5" was ignored: a nurse added after week one starts fresh at
    # the schema default (0) — carry-over is no longer captured through this form.
    assert store.load_carry_over_streaks(conn, fid).get("Late Add") == 0


# --- C2: facility settings ---------------------------------------------------


def test_hub_links_to_settings(client: FlaskClient) -> None:
    assert "/facility/Aranos/settings" in client.get("/facility/Aranos").get_data(
        as_text=True
    )


def test_settings_get_shows_the_team_fact(dsn: str) -> None:
    # 2026-07-14 standard-week ruling: settings is read-only now — a plain
    # team-facts card (design §6), no editable coverage numbers.
    _seed_teamed_facility(dsn, "Fresh")
    body = _client_for(dsn).get("/facility/Fresh/settings").get_data(as_text=True)
    assert "staffs about" in body  # settings.team_fact copy


def test_settings_post_is_not_allowed(dsn: str) -> None:
    # There is nothing left to edit here — POST is no longer a route method.
    _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post("/facility/Fresh/settings", data={})
    assert resp.status_code == 405


# --- D2/D3: short-staffed settings toggle (quiet card, targeted nudge) -------


def test_settings_toggle_flips_short_staffed(client: FlaskClient) -> None:
    """The card is on the settings page (never a default, never a per-week
    button — rulings D2/D3), and POSTing it flips the standing declaration,
    persists it, and shows the verbatim ON/OFF state + flash copy."""
    page = client.get("/facility/Aranos/settings")
    assert b"short-staffed" in page.data.lower()

    resp = client.post(
        "/facility/Aranos/settings/short-staffed",
        data={"enabled": "1"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert i18n._CATALOG["short_staffed.state_on"]["en"] in body
    assert i18n._CATALOG["flash.short_staffed_on"]["en"] in body

    conn = store.connect(client.application.config["DATABASE_URL"])
    assert store.load_facility_by_name(conn, OWNER, "Aranos").short_staffed is True

    resp2 = client.post(
        "/facility/Aranos/settings/short-staffed",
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
        "/facility/KH/d/ICU/settings/short-staffed", data={"enabled": "1"}
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/facility/KH/d/ICU/settings")

    conn = store.connect(client.application.config["DATABASE_URL"])
    assert store.load_facility_by_name(conn, OWNER, "KH").short_staffed is True


def test_short_staffed_toggle_is_owner_scoped(client: FlaskClient) -> None:
    """POSTing the toggle for a facility owned by someone else 404s through the
    resolver — the same tenant-isolation pattern every other unit route relies
    on (security audit 2026-07-13), never a leaked or accidental write."""
    conn = store.connect(client.application.config["DATABASE_URL"])
    other = uuid.UUID("00000000-0000-0000-0000-000000000002")
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
        (other,),
    )
    store.save_combined_facility(conn, other, "Theirs", [])

    resp = client.post("/facility/Theirs/settings/short-staffed", data={"enabled": "1"})
    assert resp.status_code == 404
    assert store.load_facility_by_name(conn, other, "Theirs").short_staffed is False


def test_short_staffed_nudge_appears_only_for_teams_that_need_it(
    client: FlaskClient,
) -> None:
    """The nudge is a subtle, single line inside the card — shown only when the
    team's own arithmetic (team_size < min_team or rn_count < 2) cannot meet
    the legal floor; never a banner, never shown to a healthily-staffed ward."""
    nudge_snippet = i18n._CATALOG["short_staffed.nudge"]["en"][:30]

    aranos = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert nudge_snippet not in aranos  # fixture team: 6 floor nurses, 2 RNs

    dsn = client.application.config["DATABASE_URL"]
    _seed_teamed_facility(dsn, "Fresh")  # 2 nurses, 1 RN — below the legal floor
    small = client.get("/facility/Fresh/settings").get_data(as_text=True)
    assert nudge_snippet in small


def test_nudge_disappears_once_short_staffed_mode_is_already_on(
    client: FlaskClient,
) -> None:
    """The nudge suggests turning the mode on — once it's already on, showing
    it again is noise, not a subtle suggestion."""
    dsn = client.application.config["DATABASE_URL"]
    _seed_teamed_facility(dsn, "Fresh")
    conn = store.connect(dsn)
    facility = store.load_facility_by_name(conn, OWNER, "Fresh")
    store.set_short_staffed(conn, facility.id, True)

    body = _client_for(dsn).get("/facility/Fresh/settings").get_data(as_text=True)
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
    conn = store.connect(db)
    fac = store.load_facility_by_name(conn, OWNER, facility)
    store.set_short_staffed(conn, fac.id, True)


def test_refusal_hints_short_staffed_mode_for_undeclared_h4(
    db: str, client: FlaskClient
) -> None:
    # Undeclared 4-nurse/1-RN team: precheck's team_too_small trips first
    # (failing_constraint H4) — the exact moment the hint should appear.
    _add_tiny_team(db, "Tiny")
    resp = client.post("/facility/Tiny/generate", data={"week": _SUNDAY})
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

    resp = client.post("/facility/Bare/generate", data={"week": _SUNDAY})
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

    resp = client.post("/facility/AllEN/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    page_text = resp.get_data(as_text=True)
    assert i18n._CATALOG["infeasible.short_staffed_hint"]["en"][:30] not in page_text


def test_declared_roster_page_shows_the_block_marks(
    db: str, client: FlaskClient
) -> None:
    # Declared 4-nurse/1-RN team: H3/H4 relax and the week generates, with
    # RN-less blocks warned — proves Task 5's warnings module output flows
    # through the existing roster-page warnings section unchanged.
    _add_tiny_team(db, "Thin")
    _declare_short_staffed(db, "Thin")

    resp = client.post(
        "/facility/Thin/generate", data={"week": _SUNDAY}, follow_redirects=True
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
    body = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert 'href="/privacy"' in body and 'href="/terms"' in body


def test_export_downloads_only_the_owners_data(client: FlaskClient) -> None:
    """The export endpoint returns a JSON attachment of just this owner's data.

    The seeded ``client`` runs as the dev owner with one facility (Aranos) and a
    team; a second owner's facility must never appear in the download.
    """
    conn = store.connect(client.application.config["DATABASE_URL"])
    other = uuid.UUID("00000000-0000-0000-0000-000000000002")
    conn.execute(
        "INSERT INTO auth.users (id) VALUES (%s) ON CONFLICT (id) DO NOTHING", (other,)
    )
    store.save_combined_facility(conn, other, "Theirs", [])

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
    conn = store.connect(client.application.config["DATABASE_URL"])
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


# --- Delete one facility + the account page (menu / IA rework) ---------------


def test_facility_delete_confirm_page_renders(client: FlaskClient) -> None:
    """The confirm page warns, names the facility, and asks it be typed back."""
    body = client.get("/facility/Aranos/delete").get_data(as_text=True)
    assert "cannot be undone" in body.lower()
    assert 'name="confirm_name"' in body
    assert "Aranos" in body  # the name to type is shown to copy


def test_facility_delete_removes_it_and_redirects(client: FlaskClient) -> None:
    """Typing the facility's name deletes it, then returns to the facilities list."""
    resp = client.post("/facility/Aranos/delete", data={"confirm_name": "Aranos"})
    assert resp.status_code == 302
    assert resp.headers["Location"] in ("/", "http://localhost/")
    # It's gone: its pages 404 and it no longer appears on the home list.
    assert client.get("/facility/Aranos").status_code == 404
    assert b"Aranos" not in client.get("/").data


def test_facility_delete_shows_success_flash(client: FlaskClient) -> None:
    """Following the redirect renders the flashed confirmation (visible feedback)."""
    resp = client.post(
        "/facility/Aranos/delete",
        data={"confirm_name": "Aranos"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Facility deleted" in resp.get_data(as_text=True)


def test_facility_delete_rejects_a_wrong_name(client: FlaskClient) -> None:
    """A confirmation that doesn't match the facility name deletes nothing."""
    resp = client.post("/facility/Aranos/delete", data={"confirm_name": "Wrong"})
    assert resp.status_code == 200  # the confirm page is re-shown, with an error
    assert "match" in resp.get_data(as_text=True).lower()
    # The facility is untouched.
    assert client.get("/facility/Aranos").status_code == 200


def test_facility_delete_is_walled_for_anonymous_users(dsn: str) -> None:
    """Without a session the destructive route bounces to login — never reachable."""
    resp = _public_client(dsn).get("/facility/Aranos/delete")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_settings_links_to_facility_delete_not_account_actions(
    client: FlaskClient,
) -> None:
    """Facility Settings holds the facility danger zone; account-wide data rights
    have moved off it onto the Account page."""
    body = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert 'href="/facility/Aranos/delete"' in body  # the danger zone is here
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
    """A signed-in page shows the Account link in the top bar (the 'menu')."""
    body = client.get("/facility/Aranos").get_data(as_text=True)
    assert 'href="/account"' in body


def test_public_landing_has_no_account_link(dsn: str) -> None:
    """The logged-out landing page shows no account link (nothing to account for)."""
    body = _public_client(dsn).get("/").get_data(as_text=True)
    assert 'href="/account"' not in body


# --- deleting a saved week through the web (redo a roster) ------------------


def test_week_delete_confirm_then_post_then_redo(client: FlaskClient) -> None:
    """The full redo loop: confirm page → delete → week gone → regenerate."""
    confirm = client.get(f"/facility/Aranos/week/{_SUNDAY}/delete")
    assert confirm.status_code == 200
    body = confirm.get_data(as_text=True)
    assert "cannot be undone" in body  # the warning is on the page
    assert "carry-over" in body  # and the seam consequence is explained

    resp = client.post(f"/facility/Aranos/week/{_SUNDAY}/delete")
    assert resp.status_code == 302
    assert "/facility/Aranos" in resp.headers["Location"]

    # The week is gone…
    assert client.get(f"/facility/Aranos/week/{_SUNDAY}").status_code == 404
    # …and can be generated again into the same slot.
    redo = client.post("/facility/Aranos/generate", data={"week": _SUNDAY})
    assert redo.status_code == 302
    assert f"/facility/Aranos/week/{_SUNDAY}" in redo.headers["Location"]


def test_week_delete_unknown_week_is_404(client: FlaskClient) -> None:
    assert client.get("/facility/Aranos/week/2030-01-06/delete").status_code == 404
    assert client.post("/facility/Aranos/week/2030-01-06/delete").status_code == 404


def test_roster_page_links_to_week_delete(client: FlaskClient) -> None:
    body = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert f"/facility/Aranos/week/{_SUNDAY}/delete" in body


# --- bulk-deleting saved weeks (selection mode, spec 2026-07-16) ------------


def test_weeks_delete_confirm_lists_only_existing_selected_weeks(
    client: FlaskClient, db: str
) -> None:
    """The confirm page shows exactly the selected weeks that exist; a week
    never saved is dropped, not an error (it may have raced away)."""
    _save_extra_week(db, _SUNDAY2)
    resp = client.get(
        "/facility/Aranos/weeks/delete"
        f"?weeks={_SUNDAY}&weeks={_SUNDAY2}&weeks=2030-01-05"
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
    body = client.get(
        f"/facility/Aranos/weeks/delete?weeks={_SUNDAY}&weeks={_SUNDAY2}"
    ).get_data(as_text=True)
    assert body.index("Sun 07 Jun 2026") < body.index("Sun 31 May 2026")


def test_weeks_delete_confirm_single_week_uses_singular_copy(
    client: FlaskClient,
) -> None:
    body = client.get(f"/facility/Aranos/weeks/delete?weeks={_SUNDAY}").get_data(
        as_text=True
    )
    assert "Delete 1 week" in body
    assert "Delete 1 weeks" not in body


def test_weeks_delete_confirm_malformed_date_is_404(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/weeks/delete?weeks=not-a-date")
    assert resp.status_code == 404


def test_weeks_delete_confirm_empty_selection_bounces_back(
    client: FlaskClient,
) -> None:
    """Nothing selected (or everything already gone) returns to selection
    mode with a flash — never an error page or an empty confirm."""
    resp = client.get("/facility/Aranos/weeks/delete")
    assert resp.status_code == 302
    assert "/facility/Aranos/weeks?select=1" in resp.headers["Location"]


def test_weeks_delete_unknown_facility_is_404(client: FlaskClient) -> None:
    resp = client.get(f"/facility/Nope/weeks/delete?weeks={_SUNDAY}")
    assert resp.status_code == 404


def test_weeks_bulk_delete_post_deletes_from_the_earliest_pick_onward(
    client: FlaskClient, db: str
) -> None:
    """The full bulk round trip (decision 013): picking the middle week deletes
    it and the week after it; the week before it survives."""
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    resp = client.post(
        "/facility/Aranos/weeks/delete",
        data={"weeks": [_SUNDAY2]},
        follow_redirects=True,
    )

    assert resp.status_code == 200
    assert "2 weeks deleted" in resp.get_data(as_text=True)
    assert client.get(f"/facility/Aranos/week/{_SUNDAY2}").status_code == 404
    assert client.get(f"/facility/Aranos/week/{_SUNDAY3}").status_code == 404
    assert client.get(f"/facility/Aranos/week/{_SUNDAY}").status_code == 200


def test_weeks_bulk_delete_never_leaves_a_later_week_behind(
    client: FlaskClient, db: str
) -> None:
    """Picking weeks 1 and 3 used to leave week 2 planned against a deleted
    week 1 — the seam hazard decision 013 closes. Every later week goes."""
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    client.post("/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY, _SUNDAY3]})

    for week in (_SUNDAY, _SUNDAY2, _SUNDAY3):
        assert client.get(f"/facility/Aranos/week/{week}").status_code == 404


def test_weeks_delete_confirm_marks_the_later_weeks_it_adds(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    body = client.get(f"/facility/Aranos/weeks/delete?weeks={_SUNDAY2}").get_data(
        as_text=True
    )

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

    body = client.get(f"/facility/Aranos/week/{_SUNDAY2}/delete").get_data(as_text=True)
    assert "These later weeks will be deleted too" in body
    assert "Sun 14 Jun 2026" in body

    resp = client.post(
        f"/facility/Aranos/week/{_SUNDAY2}/delete", follow_redirects=True
    )
    assert "2 weeks deleted" in resp.get_data(as_text=True)
    assert client.get(f"/facility/Aranos/week/{_SUNDAY3}").status_code == 404
    assert client.get(f"/facility/Aranos/week/{_SUNDAY}").status_code == 200


def test_week_delete_confirm_for_the_latest_week_lists_nothing_else(
    client: FlaskClient,
) -> None:
    body = client.get(f"/facility/Aranos/week/{_SUNDAY}/delete").get_data(as_text=True)
    assert "These later weeks will be deleted too" not in body


def test_weeks_bulk_delete_post_single_week_uses_singular_flash(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/facility/Aranos/weeks/delete",
        data={"weeks": [_SUNDAY]},
        follow_redirects=True,
    )
    assert "1 week deleted" in resp.get_data(as_text=True)


def test_weeks_bulk_delete_post_stale_selection_is_graceful(
    client: FlaskClient,
) -> None:
    """A double submit (weeks already gone) flashes, never errors (spec)."""
    first = client.post("/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]})
    assert first.status_code == 302

    resp = client.post(
        "/facility/Aranos/weeks/delete",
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
        resp = client.post("/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]})
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 302
    audits = [r for r in records if getattr(r, "action", None) == "roster.delete"]
    assert [getattr(r, "week", None) for r in audits] == [_SUNDAY]


def test_weeks_bulk_delete_requires_a_csrf_token(db: str) -> None:
    """The app-wide CSRF guard covers the new POST (it is not exempt)."""
    app = create_app(db)
    app.config["LOGIN_DISABLED"] = True  # wall off; CSRF stays ON
    resp = app.test_client().post(
        "/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]}
    )
    assert resp.status_code == 403


def test_weeks_page_offers_select_and_keeps_links_in_normal_mode(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/weeks").get_data(as_text=True)
    assert "weeks?select=1" in body  # the Select toggle
    assert f'href="/facility/Aranos/week/{_SUNDAY}"' in body  # cards still links
    assert 'type="checkbox"' not in body


def test_weeks_selection_mode_swaps_links_for_checkboxes(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/weeks?select=1").get_data(as_text=True)
    assert f'value="{_SUNDAY}"' in body
    assert 'type="checkbox"' in body
    assert "checked" not in body  # nothing preselected without &all=1
    assert f'href="/facility/Aranos/week/{_SUNDAY}"' not in body  # not links now
    assert "/facility/Aranos/weeks/delete" in body  # the form target
    assert "Select all" in body
    assert "Cancel" in body


def test_weeks_select_all_prechecks_every_box_and_offers_clear(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    body = client.get("/facility/Aranos/weeks?select=1&all=1").get_data(as_text=True)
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
    body = client.get("/facility/Empty/weeks").get_data(as_text=True)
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
    body = client.get("/facility/Empty/weeks?select=1").get_data(as_text=True)
    assert 'type="checkbox"' not in body
    assert "<form" not in body
    assert "No rosters saved yet." in body  # saved_weeks.empty copy


def test_weeks_delete_confirm_nested_departmental_route_responds(
    client: FlaskClient,
) -> None:
    """The department-nested variant of the confirm route resolves and
    behaves the same as the flat facility route (spec 2026-07-16)."""
    _make_departmental(client, "KH", "ICU")
    base = "/facility/KH/d/ICU"
    for nurse_name, rank in _TEAM:
        client.post(base + "/team/add", data={"nurse_name": nurse_name, "rank": rank})
    gen = client.post(base + "/generate", data={"week": _SUNDAY})
    assert gen.status_code == 302

    resp = client.get(f"{base}/weeks/delete?weeks={_SUNDAY}")
    assert resp.status_code == 200
    assert "Sun 31 May 2026" in resp.get_data(as_text=True)


# --- bulk remove staff (selection mode on the team page) --------------------


def test_team_page_offers_select_when_there_is_a_team(client: FlaskClient) -> None:
    body = client.get("/facility/Aranos/team").get_data(as_text=True)
    assert "team?select=1" in body


def test_team_select_mode_renders_checkboxes_and_form(client: FlaskClient) -> None:
    """Selection mode swaps the edit links for checkboxes, as the weeks page
    does — server-rendered, so it works with no JavaScript (checklist §11)."""
    body = client.get("/facility/Aranos/team?select=1").get_data(as_text=True)
    assert body.count('type="checkbox"') == 7  # the seeded team
    assert 'href="/facility/Aranos/team/RN1/edit"' not in body  # not links now
    assert "/facility/Aranos/team/delete" in body  # the form target
    assert "Select all" in body
    assert "Cancel" in body


def test_team_select_all_prechecks_every_box_and_offers_clear(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/team?select=1&all=1").get_data(as_text=True)
    assert body.count("checked") == 7
    assert "Clear all" in body
    assert "Select all" not in body


def test_team_page_without_team_offers_no_select(client: FlaskClient) -> None:
    """An empty team has nothing to select — the toggle would be noise."""
    assert _run(client.application.config["DATABASE_URL"], "add-facility", "Empty") == 0
    body = client.get("/facility/Empty/team").get_data(as_text=True)
    assert "select=1" not in body


def test_team_select_mode_with_zero_nurses_shows_empty_state(
    client: FlaskClient,
) -> None:
    """``?select=1`` forced on an empty team renders the empty state, not a
    selection form with nothing to select."""
    assert _run(client.application.config["DATABASE_URL"], "add-facility", "Empty") == 0
    body = client.get("/facility/Empty/team?select=1").get_data(as_text=True)
    assert 'type="checkbox"' not in body


def test_team_delete_confirm_lists_only_nurses_still_on_the_team(
    client: FlaskClient,
) -> None:
    """A name that raced away is dropped, not an error."""
    resp = client.get("/facility/Aranos/team/delete?nurses=RN1&nurses=EN1&nurses=Ghost")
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
    body = client.get("/facility/Aranos/team/delete?nurses=RN1").get_data(as_text=True)
    assert "Remove 1 person" in body
    assert "Remove 1 people" not in body


def test_team_delete_confirm_warns_about_the_carry_over_reset(
    client: FlaskClient,
) -> None:
    """Remove + re-add resets the consecutive-days streak the seam check needs
    (the reason store.rename_nurse exists) — she must be told before, not after."""
    body = client.get("/facility/Aranos/team/delete?nurses=RN1").get_data(as_text=True)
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
    body = client.get("/facility/Aranos/team/delete?nurses=RN1&nurses=RN2").get_data(
        as_text=True
    )
    assert "Registered Nurse" in body


def test_team_delete_confirm_no_rn_warning_absent_when_an_rn_survives(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/team/delete?nurses=RN1").get_data(as_text=True)
    assert "Registered Nurse" not in body


def test_team_delete_confirm_empty_selection_bounces_back(
    client: FlaskClient,
) -> None:
    """Nothing selected returns to selection mode with a flash — never an
    error page or an empty confirm."""
    resp = client.get("/facility/Aranos/team/delete")
    assert resp.status_code == 302
    assert "/facility/Aranos/team?select=1" in resp.headers["Location"]


def test_team_delete_unknown_facility_is_404(client: FlaskClient) -> None:
    resp = client.get("/facility/Nope/team/delete?nurses=RN1")
    assert resp.status_code == 404


def test_team_bulk_delete_post_removes_selected_and_flashes_count(
    client: FlaskClient,
) -> None:
    """The full round trip: two of seven go, the rest of the team survives."""
    resp = client.post(
        "/facility/Aranos/team/delete",
        data={"nurses": ["EN1", "EN4"]},
        follow_redirects=True,
    )

    assert resp.status_code == 200
    assert "2 people removed" in resp.get_data(as_text=True)
    body = client.get("/facility/Aranos/team").get_data(as_text=True)
    assert "EN1" not in body
    assert "EN4" not in body
    assert "EN2" in body


def test_team_bulk_delete_post_single_nurse_uses_singular_flash(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/facility/Aranos/team/delete",
        data={"nurses": ["EN1"]},
        follow_redirects=True,
    )
    assert "1 person removed" in resp.get_data(as_text=True)


def test_team_bulk_delete_post_with_nothing_selected_bounces_back(
    client: FlaskClient,
) -> None:
    resp = client.post("/facility/Aranos/team/delete", data={})
    assert resp.status_code == 302


def test_team_bulk_delete_leaves_past_rosters_intact(client: FlaskClient) -> None:
    """Roster rows are name snapshots with no FK to the team — a removed
    nurse must not erase the week she actually worked."""
    client.post("/facility/Aranos/team/delete", data={"nurses": ["RN1"]})
    assert client.get(f"/facility/Aranos/week/{_SUNDAY}").status_code == 200


def test_team_delete_confirm_nested_departmental_route_responds(
    client: FlaskClient,
) -> None:
    """The department-nested variant of the confirm route resolves the same."""
    _make_departmental(client, "KH", "ICU")
    base = "/facility/KH/d/ICU"
    for nurse_name, rank in _TEAM:
        client.post(base + "/team/add", data={"nurse_name": nurse_name, "rank": rank})

    resp = client.get(f"{base}/team/delete?nurses=RN1")
    assert resp.status_code == 200
    assert "RN1" in resp.get_data(as_text=True)


def test_home_lists_facilities_flat(client: FlaskClient) -> None:
    # The facilities list renders each facility as a flat card (Phase 1: no
    # grouping — that returns with the departments UI in a later phase).
    body = client.get("/").get_data(as_text=True)
    assert "Aranos" in body


def test_generate_page_has_a_plain_submit_no_banner(client: FlaskClient) -> None:
    # 2026-07-14 standard-week ruling removed the capacity-banner/guided-choice
    # protocol entirely — the form is a single plain submit now.
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert "capacityBanner" not in page
    assert "target_choice" not in page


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
        client.post("/facility/Aranos/generate", data={"week": _SUNDAY})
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
        resp = client.post("/facility/Aranos/generate", data={"week": _SUNDAY})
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
        resp = client.post("/facility/Aranos/generate", data={"week": _SUNDAY})
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 200
    assert b"ran out of time" in resp.data  # the nurse still sees the message
    [timeout] = [r for r in records if r.getMessage() == "solve_timeout"]
    line = json.loads(logging_config.JsonFormatter().format(timeout))
    assert line["event"] == "solve_timeout"
    assert line["week"] == _SUNDAY
