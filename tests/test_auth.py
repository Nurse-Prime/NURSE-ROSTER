"""Tests for the login wall and Supabase Auth integration (build-plan P3).

These run against the *real* local Supabase Auth service (GoTrue) — sign-ups
and sign-ins are genuine, so what's proven here is the actual security
behaviour, not a mock's: anonymous users are walled out, the PWA shell stays
public, sessions survive and refresh, and — the productized point of it all —
one signed-in owner can never see another owner's facilities.
"""

import uuid

import pytest
from flask import Flask, session
from flask.testing import FlaskClient

from app import cli
from web import auth, create_app

# Local GoTrue accepts any syntactically valid address (confirmations are off).
_PASSWORD = "a-fine-password"


def _fresh_email() -> str:
    return f"nurse-{uuid.uuid4().hex[:12]}@example.com"


@pytest.fixture
def app(dsn: str) -> Flask:
    """The real app: login wall ON; CSRF off so tests can POST directly."""
    application = create_app(dsn)
    application.config["CSRF_PROTECT"] = False
    return application


@pytest.fixture
def client(app: Flask) -> FlaskClient:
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
    assert "logout" in resp.get_data(as_text=True).lower()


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


def test_login_next_must_be_same_site(client: FlaskClient) -> None:
    """The next parameter can never become an open redirect."""
    email = _fresh_email()
    _signup(client, email)
    client.post("/logout")
    for evil in ("https://evil.example/", "//evil.example/x"):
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

    client_b = app.test_client()
    _signup(client_b, _fresh_email())
    assert "Aranos HC" not in client_b.get("/").get_data(as_text=True)
    assert client_b.get("/facility/Aranos%20HC").status_code == 404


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
