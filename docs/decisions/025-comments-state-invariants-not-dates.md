# 025 — Comments state invariants, not dates

- **Date:** 2026-10-10
- **Owner:** Claude, approved by the user (fix 8 of the architecture-fixes
  plan). Amends decision 003, item 2.

## Context

Decision 003 asked every docstring to say *why*, and added: "where a rule
exists because of something that happened, the docstring says so and dates
it." Applied for two months, that produced 98 dated citations across
`engine/`, `app/` and `web/` ("ruling 2026-07-14", "rulings D2/D3,
2026-07-17", "design 2026-09-09-rotation-fairness-design.md §4"), and prose
reached 35% of the non-blank lines. A reader meeting `(rulings D2/D3,
2026-07-17)` in the solver has to find the design document, decode D2, and
work out whether the ruling still holds. The date says *when*, never *what*,
and nothing stopped the same ruling being paraphrased in nine places.

## Decision

1. **A comment states the invariant the code keeps, never the date it was
   decided.** History lives in `docs/decisions/NNN` or in the spec's own
   amendment notes. A comment cites a spec rule id (`H8`, `S17`, `spec §5`)
   or a decision number, and nothing else.
2. **A docstring is one line of what, plus why only when the why is not
   obvious from the code.** It cites rule ids and decision numbers the same
   way.
3. **Comments that restate the code are deleted.**
4. **A test guards it.** `tests/test_code_hygiene.py` fails on any date in
   `YYYY-MM-DD` form in the scanned source roots. It scans `engine/` from
   this record; `app/` and `web/` join as each layer is de-narrated, one
   pull request per layer. The pattern matches real calendar dates only, so
   a deliberately invalid example in an error-message docstring is not a
   citation.
5. **The rulings the code cited most, and that had no record, got one in the
   same pull request:** 026 (the standard week is law), 027 (understaffing:
   the declaration and the forced exemptions), 028 (plain refusals and the
   solve-quality note). The design documents under `docs/superpowers/` stay
   where they are; a record is the stable name a comment can point at.

## Why

A date is a pointer whose target the reader must go and find; a decision
number is a pointer whose target is in the repository and says what was
decided, why, and what was rejected. Routing every citation through a record
also means each ruling is described once, so when it changes one file
changes. The prose cut is not cosmetic either: the comment that recounts a
rule's history beside the code that implements it is the comment most likely
to go stale when the rule moves, because the rule's test fails and the
comment does not.

## Rejected alternatives

- **Keep the dates and add the decision numbers** — two pointers, one of
  them dead weight.
- **Delete the history outright** — the records keep it. Decision 003's
  intent, that a newcomer should not have to ask, still holds; the answer
  just lives in one place per ruling.
- **A linter rule instead of a test** — nothing in the ruff, black and mypy
  set inspects comment content. A test runs in the same lane as everything
  else and needs no new tool.
