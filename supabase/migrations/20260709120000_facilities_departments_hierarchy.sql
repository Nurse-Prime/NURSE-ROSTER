-- Facilities → Departments: a real two-level hierarchy.
--
-- Replaces the facility_group *label* (20260708120000) with a real entity model:
--   * facility   = the building/organisation (new parent table), kind =
--                  'combined' (one implicit department) | 'departmental'
--                  (several departments the in-charge rosters separately)
--   * department = the roster unit (renamed from the old `facility` table):
--                  its own team, coverage config, and stream of weeks.
--
-- See docs/superpowers/specs/2026-07-09-facilities-departments-hierarchy.md.
--
-- The engine is untouched — it still receives one team + one config. Only the
-- data model, store, and web layers move.
--
-- SAFETY: one migration, applied as a single transaction (Supabase runs each
-- migration file transactionally; the SET NOT NULL on department.facility_id
-- below is the backfill's safety net — if any row failed to link, the whole
-- migration aborts rather than leaving a half-migrated database). The production
-- run is additionally gated on a snapshot taken immediately before (the real
-- rollback — this migration has no down file, matching Supabase's forward-only
-- model; local dev rolls back with `supabase db reset`).

-- ---------------------------------------------------------------------------
-- 1. Free the name `facility` for the new parent: the old unit becomes `department`.
--    Data, PK, identity sequence, inbound FKs from nurse/roster all follow.
-- ---------------------------------------------------------------------------

alter table public.facility rename to department;

-- The old RLS policies (renamed along with the table, and the sibling tables'
-- policies that reference it) are all rebuilt at the end — drop them now so the
-- column surgery below (dropping department.owner_id) has nothing depending on it.
drop policy "owner_all_facility"     on public.department;
drop policy "owner_all_nurse"        on public.nurse;
drop policy "owner_all_roster"       on public.roster;
drop policy "owner_all_roster_nurse" on public.roster_nurse;
drop policy "owner_all_roster_cell"  on public.roster_cell;

-- Rename the old table's auto-named objects that would otherwise collide with the
-- new `facility` table's own auto-named pkey / identity sequence (index and
-- sequence names are unique per schema).
alter index    public.facility_pkey   rename to department_pkey;
alter sequence public.facility_id_seq rename to department_id_seq;
-- The department's identity is now (facility_id, name), not (owner_id, name):
-- drop the old per-owner-name unique (frees the `facility_owner_id_name_key`
-- index name for the new parent). owner_id the *column* stays for the backfill.
alter table public.department drop constraint facility_owner_id_name_key;

-- ---------------------------------------------------------------------------
-- 2. The new parent facility table.
-- ---------------------------------------------------------------------------

create table public.facility (
    id       bigint generated always as identity primary key,
    owner_id uuid   not null references auth.users (id) on delete cascade,
    name     text   not null,
    -- 'combined'     — a clinic: one implicit department, departments UI hidden.
    -- 'departmental' — a hospital: several departments rostered separately.
    kind     text   not null default 'combined'
             check (kind in ('combined', 'departmental')),
    unique (owner_id, name)
);
create index on public.facility (owner_id);

-- ---------------------------------------------------------------------------
-- 3. Link departments to a parent facility, then backfill existing rows.
-- ---------------------------------------------------------------------------

alter table public.department
    add column facility_id bigint references public.facility (id) on delete cascade;

-- Standalone units (no group label) → one 'combined' facility each, named after
-- the unit. The old unique(owner_id, name) guaranteed these names are unique per
-- owner, so the (owner_id, name) join back is 1:1.
with new_combined as (
    insert into public.facility (owner_id, name, kind)
    select owner_id, name, 'combined'
    from public.department
    where facility_group is null
    returning id, owner_id, name
)
update public.department d
set facility_id = nc.id
from new_combined nc
where d.facility_group is null
  and nc.owner_id = d.owner_id
  and nc.name = d.name;

-- Grouped units (share a facility_group) → one 'departmental' facility per
-- distinct (owner_id, group), named after the group; every sibling links to it.
with new_departmental as (
    insert into public.facility (owner_id, name, kind)
    select distinct owner_id, facility_group, 'departmental'
    from public.department
    where facility_group is not null
    returning id, owner_id, name
)
update public.department d
set facility_id = nd.id
from new_departmental nd
where d.facility_group is not null
  and nd.owner_id = d.owner_id
  and nd.name = d.facility_group;

-- Safety net: a department the backfill missed aborts the whole migration here.
alter table public.department alter column facility_id set not null;
create index on public.department (facility_id);

-- Now the old identity columns can go; the new identity is (facility_id, name).
alter table public.department drop column owner_id;
alter table public.department drop column facility_group;
alter table public.department
    add constraint department_facility_id_name_key unique (facility_id, name);

-- ---------------------------------------------------------------------------
-- 4. Repoint the child FKs: nurse/roster now belong to a department, not a facility.
--    Column + constraint renames only — the FK target already followed the table
--    rename in step 1, so no data moves.
-- ---------------------------------------------------------------------------

alter table public.nurse rename column facility_id to department_id;
alter table public.nurse rename constraint nurse_facility_id_fkey     to nurse_department_id_fkey;
alter table public.nurse rename constraint nurse_facility_id_name_key to nurse_department_id_name_key;

alter table public.roster rename column facility_id to department_id;
alter table public.roster rename constraint roster_facility_id_fkey            to roster_department_id_fkey;
alter table public.roster rename constraint roster_facility_id_week_start_key  to roster_department_id_week_start_key;

-- ---------------------------------------------------------------------------
-- 5. Row-Level Security, rebuilt for the new shape. Ownership derives through
--    the facility; each child scopes one join hop further up.
-- ---------------------------------------------------------------------------

grant select, insert, update, delete on public.facility to authenticated;
alter table public.facility enable row level security;

-- Facility: you may touch a facility row only if you own it.
create policy "owner_all_facility" on public.facility
    for all
    using (owner_id = auth.uid())
    with check (owner_id = auth.uid());

-- Department: scoped through its facility's owner.
create policy "owner_all_department" on public.department
    for all
    using (facility_id in (select id from public.facility where owner_id = auth.uid()))
    with check (facility_id in (select id from public.facility where owner_id = auth.uid()));

-- Nurse / roster: scoped through department -> facility.
create policy "owner_all_nurse" on public.nurse
    for all
    using (department_id in (
        select d.id from public.department d
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (department_id in (
        select d.id from public.department d
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ));

create policy "owner_all_roster" on public.roster
    for all
    using (department_id in (
        select d.id from public.department d
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (department_id in (
        select d.id from public.department d
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ));

-- roster_nurse / roster_cell: one hop deeper — roster -> department -> facility.
create policy "owner_all_roster_nurse" on public.roster_nurse
    for all
    using (roster_id in (
        select r.id from public.roster r
        join public.department d on d.id = r.department_id
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (roster_id in (
        select r.id from public.roster r
        join public.department d on d.id = r.department_id
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ));

create policy "owner_all_roster_cell" on public.roster_cell
    for all
    using (roster_id in (
        select r.id from public.roster r
        join public.department d on d.id = r.department_id
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (roster_id in (
        select r.id from public.roster r
        join public.department d on d.id = r.department_id
        join public.facility f on f.id = d.facility_id
        where f.owner_id = auth.uid()
    ));
