"""Tests for observability and friendly error handling (build-plan P6).

These prove the reliability/observability contract WITHOUT a database: a forced
500 and a 404 render the calm, translated error page (never a traceback), and the
structured log emits identifiers only — never a name, email, token, or cookie
(§7 [T1], §8, §11). They build an app the same way tests/test_web.py does but skip
DB seeding: an error route and a no-DB route are all these assertions touch.

The audit-trail call sites in web/views.py run only on a successful mutation,
which needs the database; those are covered at integration (see the report), not
here, because this file deliberately avoids the shared local Supabase.
"""

import datetime
import json
import logging
import runpy
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from flask import Flask, request
from flask.testing import FlaskClient
from gunicorn import config as gunicorn_config

from engine import solve_week
from web import create_app, logging_config, observability

# A DSN that is never connected to — these tests only hit routes that don't touch
# the database, so the app builds and serves without a live Postgres.
_OFFLINE_DSN = "postgresql://nobody@127.0.0.1:1/none"


class _ListHandler(logging.Handler):
    """Capture LogRecords straight off the structured logger.

    The ``web`` logger deliberately does NOT propagate to the root (so production
    doesn't double-print), which means pytest's ``caplog`` — it hooks the root —
    sees nothing. Attaching this handler directly is the reliable way to assert on
    the records the app actually emits.
    """

    def __init__(self) -> None:
        """Start with an empty record list; the handler keeps everything it sees."""
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Keep the record itself, unformatted.

        Assertions read record *attributes* (``action``, ``request_id``, …),
        so formatting here would throw away exactly what the tests check.
        """
        self.records.append(record)


@pytest.fixture
def captured_logs() -> Iterator[list[logging.LogRecord]]:
    """Records emitted on the structured ``web`` logger during the test.

    ``configure_logging`` is what raises the logger to INFO, and it normally runs
    as a side effect of building an app. Calling it here (it is idempotent) means
    a test that logs *without* building one still sees its records, rather than
    silently capturing nothing because INFO was below the default level.
    """
    logging_config.configure_logging()
    handler = _ListHandler()
    logger = logging_config.logger
    logger.addHandler(handler)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)


def _fields(record: logging.LogRecord) -> dict[str, Any]:
    """The structured ``extra`` fields attached to a record, as a plain dict.

    ``LogRecord`` declares no attributes for our own fields, so reading them as
    ``record.event`` is invisible to the type checker. Going through
    ``__dict__`` keeps the assertions type-checked and reads the record exactly
    the way :class:`~web.logging_config.JsonFormatter` does.
    """
    return record.__dict__


def _app() -> Flask:
    """An app with the login wall and CSRF off, plus a route that raises 500.

    Mirrors the test_web.py client setup (LOGIN_DISABLED / CSRF_PROTECT off) so no
    auth or token plumbing is needed, then adds a ``/boom`` route whose only job is
    to raise an unexpected exception and exercise the global handler.
    """
    app = create_app(_OFFLINE_DSN, verify_database=False)
    app.config["LOGIN_DISABLED"] = True
    app.config["CSRF_PROTECT"] = False

    @app.route("/boom")
    def _boom() -> str:
        raise RuntimeError("synthetic failure for the test")

    return app


@pytest.fixture
def client() -> FlaskClient:
    return _app().test_client()


def test_unhandled_error_renders_friendly_page_not_traceback(
    client: FlaskClient,
) -> None:
    """A 500 shows the calm error page, never the exception or a stack trace."""
    response = client.get("/boom")
    assert response.status_code == 500
    body = response.get_data(as_text=True)
    # The reassuring, translated copy is present...
    assert "Something went wrong" in body
    # ...and the developer-facing failure detail is NOT leaked to the nurse.
    assert "synthetic failure for the test" not in body
    assert "RuntimeError" not in body
    assert "Traceback" not in body


def test_not_found_renders_friendly_page(client: FlaskClient) -> None:
    """A 404 shows the translated not-found page, not a bare Werkzeug 404."""
    response = client.get("/no-such-page-anywhere")
    assert response.status_code == 404
    body = response.get_data(as_text=True)
    assert "Page not found" in body
    # "couldn't" renders HTML-escaped (couldn&#39;t); match a stable substring.
    assert "find that page" in body
    # The default Werkzeug 404 phrasing must have been replaced by our page.
    assert "Go home" in body


def test_request_log_emits_identifiers_not_pii(
    client: FlaskClient, captured_logs: list[logging.LogRecord]
) -> None:
    """The request log carries the owner UUID and path — never a name/email/token.

    We capture the structured logger's records and assert both the *shape* (the
    fields that should be there) and the *absence* of any personal field, which is
    the §8 privacy guarantee.
    """
    client.get("/offline")  # a real route that needs no database

    request_lines = [r for r in captured_logs if r.getMessage() == "request"]
    assert request_lines, "expected a structured request log line"
    record = request_lines[-1]

    # The fields we DO log: identifiers and request metadata.
    fields = _fields(record)
    assert fields["event"] == "request"
    assert fields["method"] == "GET"
    assert fields["path"] == "/offline"
    assert fields["status"] == 200
    assert "request_id" in fields
    assert "duration_ms" in fields

    # The true privacy surface is the SERIALISED line — what actually leaves the
    # process. Assert the rendered JSON contains only whitelisted keys and no
    # personal field, regardless of any standard attribute on the record itself.
    payload = json.loads(logging_config.JsonFormatter().format(record))
    allowed_keys = {"ts", "level", "logger", "message"} | set(
        logging_config._ALLOWED_EXTRA_FIELDS
    )
    assert (
        set(payload) <= allowed_keys
    ), f"unexpected key(s): {set(payload) - allowed_keys}"
    for forbidden in ("nurse_name", "email", "password", "token", "cookie", "session"):
        assert forbidden not in payload, f"log line leaked {forbidden!r}"


def test_json_formatter_drops_non_whitelisted_fields() -> None:
    """The formatter serialises only whitelisted fields — a stray extra is dropped.

    This is the structural privacy backstop: even if a future call site attached a
    nurse name as ``extra``, the JSON line would not contain it, because the
    formatter writes only the named allow-list (§8).
    """
    formatter = logging_config.JsonFormatter()
    record = logging.LogRecord(
        name=logging_config.LOGGER_NAME,
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="audit",
        args=(),
        exc_info=None,
    )
    # One whitelisted field and one that must be dropped (a "leaked" name).
    record.action = "roster.generate"  # whitelisted
    record.nurse_name = "Sister Mary"  # NOT whitelisted — must not appear
    line = formatter.format(record)
    payload = json.loads(line)

    assert payload["action"] == "roster.generate"
    assert "nurse_name" not in payload
    assert "Sister Mary" not in line


def test_log_audit_serialises_uuid_and_identifiers(
    captured_logs: list[logging.LogRecord],
) -> None:
    """A roster-generate audit event records owner/facility/week as identifiers."""
    owner = uuid.uuid4()
    logging_config.log_audit(
        action="roster.generate",
        owner_id=owner,
        facility_id=7,
        week="2026-05-31",
    )
    record = [r for r in captured_logs if r.getMessage() == "audit"][-1]
    audit = _fields(record)
    assert audit["event"] == "audit"
    assert audit["action"] == "roster.generate"
    assert audit["owner_id"] == str(owner)  # UUID rendered as a string
    assert audit["facility_id"] == 7
    assert audit["week"] == "2026-05-31"

    # And the rendered JSON line is clean and parseable.
    line = logging_config.JsonFormatter().format(record)
    assert json.loads(line)["action"] == "roster.generate"


def test_sentry_inert_without_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no SENTRY_DSN, init_sentry does nothing and reports it stayed inert."""
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert observability.init_sentry() is False


# ---------------------------------------------------------------------------
# Sentry delivery (§8 [T2]). These exist because the obvious wiring is silently
# wrong: Flask does NOT send ``got_request_exception`` for an exception that has
# a registered error handler, and web.observability registers a catch-all one —
# so Sentry's FlaskIntegration never sees a real bug here. Measured on this
# stack: a catch-all handler takes the integration from 1 event to 0. The fix is
# the explicit capture in _capture_to_sentry, and these tests hold it in place.
# ---------------------------------------------------------------------------

# Host is a reserved .invalid name and before_send drops every event, so nothing
# is ever delivered and no test touches the network.
_FAKE_DSN = "https://public@o0.ingest.example.invalid/1"


@pytest.fixture
def sentry_events(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """Events the *shipped* Sentry config would send, recorded offline.

    Sentry is initialised through the app's own :func:`init_sentry`, not a
    hand-rolled ``sentry_sdk.init``, so these tests assert against the real
    production configuration. ``before_send`` then records each event and returns
    ``None``, which drops it before any transport runs. The global client is
    reset afterwards so no later test inherits a recording one.
    """
    sentry_sdk = pytest.importorskip("sentry_sdk")
    monkeypatch.setenv("SENTRY_DSN", _FAKE_DSN)
    assert observability.init_sentry() is True
    # Unset before any app is built: create_app calls init_sentry() again, and a
    # re-init would replace the client and discard the recorder installed below.
    monkeypatch.delenv("SENTRY_DSN")

    events: list[dict[str, Any]] = []
    # Chain, don't replace: the shipped before_send is the PII scrubber, so
    # recording must happen after it to assert on what would really be sent.
    scrub = sentry_sdk.get_client().options["before_send"]

    def _record(event: dict[str, Any], hint: object) -> None:
        events.append(scrub(event, hint))
        return None  # drop it — recording is all these tests need

    sentry_sdk.get_client().options["before_send"] = _record
    try:
        yield events
    finally:
        sentry_sdk.get_global_scope().set_client(None)


def test_unhandled_exception_reaches_sentry_tagged_with_request_id(
    sentry_events: list[dict[str, Any]],
) -> None:
    """A crash raises exactly one Sentry event, tagged with the id on the page.

    *That* it arrives at all is the explicit capture doing its job (the Flask
    integration is blind here — see the section note). That exactly **one**
    arrives is ``LoggingIntegration(event_level=None)`` doing its: at the SDK's
    default, _log_traceback's ERROR line raises a second event for the same bug
    (measured on this stack: 2 events, DedupeIntegration does not merge them).
    """
    response = _app().test_client().get("/boom")

    assert response.status_code == 500
    assert len(sentry_events) == 1
    event = sentry_events[0]
    assert event["exception"]["values"][0]["type"] == "RuntimeError"
    # The id the nurse reads off the error page as "Reference:" is the id on the
    # event, so a reported problem finds its traceback in a single lookup.
    request_id = event["tags"]["request_id"]
    assert request_id and request_id != "-"
    assert request_id in response.get_data(as_text=True)


def test_error_log_alone_raises_no_sentry_event(
    sentry_events: list[dict[str, Any]],
) -> None:
    """An ERROR log line is a breadcrumb, not an alert of its own.

    The guard against re-introducing the duplicate: if someone restores the
    logging integration's default event_level, this fails.
    """
    try:
        raise ValueError("a logged error with no explicit capture")
    except ValueError as exc:
        logging_config.logger.error("unhandled exception", exc_info=exc)

    assert sentry_events == []


@pytest.fixture
def sentry_logs(sentry_events: list[dict[str, Any]]) -> list[object]:
    """Log lines the shipped config would send as Sentry Logs, recorded offline.

    Rides on ``sentry_events`` for the real client; ``before_send_log`` records
    each log and returns ``None`` so nothing is ever transported.
    """
    import sentry_sdk

    logs: list[object] = []

    def _record(log: object, _hint: object) -> None:
        logs.append(log)
        return None

    sentry_sdk.get_client().options["before_send_log"] = _record
    return logs


def test_log_lines_are_never_sent_as_sentry_logs(sentry_logs: list[object]) -> None:
    """Sentry 3's logging integration ships every INFO line as a Sentry Log by
    default — a new stream out of the app, with nothing to gain from it. Log
    lines stay breadcrumbs on a crash report, never sent on their own."""
    logging_config.logger.info("solve finished")
    logging_config.logger.error("something failed")

    assert sentry_logs == []


def test_a_trace_header_from_outside_sends_no_spans(
    sentry_events: list[dict[str, Any]],
) -> None:
    """Sentry 3 lets an incoming ``sentry-trace`` header that says "sampled"
    switch on span sending even with tracing off. Spans bypass _scrub_event and
    count against a billed quota, so any bot sending that header would open a
    new, paid stream out of the app. Every envelope is recorded at the
    transport, the only place spans can be seen."""
    import sentry_sdk
    from sentry_sdk.transport import Transport

    item_types: list[str] = []

    class _Recorder(Transport):
        def capture_envelope(self, envelope: Any) -> None:
            item_types.extend(item.type for item in envelope.items)

    client = sentry_sdk.get_client()
    client.transport = _Recorder(client.options)

    response = (
        _app()
        .test_client()
        .get(
            "/healthz",
            headers={
                "sentry-trace": "771a43a4192642f0b136d5159a501700-1234567890abcdef-1",
                "baggage": "sentry-trace_id=771a43a4192642f0b136d5159a501700,"
                "sentry-sampled=true",
            },
        )
    )
    sentry_sdk.flush()

    assert response.status_code == 200
    assert "span" not in item_types
    assert "transaction" not in item_types


def test_no_route_takes_a_name(client: FlaskClient) -> None:
    """URLs carry ids, never names (decision 018), so a path is loggable as it
    is. The only free-text converters are the legacy name-keyed redirects, the
    language switch, the week date and the month (YYYY-MM, anything else is a
    404 — decision 043); anything else would put a facility's or a nurse's
    name into every request line."""
    allowed_text = {
        "pages.legacy_facility",
        "pages.set_language",
        "pages.roster",
        "pages.roster_delete",
        "pages.month",
        "static",
    }
    for rule in client.application.url_map.iter_rules():
        for converter in rule._converters.values():
            if type(converter).__name__ != "IntegerConverter":
                assert rule.endpoint in allowed_text, (rule.rule, rule.endpoint)


def test_sentry_event_carries_no_query_body_referer_or_locals(
    sentry_events: list[dict[str, Any]],
) -> None:
    """Nothing that can name a nurse reaches Sentry (§8, review 2026-09-30).

    Sentry 3's ``data_collection`` defaults would send most of these: the query
    string (the refusal page's go-back link carries ``?off=Name|date|leave:sick``),
    the form body, the Referer (the previous page's full URL), cookies, the
    client IP (from the connection or an edge-added header), a header that only
    resembles an allowed one, and the crashing frame's local variables.
    """
    app = _app()

    @app.route("/boom-form", methods=["POST"])
    def _boom_form() -> str:
        nurse_name = request.form["nurse_name"]  # a local the frame would carry
        raise RuntimeError(f"synthetic failure ({len(nurse_name)} chars)")

    test_client = app.test_client()
    test_client.set_cookie("session", "Maria Nangolo")
    response = test_client.post(
        "/boom-form?off=Maria%20Nangolo|2026-10-04|leave:sick",
        data={"nurse_name": "Maria Nangolo"},
        headers={
            "Referer": "https://off-on-duty.com/sheet?nurses=Maria%20Nangolo",
            "Cf-Connecting-Ip": "203.0.113.9",
            "X-Forwarded-Host": "maria-nangolo.example",
        },
        environ_base={"REMOTE_ADDR": "198.51.100.7"},
    )

    assert response.status_code == 500
    assert len(sentry_events) == 1
    event = sentry_events[0]
    # Source context is lines of *our code* around each frame — never user data
    # in production, but this test's own source spells the name out.
    for exception in event["exception"]["values"]:
        for frame in exception["stacktrace"]["frames"]:
            for key in ("pre_context", "context_line", "post_context"):
                frame.pop(key, None)
    sent = json.dumps(event, default=str)
    assert "Maria" not in sent and "Nangolo" not in sent
    assert "leave:sick" not in sent
    assert "203.0.113.9" not in sent
    assert "198.51.100.7" not in sent
    assert "maria-nangolo" not in sent.lower()
    assert not event.get("user", {}).get("ip_address")
    assert {name.lower() for name in event["request"].get("headers", {})} <= {
        "user-agent",
        "content-type",
        "content-length",
        "host",
    }
    assert not event["request"].get("cookies")


def test_gunicorn_writes_no_access_line_even_when_render_turns_it_on() -> None:
    """gunicorn's access line logs the full URL (query string included) and the
    Referer, both of which can name a nurse. Render sets
    GUNICORN_CMD_ARGS="--access-logfile - …" on every Python service, and those
    args override the config file — so ``accesslog = None`` alone never took
    effect in production (seen in Render's logs, 2026-09-30). The configured
    logger class must write nothing even with the access log switched on; the
    app's own request line, path only, is the access log."""
    namespace = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "gunicorn.conf.py")
    )
    cfg = gunicorn_config.Config()
    for name, value in namespace.items():
        if name in cfg.settings:
            cfg.set(name, value)
    cfg.set("accesslog", "-")  # exactly what Render's GUNICORN_CMD_ARGS does
    logger = cfg.logger_class(cfg)
    captured = _ListHandler()
    logger.access_log.addHandler(captured)

    logger.access(
        SimpleNamespace(status="200 OK", sent=2244, headers=[]),
        SimpleNamespace(headers=[]),
        {
            "REQUEST_METHOD": "GET",
            "RAW_URI": "/team/delete?nurses=Maria+Nangolo",
            "PATH_INFO": "/team/delete",
            "QUERY_STRING": "nurses=Maria+Nangolo",
            "SERVER_PROTOCOL": "HTTP/1.1",
            "HTTP_REFERER": "https://off-on-duty.com/sheet?off=Maria|leave:sick",
        },
        datetime.timedelta(milliseconds=5),
    )

    assert captured.records == []
    assert namespace["errorlog"] == "-"  # errors still reach Render's logs


def test_sentry_records_the_release_and_keeps_pii_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Which deploy broke is recorded; request bodies/headers never are."""
    sentry_sdk = pytest.importorskip("sentry_sdk")
    monkeypatch.setenv("SENTRY_DSN", _FAKE_DSN)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc123def456")
    try:
        assert observability.init_sentry() is True
        options = sentry_sdk.get_client().options
        assert options["release"] == "abc123def456"
        # Bodies and headers carry the email, password, or session cookie that the
        # log formatter's allow-list is built to keep out (§8) — same rule here.
        # Every category is set explicitly: Sentry 3's defaults collect more.
        collected = options["data_collection"]
        assert collected["user_info"] is False
        assert collected["cookies"]["mode"] == "off"
        assert collected["url_query_params"]["mode"] == "off"
        assert collected["http_bodies"] == []
        assert collected["stack_frame_variables"] is False
        assert collected["http_headers"]["request"]["mode"] == "allowlist"
        assert sorted(collected["http_headers"]["request"]["terms"]) == [
            "content-length",
            "content-type",
            "host",
            "user-agent",
        ]
        assert collected["database_query_data"] is False
        assert collected["queues"] is False
        assert collected["graphql"] == {"document": False, "variables": False}
        assert collected["gen_ai"] == {"inputs": False, "outputs": False}
        assert collected["mcp"] == {"inputs": False, "outputs": False}
        assert options["max_request_body_size"] == "never"
    finally:
        sentry_sdk.get_global_scope().set_client(None)


def test_sentry_labels_a_detected_production_deploy_as_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Render deploy without ENV is still production (decision 012) — its
    alerts must not be filed under "development"."""
    sentry_sdk = pytest.importorskip("sentry_sdk")
    monkeypatch.setenv("SENTRY_DSN", _FAKE_DSN)
    monkeypatch.delenv("ENV", raising=False)
    try:
        assert observability.init_sentry(production=True) is True
        assert sentry_sdk.get_client().options["environment"] == "production"
    finally:
        sentry_sdk.get_global_scope().set_client(None)


# ---------------------------------------------------------------------------
# Solver observability (2026-07-16 production finding): the SOLVER_WORKERS
# knob and the per-solve stats line — how we see decay instead of guessing.
# ---------------------------------------------------------------------------


def test_solver_workers_env_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    """SOLVER_WORKERS=2 in the host environment caps CP-SAT's parallelism."""
    monkeypatch.setenv("SOLVER_WORKERS", "2")
    app = create_app(_OFFLINE_DSN, verify_database=False)
    assert app.config["SOLVER_WORKERS"] == 2


def test_solver_workers_absent_means_library_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset locally: a fast dev machine keeps CP-SAT's own default."""
    monkeypatch.delenv("SOLVER_WORKERS", raising=False)
    app = create_app(_OFFLINE_DSN, verify_database=False)
    assert app.config["SOLVER_WORKERS"] is None


def test_solver_workers_garbage_is_ignored_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed value must not take the app down; it falls back loudly."""
    monkeypatch.setenv("SOLVER_WORKERS", "many")
    app = create_app(_OFFLINE_DSN, verify_database=False)
    assert app.config["SOLVER_WORKERS"] is None


def test_solve_week_is_the_engine_with_the_worker_cap_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The handlers' solver is the real engine with this host's cap bound in,
    so the cap reaches CP-SAT without the service knowing about workers."""
    monkeypatch.setenv("SOLVER_WORKERS", "2")
    app = create_app(_OFFLINE_DSN, verify_database=False)
    solve = app.config["SOLVE_WEEK"]
    assert solve.func is solve_week
    assert solve.keywords == {"num_workers": 2}


def test_log_solve_emits_stats_and_identifiers_only(
    captured_logs: list[logging.LogRecord],
) -> None:
    """One JSON line per solve: statuses, objective, proven bound, wall time,
    team size — identifiers and numbers only, never a nurse's name (§8)."""
    logging_config.log_solve(
        facility_id=7,
        week="2026-07-26",
        phase_a_status="OPTIMAL",
        phase_b_status="FEASIBLE",
        objective=1936,
        best_bound=1395,
        wall_time_s=29.716,
        team_size=17,
    )
    [record] = [r for r in captured_logs if r.getMessage() == "solve"]
    line = json.loads(logging_config.JsonFormatter().format(record))
    assert line["event"] == "solve"
    assert line["facility_id"] == 7
    assert line["week"] == "2026-07-26"
    assert line["phase_a_status"] == "OPTIMAL"
    assert line["phase_b_status"] == "FEASIBLE"
    assert line["objective"] == 1936
    assert line["best_bound"] == 1395
    assert line["solve_ms"] == 29716
    assert line["team_size"] == 17


def test_log_infeasible_emits_identifiers_never_names(
    captured_logs: list[logging.LogRecord],
) -> None:
    """One JSON line per refused week (§8; first external refusal 2026-07-16
    arrived as a screenshot because log_solve only fires on success). Rule
    codes and identifiers only — the reason TEXT names nurses and must never
    be loggable."""
    logging_config.log_infeasible(
        facility_id=7,
        week="2026-07-19",
        failing_constraint="H3",
        reason_key="no_rn_on_day_carry",
        failing_day="2026-07-20",
    )
    [record] = [r for r in captured_logs if r.getMessage() == "infeasible"]
    line = json.loads(logging_config.JsonFormatter().format(record))
    assert line["event"] == "infeasible"
    assert line["facility_id"] == 7
    assert line["week"] == "2026-07-19"
    assert line["failing_constraint"] == "H3"
    assert line["reason_key"] == "no_rn_on_day_carry"
    assert line["failing_day"] == "2026-07-20"
    # The reason text is not even a parameter — a name can't leak by design.
    assert "reason" not in line


def test_log_solve_timeout_emits_event(
    captured_logs: list[logging.LogRecord],
) -> None:
    """A timeout proves nothing about the week, but a host that times out
    repeatedly is decaying — distinct event, queryable in production (§8)."""
    logging_config.log_solve_timeout(facility_id=7, week="2026-07-19")
    [record] = [r for r in captured_logs if r.getMessage() == "solve_timeout"]
    line = json.loads(logging_config.JsonFormatter().format(record))
    assert line["event"] == "solve_timeout"
    assert line["facility_id"] == 7
    assert line["week"] == "2026-07-19"


def test_the_keep_alive_probe_logs_an_unreachable_database(
    captured_logs: list[logging.LogRecord], db: str
) -> None:
    """The public probe only says "unavailable" (decision 036); the reason goes
    to the server log, so a paused database is diagnosable without a guess."""
    from web.db import close_pool

    app = create_app(db)
    client = app.test_client()
    client.get("/healthz/db")  # opens the pool
    close_pool(app)  # an opened pool, once closed, never reopens: every call fails
    client.get("/healthz/db")

    [record] = [r for r in captured_logs if r.getMessage() == "db_unreachable"]
    line = json.loads(logging_config.JsonFormatter().format(record))
    assert line["event"] == "db_unreachable"
    assert line["error_type"] == "PoolClosed"
