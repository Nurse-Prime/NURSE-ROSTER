"""Gunicorn configuration for the production web service (Render).

Why this file exists: the bare ``gunicorn "web:create_app()"`` command relied on
gunicorn's **default 30-second worker timeout**. The roster solver is itself
allowed up to 30 seconds (``engine.solver._SOLVER_TIME_LIMIT_SECONDS``); add the
round-trip to Supabase to save the result and a legitimate "generate" request can
overrun 30s. Gunicorn then SIGKILLs the worker mid-request — the nurse sees a 500
even though the roster was already committed. The fix is simply to give the
worker far more time than the solver can ever take, so the two never collide.

These values are read by gunicorn when started with ``-c gunicorn.conf.py``.
"""

import os

# Bind to the port Render injects (0.0.0.0 so the platform can reach us); fall
# back to 8000 for a local ``gunicorn -c gunicorn.conf.py "web:create_app()"``.
bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"

# The worker timeout MUST stay comfortably above the solver's own limit (30s)
# plus database save latency. 120s is generous headroom; a solve that genuinely
# can't finish is already stopped at 30s by the engine and returns a clean
# "infeasible/timed-out" page — it never reaches this ceiling.
timeout = 120
graceful_timeout = 120

# A couple of workers so one slow solve doesn't block every other request. Kept
# small on purpose: CP-SAT is CPU/memory-heavy and Render instances are modest.
# Override with the WEB_CONCURRENCY env var if the instance size changes.
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))

# No gunicorn access log: its default line records the full URL, query string
# included, plus the Referer — both can name a nurse or a sick-leave day. The
# app writes its own request line (path only, nurse names redacted — see
# docs/decisions/002-*.md), so nothing is lost. Errors still go to stderr, which
# Render captures (no log files on ephemeral disks).
accesslog = None
errorlog = "-"
