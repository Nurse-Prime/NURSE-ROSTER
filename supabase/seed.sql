-- Local-stack seed: runs after the migrations on `supabase start` (first run)
-- and `supabase db reset`. Never reaches production — `supabase db push`
-- applies migrations only.

-- The app role's LOCAL password, in the same spirit as the stack's own
-- postgres:postgres. The role itself comes from the migrations; production sets
-- a real password out of band (docs/runbook.md, "The app's database role").
alter role app_user with password 'app_user';
