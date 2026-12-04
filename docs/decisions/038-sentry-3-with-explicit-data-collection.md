# 038 — Sentry 3, with every data category set explicitly

- **Date:** 2026-12-04
- **Owner:** Primus (approved the design 2026-12-04, on the condition that no
  money is involved). Supersedes 037.

## Context

Decision 037 held `sentry-sdk` on 2.x because 3.0 removed `send_default_pii`
and `include_local_variables`, the two settings `init_sentry` relied on to keep
personal data off crash reports. 3.x is where fixes continue. Two 3.0 changes
would each have sent more than today if migrated naively:

- `data_collection`, the replacement setting, collects more by default: user
  identity and client IP, cookies, request bodies, URL query parameters and
  stack-frame variables. Measured on this app: a crash report carried the
  connection's IP, the `session` cookie and `nurse_name` from the frame.
- An enabled `LoggingIntegration` now also sends every INFO-and-above log line
  to Sentry as a "Sentry Log" — a new stream, separate from crash reports.
- With tracing off, an incoming `sentry-trace` header marked "sampled" still
  starts spans, so any caller could open a span stream. Spans never pass
  `before_send`, and they are billed against a span quota.

## Decision

- `sentry-sdk[flask]==3.0.2`.
- `init_sentry` sets every `data_collection` category explicitly: user info,
  cookies, URL query params, bodies, stack-frame variables, GraphQL, gen-AI,
  MCP, database query data and queues all off; request headers allow-listed to
  `_SENTRY_HEADERS_KEPT`. `max_request_body_size="never"` stays.
- `LoggingIntegration(event_level=None, level=None)`: no event from a log line,
  no Sentry Logs; breadcrumbs stay.
- `ignore_spans=[re.compile(".*")]`: every span is dropped where it is created,
  from Flask, httpx or any later integration, and tracing stays off.
- `_scrub_event` stays unchanged as a second layer. Sentry's header allow-list
  matches by substring (`host` also admits `x-forwarded-host`) and keeps blocked
  names with a `[Filtered]` value; the scrubber's exact allow-list is what
  reproduces today's behaviour.
- Dependabot's hold on `sentry-sdk` majors is lifted.

## Why

Primus: keep Sentry current without sending anything new, and at no cost. Every
category is spelled out rather than relying on Sentry's "roughly equivalent"
migration config, so a reader can see what leaves the app, and the tests in
`tests/test_observability.py` fail if a cookie, an IP, a body, a query string, a
frame variable, a stray header, a Sentry Log or a span ever goes out.

## Rejected alternatives

- **Sentry's migration-guide config** — denylists where today's behaviour is an
  allow-list, and only "roughly" equivalent.
- **`_scrub_event` alone** — it only edits `event["request"]`; it cannot stop
  frame variables, user identity or Sentry Logs.
