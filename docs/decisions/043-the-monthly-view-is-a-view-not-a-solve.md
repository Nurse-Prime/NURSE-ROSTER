# 043 — The monthly view is a view, not a solve

- **Date:** 2026-12-16
- **Owner:** Primus (monthly as an option, the nudge, one joined roster, the calendar month, worked-only Sun/PH hours, building it on weekly planning); Claude (facility-level switch, server-side dismissal, Sunday-month counting, the phone layout, the default month)

## Context

Users asked (relayed 2026-12-01) for "one roster covering the whole month".
Each week is planned on its own and the seam between weeks is how the 6-day
limit is kept (decision 013). A week can take the solver up to 30 seconds and
the live server runs one request at a time with a 120-second limit, so a
month solved in one request is not possible as the app stands.

## Decision

- **Primus:** monthly view is an option a facility switches on in Settings,
  off by default. In-charges are told it exists by an occasional nudge on the
  register, because "no one really just goes to settings". The month's weeks
  are joined into one long roster you scroll, on the phone too. The month is
  the calendar month, 1st to 31st, because that is how claims are made. The
  Sun/PH column counts hours actually worked on Sundays and public holidays.
  It is built on top of today's weekly planning (approach 1 of the design).
- **Claude:**
  - The switch lives on the facility, like short-staffed mode, so every ward
    of a hospital shares it.
  - "Not now" is stored on the facility as the month dismissed, so the nudge
    stays hidden on her other devices too. The nudge shows only in the
    month's last 7 days and only once two weeks are stored.
  - A weekend off is counted in the month its Sunday falls in, so it is
    never counted twice.
  - On a phone the month totals sit in a table below the strip rather than
    in a fixed right-hand column, which would leave about five days visible
    at 360px.
  - With no month in the address, the page opens on the month most of the
    newest stored week falls in.
  - The weekend-off test (spec S17) moved into one function,
    `engine/weekend_off.py`, which the history and the month view share.

## Why

Primus: users want to see "when they have weekend offs and how much they are
claiming that month", and "the weeks should be joined in one long roster that
users can scroll to see clear overtime distributions, weekend offs, etc."
Building it as a view leaves every scheduling rule, the solver and the
week-by-week planning untouched.

## Rejected alternatives

- **Plan the month in one sitting, the browser sending each week in turn:**
  needs future weeks' requests held beyond the tab (decision 032) and leaves a
  half-planned month if the phone is closed. A possible later addition on top
  of this one.
- **The server solves the month in the background:** needs the background-solve
  machinery the build plan parks behind a measured trigger (fix 7c).
- **Monthly replacing weekly:** weekly users would lose the form they use.
