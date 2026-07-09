# Facility departments — design

**Date:** 2026-07-08
**Status:** approved (Primus, 2026-07-08) — implemented on feat/facility-departments (2026-07-09)
**Scope:** web + store + one schema migration. Engine untouched.

## Problem

The app has no concept of a department. A nurse-in-charge responsible for more
than one department at the same facility can already model this — a row in
`facility` is really a *roster unit* (one team + one coverage config + one
stream of weeks), and one account may own many units — but the UI hides that:
everything is labelled "facility", the list is flat, and two departments of one
facility show as two unrelated cards distinguishable only by naming discipline.

## Decision

Add the department relationship as **display metadata, not identity**: one
optional label on the existing `facility` row naming the larger facility the
unit belongs to. The unit's `name` remains the sole identity, exactly as today.

Scenario this serves (confirmed): one in-charge running two or more departments
with **disjoint teams** — no nurse appears in more than one unit's roster.

Rejected alternatives:

- **Composite identity** `(name, department)` — forces a new unique constraint,
  a new URL scheme, and touches every route handler (11 use
  `_load_facility_or_404(name)`). Buys nothing for disjoint teams.
- **A `department` table under `facility`** — creates two entities that both
  mean "roster unit" depending on context; two sources of truth for one
  concept. The engine's whole architecture is "one self-contained unit in, one
  roster out"; a hierarchy re-derives the unit concept one level down.

## Design

### Schema (one migration)

```sql
alter table public.facility add column facility_group text;
```

- Nullable. No default. No constraint change — `unique (owner_id, name)`
  stays, so unit names remain unique across the whole account.
- No RLS change: the column rides on `facility`, already owner-scoped.

**Accepted trade-off:** an in-charge with two facilities that each have a
"Maternity" must name the units distinctly (e.g. "Katutura Maternity"). The
confirmed scenario is one boss, one facility, several departments, so this is
acceptable; if a real user ever hits it, promotion to composite identity is a
later migration with the data already in place.

### Store (`app/store.py`)

- `StoredFacility` gains `facility_group: str | None`.
- `StoredFacility.display_name` property: `"{facility_group} — {name}"` when
  grouped, else `name`. **The one source of truth for the display form** —
  every template that shows full context uses it.
- `save_facility` takes and writes the optional label.
- `load_facility`, `load_facility_by_name`, `list_facilities` carry the column.
- `list_facilities` returns `(id, name, facility_group)` ordered by
  `(facility_group NULLS FIRST, name)`: ungrouped units render first in plain
  alphabetical order (today's look, unchanged for existing users), grouped
  sections follow alphabetically by group.
- A new `update_facility_group(conn, facility_id, group: str | None)` so the
  label is editable after creation. `update_facility_config` stays
  coverage-only.
- `export_owner_data` includes `facility_group` per facility — the export must
  carry all the user's data (checklist §6).
- Normalisation in one place at the web boundary: a submitted empty/whitespace
  label is stored as NULL, never `''` — one representation for "no group".

### Web

- **Facilities list** (`facilities.html`): units sharing a `facility_group`
  render grouped under that heading; ungrouped units render flat as today. No
  tabs — units are peers, not children.
- **New-facility form** (`facility_new.html` / `facility_new` view): one
  optional field, "Part of a larger facility? (optional)". The MoHSS facility
  directory autocomplete (`web/directory.py`) attaches to this field as well
  as to the name field.
- **Settings** (`settings.html` / `settings` view): the label is editable
  there — a typo must not be permanent.
- **Facility page and printed roster**: headers use `display_name`, so the
  paper handed to the matron carries "Katutura Health Centre — Maternity".
- URLs unchanged: `/facility/<name>/…` everywhere, since `name` is still the
  identity.

### Engine

Untouched. It still receives one unit's team and config; this feature is
invisible to it.

### i18n

New EN + Afrikaans keys: the form field label + hint, and any list-heading
affordance. (Group headings themselves are user data, not translated.)

### Tests

- Store: round-trip a facility with and without `facility_group`; list
  ordering groups adjacent; label editable.
- Web: grouped list renders headings; ungrouped list renders exactly as
  before (default-unchanged regression); form accepts and persists the
  optional field; roster/facility headers show `display_name`.

## Out of scope (each is a different feature)

- **Shared staff across units** — legal caps (H5 60 h/week, H7 6-day streak)
  would have to hold across rosters combined; the engine solves one unit at a
  time. A hard cross-roster-coupling problem, same class as the week-seam bug,
  sideways. Not attempted here.
- "Move nurse between units" helper (workaround: add to new unit, remove from
  old).
- Matron / multi-user visibility across accounts.
- Any `department` table or tab hierarchy.
