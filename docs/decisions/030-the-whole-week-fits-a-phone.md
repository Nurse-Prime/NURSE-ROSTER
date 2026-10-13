# 030 — The whole week fits a phone, in the register's own codes

- **Date:** 2026-10-13
- **Owner:** Delegated by Primus

## Context

A walk-through at 360px (a cheap Android phone) found the register 1,100px
wide: one day visible at a time, names broken letter by letter, the action bar
not sticking. Three layouts were on the table: a compact whole-week grid, one
day at a time, or a card per nurse. Shift cells said "Full" and "Off" for what
the paper register writes as 7-7, D and D(r).

## Decision

- **On a phone the grid shrinks to fit all seven days**: a narrow name column
  and seven columns of at least 34px, no sideways scroll. Hours move under the
  name; the rank prefix goes (the band says it). Wider screens keep the
  existing layout. What she sees is still the form the matron gets
  (decision 005).
- **Cells use the register's codes**: 7-7, AM, PM, 4–7, D, D(r), and Leave.
  The leave kind is still chosen when marking and read out to screen readers,
  but the cell shows "Leave", as the stored week does.
- **"Print or save as PDF"** replaces "Print / share". Sending the roster
  straight to WhatsApp as an image is not built; on Android, saving the PDF
  and sharing it is the route.

## Why

Primus handed these to Claude: "I know we are on the same page. Finish and
make sure that everything is up to standard." The reason given at the time of
the recommendation: one day at a time loses the week pattern a nurse-in-charge
reads at a glance, and cards depart from the form decision 005 chose.

## Rejected alternatives

- **One day at a time** — biggest tap targets, but the week pattern is lost,
  and it is what the broken layout already did.
- **A card per nurse** — good for leave runs, but no view of who is on duty on
  a given day, and far from the paper form.
- **Keep "Full" / "Off"** — readable to a newcomer, but not what she writes,
  and "Off" hid the difference between her request and the engine's rest.
