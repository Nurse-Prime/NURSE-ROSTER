"""Structured logging for the web service (checklist §8, decision 002).

One JSON object per line on stdout, which the host captures. Identifiers,
never identities: an owner id, a facility id, a week date, and never a nurse's
name, an email, a password, a token or a cookie. The allow-list below is most
of that guarantee; the rest is that URLs carry only ids (decision 018), so
``path`` never holds a name. The request log, the audit log and the solve
lines all share the format, and :class:`JsonFormatter` drops every field not
named in the allow-list, so a stray ``logger.info`` can never leak a name.
"""

import json
import logging
import sys
import uuid
from typing import Any

# The single logger every structured event flows through. A fixed name (not
# ``__name__``) so call sites in any module reach the same configured logger.
LOGGER_NAME = "web"

logger = logging.getLogger(LOGGER_NAME)

# The ONLY record attributes the formatter will serialise. This is an allow-list
# on purpose (§8): a field not named here is never written, so logging cannot
# accidentally leak a name, email, token, or cookie even if one is attached. Add
# a field here only after confirming it carries an identifier, not identity.
_ALLOWED_EXTRA_FIELDS = frozenset(
    {
        "event",  # "request" | "audit" | "solve" — what kind of line this is
        "request_id",  # correlates a request line with its error traceback
        "owner_id",  # the account UUID (an identifier, never a name/email)
        "method",  # HTTP method
        "path",  # URL path (no query string — it can carry input)
        "status",  # HTTP status code
        "duration_ms",  # request latency, milliseconds
        "facility_id",  # audit/solve: which facility (an integer id, not its name)
        "week",  # audit/solve: which week (ISO date string)
        "action",  # audit: what changed (e.g. "roster.generate")
        "phase_a_status",  # solve: CP-SAT status of the RN-pair phase
        "phase_b_status",  # solve: CP-SAT status of the arrangement phase
        "objective",  # solve: phase-B score of the returned roster
        "best_bound",  # solve: phase-B proven lower bound (gap = search health)
        "solve_ms",  # solve: total search wall-clock, milliseconds
        "team_size",  # solve: how many nurses were rostered (a count, no names)
        "failing_constraint",  # infeasible: which rule refused (H3/H4/unknown)
        "reason_key",  # infeasible: machine-readable refusal kind
        "failing_day",  # infeasible: ISO date of the first failing day, if known
        "error_type",  # db_unreachable: the exception class only, never its text
    }
)

# Attributes present on every LogRecord by default; never treated as "extra".
_STANDARD_RECORD_ATTRS = frozenset(vars(logging.makeLogRecord({})).keys())


class JsonFormatter(logging.Formatter):
    """Render a log record as one compact JSON line of whitelisted fields.

    Always present: timestamp, level, logger, message. Any record ``extra`` whose
    key is in :data:`_ALLOWED_EXTRA_FIELDS` is added; everything else is dropped,
    so an unexpected attribute can never leak through. Exception info is rendered
    into a ``traceback`` string (server-side only — it is never shown to a user).
    """

    def format(self, record: logging.LogRecord) -> str:
        """Serialise one record to a JSON line, dropping any field not whitelisted.

        Allow-list, never deny-list: an ``extra`` key nobody vetted is
        discarded rather than printed, so a future ``logger.info(...,
        extra={"nurse": name})`` cannot leak a person's name into the logs by
        accident (§8). That is why unknown keys are skipped silently instead
        of raising — the safe behaviour must also be the effortless one.
        """
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD_RECORD_ATTRS or key not in _ALLOWED_EXTRA_FIELDS:
                continue
            payload[key] = _jsonable(value)
        if record.exc_info:
            payload["traceback"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _jsonable(value: object) -> object:
    """Coerce a value to something ``json.dumps`` accepts, keeping it lossless.

    UUIDs and dates serialise to their string form; everything else is passed
    through (it is already a primitive in normal use).
    """
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def configure_logging() -> None:
    """Send the structured logger to stdout once, as JSON lines.

    Idempotent: calling it twice (two app factories in one test process) does not
    stack duplicate handlers. Level is INFO — request and audit lines are
    operational signal, not debug noise. ``propagate`` is left off the root so we
    do not double-print through any default handler.
    """
    if any(getattr(h, "_roster_json", False) for h in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    # Tag our handler so a second configure_logging() call recognises and skips it.
    handler._roster_json = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def log_request(
    *,
    request_id: str,
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    owner_id: uuid.UUID | str | None,
) -> None:
    """Emit one structured line for a completed request (§8).

    The path carries no query string, which can hold user input; paths
    themselves carry only ids (decision 018). ``request_id`` ties this line to
    any error traceback logged for the same request.
    """
    logger.info(
        "request",
        extra={
            "event": "request",
            "request_id": request_id,
            "method": method,
            "path": path,
            "status": status,
            "duration_ms": round(duration_ms, 1),
            "owner_id": str(owner_id) if owner_id is not None else None,
        },
    )


def log_audit(
    *,
    action: str,
    owner_id: uuid.UUID | str | None,
    facility_id: int | None = None,
    week: str | None = None,
) -> None:
    """Emit a structured audit event (§8): who changed what, when.

    ``owner_id`` and ``facility_id`` are identifiers, never names; ``action``
    is a stable verb such as ``"roster.generate"``.
    """
    logger.info(
        "audit",
        extra={
            "event": "audit",
            "action": action,
            "owner_id": str(owner_id) if owner_id is not None else None,
            "facility_id": facility_id,
            "week": week,
        },
    )


def log_solve(
    *,
    facility_id: int,
    week: str,
    phase_a_status: str,
    phase_b_status: str,
    objective: int | None,
    best_bound: int | None,
    wall_time_s: float,
    team_size: int,
) -> None:
    """Emit one structured line per successful solve (§8, decision 028).

    The permanent record of search health: the phase statuses and the
    objective-vs-proven-bound gap show whether the production host runs the
    search to (near-)optimal or decays under its time limit — the transient
    quality-note flash cannot be queried after the fact. Numbers, statuses and
    identifiers only; never a nurse's name (the formatter's allow-list would
    drop one anyway).
    """
    logger.info(
        "solve",
        extra={
            "event": "solve",
            "facility_id": facility_id,
            "week": week,
            "phase_a_status": phase_a_status,
            "phase_b_status": phase_b_status,
            "objective": objective,
            "best_bound": best_bound,
            "solve_ms": round(wall_time_s * 1000),
            "team_size": team_size,
        },
    )


def log_infeasible(
    *,
    facility_id: int,
    week: str,
    failing_constraint: str,
    reason_key: str,
    failing_day: str | None,
) -> None:
    """Emit one structured line per refused week (§8).

    Identifiers and rule codes only: the reason text names nurses and is
    deliberately not even a parameter here.
    """
    logger.info(
        "infeasible",
        extra={
            "event": "infeasible",
            "facility_id": facility_id,
            "week": week,
            "failing_constraint": failing_constraint,
            "reason_key": reason_key,
            "failing_day": failing_day,
        },
    )


def log_db_unreachable(*, error_type: str) -> None:
    """Emit one structured line when the keep-alive probe cannot reach the database.

    The public probe answers only "unavailable" (decision 036); the reason
    lands here as the exception's class name; its message can name hosts and
    roles, so it stays out of the log.
    """
    logger.warning(
        "db_unreachable", extra={"event": "db_unreachable", "error_type": error_type}
    )


def log_solve_timeout(*, facility_id: int, week: str) -> None:
    """Emit one structured line when the solver ran out of time (§8).

    Distinct from ``infeasible``: a timeout proves nothing about the week
    (engine trust guarantee), but a host that times out repeatedly is decaying
    and must be visible without a user report.
    """
    logger.info(
        "solve_timeout",
        extra={
            "event": "solve_timeout",
            "facility_id": facility_id,
            "week": week,
        },
    )
