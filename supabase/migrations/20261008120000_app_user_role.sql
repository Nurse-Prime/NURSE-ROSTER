-- The application's own database role (architecture fix 6, decision 022).
--
-- Until now the app connected as `postgres`, a role that bypasses Row-Level
-- Security, so the owner policies in the earlier migrations never ran: the
-- application layer was the only tenant boundary. `app_user` is the role the
-- app connects as from now on. It cannot bypass RLS, and its table privileges
-- come from membership of `authenticated` — the role the policies and grants
-- were written for — so a connection that has not been scoped to an owner
-- (app/store.py::connect) sees no rows and can write none.
--
-- No password here: a password in a migration is a committed secret. Production
-- sets one once in the SQL editor (docs/runbook.md); the local stack sets a dev
-- password in supabase/seed.sql.
--
-- Roles are cluster-wide, not per database, so this file is safe to run again:
-- a local `supabase db reset` recreates the database but keeps the role.

do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'app_user') then
        create role app_user login nobypassrls;
    end if;
end
$$;

grant authenticated to app_user;
