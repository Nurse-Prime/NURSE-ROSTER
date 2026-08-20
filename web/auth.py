"""Supabase Auth integration for the web interface (build-plan P3).

Authentication is **Supabase's job** — this module is a thin HTTP client over
its GoTrue REST endpoints (sign-up, password sign-in, token refresh, sign-out)
plus the Flask session plumbing around them. We never see, store, or hash a
password ourselves beyond forwarding it to Supabase over the wire: the
checklist's "do not roll your own authentication" rule (§5 T1).

Authorization model (locked 2026-06-10): **app-scoped**. The app keeps its own
server database connection and scopes every query by the logged-in owner's id
(the P2 store API); Postgres Row-Level Security stays enabled as a backstop for
any non-app access path. The logged-in user's identity therefore lives in
Flask's *signed* session cookie — tamper-proof under ``SECRET_KEY`` — holding
the Supabase user id plus the access/refresh token pair. When the access token
expires (~1 hour) the next request refreshes it transparently, which also
re-validates the account against Supabase; a revoked user is signed out at that
point rather than keeping a forever-cookie.

Error texts are returned as i18n *keys* (``error.auth.*``) so the templates
can show them in the nurse's language.
"""

import base64
import datetime
import hashlib
import secrets
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from flask import current_app, session

# Leeway so a token that is *about* to expire is refreshed now rather than used
# and rejected mid-request.
_EXPIRY_SKEW_SECONDS = 60

# The flask.session key everything below lives under.
_SESSION_KEY = "auth"

# The flask.session key for an in-flight OAuth handshake (the PKCE verifier and
# the post-login destination), set when the flow starts and consumed on return.
_OAUTH_KEY = "oauth"

_TIMEOUT = httpx.Timeout(10.0)


class AuthError(Exception):
    """A sign-in/sign-up problem with a translatable, nurse-friendly message.

    ``key`` is an ``error.auth.*`` i18n catalog key — never a raw upstream
    message, so internals are not leaked and the text can be translated.
    """

    def __init__(self, key: str) -> None:
        """Carry the i18n key as both the exception message and ``.key``.

        Templates read ``.key`` to translate; logs and tracebacks get the same
        string via the base message. Deliberately no raw upstream text: a
        GoTrue error can name internals, and "invalid_credentials" must reach
        the nurse as her own language's "wrong email or password".
        """
        super().__init__(key)
        self.key = key


@dataclass(frozen=True)
class AuthSession:
    """One authenticated Supabase session, as returned by GoTrue."""

    user_id: uuid.UUID
    email: str
    access_token: str
    refresh_token: str
    expires_at: int  # unix timestamp


@dataclass(frozen=True)
class SignUpResult:
    """The outcome of a sign-up.

    ``session`` is ``None`` when the project requires email confirmation first
    (production may; the local stack does not) — the user exists but must
    confirm before signing in.
    """

    session: AuthSession | None


class AuthClient:
    """A minimal client for the four GoTrue endpoints this app uses."""

    def __init__(self, base_url: str, anon_key: str) -> None:
        """Point the client at a Supabase project's GoTrue endpoints.

        The **anon** key is the public, RLS-respecting one — safe to hold on
        every request. Its elevated sibling (the service-role key, which
        bypasses Row-Level Security) lives only in :class:`AdminClient`, so a
        bug in the everyday sign-in path can never reach it.
        """
        self._auth_url = base_url.rstrip("/") + "/auth/v1"
        self._headers = {"apikey": anon_key}

    def sign_up(self, email: str, password: str) -> SignUpResult:
        """Create an account. Raises ``AuthError`` with a friendly key on failure."""
        data = self._post("/signup", {"email": email, "password": password})
        if "access_token" in data:  # confirmations off: signed in immediately
            return SignUpResult(session=_parse_session(data))
        return SignUpResult(session=None)  # must confirm the email first

    def sign_in(self, email: str, password: str) -> AuthSession:
        """Password sign-in. Raises ``AuthError`` on bad credentials etc."""
        data = self._post(
            "/token?grant_type=password", {"email": email, "password": password}
        )
        return _parse_session(data)

    def oauth_authorize_url(
        self, provider: str, redirect_to: str, code_challenge: str
    ) -> str:
        """The Supabase URL that starts an OAuth sign-in.

        We redirect the browser here; Supabase runs the provider handshake
        (e.g. Google) and returns the user to ``redirect_to`` with a one-time
        code. PKCE: we send the ``code_challenge`` now and keep its verifier in
        the session, so only this browser can complete the exchange — which also
        defuses login-CSRF (a forged callback can't match our stored verifier).
        """
        query = urllib.parse.urlencode(
            {
                "provider": provider,
                "redirect_to": redirect_to,
                "code_challenge": code_challenge,
                "code_challenge_method": "s256",
            }
        )
        return f"{self._auth_url}/authorize?{query}"

    def exchange_code(self, auth_code: str, code_verifier: str) -> AuthSession:
        """Trade the one-time OAuth code (+ PKCE verifier) for a session.

        Same token shape as password sign-in, so the session plumbing below is
        reused unchanged — only *how* we obtain the tokens differs.
        """
        data = self._post(
            "/token?grant_type=pkce",
            {"auth_code": auth_code, "code_verifier": code_verifier},
        )
        return _parse_session(data)

    def refresh(self, refresh_token: str) -> AuthSession:
        """Exchange a refresh token for a fresh session (rotates the token)."""
        data = self._post(
            "/token?grant_type=refresh_token", {"refresh_token": refresh_token}
        )
        return _parse_session(data)

    def sign_out(self, access_token: str) -> None:
        """Revoke the session server-side. Best-effort: a failure is ignored —
        the local cookie is cleared regardless, which is what signs the user out."""
        try:
            httpx.post(
                self._auth_url + "/logout",
                headers={**self._headers, "Authorization": f"Bearer {access_token}"},
                timeout=_TIMEOUT,
            )
        except httpx.HTTPError:
            pass

    def _post(self, path: str, payload: dict[str, str]) -> dict[str, Any]:
        """POST to a GoTrue endpoint, turning every failure into an AuthError.

        The single funnel all four public methods share, so no caller has to
        repeat the error handling. Three failure modes collapse to one
        translatable key: the network is unreachable, the response is not JSON,
        or the status is >= 400 (mapped by :func:`_error_key`). Nothing raw
        from upstream escapes — an ``httpx`` traceback must never reach a nurse.
        """
        try:
            response = httpx.post(
                self._auth_url + path,
                json=payload,
                headers=self._headers,
                timeout=_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise AuthError("error.auth.unreachable") from exc
        body: dict[str, Any] = {}
        if response.headers.get("content-type", "").startswith("application/json"):
            body = response.json()
        if response.status_code >= 400:
            raise AuthError(_error_key(body))
        return body


class AdminClient:
    """GoTrue **admin** operations, authorised by the service-role key.

    Kept separate from :class:`AuthClient` on purpose: this client wields the
    service-role key, which bypasses Row-Level Security and can act on *any*
    account. It is used by exactly one path — irreversible account deletion — so
    its blast radius is contained to that one method rather than woven through the
    everyday sign-in client every request builds.
    """

    def __init__(self, base_url: str, service_role_key: str) -> None:
        """Point the client at GoTrue's admin endpoints, with the elevated key.

        The service-role key must be sent as *both* ``apikey`` and a bearer
        token — GoTrue's admin routes check the role in the Authorization
        header, not just the api key. This key bypasses Row-Level Security and
        can act on any account, which is why it is confined to this class and
        the one destructive method below.
        """
        self._admin_url = base_url.rstrip("/") + "/auth/v1/admin"
        # The service-role key authorises as both apikey and bearer — GoTrue's
        # admin endpoints require the elevated role in the Authorization header.
        self._headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
        }

    def delete_user(self, user_id: uuid.UUID) -> None:
        """Delete a Supabase Auth user by id (GoTrue admin endpoint).

        This removes the row in ``auth.users``, which CASCADEs every facility the
        user owns (``facility.owner_id ... on delete cascade``). Raises
        ``AuthError`` if GoTrue is unreachable or refuses — the caller surfaces a
        clear failure rather than telling the nurse her account is gone when it
        isn't.
        """
        try:
            response = httpx.delete(
                f"{self._admin_url}/users/{user_id}",
                headers=self._headers,
                timeout=_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise AuthError("error.auth.unreachable") from exc
        if response.status_code >= 400:
            raise AuthError("error.auth.delete_failed")


def generate_pkce_pair() -> tuple[str, str]:
    """Return a ``(code_verifier, code_challenge)`` pair for an OAuth PKCE flow.

    The verifier is a high-entropy secret kept in the session; the challenge is
    its SHA-256, base64url-encoded without padding (the ``s256`` method) and is
    the only half that travels to the provider.
    """
    verifier = secrets.token_urlsafe(64)  # ~86 chars, within the 43–128 spec
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _error_key(body: dict[str, Any]) -> str:
    """Map a GoTrue error body to an i18n key — never leak the raw message."""
    code = str(body.get("error_code") or body.get("code") or "")
    if code == "invalid_credentials":
        return "error.auth.bad_credentials"
    if code in ("user_already_exists", "email_exists"):
        return "error.auth.email_exists"
    if code == "weak_password":
        return "error.auth.weak_password"
    if code == "validation_failed":
        return "error.auth.invalid_email"
    if code == "over_request_rate_limit":
        return "error.auth.rate_limited"
    return "error.auth.failed"


def _parse_session(data: dict[str, Any]) -> AuthSession:
    """Build an AuthSession from a GoTrue token/signup response."""
    try:
        user = data["user"]
        expires_at = int(
            data.get("expires_at") or time.time() + int(data["expires_in"])
        )
        return AuthSession(
            user_id=uuid.UUID(str(user["id"])),
            email=str(user.get("email") or ""),
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            expires_at=expires_at,
        )
    except (KeyError, TypeError, ValueError) as exc:
        # An unexpected response shape — treat as a failed sign-in, not a crash.
        raise AuthError("error.auth.failed") from exc


# ---------------------------------------------------------------------------
# Flask session plumbing
# ---------------------------------------------------------------------------


def client_from_config() -> AuthClient:
    """The AuthClient for this app's configured Supabase project."""
    return AuthClient(
        base_url=str(current_app.config["SUPABASE_URL"]),
        anon_key=str(current_app.config["SUPABASE_ANON_KEY"]),
    )


def admin_client_from_config() -> AdminClient:
    """The AdminClient for this app's Supabase project (service-role key).

    Reads ``SUPABASE_SERVICE_ROLE_KEY`` (set in :func:`web.create_app`). Only the
    account-deletion path uses it; everything else goes through the anon-key
    :func:`client_from_config`.
    """
    return AdminClient(
        base_url=str(current_app.config["SUPABASE_URL"]),
        service_role_key=str(current_app.config["SUPABASE_SERVICE_ROLE_KEY"]),
    )


def login_session(auth_session: AuthSession) -> None:
    """Record a signed-in user in the (signed, httponly) Flask session cookie."""
    session.permanent = True  # survive the browser closing; nurses stay signed in
    session[_SESSION_KEY] = {
        "user_id": str(auth_session.user_id),
        "email": auth_session.email,
        "access_token": auth_session.access_token,
        "refresh_token": auth_session.refresh_token,
        "expires_at": auth_session.expires_at,
    }


def begin_oauth(next_path: str | None) -> str:
    """Start an OAuth handshake: stash a fresh PKCE verifier (and where to land
    afterwards) in the session, and return the challenge to send to the provider."""
    verifier, challenge = generate_pkce_pair()
    session[_OAUTH_KEY] = {"verifier": verifier, "next": next_path}
    return challenge


def take_oauth_verifier() -> tuple[str | None, str | None]:
    """Pop the stored PKCE verifier and post-login path (single use).

    Returns ``(None, None)`` when there is no in-flight handshake — a stale,
    duplicated, or forged callback — which the caller treats as a failed sign-in.
    """
    stored = session.pop(_OAUTH_KEY, None)
    if not isinstance(stored, dict):
        return None, None
    verifier = stored.get("verifier")
    next_path = stored.get("next")
    return (
        verifier if isinstance(verifier, str) else None,
        next_path if isinstance(next_path, str) else None,
    )


def logout_session() -> None:
    """Sign out locally: revoke server-side best-effort, then drop the cookie."""
    stored = session.pop(_SESSION_KEY, None)
    if isinstance(stored, dict) and stored.get("access_token"):
        client_from_config().sign_out(str(stored["access_token"]))


def current_owner() -> uuid.UUID | None:
    """The signed-in user's id, or ``None`` when no valid session exists.

    When the stored access token has (nearly) expired, the refresh token is
    exchanged for a fresh session — transparently extending the sign-in AND
    re-validating the account against Supabase. A failed refresh (revoked user,
    rotated token) clears the session: the request proceeds as signed-out.
    """
    stored = session.get(_SESSION_KEY)
    if not isinstance(stored, dict):
        return None
    try:
        user_id = uuid.UUID(str(stored["user_id"]))
        expires_at = int(stored["expires_at"])
        refresh_token = str(stored["refresh_token"])
    except KeyError, TypeError, ValueError:
        session.pop(_SESSION_KEY, None)  # a malformed/stale cookie: sign out
        return None

    if time.time() < expires_at - _EXPIRY_SKEW_SECONDS:
        return user_id

    try:
        refreshed = client_from_config().refresh(refresh_token)
    except AuthError:
        session.pop(_SESSION_KEY, None)
        return None
    login_session(refreshed)
    return refreshed.user_id


def current_email() -> str:
    """The signed-in user's email for display, or an empty string."""
    stored = session.get(_SESSION_KEY)
    if isinstance(stored, dict):
        return str(stored.get("email") or "")
    return ""


# Re-exported so callers needing "how long is a session" reason in one place.
SESSION_LIFETIME = datetime.timedelta(days=30)
