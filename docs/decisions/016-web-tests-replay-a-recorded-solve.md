# 016 — The web and service tests replay a recorded solve

- **Date:** 2026-10-05
- **Owner:** Claude (implementation decision inside fix 1 of the approved
  architecture-fixes plan; no scheduling rule or user-facing behaviour changes)

## Context

Every web test ran a real CP-SAT solve. The shared fixture seeded its week
through the CLI, so each of the 235 tests in `test_web.py` and `test_sheet.py`
paid for a search it never looked at; the two files took 48 of the suite's 78
minutes on 2026-10-04, and about 130 minutes on a slower runner the same day.
That cost is what made decision 015 turn the suite off on pushes to `main`.

The root cause was structural: the service imported the solver as a module
global, so nothing above the engine could swap it. The service tests worked
around that by monkeypatching the module attribute, which the web fixture had
no clean way to do.

## Decision

- `app.service.generate_week` takes the solver as a keyword parameter,
  `solve`, with the real engine as the default. The service no longer knows
  about CP-SAT settings: the web app binds its worker cap with
  `functools.partial` and stores the result in `app.config["SOLVE_WEEK"]`,
  which the generate handlers pass through.
- `tests/fakes.py` provides the doubles. `replay_solver` returns the real
  engine's recorded answer for the seeded team (`tests/fixtures/seeded_week.json`,
  written by `scripts/record_seeded_week.py`), `template_solver` builds a
  deterministic standard-week roster for any other input, and `refusing`,
  `returning` and `timing_out` cover the other outcomes. Every double runs the
  engine's own validation and capacity precheck first, so the refusal and
  validation pages are tested against the real messages.
- The shared `db` fixture seeds its week through the service with the replay
  fake; the `client` fixture puts the fake in the app's config. Tests that
  must run the real engine carry the `real_solver` pytest marker.

## Why

A recording, not a hand-written grid, so every assertion written against the
seeded week keeps holding: the grid is the engine's own answer, and when the
engine's answer for the seed changes, regenerating the fixture is a reviewable
diff rather than a silent shift. A deterministic solve, so the recording is
the same on any machine with the same OR-Tools version.

Injection by parameter rather than by monkeypatching, because the parameter
is visible in the signature, works for the web app without reaching into
module state, and makes the service's one real responsibility explicit: the
seam and the persistence, never the search.

## Rejected alternatives

- **A session-scoped cache of the real solve** — same speed-up, but the first
  test would still solve, the cache would be invisible to a reader of the
  fixture, and tests that post new weeks with pins would solve again.
- **Keep monkeypatching, add it to the web fixture** — works, but patches the
  module global that the web app's bound solver no longer reads, so it would
  have had to patch two places and stay in step forever.
- **A hand-written legal grid for the seed** — would need its own proof of
  legality and would invalidate every assertion that was written against the
  real roster's shape.
