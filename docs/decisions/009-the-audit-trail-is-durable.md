# 009 — The audit trail is durable, and the funnel comes with it

**Date:** 2026-08-25
**Owner:** Primus (purpose and scope) / Claude (implementation shape)

## Context

The sheet rebuild (PR #70) exists to fix an activation leak: 32 signups, ~5 active,
9 stalled after entering a full team. It is now live, and we still cannot see whether
it worked. `log_solve`, `log_infeasible` and `log_solve_timeout` all fire *after*
generate — downstream of the stall — and `web._audit`, which does emit the right
verbs at the right moments, is log-only and ages out of the host's retention. The
2026-08-20 design recorded this as a known risk and recommended making `_audit`
durable; this is that decision.

## Decision

One table, `audit_event`, fed by the existing `_audit` funnel — successful mutations
only. No view events, no attempt events.

Primus chose this over full funnel instrumentation: a stalled in-charge simply has no
`roster.generate` row, so "of the owners who saved a team, how many ever generated?"
is answerable from successful writes alone. The checklist §8 [T2] audit trail is the
same table, and comes free.

Implementation shape (Claude's):

- **The write is best-effort.** By the time `_audit` runs, the nurse's own work has
  already committed in its own transaction. A failing bookkeeping insert is caught
  and logged, never raised — showing her an error for a save that succeeded would be
  a worse failure than a missing row. Not silent: the failure logs, and the
  structured `audit` line still fires regardless.
- **`facility_id` is not a foreign key.** A `facility.delete` event has to outlive
  the facility it names; `on delete cascade` would erase exactly the record worth
  keeping, and `set null` would erase which facility it was.
- **`owner_id` cascades from `auth.users`,** and `delete_all_owner_data` deletes the
  owner's rows too. §6 [T2] says deleting an account deletes *all* associated data,
  and `owner_id` is the personal link. The trail loses some compliance value by being
  erasable on request; the nurse's erasure right outranks it.
- **The sheet's bulk save gets its own verb, `team.add`,** so a sheet cohort is
  distinguishable from the legacy one-at-a-time `nurse.add` route.
- **`sheet_carry_over` gains the event it never had.** It sits exactly between a
  saved team and a generated week — the gap the funnel most needed to see.

## Why (Primus)

We shipped a rebuild to fix a leak we cannot measure, and every day it runs
uninstrumented is cohort data gone for good. This is the only item on the list that
gets worse by waiting.

## Rejected alternatives

- **Full funnel instrumentation** (sheet views, refused attempts, skips) — tells us
  *where* on the screen she stopped, but scatters event sites through `views.py`,
  enlarges the privacy surface, and view events are the easiest to get wrong. The
  counts come first; if they prove insufficient, this is still available.
- **Audit-trail framing only** — same table in practice, but designed for retention
  rather than for counting, which is not the question we have.
- **Keeping it log-only and querying the host's logs** — the retention window is the
  whole problem.
