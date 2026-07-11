# Facilities → Departments: two-level hierarchy — design

**Date:** 2026-07-09
**Status:** approved (Primus, 2026-07-09) — implemented on feat/departments-hierarchy, Phases 1–5 (2026-07-11); AF draft strings pending Primus's correction pass
**Supersedes:** `2026-07-08-facility-departments-design.md` (the `facility_group` label approach). That feature shipped (PR #45) but models a department as an optional *text label* on a flat facility row. This spec replaces it with a real entity hierarchy.
**Scope:** schema migration (live DB) + store + web + i18n + tests. **Engine untouched — zero-line diff.**

---

## Problem

The label approach can't give departments *distinct behaviour* — only distinct
wording. A `facility` row is still the roster unit; "departments" are separate
rows that merely share a `facility_group` string and cluster under a heading.
The owner wants the inverse shape: **a facility that *contains* departments**,
where each department is a first-class roster unit (its own team, its own
coverage settings, its own stream of weeks), and where a small clinic and a big
hospital behave differently — not just read differently.

The root friction is vocabulary the label approach entrenched: in the code
`facility` means *roster unit*, while in the clinical world (and in
`facility_group`) it means *the building*. This spec resolves that.

---

## Decisions (locked with Primus, 2026-07-09)

1. **Two-level entity model.** `facility` (the building/organisation) **contains**
   one or more `department` rows (each a roster unit). A roster, a team, and a
   coverage config all belong to a **department**.
2. **Full physical rename.** The current `facility` table (the roster unit) is
   renamed to `department`; a new `facility` parent table is introduced. After
   this, code vocabulary matches the owner's: facility = building, department =
   unit. (Chosen over a lower-churn `organisation`-parent that would keep the
   permanent mismatch.)
3. **Explicit type at setup.** When adding a facility the user picks its `kind`:
   - **`combined`** (small clinic / small health centre): the facility has a
     single implicit department; the departments UI is hidden; the app behaves
     exactly as it does today.
   - **`departmental`** (hospital / large health centre): the user manages a
     Departments section — add Male Ward, ICU, OPD, IPD, etc. — and picks one to
     roster.
4. **Disjoint teams.** A nurse belongs to exactly one department. No shared /
   floating staff across departments — that is a separate, larger build (the
   engine solves one self-contained unit at a time). This keeps the engine a
   zero-line diff.
5. **URL scheme:** combined facilities keep today's flat URLs
   (`/facility/<name>/…`, existing bookmarks preserved); departmental facilities
   nest each department under `/facility/<name>/d/<department>/…`.
6. **Ownership derives through the facility.** `department` drops its own
   `owner_id`; tenancy flows `department → facility.owner_id`. One source of
   truth for ownership.
7. **FK columns renamed for clarity:** `nurse.facility_id → department_id`,
   `roster.facility_id → department_id`.

---

## Schema (one migration, one transaction)

New parent table:

```sql
create table public.facility (
    id       bigint generated always as identity primary key,
    owner_id uuid   not null references auth.users(id) on delete cascade,
    name     text   not null,
    kind     text   not null default 'combined'
             check (kind in ('combined', 'departmental')),
    unique (owner_id, name)
);
create index on public.facility (owner_id);
```

The roster unit (renamed from `facility`):

```sql
-- renamed from public.facility; id + identity sequence + inbound FKs carry over
public.department (
    id              bigint identity primary key,      -- unchanged
    facility_id     bigint not null references public.facility(id) on delete cascade,  -- NEW
    name            text   not null,                  -- unchanged
    coverage_target integer not null,                 -- unchanged
    coverage_floor  integer not null,                 -- unchanged
    unique (facility_id, name)                         -- was unique(owner_id, name)
    -- owner_id: DROPPED (derives via facility)
    -- facility_group: DROPPED (superseded)
);
create index on public.department (facility_id);
```

- `nurse.facility_id → nurse.department_id`; `unique(department_id, name)`.
- `roster.facility_id → roster.department_id`; `unique(department_id, week_start)`.
- `roster_nurse`, `roster_cell`: **structurally untouched** (they key on
  `roster_id` and store `nurse_name` as a snapshot string — no FK). Only their
  RLS subqueries gain one join hop.
- **RLS:** the parent `facility` gets today's `owner_id = auth.uid()` policy;
  `department` gets the subquery pattern one level up; `nurse`/`roster` repoint
  through `department → facility`; `roster_nurse`/`roster_cell` add one join hop.
  (RLS is defence-in-depth; app-level `owner_id` scoping remains the live
  control, since the request path connects without a per-user JWT.)

### Identity change this unlocks

`unique(owner_id, name)` on the unit becomes `unique(facility_id, name)` on the
department. Two different facilities can now each have a "Maternity" — the exact
trade-off the label spec had to decline.

---

## Migration + backfill (live production DB)

Single migration file, single transaction, in order:

1. `alter table public.facility rename to department;` (frees the name
   `facility`; data, PK, sequence, and inbound FKs follow automatically).
2. Create the new `public.facility` parent (+ grants, RLS, policy).
3. `alter table public.department add column facility_id bigint references public.facility(id) on delete cascade;` (nullable for now).
4. **Backfill combined** (`facility_group IS NULL`): for each standalone
   department, insert one parent `facility(owner_id, name, kind='combined')`
   named after the department, then set `department.facility_id`.
5. **Backfill departmental** (`facility_group IS NOT NULL`): for each distinct
   `(owner_id, facility_group)`, insert one parent
   `facility(owner_id, name=facility_group, kind='departmental')`; link every
   sibling department to it.
6. `alter table public.department alter column facility_id set not null;` — a
   backfill that missed any row aborts the whole transaction here (safety net).
7. Swap constraints: drop the old `(owner_id, name)` unique, drop
   `department.owner_id`, add `unique(facility_id, name)`.
8. Rename FK columns `nurse.facility_id`/`roster.facility_id → department_id`
   and their unique constraints.
9. Rebuild RLS policies with the new join paths.

**Safety:**
- Whole migration wrapped `BEGIN … COMMIT`; step 6 guarantees no half-migrated
  state.
- **Pre-flight read-only audit** against a prod snapshot before writing final
  backfill SQL: prove no `combined` parent name (== a standalone department
  name) collides with an existing group name for the same owner. With the
  current single-owner dataset this is near-impossible, but it's checked, not
  assumed. If a collision exists, disambiguate the combined parent name — decided
  with Primus.
- **Rollback story = snapshot, not down-migration.** A best-effort down migration
  ships for local/dev, but the production run is gated on a Supabase snapshot /
  PITR checkpoint taken immediately before; restore-from-snapshot is the real
  rollback.
- **Deploy order:** apply the migration to hosted Supabase **before** deploying
  the renamed code (the new store selects tables that don't exist until then).

---

## Store (`app/store.py`)

- `StoredFacility` → **`StoredDepartment`** (the roster unit): `id`,
  `facility_id`, `name`, `config`, `nurses`. Drops `facility_group` and
  `display_name`. `config`/`nurses` stay plain engine types — the engine-type
  boundary is preserved exactly.
- **New `StoredFacility`** (parent): `id`, `name`, `kind`; plus
  `list_departments(conn, facility_id) -> [(id, name)]`.
- Function map: `save_facility`→ splits into `save_facility(owner_id, name, kind)`
  + `save_department(facility_id, name, config, nurses)`; `load_facility`→
  `load_department`; `update_facility_config`→`update_department_config`;
  `update_facility_group` **deleted**; `delete_facility` (parent, cascades) +
  new `delete_department`; `list_facilities`→ returns `(id, name, kind)` +
  `list_departments`; all nurse/roster/carry-over/roster functions keep their
  bodies with `facility_id → department_id`. `_TABLES` gains `facility`+
  `department`. `export_owner_data`/`delete_all_owner_data` iterate
  `facility → departments → rosters`, still owner-scoped at the top.
- **Engine seam unchanged.** `app/service.py:generate_week(conn, department_id, …)`
  is an identifier rename only — it still reads `dept.nurses` + `dept.config`,
  builds the same `RosterInput`, calls the same `solve_week`. `RosterInput`,
  `FacilityConfig`, `solve_week` are byte-identical. This is a *no-logic rename*.

---

## Web / UX

- **New-facility form:** a required **combined vs departmental** choice (two
  radio cards + hints). Combined → create facility + auto-create its sole
  department (name = facility name) with the `target`/`floor` from the form →
  land on today's flat hub. Departmental → create facility (name only; MoHSS
  directory autocomplete attaches here — the building is the real MoHSS
  facility) → land on an empty Departments list. Coverage fields show only for
  combined (progressive disclosure; no-JS fallback renders them and the
  departmental branch ignores them, collecting coverage per-department instead).
- **Departments section** (departmental only): list + "Add department",
  per-department settings (config), per-department delete (typed-name confirm,
  like `facility_delete`).
- **One resolver, not 11 forks.** Replace `_load_facility_or_404(name)` with
  `_resolve_department_or_404(facility, department=None)`: load the parent by
  name (404 if none); if `department is None` require `kind='combined'` and
  return its sole department; else require `kind='departmental'` and load the
  named department. Each roster-unit view gets two route decorators (flat +
  nested) and this shared resolver; bodies change from `fac` to `dept` and use
  `dept.id`. A small `unit.url_kwargs` context helper keeps templates
  branch-free.
- **Header/breadcrumb + `display_name` retirement.** A `_unit_header.html`
  partial used by team/weeks/settings/generate/roster: combined shows the plain
  name (today's look); departmental shows `Facility / Department`
  (e.g. "Katutura Hospital / ICU"), and printed rosters carry both so the sheet
  handed to the matron is unambiguous. This also fixes today's inconsistency
  where `display_name` is applied only on the hub + roster page.
- `_group_facilities` retires (grouping is now real structure).

---

## i18n (`web/i18n.py`)

New EN + Afrikaans keys (all AF values are first drafts — flagged for Primus's
correction): the setup toggle (`new_facility.kind.*`), the departments section
(`departments.*`, `action.add_department`, `department.new.*`,
`field.department_name`), department settings/delete
(`department_settings.*`, `department_delete.*`, `error.department_delete.mismatch`),
and flashes (`flash.department_created/deleted/updated`). Reuse existing coverage
labels (`field.aim_for`, `field.at_least`, `new_facility.staff_per_shift`,
`new_facility.legal_note`) for the per-department config form.
**Retire** `field.facility_group` + `new_facility.group_hint` — which also
resolves the two AF strings from the label work that were pending correction.
`tests/test_i18n.py` enforces EN+AF completeness (a gate on every new key).

---

## Tests

- **Golden Aranos** (`test_golden_aranos.py`): **unchanged** — it calls the
  engine directly and is the combined case; its continued pass proves the engine
  is untouched. In every phase's gate.
- **Migration/backfill test** (new): hand-build legacy-shaped rows (a NULL-group
  facility; two rows sharing a `facility_group`), run the backfill statements,
  assert combined→one facility named after it, grouped→one departmental facility
  named after the group with both departments linked, every department
  `facility_id` non-null, and `roster_nurse`/`roster_cell` snapshots identical
  before/after. Highest-value new test — guards the live data.
- **Store** (`test_store.py`): rename throughout; facility-parent CRUD; combined
  auto-department; departmental multi-department; two facilities with same
  department name coexist; ownership-derives-through-facility isolation;
  delete-facility cascades; `list_facilities`→`(id,name,kind)`.
- **Service** (`test_service.py`): id renames; the seam still carries
  `ending_streak`/Sunday/weekend history across weeks (regression that the
  rename changed nothing).
- **Web** (`test_web.py`): setup toggle both paths; departments CRUD; combined
  hides departments; flat URLs still work; nested URLs work + `kind`-mismatch
  404/redirect; header shows facility/department for departmental, bare name for
  combined; owner isolation across the new join.
- Hard-constraint + infeasibility tests are engine-level and unaffected.

---

## Phasing (each its own green PR; base off `main`)

- **Phase 1 — model swap, behaviour-invariant:** migration + store rewrite +
  `service.py`/`cli.py` id renames + update existing tests. Every existing
  facility becomes a `combined` facility with one department; flat URLs resolve
  via `_resolve_department_or_404(name, None)`; `display_name` → bare name. **No
  new behaviour**; all ~355 tests green. Large diff, one concept (a rename).
- **Phase 2 — setup toggle:** combined vs departmental radios; departmental path
  creates a departmental facility → empty departments list.
- **Phase 3 — departments section + nested URLs:** departments landing, CRUD,
  the second route decorator + resolver + `kind` guards on every unit handler.
  The biggest *behavioural* change; isolated. Combined stays flat.
- **Phase 4 — navigation + header consistency + i18n cleanup:** `_unit_header`
  breadcrumb everywhere; remove the old label keys; finalise AF with Primus.
- **Phase 5 — gate + deploy runbook:** black/ruff/mypy clean, full suite, mark
  spec implemented, PR with the "snapshot → `supabase db push` → deploy" runbook.

---

## Out of scope / deferred (each a different feature)

- **Shared / floating staff across departments** — cross-roster legal coupling
  (H5, H7 across combined rosters); the engine solves one unit at a time.
- **MoHSS `type`/region column on `facility`** — the directory autocomplete
  already supplies type/region at input time; storing it is a separate feature.
  (Open: add now or defer — recommend defer.)
- **"Split this clinic into departments" later** — converting a `combined`
  facility to `departmental` after the fact; not built here.
- **CLI facility/department verbs** — may lag the web by a phase (compile +
  tests green, feature parity later). Open question for Primus.
