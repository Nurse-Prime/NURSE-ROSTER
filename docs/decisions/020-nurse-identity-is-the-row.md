# 020 — A nurse's identity is her row, not her name

- **Date:** 2026-10-07
- **Owner:** Claude (implementation decision inside fix 4 of the approved
  architecture-fixes plan; one rule amended by Primus during the build — see
  "Reconstructed rows" below; no scheduling rule changes)

## Context

Stored weeks recorded each nurse by name, with no key back to her `nurse`
row. A rename therefore rewrote three tables through staged temporary names;
a departed nurse and a new hire who reused her name silently shared one
history, including the carry-over streak H7 is checked across; and removing
a nurse had to delete her row, because the team's unique name constraint
left no room to keep it.

## Decision

- `roster_nurse` and `roster_cell` reference `nurse.id`. The name is read off
  the nurse row when a week is loaded, so a rename is one UPDATE and shows on
  every week at once.
- A nurse row carries `active`. Removing a nurse deactivates her row when any
  stored week references it; only a never-rostered nurse is deleted. Names
  are unique among a department's *active* rows (a partial unique index), so
  a namesake may join after a nurse left, as her own row.
- The service matches stored weeks to the current team by row id
  (`StoredRoster.for_members`), and "has derived history" is id-based. A
  namesake inherits nothing and is asked her carry-over like any newcomer.
- **Reconstructed rows.** Nurses removed before the migration are rebuilt
  from the names their weeks still hold, as inactive rows with rank and
  midwife flag **unknown (NULL)**. The plan said `EN`; Primus rejected it:
  the tool does not know a departed nurse's rank and must not invent one.
  Inactive rows never reach the engine, so nothing needs the value, and a
  check constraint keeps both facts NOT NULL on every active row.
- One guard: an active nurse may not be renamed to a departed colleague's
  name while the two share a stored week, since that week would show two
  rows under one name. A namesake may still be *added* (she shares no week).
- The foreign keys are `NO ACTION`, deferred: a department delete cascades
  through nurses and rosters in one statement, and a stray delete of one
  referenced nurse row is refused rather than silently taking her weeks.
- The three columns written but never read since the 2026-07-14 ruling
  (`department.coverage_target`, `department.coverage_floor`,
  `roster.planned_target`) are dropped. The account export carries a
  `format` number (now 2) so an old file can be told apart.

## Why

The engine keys one week's solve by name, which stays sound because it only
ever sees the active team. Everything that spans weeks — the seam, the
rotations, "who has been asked" — is about a person, and a name is not a
person: the same name can belong to two people in one ward's history. Keying
history by the row makes the seam read the right person's streak, which is
the bug the product exists to prevent.

## Rejected alternatives

- **Refuse a namesake** (keep names globally unique per department) — would
  force the in-charge to misspell a real colleague's name to add her.
- **`ON DELETE CASCADE` on the nurse key** — simpler cascades, but a stray
  delete of a nurse row would silently erase signed history.
- **`ON DELETE RESTRICT`** — refuses the department cascade itself: an
  immediate check fires while the rosters still reference the nurse.
- **Keep the removed-name-reuse rule in the team editor** — its reason (a
  removed nurse's history sharing a week with the renamed one) is gone;
  removing and re-adding a name in one save now yields a distinct nurse.
