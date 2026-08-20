# 004 — Bulk actions: two selection models, deliberately

- **Date:** 2026-08-19
- **Owner:** Claude (implementation decision, inside a direction Primus approved:
  "let me select several team members and delete them" and "let me mark a whole
  week of leave in one go")

## Context

Two screens made the in-charge repeat herself. Removing a nurse meant opening
her edit page and scrolling to the bottom, once per nurse. Marking a week of
vacation meant tapping each of seven day-cells twice and picking a leave type
each time — about 21 taps for one nurse's week.

Both are "select several things, then act on them". The obvious instinct was one
shared selection component. I didn't do that.

## Decisions

**1. The team page uses server-rendered selection; the off-grid uses client-side
selection.** Each screen keeps the contract it already had:

- The team list is plain server-rendered HTML whose sibling — the saved-weeks
  list — already had exactly this feature (`?select=1`, `&all=1`, GET → confirm
  page → POST). Copying it cost almost nothing and inherits its property that
  bulk delete works with JavaScript switched off, which the weeks code comments
  call out as deliberate for cheap phones (checklist §11).
- The off-grid is already a JavaScript surface: marks live only in the page
  until submit, and the existing tap-to-cycle behaviour is client-side. A
  server round trip per selected cell would be slower and worse on a weak
  connection — the opposite of what the weeks pattern buys.

A shared abstraction would have forced one of the two screens onto the wrong
side of that line to satisfy a symmetry no user experiences.

**2. Tapping a nurse's name *selects* her week rather than filling it.** Filling
directly would be one tap fewer but only serves whole weeks. Selecting first
means trimming to a 4- or 5-day stretch costs one tap per dropped day, so the
partial case — which Primus raised immediately — is a first-class path rather
than a fallback to the old cell-by-cell grind.

**3. The confirm page carries consequences the list cannot show.** Two of them:

- **The carry-over.** Before any week is generated the streak lives on the nurse
  row (`nurse.carry_over_streak`), so deleting the row deletes what she was set
  up with. Afterwards `_seam_inputs` reads it from the previous stored roster
  and matches **by name** — so re-adding the identical spelling recovers it, and
  a different spelling silently starts her at zero, re-opening the >6-day run
  H7 exists to prevent. That is the same hazard `store.rename_nurse` was written
  for, so the page says: to fix a name, edit her, do not remove and re-add.
  (The first draft of this copy claimed a flat "starts at zero" — true only at
  cold start, wrong once weeks exist. Checked against `app/service.py`, not
  assumed.)
- **The RN floor.** Removing every RN leaves a team the engine refuses at
  precheck (H3's hard remnant; the SRN does not count — she works 4-7 outside
  the floor), so the page says so before the removal rather than at generate
  time.

**4. `store.remove_nurses` does not raise on an unknown name**, unlike the
single-nurse `remove_nurse`. Its caller is a multi-select whose selection can
legitimately go stale in another tab, so it mirrors `delete_rosters`: one
transaction, `RETURNING` what actually went, and the flash/audit count reflect
the database rather than the form. An unknown *department* still raises — that
is a routing bug, not a stale selection.

## Rejected alternatives

- **One shared selection component for both screens** — would have pushed one
  screen onto the wrong rendering model; see decision 1.
- **Tap-the-name fills the row immediately** — cheapest for whole weeks, bad for
  partial ones; see decision 2.
- **A separate "Select" mode button on the off-grid** — a second idiom on a
  screen that already has one, when the name tap is a perfectly good entry point.
- **Checkbox column on the off-grid** — costs horizontal room on a phone in a
  grid that already scrolls sideways over seven days.
