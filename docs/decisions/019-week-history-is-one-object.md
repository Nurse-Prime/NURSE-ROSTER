# 019 — What the stored weeks contribute is one object, derived once

- **Date:** 2026-10-07
- **Owner:** Claude (implementation decision inside fix 3 of the approved
  architecture-fixes plan; no scheduling rule changes)

## Context

Nine of `RosterInput`'s fifteen fields were facts derived from stored weeks,
four of which only fed warnings. The service derived them at generation
time (`_seam_inputs_for`, `CadenceFacts`) and the web layer re-derived them
at view time (`_prev_saturday_full_for`, `cadence_facts_for`), with comments
promising the two agreed. Two derivations of the same facts is how a stored
week's warnings end up disagreeing with what generation saw.

## Decision

- `engine.WeekHistory` groups the nine facts; `RosterInput.history` carries
  it, defaulting to the cold-start state. The engine reads `history.*`;
  `generate_warnings` takes the history instead of five keyword facts.
- `app.service.derive_week_history` is the one pure derivation, and
  `week_history_for` the one loader around it. Generation calls the
  derivation after applying its contiguity policy (`CarryOverGapError`); the
  sheet calls the loader to re-derive a stored week's warnings. A test
  asserts the two produce an equal history.
- Across a gap in the stored weeks the loader finds no seam (the carry-over
  and both Saturday flags read empty) and still reads the rotation facts.
  Only generation refuses a gap.

## Why

One derivation cannot disagree with itself. The grouping also says what the
inputs are: the team and this week's pins are the in-charge's; the history
is the tool's own memory of the weeks it produced.

## Rejected alternatives

- **Keep two derivations and test them equal** — the test exists now too,
  but the duplication it guarded is gone.
- **Persist the derived facts with the stored week** — every fact is
  derivable from the grids, and persisting would freeze a warning's inputs
  at generation time while the grids around it can still be deleted.
