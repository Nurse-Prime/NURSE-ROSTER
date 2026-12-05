# 037 — Sentry stays on 2.x until it gets its own migration

- **Date:** 2026-12-04
- **Owner:** Primus (chose between two options Claude presented)
- **Superseded by 038** (2026-12-04).

## Context

Dependabot's weekly group PR #110 moved `sentry-sdk` from 2.71.0 to 3.0.2 alongside
seven routine bumps. Sentry 3.0 removed `send_default_pii` and
`include_local_variables`, both passed by `init_sentry` (`web/observability.py`) to
keep personal data off crash reports. 3.0.2's `sentry_sdk.init` raises
`TypeError: Unknown option` for them, so with `SENTRY_DSN` set every production boot
would fail. CI's type check caught it on #110.

## Decision

Dependabot ignores **major** `sentry-sdk` version updates (`.github/dependabot.yml`).
Minor and patch updates within 2.x still arrive in the weekly group, and security
updates are not affected by the ignore rule. Moving to 3.x is its own pull request.

#110 was merged before this rule landed, so 3.0.2 reached `main` and production
(inert there only because `SENTRY_DSN` is unset). `requirements.txt` pins it back
to 2.77.0, the newest 2.x.

## Why

Primus chose this over migrating now. The reasoning presented, which Primus
accepted: it lets the other seven updates ship today, while the Sentry 3 change
gets the care it needs on its own. That change decides what personal data leaves
for an external service: 3.0's replacement setting, `data_collection`, collects
more by default than today's setup (cookies, client IP, and stack-frame variables
no longer scrubbed), so it has to be configured to match today's behaviour exactly
and proven by tests, not done inside a dependency bump.

## Rejected alternatives

- **Migrate to Sentry 3 now** — a privacy-sensitive rewrite done under pressure to
  unblock unrelated bumps.
- **Hand-edit #110 back to Sentry 2.x** — Dependabot stops maintaining a PR once a
  person pushes to it, and the 3.x bump would reappear next week anyway.
- **`@dependabot ignore sentry-sdk major version` comment** — same effect, but the
  rule lives only in Dependabot's state, invisible in the repo.

## Follow-up

2.x will stop receiving fixes eventually. Migrating `init_sentry` to
`data_collection` (with the existing PII tests in `tests/test_observability.py`
extended to cover it) is owed; once it lands, remove this ignore rule.
