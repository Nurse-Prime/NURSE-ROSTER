# 006 — The sheet's state comes from the selected week, not from "has this ward ever been rostered"

- **Date:** 2026-08-20
- **Owner:** Claude (implementation decision inside the direction Primus already
  approved in [005](005-the-register-is-the-interface.md); it changes no rule and
  no user-facing promise, only which of the four states the sheet resolves to)

## Context

The implementation plan derived the sheet's state as:

```python
state = "empty" if not fac.nurses else ("roster" if weeks else "team")
```

where `weeks = store.list_roster_weeks(...)` — "does this ward have any stored
roster at all". Taken literally, the first generated week pins the sheet in
State 4 forever: the grid always shows a stored week, the bar always reads
"Share with the matron", and there is no way back to the marking state. The one
screen that replaced five would have had no path to week 2.

The spec says the opposite in §2: *"From week 2 onward she starts at State 2 —
her ward is already down the left column, and the job is: mark who's off,
generate, share."*

## Decision

State is read off the **selected week**, not off the ward's history:

- the selected week is `?week=` when present, else the week after the most
  recent stored one (`_selected_week`, which already existed for the generate
  form);
- `state == "roster"` only when a roster is actually stored **for that week**;
- a successful generate redirects to `…/sheet?week=<the week just generated>`,
  so State 4 is what she lands on immediately after solving.

## Why

The plan's rule and the spec's sentence disagree, and the spec is the one that
describes a usable product — with the plan's rule the sheet is a dead end after
week 1. Deriving state from the selected week satisfies both readings at once:
she opens on next week ready to mark (State 2), and sees the finished register
(State 4) exactly when she is looking at a week that has one. It also keeps the
design's central property — *state is derived from stored data, never from a
wizard step* — because the selected week is itself just a URL plus what is
stored.

## Rejected alternatives

- **Follow the plan literally and add a separate "next week" link** — restores a
  navigation step to the screen whose entire purpose is having none.
- **Always open on State 2 and reach the finished week through the existing
  roster page** — splits the register in two again, which is the shape the
  rebuild exists to remove.
