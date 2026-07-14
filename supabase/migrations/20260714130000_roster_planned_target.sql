-- The coverage target a week was actually planned at (Primus's ruling
-- 2026-07-14, closing the sustainable-target follow-up #1).
-- department.coverage_target is the STANDING demand; the generate page's
-- guided choice may lower it for one week (design doc 2026-07-12). Persisting
-- the effective value lets the roster page judge warnings against what the
-- in-charge actually chose, instead of scolding her for following the
-- recommendation. Backfill: existing weeks are assumed planned at their
-- department's current standing target (the best available approximation).
alter table public.roster add column planned_target integer;

update public.roster r
set planned_target = d.coverage_target
from public.department d
where d.id = r.department_id;

alter table public.roster alter column planned_target set not null;
