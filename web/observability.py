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
   run never require the package. Exceptions reach Sentry through *one* explicit
   call (:func:`_capture_to_sentry`) rather than an integration hook — see that
   function for why the Flask integration alone would never fire here.
"""

import os
import time
import uuid
from typing import TYPE_CHECKING

from flask import Flask, Response, g, render_template, request
from werkzeug.exceptions import HTTPException

from web import logging_config

if TYPE_CHECKING:
    # Types only — the runtime import stays optional (see init_sentry). When
    # sentry-sdk is absent these resolve to Any via the pyproject override, so
    # type-checking works with or without the package installed.
    from sentry_sdk.types import Event, Hint

# Request-scoped keys on ``g``. Names are namespaced to avoid colliding with the
# app's own ``g.lang`` / ``g.owner_id`` / ``g.csrf_token``.
_REQUEST_ID_ATTR = "request_id"
_REQUEST_START_ATTR = "_request_start"

# The only request headers a Sentry event keeps (lower-cased) — enough to tell
# a phone from a desktop and a form post from a page load, nothing that names
# a person or a previous page.
_SENTRY_HEADERS_KEPT = frozenset(
    {"user-agent", "content-type", "content-length", "host"}
)


def init_sentry(production: bool = False) -> bool:
    """Initialise Sentry iff ``SENTRY_DSN`` is set; otherwise do nothing (§8 [T2]).

    Returns ``True`` when Sentry was initialised, ``False`` when it stayed inert
    (no DSN, or the SDK is not installed). The import lives *inside* the ``dsn``
    branch so neither type-checking nor a normal run needs ``sentry-sdk`` present
    — it is an optional production dependency the host installs and enables.
    ``production`` comes from the app factory's own detection (passed in rather
    than imported, which would be circular), so a deploy detected without
    ``ENV`` is still filed under "production".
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
        from sentry_sdk.integrations.logging import LoggingIntegration
    except ImportError:
        # DSN set but the SDK isn't installed — log loudly, don't crash the app.
        logging_config.logger.warning("SENTRY_DSN set but sentry-sdk not installed")
        return False
    sentry_sdk.init(
        dsn=dsn,
        integrations=[
            FlaskIntegration(),
            # ``event_level=None`` turns OFF the logging integration's default of
            # promoting every ERROR record to a Sentry event. Left at its default
            # it would raise an event for _log_traceback's ``logger.error`` while
            # _capture_to_sentry raises another for the same exception — one bug,
            # two alerts. Breadcrumbs stay on (``level`` keeps its INFO default),
            # so an event still arrives carrying the request/solve/audit lines
            # that preceded it.
            LoggingIntegration(event_level=None),
        ],
        # Keeps cookies, the client IP and the auth headers off events. It does
        # NOT keep off form bodies, frame locals, the query string or Referer —
        # the two options below and _scrub_event handle those (§8).
        send_default_pii=False,
        # A form body can hold a nurse's name, a marked day-off grid, an email.
        max_request_body_size="never",
        # Every frame's locals would otherwise ride along — nurse_name included.
        include_local_variables=False,
        environment=(
            "production" if production else os.environ.get("ENV", "development")
        ),
        # Which deploy broke. Render exposes the running commit as
        # RENDER_GIT_COMMIT; unset locally, and Sentry simply records no release.
        release=os.environ.get("RENDER_GIT_COMMIT") or None,
        # Sentry builds the event's URL itself, from the request — our log
        # redaction cannot reach it, so it is scrubbed on the way out.
        before_send=_scrub_event,
    )
    return True


def _scrub_event(event: "Event", _hint: "Hint") -> "Event":
    """Strip a nurse's name out of a Sentry event before it leaves the process (§8).

    ``send_default_pii=False`` keeps cookies and the client IP off the event, but
    not the URL, the query string, the body, or the Referer. One route names a
    nurse in the path (see :func:`web.logging_config.redact_path`, the single
    source of that rule); the query string can carry a marked day-off grid with
    leave types (``?off=Name|date|leave:sick``); the Referer is the previous
    page's full URL. The path is redacted, the query string and body are
    dropped, and only an allow-list of headers survives — so a header added at
    the edge (a forwarded client IP) can't slip through either. The transaction
    is redacted too, since it is derived from the same path.
    """
    request_data = event.get("request")
    if isinstance(request_data, dict):
        url = request_data.get("url")
        if isinstance(url, str):
            request_data["url"] = logging_config.redact_path(url)
        request_data.pop("query_string", None)
        request_data.pop("data", None)
        headers = request_data.get("headers")
        if isinstance(headers, dict):
            request_data["headers"] = {
                name: value
                for name, value in headers.items()
                if name.lower() in _SENTRY_HEADERS_KEPT
            }
    transaction = event.get("transaction")
    if isinstance(transaction, str):
        event["transaction"] = logging_config.redact_path(transaction)
    return event


def register_request_logging(app: Flask) -> None:
    """Mint a request id on the way in and log the request on the way out (§8).

    The ``before_request`` here runs after the app's own hooks register, so
    ``g.owner_id`` (set by the login wall) is available to the ``after_request``
    line when the request was authenticated.
    """

    @app.before_request
    def _start_request() -> None:
        """Stamp this request with a correlation id and a start time."""
        # A short correlation id: enough entropy to be unique in the logs, short
        # enough to eyeball. Stored on g so the error handlers can quote it.
        setattr(g, _REQUEST_ID_ATTR, uuid.uuid4().hex[:12])
        setattr(g, _REQUEST_START_ATTR, time.perf_counter())

    @app.after_request
    def _log_request(response: Response) -> Response:
        """Emit one structured line per request, then return the response as-is.

        Path only, never the query string: a query can carry a nurse's name or
        a marked day-off grid, and neither belongs in a log (§8). The response
        is passed through untouched — this hook observes, it never rewrites.
        """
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
        """A calm "not found" page. Not logged as a bug — a stale bookmark, a
        mistyped week, or a deleted facility all land here legitimately."""
        return _render_error("error.page.not_found", 404), 404

    @app.errorhandler(403)
    def _forbidden(error: HTTPException) -> tuple[str, int]:
        """A calm "not allowed" page, e.g. a rejected CSRF token."""
        return _render_error("error.page.forbidden", 403), 403

    @app.errorhandler(500)
    def _server_error(error: Exception) -> tuple[str, int]:
        """A real bug: log the traceback for us, show the friendly page to her."""
        _log_traceback(error)
        return _render_error("error.page.server", 500), 500

    @app.errorhandler(Exception)
    def _unhandled(error: Exception) -> HTTPException | tuple[str, int]:
        """Catch-all so no exception can ever escape as a stack trace.

        Passes deliberate ``abort(...)`` calls straight through and treats
        only genuinely unexpected exceptions as 500s — see the comment below
        for why returning the HTTPException matters rather than re-raising it.
        """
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
    us join it to the request log entry for the same request. The same exception
    is then forwarded to Sentry, so a crash raises an alert as well as a log line.
    """
    logging_config.logger.error(
        "unhandled exception",
        exc_info=error,
        extra={
            "event": "error",
            "request_id": getattr(g, _REQUEST_ID_ATTR, "-"),
            # Redacted for the same reason log_request redacts: one route carries
            # a nurse's name in the URL, and a 500 there must not log it.
            "path": logging_config.redact_path(request.path) if request else "-",
        },
    )
    _capture_to_sentry(error)


def _capture_to_sentry(error: BaseException) -> None:
    """Forward a 500's exception to Sentry explicitly (§8 [T2]).

    This call is deliberate, not redundant. Sentry's ``FlaskIntegration`` learns
    about crashes by subscribing to Flask's ``got_request_exception`` signal, and
    Flask does **not** send that signal for an exception that has a registered
    error handler — which is exactly what :func:`register_error_handlers`
    installs. So the integration alone would never see a real bug here, and
    installing a DSN would buy silence. Capturing at the one place we already
    catch is the honest fix.

    Safe in every configuration: with no ``SENTRY_DSN`` the SDK holds a
    non-recording client and both calls below are no-ops, and with the optional
    package absent we return before touching it. Never raises — a failure to
    report an error must not become a second error inside the error handler.
    """
    try:
        import sentry_sdk
    except ImportError:
        return  # optional dependency (see init_sentry); the log line still has it
    try:
        # The one id that joins all three views of an incident: what the nurse
        # reads on the error page as "Reference:", what the JSON log line
        # carries, and now what the Sentry event is tagged with.
        sentry_sdk.set_tag("request_id", getattr(g, _REQUEST_ID_ATTR, "-"))
        sentry_sdk.capture_exception(error)
    except Exception:  # noqa: BLE001 — reporting a crash must never cause one
        # We are already inside the error handler; the traceback is safely in the
        # log above, so degrade to a note rather than losing the friendly page.
        logging_config.logger.warning("could not report an exception to Sentry")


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
