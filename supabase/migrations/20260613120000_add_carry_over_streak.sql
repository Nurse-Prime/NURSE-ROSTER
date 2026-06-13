-- Cold-start carry-over: each nurse's trailing consecutive-work streak as of the
-- Saturday before their facility's FIRST generated week (engine spec §10, H7).
--
-- Most nurses-in-charge are already running a hand-drawn register when they adopt
-- the tool, so week one is not really week one — without this, the seam check
-- (no >6 consecutive days) cold-starts every nurse at 0 and can miss a nurse who
-- is already mid-streak. After the first generated week the tool carries the
-- streak forward itself from the stored roster, so this column only ever feeds
-- that very first solve.
--
-- The 0–6 legal ceiling is the Labour Act (engine.config), kept in code not data,
-- so the column carries only a non-negative integrity bound here. Default 0 means
-- existing rows (and nurses added without onboarding the streak) read as a cold
-- start, exactly as before this migration.

alter table public.nurse
    add column carry_over_streak integer not null default 0
        check (carry_over_streak >= 0);
