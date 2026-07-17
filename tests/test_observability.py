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

import json
import logging
import uuid
from collections.abc import Iterator

import pytest
from flask import Flask
from flask.testing import FlaskClient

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
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def captured_logs() -> Iterator[list[logging.LogRecord]]:
    """Records emitted on the structured ``web`` logger during the test."""
    handler = _ListHandler()
    logger = logging_config.logger
    logger.addHandler(handler)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)


def _app() -> Flask:
    """An app with the login wall and CSRF off, plus a route that raises 500.

    Mirrors the test_web.py client setup (LOGIN_DISABLED / CSRF_PROTECT off) so no
    auth or token plumbing is needed, then adds a ``/boom`` route whose only job is
    to raise an unexpected exception and exercise the global handler.
    """
    app = create_app(_OFFLINE_DSN)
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
    assert record.event == "request"
    assert record.method == "GET"
    assert record.path == "/offline"
    assert record.status == 200
    assert hasattr(record, "request_id")
    assert hasattr(record, "duration_ms")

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
    audit = [r for r in captured_logs if r.getMessage() == "audit"][-1]
    assert audit.event == "audit"
    assert audit.action == "roster.generate"
    assert audit.owner_id == str(owner)  # UUID rendered as a string
    assert audit.facility_id == 7
    assert audit.week == "2026-05-31"

    # And the rendered JSON line is clean and parseable.
    line = logging_config.JsonFormatter().format(audit)
    assert json.loads(line)["action"] == "roster.generate"


def test_sentry_inert_without_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no SENTRY_DSN, init_sentry does nothing and reports it stayed inert."""
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert observability.init_sentry() is False


# ---------------------------------------------------------------------------
# Solver observability (2026-07-16 production finding): the SOLVER_WORKERS
# knob and the per-solve stats line — how we see decay instead of guessing.
# ---------------------------------------------------------------------------


def test_solver_workers_env_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    """SOLVER_WORKERS=2 in the host environment caps CP-SAT's parallelism."""
    monkeypatch.setenv("SOLVER_WORKERS", "2")
    app = create_app(_OFFLINE_DSN)
    assert app.config["SOLVER_WORKERS"] == 2


def test_solver_workers_absent_means_library_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset locally: a fast dev machine keeps CP-SAT's own default."""
    monkeypatch.delenv("SOLVER_WORKERS", raising=False)
    app = create_app(_OFFLINE_DSN)
    assert app.config["SOLVER_WORKERS"] is None


def test_solver_workers_garbage_is_ignored_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed value must not take the app down; it falls back loudly."""
    monkeypatch.setenv("SOLVER_WORKERS", "many")
    app = create_app(_OFFLINE_DSN)
    assert app.config["SOLVER_WORKERS"] is None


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
