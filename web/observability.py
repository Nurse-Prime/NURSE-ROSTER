"""Wiring for observability and friendly error handling (build-plan P6).

This module owns three things that :func:`web.create_app` switches on, kept here
so the app factory stays a thin assembly:

1. **Error handlers** (§7 [T1], §11) — a nurse must never see a stack trace or
   developer jargon. We register handlers for 404 / 403 / 500 and a catch-all
   ``Exception``; each logs the full traceback *server-side* (tagged with the
   request id, so it ties back to the request log line) and renders a calm,
   plain-language, translated page. The 500 page reassures and links home.

2. **A per-request id and request log** (§8) — a short id minted at the start of
   each request and emitted, with method/path/status/latency and the owner id
   when known, after the response. The same id is attached to any error
   traceback, so one incident is reconstructable from the logs.

3. **Sentry** (§8 [T2]) — *opt-in*. If ``SENTRY_DSN`` is set we initialise the
   SDK; if it is unset this is completely inert (and the SDK need not even be
   installed). The import is lazy and guarded so type-checking and a normal local
   run never require the package.
"""

import os
import time
import uuid

from flask import Flask, Response, g, render_template, request
from werkzeug.exceptions import HTTPException

from web import logging_config

# Request-scoped keys on ``g``. Names are namespaced to avoid colliding with the
# app's own ``g.lang`` / ``g.owner_id`` / ``g.csrf_token``.
_REQUEST_ID_ATTR = "request_id"
_REQUEST_START_ATTR = "_request_start"


def init_sentry() -> bool:
    """Initialise Sentry iff ``SENTRY_DSN`` is set; otherwise do nothing (§8 [T2]).

    Returns ``True`` when Sentry was initialised, ``False`` when it stayed inert
    (no DSN, or the SDK is not installed). The import lives *inside* the ``dsn``
    branch so neither type-checking nor a normal run needs ``sentry-sdk`` present
    — it is an optional production dependency the host installs and enables.
    """
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        # Imported lazily: only a production process with a DSN set ever needs the
        # package. mypy stays clean WITHOUT sentry-sdk installed via the
        # ignore_missing_imports override for sentry_sdk.* in pyproject.toml.
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
    except ImportError:
        # DSN set but the SDK isn't installed — log loudly, don't crash the app.
        logging_config.logger.warning("SENTRY_DSN set but sentry-sdk not installed")
        return False
    sentry_sdk.init(
        dsn=dsn,
        integrations=[FlaskIntegration()],
        # Don't attach request bodies/headers to events — they can carry the
        # email, password, or session cookie we are careful never to log (§8).
        send_default_pii=False,
        environment=os.environ.get("ENV", "development"),
    )
    return True


def register_request_logging(app: Flask) -> None:
    """Mint a request id on the way in and log the request on the way out (§8).

    The ``before_request`` here runs after the app's own hooks register, so
    ``g.owner_id`` (set by the login wall) is available to the ``after_request``
    line when the request was authenticated.
    """

    @app.before_request
    def _start_request() -> None:
        # A short correlation id: enough entropy to be unique in the logs, short
        # enough to eyeball. Stored on g so the error handlers can quote it.
        setattr(g, _REQUEST_ID_ATTR, uuid.uuid4().hex[:12])
        setattr(g, _REQUEST_START_ATTR, time.perf_counter())

    @app.after_request
    def _log_request(response: Response) -> Response:
        start = getattr(g, _REQUEST_START_ATTR, None)
        duration_ms = (time.perf_counter() - start) * 1000.0 if start else 0.0
        logging_config.log_request(
            request_id=getattr(g, _REQUEST_ID_ATTR, "-"),
            method=request.method,
            path=request.path,  # no query string — it can carry input (§8)
            status=response.status_code,
            duration_ms=duration_ms,
            owner_id=getattr(g, "owner_id", None),
        )
        return response


def register_error_handlers(app: Flask) -> None:
    """Friendly, translated error pages instead of tracebacks (§7 [T1], §11).

    404 / 403 get a calm "not found" / "not allowed" page; 500 and any
    uncaught exception get a reassuring "something went wrong" page that links
    home. Every 500-class error logs its full traceback server-side, tagged with
    the request id, so the cause is recoverable from the logs without ever showing
    a nurse a stack trace.
    """

    @app.errorhandler(404)
    def _not_found(error: HTTPException) -> tuple[str, int]:
        return _render_error("error.page.not_found", 404), 404

    @app.errorhandler(403)
    def _forbidden(error: HTTPException) -> tuple[str, int]:
        return _render_error("error.page.forbidden", 403), 403

    @app.errorhandler(500)
    def _server_error(error: Exception) -> tuple[str, int]:
        _log_traceback(error)
        return _render_error("error.page.server", 500), 500

    @app.errorhandler(Exception)
    def _unhandled(error: Exception) -> HTTPException | tuple[str, int]:
        # An HTTPException carries its own status (e.g. abort(400)) and is not a
        # bug — return it unchanged so Flask sends its own response. (Re-raising
        # it here does NOT fall back to the default rendering: an exception
        # escaping an error handler is escalated to a 500, which turned every
        # route-level abort(400) into a server error.) Only a genuinely
        # unexpected exception falls through to the 500 page.
        if isinstance(error, HTTPException):
            return error
        _log_traceback(error)
        return _render_error("error.page.server", 500), 500


def _log_traceback(error: BaseException) -> None:
    """Record a 500's full traceback server-side, tied to the request id (§8).

    The traceback is for us, never the user. ``exc_info`` makes the JSON
    formatter attach the rendered traceback to the log line; ``request_id`` lets
    us join it to the request log entry for the same request.
    """
    logging_config.logger.error(
        "unhandled exception",
        exc_info=error,
        extra={
            "event": "error",
            "request_id": getattr(g, _REQUEST_ID_ATTR, "-"),
            "path": request.path if request else "-",
        },
    )


def _render_error(message_key: str, status: int) -> str:
    """Render the friendly error page, defensively (§7 [T1], §11).

    The page must appear even when the failure happened *before* the normal
    request context was fully set up, so rendering is wrapped: if the template or
    its context globals are themselves broken, we fall back to a hard-coded,
    bilingual plain-text page rather than letting the error handler error. The
    request id is surfaced (small, muted) so a nurse who reports a problem can
    quote it and we can find the exact traceback.
    """
    request_id = getattr(g, _REQUEST_ID_ATTR, "")
    try:
        return render_template(
            "error.html", message_key=message_key, request_id=request_id
        )
    except Exception:  # noqa: BLE001 — a failing error page must still say *something*
        # Last-resort static fallback: no i18n, no templating, can't itself fail.
        return (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<title>Something went wrong</title></head><body>"
            "<h1>Something went wrong / Iets het verkeerd geloop</h1>"
            "<p>Please try again in a moment. / Probeer asseblief weer oor 'n "
            "oomblik.</p>"
            "<p><a href='/'>Home</a></p></body></html>"
        )
