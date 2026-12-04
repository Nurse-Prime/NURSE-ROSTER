# 034 — The last-off question has its own page, and it is compulsory

- **Date:** 2026-12-03
- **Owner:** Primus (project-shaping: it amends decision 005 and reverses its
  #7, and changes what every new user sees first)

## Context

Primus set up a ward on his phone and mistook the register grid for the
"When was she last off?" question: the screen put both jobs on one page. Tracing
it also showed "I don't know" quietly meant "she has just been off", and that a
"Saturday" answer was indistinguishable from "not answered". Design:
`docs/superpowers/specs/2026-12-01-last-off-own-page-design.md`. Amends decision
005 (one-screen register) and engine spec §10.

## Decision

- The question lives on its own page, `/d/<id>/last-off`, and the register
  redirects there whenever a nurse about to be planned is still unanswered. The
  two are never on screen together; Back behaves, and where she lands is decided
  from saved data.
- The page is **compulsory**: no way past it without an answer for every asked
  nurse. This reverses 005 #7 ("skipping stays allowed").
- The fact is stored, not the count: the date she was last off and the Saturday
  the question was about; the 0–6 count is worked out each time a roster is made
  (engine unchanged).

## Why (Primus)

On the mistake: *"on mobile, it seems like it's one page and one thing… They don't
read deeply. Most of them are running on autopilot, and people are tired… I just
oversaw the thing, so I know I'm not the only one who's going to oversee this and
make this mistake."* (design §1)

On compulsory: *"yes, make page 1 compulsory"* (2026-12-01, design §4.5). Why it
is now affordable: "New here, or on leave" (decision 035) makes every answer one
tap, and a skip used to start a nurse fresh with nothing but an unread warning.

On storing the fact: *"lets fix the root cause of the problem"* (2026-12-01,
design §4.4).

## Rejected

- **B. One address that takes turns** — less code, but one address showing two
  screens is harder to test and Back behaves oddly.
- **C. Same page, better separated** — smallest change, but keeps the "one page,
  two jobs" layout that caused the mistake.
- **Keep skipping allowed (005 #7)** — the skip meant "start fresh" with only an
  unread warning to say so.
- **Keep storing only the 0–6 count** — relative to a Saturday never stored, so
  nothing can tell when an answer has gone stale.
