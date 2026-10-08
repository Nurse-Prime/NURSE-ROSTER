"""The web interface: a phone-first, server-rendered view of stored rosters.

The thinnest layer over :mod:`app.service` / :mod:`app.store` — the visual
analogue of :mod:`app.cli`. It holds no scheduling logic and no SQL; routes call
the store/service and hand the result to a template. Dependencies point one way
only: ``web`` imports ``app`` and ``engine``, and nothing imports ``web``
(data model → engine → app → web).

Run it for development with ``python -m web`` (see :mod:`web.__main__`).
"""

import functools
import os
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, request, url_for
from werkzeug.security import safe_join
from werkzeug.wrappers import Response as WerkzeugResponse

from app import store
from engine import solve_week
from web import assets, auth, i18n, logging_config, observability
from web.db import POOL_KEY, close_connection
from web.views import bp

_LANG_COOKIE = "lang"

_CSRF_COOKIE = "csrf_token"

# Local Supabase defaults (the well-known demo keys every local stack shares).
# Production supplies SUPABASE_URL / SUPABASE_ANON_KEY / SECRET_KEY via env (P4).
_LOCAL_SUPABASE_URL = "http://127.0.0.1:54321"
_LOCAL_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6ImFub24iLCJleHAiOjE5ODM4MTI5OTZ9."
    "CRXP1A7WOeoJeXxjNni43kdQwgnWNReilDMblYTn_I0"
)
# The well-known service-role key every local Supabase stack ships with (a
# publicly-documented demo fixture, the same family as _LOCAL_ANON_KEY above).
# It authorises GoTrue admin operations (account deletion) against the local
# stack ONLY. Production MUST set SUPABASE_SERVICE_ROLE_KEY explicitly from the
# host's secret store — _require_production_config() refuses to boot without it.
_LOCAL_SERVICE_ROLE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4Mzgx"
    "Mjk5Nn0.EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU"
)
_DEV_SECRET_KEY = "dev-only-session-key-not-for-production"  # noqa: S105

# Endpoints reachable without signing in: the auth pages themselves, the PWA
# shell (a service worker must install before login), and the language toggle.
_PUBLIC_ENDPOINTS = frozenset(
    {
        "pages.home",
        # Readiness probe for deploy/uptime monitoring — must answer without a
        # session, or a monitor gets a 302 to /login instead of {"status": "ok"}.
        "pages.healthz",
        "pages.login",
        "pages.login_google",
        "pages.auth_callback",
        "pages.signup",
        "pages.service_worker",
        "pages.manifest",
        "pages.offline",
        "pages.set_language",
        "pages.robots_txt",
        "pages.sitemap_xml",
        # Legal + data-rights pages must be readable without an account: the
        # Privacy Policy and Terms (checklist §6/§14) and the public
        # account-deletion info page Google requires reachable without login (§13).
        "pages.privacy",
        "pages.terms",
        "pages.delete_info",
        "static",
    }
)

# Sent on every response. script/style allow 'unsafe-inline' because the base
# template registers the service worker inline and pages carry small inline
# scripts; tightening that (external files + nonces) is a follow-up milestone.
_CSP = (
    "default-src 'self'; img-src 'self' data:; "
    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _is_production() -> bool:
    """Whether this process is a production deploy.

    Declared by ``ENV=production``, or detected on Render, which always sets
    ``RENDER=true``: detection fails closed, so a deploy that forgot to declare
    itself still refuses the dev secrets rather than booting on them (see
    docs/decisions/012-production-is-detected-not-declared.md). The one switch
    the boot guard, the cookie-transport hardening and Sentry's environment
    all key off.
    """
    declared = os.environ.get("ENV", "").strip().lower() == "production"
    return declared or bool(os.environ.get("RENDER"))


def _require_production_config() -> None:
    """Refuse to boot a production app on development defaults (P4, §5/§12).

    Production is declared by ``ENV=production`` (set once in the host's
    environment). Locally nothing is required — every setting has a safe
    local-stack default — but a production process missing any secret stops
    with a message naming exactly what to set, rather than running with the
    publicly-known dev values.
    """
    if not _is_production():
        return
    required = (
        "SECRET_KEY",
        "DATABASE_URL",
        "SUPABASE_URL",
        "SUPABASE_ANON_KEY",
        # The account-deletion path (§6/§13) calls the GoTrue admin API with this;
        # it must never fall back to the publicly-known local demo key in prod.
        "SUPABASE_SERVICE_ROLE_KEY",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            "This is a production deploy (ENV=production or RENDER is set) but "
            f"these environment variables are not set: {', '.join(missing)}. Set "
            "them in the host's secret store — they must never live in the repo "
            "(.env.example documents each)."
        )
    if os.environ.get("SECRET_KEY") == _DEV_SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY is the public development key from the repo; anyone could "
            "forge a session with it. Set a long random value in the host's "
            "secret store."
        )


def _solver_workers_from_env() -> int | None:
    """Parse SOLVER_WORKERS: a cap on CP-SAT's parallel search workers.

    Unset or blank means None — the library default, right for a dev machine
    with real cores. Production sets a small cap (e.g. 2): on a ~1-CPU host
    the many-worker default thrashes the core and the search visibly decays
    (measured 2026-07-16: a live roster ≥29% above the best a healthy search
    reaches). A malformed value is ignored with a warning rather than taking
    the app down — but never silently (§7).
    """
    raw = os.environ.get("SOLVER_WORKERS", "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logging_config.logger.warning(
            "SOLVER_WORKERS=%r is not a positive integer; using the library default",
            raw,
        )
        return None
    return value


def create_app(dsn: str | None = None, *, verify_database: bool = True) -> Flask:
    """Build the Flask app, wired to a Postgres database (build-plan P2).

    The app-factory pattern: each call is an independent app, so a test can spin
    one up against its own database (mirrors how :func:`app.cli.main` takes
    ``--db``). The DSN falls back to the ``DATABASE_URL`` environment variable,
    then to the local Supabase stack — the same defaults the CLI uses, so both
    interfaces read and write the same data.

    The database is checked once, here, against the schema this code reads
    (``verify_database``, decision 023): a deploy whose migration never reached
    the database fails to start instead of failing every request. A test that
    builds an app around an unreachable address passes ``False``.

    ``OWNER_ID`` is the account every query is scoped to. Until P3 wires real
    Supabase Auth logins it is the fixed dev owner; P3 replaces it with the
    logged-in user's id per request.

    With ``ENV=production`` set, every secret must come explicitly from the
    environment — the app refuses to boot on a dev default (P4), so a deploy
    can never silently run with the local demo keys or a known session key.
    """
    _require_production_config()
    # Observability (P6, §8): structured JSON logging to stdout, and Sentry only
    # when SENTRY_DSN is set (inert otherwise). Both are safe to call on every
    # app build — configure_logging is idempotent and init_sentry no-ops with no
    # DSN — so tests that spin up many apps don't stack handlers or need the SDK.
    logging_config.configure_logging()
    observability.init_sentry(production=_is_production())
    app = Flask(__name__)
    app.config["DATABASE_URL"] = (
        dsn or os.environ.get("DATABASE_URL") or store.LOCAL_DSN
    )
    # Fail at boot, not per request, when the code is ahead of the database.
    # Under gunicorn --preload this runs in the master before any worker forks,
    # so a deploy ahead of its migration is marked failed and the host keeps
    # the previous version serving (decision 023; the 2026-10-07 outage).
    if verify_database:
        store.verify_database(app.config["DATABASE_URL"])
    # The pool every request draws its connection from (web.db, decision 024).
    # Built closed: under --preload this is still the master process, and a
    # connection opened here would be shared by every forked worker. Each
    # worker opens it on its first request.
    app.extensions[POOL_KEY] = store.open_pool(app.config["DATABASE_URL"])
    # Solver parallelism cap (2026-07-16 decay finding) — see the parser's why.
    app.config["SOLVER_WORKERS"] = _solver_workers_from_env()
    # The solver the generate handlers hand to app.service.generate_week: the
    # real engine with this host's worker cap bound in. Tests put a fake here
    # so the web layer is exercised without a CP-SAT search (tests/fakes.py).
    app.config["SOLVE_WEEK"] = functools.partial(
        solve_week, num_workers=app.config["SOLVER_WORKERS"]
    )
    # Supabase Auth (P3). The session cookie is signed with SECRET_KEY — the dev
    # default is fine locally; production MUST set it from the host's secrets (P4).
    app.config["SUPABASE_URL"] = os.environ.get("SUPABASE_URL", _LOCAL_SUPABASE_URL)
    app.config["SUPABASE_ANON_KEY"] = os.environ.get(
        "SUPABASE_ANON_KEY", _LOCAL_ANON_KEY
    )
    # Used only by the irreversible account-deletion path (GoTrue admin API). The
    # local default works against `supabase start`; production sets it explicitly
    # (the production-config guard above requires it when ENV=production).
    app.config["SUPABASE_SERVICE_ROLE_KEY"] = os.environ.get(
        "SUPABASE_SERVICE_ROLE_KEY", _LOCAL_SERVICE_ROLE_KEY
    )
    app.secret_key = os.environ.get("SECRET_KEY", _DEV_SECRET_KEY)
    # Cookie transport hardening (security audit 2026-07-13). Render already
    # redirects http→https, but the browser attaches cookies to the plain-http
    # request BEFORE the redirect — only the Secure flag keeps them off the
    # wire there. Production-only: local dev serves http://127.0.0.1, where a
    # Secure session cookie would be dropped and sign-in would silently break.
    # Lax, not Strict: the OAuth callback is a cross-site top-level GET and
    # must still carry the session cookie holding the PKCE verifier.
    app.config["SESSION_COOKIE_SECURE"] = _is_production()
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    # The one public hostname the site answers on. Production sets
    # CANONICAL_HOST=off-on-duty.com; every other host (www, the *.onrender.com
    # platform URL) is funnelled to it so search engines index a single address
    # instead of treating www/apex/onrender as duplicate content. Unset locally
    # → no canonicalisation (dev runs on 127.0.0.1).
    app.config["CANONICAL_HOST"] = os.environ.get("CANONICAL_HOST") or None
    app.permanent_session_lifetime = auth.SESSION_LIFETIME
    # Tests may disable the login wall; OWNER_ID is then the acting account
    # (mirrors CSRF_PROTECT below). Both are always ON for a real run.
    app.config.setdefault("LOGIN_DISABLED", False)
    app.config.setdefault("OWNER_ID", store.DEV_OWNER_ID)
    # CSRF token enforcement (below). On by default; a test client sets it False to
    # POST without first fetching a token.
    app.config.setdefault("CSRF_PROTECT", True)
    app.teardown_appcontext(close_connection)
    app.register_blueprint(bp)
    # Per-request id + request log, and the friendly translated error pages that
    # replace stack traces (P6, §7/§8/§11). Registered here so the request-log
    # after_request sees g.owner_id once the login wall below has set it.
    observability.register_request_logging(app)
    observability.register_error_handlers(app)

    @app.url_defaults
    def _version_static_urls(endpoint: str, values: dict[str, Any]) -> None:
        """Give every stylesheet and script URL its content version (``?v=``).

        A changed file then has a new URL, so the service worker's cache-first
        rule can never serve a stale copy (see :mod:`web.assets`). A file that
        can't be read keeps a plain URL — an error page must still render.
        """
        filename = values.get("filename")
        if endpoint != "static" or "v" in values or not isinstance(filename, str):
            return
        if not filename.endswith(assets.VERSIONED_SUFFIXES) or not app.static_folder:
            return
        path = safe_join(app.static_folder, filename)
        if path is None:
            return
        try:
            values["v"] = assets.asset_version(Path(path))
        except OSError:
            return

    @app.before_request
    def _canonical_host_redirect() -> WerkzeugResponse | None:
        """Send every request to the one canonical host (the custom-domain task).

        Registered first, so canonicalisation happens before the login wall. A
        GET/HEAD arriving on any public alias — ``www.`` most importantly — is
        301-redirected to ``CANONICAL_HOST``, so Google ranks a single URL rather
        than splitting signal across www/apex. Two deliberate exemptions:

        * Only **GET/HEAD** redirect. A 301 on a POST would drop the form body;
          in normal use a write only ever leaves an already-canonical page.
        * The platform ``*.onrender.com`` host is **left alone** — Render's
          internal health check rides on it and a redirect there can fail the
          check and block a deploy. It is instead kept out of search results
          with a ``noindex`` header (see :func:`_security_headers`).
        """
        canonical = app.config["CANONICAL_HOST"]
        if not canonical or request.method not in ("GET", "HEAD"):
            return None
        host = request.host.split(":", 1)[0].lower()  # drop any :port
        if host == canonical or host.endswith(".onrender.com"):
            return None
        query = request.query_string.decode("latin-1")
        target = f"https://{canonical}{request.path}" + (f"?{query}" if query else "")
        return redirect(target, code=301)

    @app.before_request
    def _origin_and_csrf_guard() -> None:
        """Two layered defenses on state-changing requests (review #8).

        (1) Origin check: a write whose ``Origin`` host isn't ours is a cross-site
        submission (e.g. a malicious page deleting a nurse). Same-origin posts match
        the host or omit ``Origin``. Host-only compare so a TLS-terminating tunnel
        doesn't 403 its own forms. (2) Double-submit CSRF token: the form carries a
        token the server also set as a cookie; an attacker can neither read the
        victim's cookie nor forge a matching field. No server session needed.
        """
        g.lang = i18n.normalise_lang(request.cookies.get(_LANG_COOKIE))
        g.csrf_token = request.cookies.get(_CSRF_COOKIE) or secrets.token_urlsafe(32)
        if request.method not in _WRITE_METHODS:
            return
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            abort(403)
        if app.config["CSRF_PROTECT"]:
            cookie = request.cookies.get(_CSRF_COOKIE)
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not cookie or not sent or not secrets.compare_digest(cookie, sent):
                abort(403)

    @app.before_request
    def _require_login() -> WerkzeugResponse | None:
        """Every page needs a signed-in user (P3); the PWA shell stays public.

        Registered after the CSRF guard, so the login/signup forms are still
        CSRF-protected. ``g.owner_id`` is the account every query is scoped to —
        the app-level authorization control, and what :func:`web.db.get_connection`
        scopes the request's database connection to, so Row-Level Security
        enforces the same boundary beneath it (decision 022).
        """
        if app.config["LOGIN_DISABLED"]:  # tests only — never a real run
            g.owner_id = app.config["OWNER_ID"]
            return None
        if request.endpoint is None or request.endpoint in _PUBLIC_ENDPOINTS:
            return None
        owner = auth.current_owner()  # may transparently refresh the session
        if owner is None:
            # Send them to sign in, remembering where they were heading (GET
            # only — re-issuing a redirected POST would be surprising).
            next_path = request.path if request.method == "GET" else None
            return redirect(url_for("pages.login", next=next_path))
        g.owner_id = owner
        return None

    @app.after_request
    def _security_headers(response: Response) -> Response:
        """Set the CSRF cookie (once) and baseline hardening headers (review #8)."""
        token = getattr(g, "csrf_token", None)
        if token and request.cookies.get(_CSRF_COOKIE) != token:
            response.set_cookie(
                _CSRF_COOKIE,
                token,
                samesite="Strict",
                httponly=True,
                # One source of truth for "cookies ride HTTPS only" — the same
                # production switch the session cookie uses (set in create_app).
                secure=app.config["SESSION_COOKIE_SECURE"],
            )
        if app.config["SESSION_COOKIE_SECURE"]:
            # Pin browsers to HTTPS for a year so the cookie-exposing plain-http
            # first hop stops happening at all after the first visit.
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", _CSP)
        # A response served from any non-canonical host — the *.onrender.com
        # platform URL chiefly (www is already 301'd away on GET above) — must
        # not compete with off-on-duty.com in search results.
        canonical = app.config["CANONICAL_HOST"]
        if canonical and request.host.split(":", 1)[0].lower() != canonical:
            response.headers.setdefault("X-Robots-Tag", "noindex")
        return response

    @app.context_processor
    def _inject_template_globals() -> dict[str, object]:
        """Expose the CSRF token, i18n helpers, and canonical URLs to templates."""
        lang = getattr(g, "lang", i18n.DEFAULT_LANG)
        # Absolute base for canonical/OG/sitemap URLs: the canonical host in
        # production, else whatever host this request came in on (so dev and
        # preview deploys still emit correct, self-referential links).
        canonical_host = app.config["CANONICAL_HOST"]
        site_url = (
            f"https://{canonical_host}"
            if canonical_host
            else request.url_root.rstrip("/")
        )
        return {
            "csrf_token": lambda: getattr(g, "csrf_token", ""),
            "t": lambda key: i18n.translate(key, lang),
            "current_lang": lang,
            "languages": i18n.LANGUAGES,
            # Signed-in state for the chrome (logout button, account email).
            "logged_in": getattr(g, "owner_id", None) is not None,
            "account_email": auth.current_email(),
            "site_url": site_url,
            "canonical_url": site_url + request.path,
        }

    return app
