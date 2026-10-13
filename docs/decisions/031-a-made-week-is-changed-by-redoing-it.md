# 031 — A made week is changed by redoing it; "last off" answers stay open

- **Date:** 2026-10-13
- **Owner:** Delegated by Primus

## Context

A generated week could not be changed from the register: its cells are not
tappable, and the only way out was a red "Delete this week". Decision 005 #6
(hand edits checked against the rules, then repaired) is decided but not
built, and it is a large piece of work. Separately, refusals told her to
correct a wrong "When was she last off?" answer, but no screen let her change
one once given.

## Decision

- **"Redo this week"** is a quiet link under a made week. It is the existing
  delete-and-cascade (decision 013), reached with `redo=1`: the confirm page
  explains it as a redo, the button is not red unless later weeks go too, and
  it lands back on that week with her days off and leave marked again.
- **The answers can be reopened** from the register for every nurse the tool
  has never rostered, with her current answer ticked. Nurses who appear in a
  stored week stay derived, as decision 008 requires.
- A made week no longer offers "Generate" (it could only answer "already
  made"); it offers printing first.

## Why

Delegated by Primus, as in decision 030. Redo is the stopgap until hand edits
(decision 005 #6) are built; it reuses a route that already enforces the
weeks-in-order rule, so it adds no new way to break the seam.

## Rejected alternatives

- **Build hand edits now** — the real answer, but it needs the verify-and-repair
  path through the engine; too large to bundle with a layout fix.
- **Leave delete as the only route** — red and called "Delete", it reads as
  losing work, so she would not use it to change a request.
