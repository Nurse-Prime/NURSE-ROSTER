-- Departments ruling (docs/superpowers/specs/2026-07-08-facility-departments-design.md):
-- a row in facility is a roster unit; facility_group optionally names the larger
-- facility the unit belongs to ("Katutura Health Centre" for its Maternity unit).
-- Display metadata ONLY — identity stays (owner_id, name), so no constraint,
-- index, RLS, or grant change. NULL = a standalone facility (today's default).

alter table public.facility add column facility_group text;
