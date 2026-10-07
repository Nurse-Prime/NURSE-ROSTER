-- Nurse identity by id (architecture fix 4, plan 2026-10-04; decision 020).
--
-- Until now a stored week recorded each nurse by *name*, with no key back to
-- her `nurse` row. Three things followed: a rename had to rewrite three tables
-- through staged temporary names; a nurse who left and a new hire with the same
-- name silently shared one history (and so one carry-over streak, the seam
-- H7 is checked across); and a departed nurse's row had to be deleted outright,
-- because the team's unique name constraint left no room to keep her.
--
-- After this migration a stored week references `nurse.id`, the nurse row
-- carries an `active` flag instead of being deleted, and names are unique only
-- among the *active* members of a department — so a new hire may reuse a
-- departed nurse's name without inheriting a single row of hers.
--
-- Departed nurses whose rows were deleted before this migration are
-- reconstructed from the names their stored weeks still hold, as inactive rows
-- with **unknown** rank and midwife flag (NULL): the tool no longer knows those
-- facts and must not invent them. Inactive rows never reach the engine, so an
-- active row — the only kind the engine ever sees — still always has both.
--
-- SAFETY: one file, applied as a single transaction (Supabase runs each
-- migration file transactionally). The two SET NOT NULL steps are the
-- backfill's safety net — a stored name the backfill failed to link aborts
-- the whole migration rather than leaving a half-keyed database. Forward-only,
-- like every migration here; the production rollback is the snapshot taken
-- immediately before (docs/runbook.md).

-- ---------------------------------------------------------------------------
-- 1. A nurse is deactivated, not deleted; names are unique among active rows.
-- ---------------------------------------------------------------------------

alter table public.nurse add column active boolean not null default true;

alter table public.nurse drop constraint nurse_department_id_name_key;
create unique index nurse_active_name_key
    on public.nurse (department_id, name)
    where active;

-- Reconstructed departed nurses (step 3) have an unknown rank and midwife
-- flag. Every active nurse still has both — the check keeps that invariant
-- in the database, not just in the store.
alter table public.nurse alter column rank       drop not null;
alter table public.nurse alter column is_midwife drop not null;
alter table public.nurse add constraint nurse_active_has_details
    check (not active or (rank is not null and is_midwife is not null));

-- ---------------------------------------------------------------------------
-- 2. Key the stored weeks by nurse id. The columns are added bare here and
--    get their foreign keys in step 4, after the backfill: the keys are
--    DEFERRED (see there), and a deferred check on a freshly backfilled row
--    would still be pending when the ALTER TABLEs of step 4 run, which
--    Postgres refuses ("pending trigger events").
-- ---------------------------------------------------------------------------

alter table public.roster_nurse add column nurse_id bigint;
alter table public.roster_cell  add column nurse_id bigint;

-- ---------------------------------------------------------------------------
-- 3. Reconstruct the nurses whose rows were deleted before this migration:
--    every stored name with no nurse row in the roster's department becomes an
--    inactive row with unknown details. One row per (department, name) — the
--    old unique constraint guaranteed at most one existing row per name, so
--    the backfill join below is one-to-one.
-- ---------------------------------------------------------------------------

insert into public.nurse (department_id, name, rank, is_midwife, active)
select distinct r.department_id, stored.nurse_name, null::text, null::boolean, false
from (
    select roster_id, nurse_name from public.roster_nurse
    union
    select roster_id, nurse_name from public.roster_cell
) stored
join public.roster r on r.id = stored.roster_id
where not exists (
    select 1 from public.nurse n
    where n.department_id = r.department_id and n.name = stored.nurse_name
);

update public.roster_nurse rn
set nurse_id = n.id
from public.roster r
join public.nurse n on n.department_id = r.department_id
where r.id = rn.roster_id and n.name = rn.nurse_name;

update public.roster_cell rc
set nurse_id = n.id
from public.roster r
join public.nurse n on n.department_id = r.department_id
where r.id = rc.roster_id and n.name = rc.nurse_name;

-- ---------------------------------------------------------------------------
-- 4. The id is the key; the stored name goes. Safety net: a row the backfill
--    missed fails SET NOT NULL and aborts the migration.
--
--    The foreign keys are NO ACTION (never CASCADE: a stray delete of a nurse
--    row must fail, not silently take her weeks with it) and DEFERRED:
--    deleting a department cascades to both its nurses and its rosters in one
--    statement, and only a deferred check waits until commit, by which time
--    the roster rows are gone too. An immediate check fires mid-cascade,
--    while the rosters still reference the nurse, and refuses the whole
--    delete.
-- ---------------------------------------------------------------------------

alter table public.roster_nurse alter column nurse_id set not null;
alter table public.roster_nurse drop constraint roster_nurse_pkey;
alter table public.roster_nurse add primary key (roster_id, nurse_id);
alter table public.roster_nurse drop column nurse_name;
alter table public.roster_nurse
    add constraint roster_nurse_nurse_id_fkey
    foreign key (nurse_id) references public.nurse (id)
    deferrable initially deferred;
create index on public.roster_nurse (nurse_id);

alter table public.roster_cell alter column nurse_id set not null;
alter table public.roster_cell drop constraint roster_cell_pkey;
alter table public.roster_cell add primary key (roster_id, nurse_id, day_index);
alter table public.roster_cell drop column nurse_name;
alter table public.roster_cell
    add constraint roster_cell_nurse_id_fkey
    foreign key (nurse_id) references public.nurse (id)
    deferrable initially deferred;
create index on public.roster_cell (nurse_id);

-- ---------------------------------------------------------------------------
-- 5. Housekeeping: the three columns written but never read since the
--    2026-07-14 standard-week ruling abolished the configurable coverage
--    target (the floor is law: engine.config.LegalLimits.coverage_floor).
-- ---------------------------------------------------------------------------

alter table public.department drop column coverage_target;
alter table public.department drop column coverage_floor;
alter table public.roster     drop column planned_target;
