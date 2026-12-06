# Sentry 3 migration — design

- **Date:** 2026-12-04
- **Approved by:** Primus, with one condition: no money involved.
- **Follows:** decision 037 (Sentry stays on 2.x until its own migration).

## Intent

Move `sentry-sdk` from 2.77.0 to 3.x so the app isn't left on a line that will stop
receiving fixes, **without changing what reaches Sentry**. After the migration a
crash report must carry exactly what it carries today on 2.x, nothing more. That
makes it safe to set `SENTRY_DSN` later and turn error tracking on.

## Goals

- `init_sentry` (`web/observability.py`) works on sentry-sdk 3.0.2: boots with a
  DSN set, type-checks clean.
- Today's privacy behaviour holds, proven by tests: no cookies, client IP, user
  identity, request body, query string, Referer or stack-frame variables on an event;
  only the four allow-listed headers (user-agent, content-type, content-length,
  host); the `request_id` tag and release/environment unchanged.
- One crash → one Sentry event, still (an `ERROR` log line never raises its own).

## Non-goals

- Turning error tracking on (`SENTRY_DSN` on Render) — separate step, after this
  ships; check the Sentry account's plan is free first.
- Tracing, profiling, Sentry Logs, or any other 3.x feature.

## Anti-goals

- Any new data flow to Sentry, even one that looks harmless.
- Any cost: the SDK is free; nothing here may enable a billable Sentry feature.

## Constraints

- 3.0 removed `send_default_pii` and `include_local_variables`; the replacement,
  `data_collection`, **collects more by default** than `send_default_pii=False`.
  Sentry's migration guide only promises a config that "roughly" matches — not good
  enough here, so every category is set explicitly.
- In 3.0, an enabled `LoggingIntegration` also ships every INFO-and-above log line
  to Sentry as **Sentry Logs** (its new `level` option, default INFO). Today it only
  records them as breadcrumbs on an event. Must be off: `level=None`.
- `sentry-sdk` stays optional: lazy import, inert without a DSN (decision 002).

## Approaches

1. **Explicit `data_collection` + keep `_scrub_event` (chosen).** Every
   `data_collection` category set to off/allow-list in config, and the existing
   `before_send` scrubber left in place as a second layer. Two independent guards;
   if a future 3.x release adds a category or changes a default, the scrubber still
   strips the request fields we know about, and the tests catch the rest.
2. **Copy the migration guide's "roughly equivalent" config.** Less work, but it uses
   denylists (headers, cookies, query params) where today's behaviour is an
   allow-list, and "roughly" is the opposite of decision 037's bar. Rejected.
3. **Rely on `_scrub_event` alone.** The scrubber only touches `event["request"]`;
   it can't stop stack-frame variables, user identity or Sentry Logs. Rejected.

## The design

1. `sentry_sdk.init` drops `send_default_pii` and `include_local_variables` and
   gains a `data_collection` dict turning off user info, HTTP bodies, cookies, URL
   query params and stack-frame variables, with request headers in allow-list mode
   for the four kept headers. Every other category the 3.0.2 SDK defines is set off
   too (GraphQL, gen-AI, MCP, database query data, queues) — the exact key set comes
   from the installed SDK, not the guide.
2. `max_request_body_size="never"` stays if 3.0.2 still accepts it; otherwise
   `http_bodies` covers it. Builder verifies against the installed package.
3. `LoggingIntegration(event_level=None, level=None)`: breadcrumbs stay (default
   `breadcrumb_level` INFO), events-from-logs stay off, Sentry Logs off.
4. `_scrub_event` unchanged.
5. Tests (`tests/test_observability.py`): the existing PII tests keep passing on
   3.0.2; add one proving a logged line is never sent as a Sentry Log; adjust any
   test that touches an API 3.0 renamed or removed (e.g. scope helpers).
6. `requirements.txt` → `sentry-sdk[flask]==3.0.2`; remove the `sentry-sdk` ignore
   rule from `.github/dependabot.yml`; new decision 038 superseding 037.

## Left to the builder

- The exact `data_collection` key names and value shapes in 3.0.2.
- Whether any other 2.x API used in tests or code was renamed in 3.0.
- Installing 3.0.2 into `./venv` to run the suite locally — ask Primus first
  (project rule), since the same venv serves the `feat/last-off-own-page` branch.
