-- Monthly view (design 2026-12-16, decision 043): a standing facility
-- setting, off by default, plus the month the register's nudge was last
-- dismissed (stored as that month's 1st). Facility RLS already covers both.
alter table public.facility
    add column monthly_view boolean not null default false,
    add column monthly_nudge_dismissed date;
