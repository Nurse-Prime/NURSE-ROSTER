# 013 — Weeks are planned strictly forward

- **Date:** 2026-09-30 (ruling); reason recorded 2026-10-03
- **Owner:** Primus (ruling #3 from the 2026-09-30 whole-project review)

## Context

Each week is planned against the week before it, and that seam is only read
backwards. Regenerating an older week never re-checked the stored week after
it: delete week 2, redo it with new leave, and the stored week 3 — planned
against the old week 2 — could put a nurse on day 7+ (H7), or give an EN
back-to-back fulls across the seam (H9), with nothing to flag it. Generating a
week before the first stored one had the same hole.

## Decision

- Deleting a week deletes every later week with it, in one transaction
  (`delete_week_and_later`). Both delete confirm pages list the later weeks
  that go too.
- A week can only be generated when no later week is stored
  (`LaterWeekStoredError`, raised before the solver runs).
- `store.delete_rosters_from` is the only store call that deletes weeks; the
  arbitrary-week deletes are gone.

## Why

In Primus's words: "If you are changing an old week, then everything else in
front of it must be redone, right? Why would you even change an old week."

## Rejected alternatives

- **Latest week only** — picked first on 2026-09-30, restated as cascade on
  2026-10-03: reaching an older week would mean deleting later weeks one at a
  time instead of one confirmed cascade.
- **Refuse when the following week is stored** — blocks the change without
  offering a way through it.
