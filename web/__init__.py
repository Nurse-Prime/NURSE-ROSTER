"""The web interface: a phone-first, server-rendered view of stored rosters.

The thinnest layer over :mod:`app.service` / :mod:`app.store` — the visual
analogue of :mod:`app.cli`. It holds no scheduling logic and no SQL; routes call
the store/service and hand the result to a template. Dependencies point one way
only: ``web`` imports ``app`` and ``engine``, and nothing imports ``web``
(data model → engine → app → web).

Run it for development with ``python -m web`` (see :mod:`web.__main__`).
"""

import os
from urllib.parse import urlsplit

from flask import Flask, Response, abort, request

from web.db import close_connection
from web.views import bp

_DEFAULT_DB = "roster.db"

# Sent on every response. script/style allow 'unsafe-inline' because the base
# template registers the service worker inline and pages carry small inline
# scripts; tightening that (external files + nonces) is a follow-up milestone.
_CSP = (
    "default-src 'self'; img-src 'self' data:; "
    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'self'"
)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def create_app(db_path: str | None = None) -> Flask:
    """Build the Flask app, wired to a SQLite database file.

    The app-factory pattern: each call is an independent app, so a test can spin
    one up against a throwaway database (mirrors how :func:`app.cli.main` takes
    ``--db``). The path falls back to the ``ROSTER_DB`` environment variable, then
    to ``roster.db`` — the same default the CLI uses, so both interfaces read and
    write the same data.
    """
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.environ.get("ROSTER_DB") or _DEFAULT_DB
    app.teardown_appcontext(close_connection)
    app.register_blueprint(bp)

    @app.before_request
    def _reject_cross_origin_writes() -> None:
        """Lightweight CSRF defense for the LAN/tunnel deployment.

        A state-changing request whose ``Origin`` host isn't ours is a cross-site
        submission (e.g. a malicious page POSTing to delete a nurse). Same-origin
        posts match the host or omit ``Origin`` entirely, so they pass. We compare
        only the host (not the scheme) so a TLS-terminating tunnel doesn't 403 its
        own forms. This is not a full token scheme — that stays a milestone.
        """
        if request.method in _WRITE_METHODS:
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                abort(403)

    @app.after_request
    def _security_headers(response: Response) -> Response:
        """Baseline hardening headers on every response (review #8)."""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", _CSP)
        return response

    return app
