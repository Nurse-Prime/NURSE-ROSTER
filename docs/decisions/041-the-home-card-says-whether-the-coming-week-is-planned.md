# 041 — The home card says whether the coming week is planned

- **Date:** 2026-12-13
- **Owner:** Primus (approved Claude's proposal of the same day)

## Context

The home screen was a narrow list of facility names. Primus asked for a status
card per facility, with a staff count and a "Needs planning" / "Roster ready"
pill. The first brief had placeholder numbers and a soft red "Needs planning".

## Decision

- **Real numbers, never placeholders.** The card shows the active staff across
  the facility's departments (and, for a hospital, how many departments). One
  query, `store.list_facility_summaries`.
- **"Roster ready"** means every department has stored the week that starts on
  the coming Sunday (today, if today is Sunday) or a later one. Otherwise
  **"Needs planning"**. A facility with no staff yet says **"Add your team"**.
- **Amber, not red**, for "Needs planning": red stays for danger (a week that
  cannot be staffed, a delete). Each pill has an icon as well as a colour.
- **No name in the welcome** ("Welcome back."): the account stores only an
  email, so a name would be the same for every nurse.

## Why

Primus approved the four points as proposed on 2026-12-13, adding no reason of
his own. The proposal's reasons: a made-up "Roster ready" is a wrong but
plausible display, and a nurse who trusts it may not plan the week; the real
data costs one query. The coming Sunday is the same date the planner already
uses for a first week.

## Rejected alternatives

- Placeholder stats styled as real: a false "Roster ready" is the failure the
  product exists to prevent.
- Soft red pill: would make an ordinary unplanned week look like an emergency.
- "Welcome back, <name>": needs a name field on the account (a data-model
  change), left for later.
