# 039 — A leave day shows its kind, and the kind is stored with the week

- **Date:** 2026-12-09
- **Owner:** Primus for the codes; Claude for the storage

## Context

Every leave day on the register and the printed sheet read "Leave", whatever
the kind. The in-charge marks the kind (annual, vacation, sick, compassionate,
workshop) and the engine takes it as input, but its grid only says `Leave`, and
`roster_cell` stored only the shift. So once a week was made the kind was gone,
and "Redo this week" quietly sent every leave day back as annual. Problem 5 of
the 2026-12-08 report.

## Decision

- **Codes (Primus):** Ann, Sick, Vac, Comp, Wksp. Afrikaans drafts (Jaar, Siek,
  Vak, Med, Wksw) are flagged `# review` with the rest of the Afrikaans copy.
- **Storage (Claude):** a nullable `roster_cell.leave_type` column, with a check
  that it is set only on a `Leave` cell and only to one of the five kinds. The
  service fills it from the leave entries it already passes the engine; the
  engine is untouched. A week stored before this keeps null and reads "Leave".
- Each code used in a week is spelled out once under the grid, on screen and
  on the printed sheet. The account export carries the kinds (format 4).

## Why

**Primus** (2026-12-08): the matron should see the kind of leave on the sheet
she signs, as she does on paper; he chose the five codes.

**Claude, storage:** the kind is a fact about the stored week, like the shift,
so it lives on the same row. A nullable column means no rewrite of old rows and
no change for code that doesn't know about it. The check stops a kind from
ever being written on a worked day.

## Rejected alternatives

- Make the engine output the kind (`Leave(sick)` states): changes the engine
  and every rule that matches on `Leave`, for something no rule reads.
- A separate leave table: a second write and a join for one optional field.
- Show the kind only before generating: the printed sheet, which is what the
  matron reads, would still say "Leave".
