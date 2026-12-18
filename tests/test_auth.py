"""Tests for the login wall and Supabase Auth integration (build-plan P3).

These run against the *real* local Supabase Auth service (GoTrue) — sign-ups
and sign-ins are genuine, so what's proven here is the actual security
behaviour, not a mock's: anonymous users are walled out, the PWA shell stays
public, sessions survive and refresh, and — the productized point of it all —
one signed-in owner can never see another owner's facilities.
"""

import uuid
from collections.abc import Iterator

import pytest
from flask import Flask, session
from flask.testing import FlaskClient

from app import cli, store
from web import auth, create_app, views
from web.db import close_pool

# Local GoTrue accepts any syntactically valid address (confirmations are off).
_PASSWORD = "a-fine-password"


def _fresh_email() -> str:
    """A never-before-used address for each sign-up.

    These tests hit the **real** local GoTrue service, whose ``auth.users``
    table is not truncated between tests the way the app's own tables are — so
    a reused address would fail as "email already exists" on the second run.
    """
    return f"nurse-{uuid.uuid4().hex[:12]}@example.com"


@pytest.fixture
def app(dsn: str) -> Iterator[Flask]:
    """The real app: login wall ON; CSRF off so tests can POST directly."""
    application = create_app(dsn)
    application.config["CSRF_PROTECT"] = False
    yield application
    close_pool(application)


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    """A browser against the login-gated app — no signed-in session yet."""
    return app.test_client()


def _signup(client: FlaskClient, email: str) -> None:
    """Create an account through the real form; lands signed in on home."""
    resp = client.post(
        "/signup", data={"email": email, "password": _PASSWORD}, follow_redirects=False
    )
    assert resp.status_code == 302, resp.get_data(as_text=True)


# --- the wall ---------------------------------------------------------------


def test_anonymous_user_is_redirected_to_login(client: FlaskClient) -> None:
    # A protected page bounces anonymous users to login. ("/" is now the public
    # landing page — see test_web.test_landing_page_for_logged_out_visitor.)
    resp = client.get("/facility/new")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_anonymous_post_is_redirected_not_executed(client: FlaskClient) -> None:
    resp = client.post(
        "/facility/new", data={"name": "Evil", "target": "4", "floor": "3"}
    )
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_pwa_shell_stays_public(client: FlaskClient) -> None:
    """The service worker must install before login, so the shell is public."""
    for path in ("/sw.js", "/manifest.webmanifest", "/offline", "/login", "/signup"):
        assert client.get(path).status_code == 200, path


def test_language_toggle_works_logged_out(client: FlaskClient) -> None:
    resp = client.get("/language/af")
    assert resp.status_code == 302  # back to where you came from, not a wall


# --- sign up / sign in / sign out -------------------------------------------


def test_signup_signs_in_and_home_loads(client: FlaskClient) -> None:
    _signup(client, _fresh_email())
    resp = client.get("/")
    assert resp.status_code == 200
    # Signed-in chrome: the top bar shows the Account link (which opens the page
    # holding sign out, data export and account deletion). Only rendered when
    # logged in, so it is a precise proxy for "the session took".
    assert 'href="/account"' in resp.get_data(as_text=True)


def test_signup_with_existing_email_shows_friendly_error(
    client: FlaskClient,
) -> None:
    email = _fresh_email()
    _signup(client, email)
    client.post("/logout")
    resp = client.post("/signup", data={"email": email, "password": _PASSWORD})
    assert resp.status_code == 200  # form re-shown
    assert "already exists" in resp.get_data(as_text=True)


def test_login_with_wrong_password_shows_friendly_error(
    client: FlaskClient,
) -> None:
    email = _fresh_email()
    _signup(client, email)
    client.post("/logout")
    resp = client.post("/login", data={"email": email, "password": "wrong-password"})
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "not right" in body  # the friendly message, no upstream internals
    assert "invalid_credentials" not in body


def test_login_then_logout_round_trip(client: FlaskClient) -> None:
    email = _fresh_email()
    _signup(client, email)
    client.post("/logout")

    resp = client.post(
        "/login", data={"email": email, "password": _PASSWORD}, follow_redirects=False
    )
    assert resp.status_code == 302
    assert client.get("/").status_code == 200

    client.post("/logout")
    resp = client.get("/facility/new")  # a protected page; "/" is now public
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


@pytest.mark.parametrize(
    "evil",
    [
        "https://evil.example/",
        "//evil.example/x",
        "javascript:alert(1)",
        # Werkzeug strips the tab while building the Location header, so this
        # arrives in the browser as "//evil.example" (review 2026-09-30).
        "/\t/evil.example",
        "/\\evil.example",  # browsers read "/\" as "//"
        "/\r\n/evil.example",
        "/\x0b/evil.example",
        "/\x7f/evil.example",
        "",
    ],
)
def test_safe_next_rejects_anything_that_can_leave_the_site(evil: str) -> None:
    assert views._safe_next(evil) is None


@pytest.mark.parametrize(
    "path",
    [
        "/facility/Aranos/sheet?week=2026-10-04",
        "/facility/Aranos%2FOPD/team",
        "/facility/Kéetmanshoop/sheet",
    ],
)
def test_safe_next_keeps_a_same_site_path(path: str) -> None:
    assert views._safe_next(path) == path


def test_login_next_must_be_same_site(client: FlaskClient) -> None:
    """The next parameter can never become an open redirect."""
    email = _fresh_email()
    _signup(client, email)
    client.post("/logout")
    for evil in ("https://evil.example/", "//evil.example/x", "/\t/evil.example"):
        resp = client.post(
            "/login",
            data={"email": email, "password": _PASSWORD, "next": evil},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert "evil.example" not in resp.headers["Location"]
        client.post("/logout")


# --- session refresh ---------------------------------------------------------


def test_expired_session_is_refreshed_transparently(app: Flask, dsn: str) -> None:
    """A stale access token is exchanged via the refresh token, not bounced."""
    signed_in = auth.AuthClient(
        app.config["SUPABASE_URL"], app.config["SUPABASE_ANON_KEY"]
    ).sign_up(_fresh_email(), _PASSWORD)
    assert signed_in.session is not None

    with app.test_request_context():
        auth.login_session(signed_in.session)
        session["auth"]["expires_at"] = 0  # force the expiry path
        owner = auth.current_owner()
        assert owner == signed_in.session.user_id  # refreshed, same user
        assert session["auth"]["expires_at"] > 0  # new expiry stored


def test_garbage_refresh_token_signs_out(app: Flask) -> None:
    with app.test_request_context():
        session["auth"] = {
            "user_id": str(uuid.uuid4()),
            "email": "x@example.com",
            "access_token": "stale",
            "refresh_token": "garbage",
            "expires_at": 0,
        }
        assert auth.current_owner() is None
        assert "auth" not in session


# --- per-owner isolation through real logins ---------------------------------


def test_one_owner_cannot_see_anothers_facility(app: Flask, dsn: str) -> None:
    """The productized promise: my facilities are mine alone.

    Owner A signs up and creates a facility through the real web form; owner B
    signs up and must neither list it nor reach it by URL.
    """
    client_a = app.test_client()
    _signup(client_a, _fresh_email())
    resp = client_a.post(
        "/facility/new",
        data={"name": "Aranos HC", "target": "4", "floor": "3"},
        follow_redirects=False,
    )
    assert resp.status_code == 302  # created
    assert "Aranos HC" in client_a.get("/").get_data(as_text=True)

    # The clinic opened on its register: /d/<id>/sheet. Its ids are the only
    # handle owner B could guess (decision 018).
    unit = resp.headers["Location"].split("/sheet")[0]
    unit = unit[unit.index("/d/") :]
    facility_link = client_a.get("/").get_data(as_text=True)
    assert "/f/" in facility_link

    client_b = app.test_client()
    _signup(client_b, _fresh_email())
    assert "Aranos HC" not in client_b.get("/").get_data(as_text=True)
    assert client_b.get(f"{unit}/sheet").status_code == 404
    # The old name-keyed URL resolves per owner too: never a redirect for B.
    assert client_b.get("/facility/Aranos%20HC").status_code == 404

    # The bulk-delete route resolves through the same owner scoping.
    assert client_b.get(f"{unit}/weeks/delete?weeks=2026-05-31").status_code == 404


def test_cli_seeded_data_appears_for_that_owner_only(app: Flask, dsn: str) -> None:
    """Seeding under a real user's id (--owner) shows up for them after login."""
    client_a = app.test_client()
    email = _fresh_email()
    _signup(client_a, email)
    signed_in = auth.AuthClient(
        app.config["SUPABASE_URL"], app.config["SUPABASE_ANON_KEY"]
    ).sign_in(email, _PASSWORD)
    owner_id = str(signed_in.user_id)

    assert cli.main(["--db", dsn, "--owner", owner_id, "add-facility", "Mine"]) == 0

    assert "Mine" in client_a.get("/").get_data(as_text=True)

    client_b = app.test_client()
    _signup(client_b, _fresh_email())
    assert "Mine" not in client_b.get("/").get_data(as_text=True)


# --- account deletion: the real round-trip (checklist §6 / §13) --------------


def test_account_deletion_removes_data_and_signs_out(app: Flask, dsn: str) -> None:
    """The end-to-end erasure: a real account, a facility, then a confirmed delete.

    Proves the productized data right: after deletion the owner's data is gone
    from the database AND her session is cleared (a protected page bounces her to
    login). Uses the real local GoTrue admin delete via the service-role key.
    """
    client = app.test_client()
    email = _fresh_email()
    _signup(client, email)
    signed_in = auth.AuthClient(
        app.config["SUPABASE_URL"], app.config["SUPABASE_ANON_KEY"]
    ).sign_in(email, _PASSWORD)
    owner_id = signed_in.user_id

    client.post(
        "/facility/new",
        data={"name": "Aranos HC", "target": "4", "floor": "3"},
        follow_redirects=False,
    )
    conn = store.connect(dsn, owner=owner_id)
    assert [n for _i, n, _g in store.list_facilities(conn, owner_id)] == ["Aranos HC"]

    # Re-typing the exact account email confirms the irreversible action.
    resp = client.post("/account/delete", data={"confirm_email": email})
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "deleted" in body.lower()
    assert "btn-account" not in body

    # Her data is gone, and she is signed out (a protected page → login).
    assert store.list_facilities(store.connect(dsn, owner=owner_id), owner_id) == []
    after = client.get("/facility/new")
    assert after.status_code == 302 and "/login" in after.headers["Location"]


def test_account_deletion_needs_the_matching_email(app: Flask, dsn: str) -> None:
    """A wrong typed email deletes nothing and keeps the owner signed in."""
    client = app.test_client()
    email = _fresh_email()
    _signup(client, email)
    signed_in = auth.AuthClient(
        app.config["SUPABASE_URL"], app.config["SUPABASE_ANON_KEY"]
    ).sign_in(email, _PASSWORD)
    owner_id = signed_in.user_id
    client.post("/facility/new", data={"name": "Keep", "target": "4", "floor": "3"})

    resp = client.post("/account/delete", data={"confirm_email": "wrong@example.com"})
    assert resp.status_code == 200
    assert "match" in resp.get_data(as_text=True).lower()

    # Nothing deleted; still signed in (the facility list still loads).
    conn = store.connect(dsn, owner=owner_id)
    assert [n for _i, n, _g in store.list_facilities(conn, owner_id)] == ["Keep"]
    assert client.get("/facility/new").status_code == 200
