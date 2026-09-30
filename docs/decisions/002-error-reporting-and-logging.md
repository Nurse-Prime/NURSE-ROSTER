# 002 — Error reporting: stdout JSON logs, and an explicit Sentry capture

- **Date:** 2026-08-17
- **Owner:** Claude (implementation decisions inside the approved P6
  observability direction; Primus approved making the Sentry path explicit and
  recreating the venv on 2026-08-17)

## Context

P6 shipped structured logging (`web/logging_config.py`) and friendly error pages
plus opt-in Sentry (`web/observability.py`). Reviewing it for this decision
turned up one wrong assumption in the original wiring, described below.

## Decisions

1. **Logs go to stdout as one JSON object per line — never to a log file.**
   Render captures a process's stdout; a file on Render's disk is ephemeral and
   is lost at every redeploy, so a file would be the *less* durable of the two.
   One line per request / audit / solve / infeasible / solve_timeout event.

2. **The JSON formatter serialises an allow-list of fields, not everything on
   the record** (`_ALLOWED_EXTRA_FIELDS`). Identifiers only — owner UUID,
   facility id, week — never a nurse's name, an email, a token, or a cookie.
   Why an allow-list rather than a deny-list: a field nobody thought about is
   then excluded *by default*, so a careless `logger.info("name=%s", ...)`
   cannot leak a name through this formatter. A log dump must not be a data
   breach.

3. **Exceptions are sent to Sentry by an explicit `capture_exception` call in
   `_log_traceback`, not by `FlaskIntegration`.** This corrects the original
   wiring. Flask does not send `got_request_exception` for an exception that has
   a registered error handler, and `register_error_handlers` installs a catch-all
   `@app.errorhandler(Exception)` — so the integration Sentry is normally wired
   through never fires here. Measured on this stack (sentry-sdk 2.40.0,
   Flask 3.1.3): the same crash produces 1 Sentry event without the catch-all
   handler and **0** with it.

   Before this change alerts did still arrive, but only because
   `LoggingIntegration` defaults to promoting every ERROR record to an event and
   `_log_traceback` logs one. That is an accident of a library default, not a
   decision: nothing named it, nothing tested it, and a change to the log level
   or the SDK's defaults would have removed production alerting silently.

4. **`LoggingIntegration(event_level=None)`, so an ERROR log line is a
   breadcrumb and not an alert.** With the explicit capture added, the SDK
   default would raise a second event for the same bug — measured: 2 events for
   1 crash; `DedupeIntegration` does not merge them. Breadcrumbs stay on, so an
   event still carries the request/solve/audit lines that preceded it.

5. **The request id is a Sentry tag.** One id now joins all three views of an
   incident: the "Reference:" the nurse can read off the error page, the JSON log
   line, and the Sentry event.

6. **`release` comes from `RENDER_GIT_COMMIT`** so an alert names the deploy that
   broke. Unset locally, and Sentry simply records no release.

7. **`_capture_to_sentry` never raises.** It runs inside the error handler, so
   an exception there would replace the friendly page with a bare failure. Same
   defensive shape `_render_error` already uses.

8. **The nurse's name is redacted out of logged paths** (`redact_path`), because
   the allow-list was being defeated by its own `path` field. One route names a
   person in the URL — `/facility/<f>/team/<nurse>/edit` — so renaming or
   removing a nurse wrote her name to the request log, and with Sentry on, shipped
   it to a third party in the event URL. Both sinks are now scrubbed: the log at
   the point the path enters `log_request` (so the name never reaches the record,
   and cannot escape via a second handler or a Sentry breadcrumb), and the Sentry
   event via a `before_send` hook (Sentry builds that URL itself, out of reach of
   the log redaction). `add` is preserved; any other segment under `/team/` is
   replaced, so a future `/team/<nurse>/…` route is covered on the day it lands.

   Redacting was chosen over the two alternatives because it is contained and
   changes nothing a user sees. Rejected: **logging Flask's route rule instead of
   the path**, which kills the whole class of leak but loses which facility a
   request touched; and **moving nurses to ids in URLs**, the cleanest data model
   but a user-visible URL change touching stored rosters that match nurses by
   name. Facility names are deliberately still logged — a facility is an
   institution, not a person.

9. **(2026-09-30, Claude — from the whole-project review.)** Item 8 closed the
   path but three more sinks were still open, and item 3's comment wrongly said
   `send_default_pii=False` kept bodies off events:
   - **gunicorn's access line is off.** Its default line records the full URL
     *with* query string plus the Referer — the refusal page's go-back link
     carries `?off=Name|date|leave:sick` — and those records also reached
     Sentry as breadcrumbs. The app's own request line (item 1, path only,
     redacted) already is the access log, so nothing is lost. *Correction, same
     day:* `accesslog = None` alone did nothing in production — Render sets
     `GUNICORN_CMD_ARGS="--preload --access-logfile - --bind=0.0.0.0:10000"` on
     every Python service, and those args override the config file (seen in
     Render's logs after deploy). The config now sets a `logger_class` whose
     access method writes nothing; Render's args don't touch the logger class,
     and a test builds the logger with the access log switched on to prove it.
   - **Sentry drops the body and frame locals** (`max_request_body_size="never"`,
     `include_local_variables=False`); `send_default_pii=False` covers neither
     (measured: form fields and `nurse_name` locals were on the event).
   - **`_scrub_event` drops the query string and keeps only an allow-list of
     headers** (User-Agent, Content-Type, Content-Length, Host) — the same
     allow-list reasoning as item 2, so an edge-added client-IP header or the
     Referer can't slip through.

   **Known gap, not fixed here:** some store exception *messages* name a nurse
   (e.g. "already has a nurse named 'X'"). They reach the server-side traceback
   and a Sentry event's exception value. Fixing that means structured,
   name-free errors from the store — scheduled with the Step 5 refactors.

## Rejected alternatives

- **A rotating local log file** — ephemeral disk on Render; stdout is both
  simpler and more durable there.
- **Leaving Sentry to `FlaskIntegration`** — measured to capture nothing behind a
  catch-all error handler.
- **Leaving the logging integration at its default and relying on it** — it does
  work today, but by accident rather than by decision, and it is invisible to
  anyone reading the code.
- **Removing the catch-all `errorhandler(Exception)` so the integration fires** —
  that handler is what guarantees a nurse never sees a stack trace (§7/§11). The
  reporting mechanism bends to the user-facing guarantee, not the reverse.
- **Showing the Sentry event id on the error page** instead of the request id —
  the request id is already minted for every request, ties to the log line, and
  exists even when Sentry is switched off.
