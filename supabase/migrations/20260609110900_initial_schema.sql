-- Initial schema: the five tables from app/store.py, translated to Postgres,
-- made multi-tenant (each facility owned by an authenticated user), and locked
-- down with Row-Level Security so a user can only ever touch their own rows.
--
-- Faithful translation notes (vs the SQLite schema in app/store.py):
--   * INTEGER PRIMARY KEY AUTOINCREMENT  -> bigint generated always as identity
--   * is_midwife INTEGER (0/1)           -> boolean (Postgres has a real bool type)
--   * week_start TEXT (ISO string)       -> date (Postgres has a real date type)
--   * NEW: facility.owner_id ties every facility to auth.users (multi-tenant)
--   * CHANGED: facility name is unique PER OWNER, not globally — two different
--     nurses-in-charge may each run an "Aranos". (Was UNIQUE(name); now per owner.)
--
-- The legal envelope (hour caps, rest rules) is deliberately NOT stored here: the
-- law is version-controlled code (engine.config.LegalLimits), never per-facility
-- data a user could edit to weaken it. Only the editable coverage settings live in
-- columns. See build-plan B1 / brief §5.

-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------

create table public.facility (
    id              bigint generated always as identity primary key,
    owner_id        uuid    not null references auth.users (id) on delete cascade,
    name            text    not null,
    coverage_target integer not null,
    coverage_floor  integer not null,
    -- Unique within one owner's account, not across the whole table.
    unique (owner_id, name)
);

create table public.nurse (
    id          bigint  generated always as identity primary key,
    facility_id bigint  not null references public.facility (id) on delete cascade,
    name        text    not null,
    rank        text    not null,
    is_midwife  boolean not null,
    unique (facility_id, name)
);

-- One generated week per facility.
create table public.roster (
    id          bigint generated always as identity primary key,
    facility_id bigint not null references public.facility (id) on delete cascade,
    week_start  date   not null,
    unique (facility_id, week_start)
);

-- Per-nurse weekly summary. ending_streak is what the NEXT week reads back as
-- carry_over — the week seam this whole layer exists to close — so it is stored,
-- never recomputed on load.
create table public.roster_nurse (
    roster_id     bigint  not null references public.roster (id) on delete cascade,
    nurse_name    text    not null,
    weekly_hours  integer not null,
    ending_streak integer not null,
    primary key (roster_id, nurse_name)
);

-- The grid itself: one row per (nurse, day). shift stores ShiftState.value.
create table public.roster_cell (
    roster_id  bigint  not null references public.roster (id) on delete cascade,
    nurse_name text    not null,
    day_index  integer not null,
    shift      text    not null,
    primary key (roster_id, nurse_name, day_index)
);

-- ---------------------------------------------------------------------------
-- Privileges + Row-Level Security
-- ---------------------------------------------------------------------------
-- This app requires login: only the `authenticated` role gets table access, and
-- `anon` (logged-out) gets nothing. RLS then narrows `authenticated` down to rows
-- the caller actually owns. Note for P3: a superuser/`postgres` connection BYPASSES
-- RLS — the app must connect as an authenticated role carrying the user's JWT for
-- these policies to bite.

grant select, insert, update, delete
    on public.facility, public.nurse, public.roster, public.roster_nurse, public.roster_cell
    to authenticated;

alter table public.facility     enable row level security;
alter table public.nurse        enable row level security;
alter table public.roster       enable row level security;
alter table public.roster_nurse enable row level security;
alter table public.roster_cell  enable row level security;

-- Facility: you may touch a facility row only if you own it.
create policy "owner_all_facility" on public.facility
    for all
    using (owner_id = auth.uid())
    with check (owner_id = auth.uid());

-- Nurse: scoped through its facility's owner. The subquery is itself filtered by
-- facility's RLS, so it can only ever return the caller's own facilities.
create policy "owner_all_nurse" on public.nurse
    for all
    using (facility_id in (select id from public.facility where owner_id = auth.uid()))
    with check (facility_id in (select id from public.facility where owner_id = auth.uid()));

-- Roster: scoped through its facility's owner, same pattern.
create policy "owner_all_roster" on public.roster
    for all
    using (facility_id in (select id from public.facility where owner_id = auth.uid()))
    with check (facility_id in (select id from public.facility where owner_id = auth.uid()));

-- roster_nurse / roster_cell: one level deeper — scoped through roster -> facility.
create policy "owner_all_roster_nurse" on public.roster_nurse
    for all
    using (roster_id in (
        select r.id from public.roster r
        join public.facility f on f.id = r.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (roster_id in (
        select r.id from public.roster r
        join public.facility f on f.id = r.facility_id
        where f.owner_id = auth.uid()
    ));

create policy "owner_all_roster_cell" on public.roster_cell
    for all
    using (roster_id in (
        select r.id from public.roster r
        join public.facility f on f.id = r.facility_id
        where f.owner_id = auth.uid()
    ))
    with check (roster_id in (
        select r.id from public.roster r
        join public.facility f on f.id = r.facility_id
        where f.owner_id = auth.uid()
    ));
