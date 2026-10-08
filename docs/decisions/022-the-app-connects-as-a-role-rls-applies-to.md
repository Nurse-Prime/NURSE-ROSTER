# 022 — The app connects as a role Row-Level Security applies to

- **Date:** 2026-10-08
- **Owner:** Claude, approved by the user (fix 6 of the architecture-fixes
  plan; two deviations from the written plan, below, approved 2026-10-08)

## Context

Every table has had Row-Level Security policies since the first migration,
scoping rows to `owner_id = auth.uid()` through the facility. They never ran.
The app connected as `postgres`, which carries `BYPASSRLS` on Supabase and
owns the tables besides, so the application layer was the only tenant
boundary: fifteen store functions take a bare department or roster id with
ownership "enforced upstream" by `web/views.py::_owner()` and the id-keyed
resolvers. One forgotten check in a new view would have shown one
nurse-in-charge another's ward.

## Decision

- **The app connects as `app_user`**, a role created by migration
  `20261008120000_app_user_role.sql`: `LOGIN NOBYPASSRLS`, member of
  `authenticated`, the role the policies and grants were written for. It has
  no password in the repo. Production sets one once in the SQL editor; the
  local stack sets a dev password in `supabase/seed.sql`.
- **Every connection is scoped to one owner.** `store.connect(dsn, owner=)`
  calls `scope_to_owner`, which sets `request.jwt.claims` to
  `{"sub": "<owner>"}` — the setting `auth.uid()` reads, the same channel
  Supabase's API fills from a user's token. `web/db.py` scopes each request's
  connection to `g.owner_id` and refuses to open one without an owner; the
  CLI scopes to `--owner`.
- **Unscoped means nothing.** Under `app_user` a connection with no owner sees
  no rows and can write none. The admin role (`store.LOCAL_ADMIN_DSN`) exists
  only for what the app role may not do: Supabase's `auth.users` (the dev
  owner, the tests' second account), creating scratch databases, and the test
  suite's truncation between tests.
- **Both layers stay.** Application scoping remains the working control and
  the only one that can give a friendly 404; RLS is the backstop that now
  actually runs. The policy fires before any foreign key, so a store write
  under another owner's id surfaces as `InsufficientPrivilege`; where the
  store already turned the foreign-key error into "no facility with id N", it
  turns the policy's refusal into the same words — an id-keyed message never
  confirms that another owner's row exists.
- **No `SET ROLE` in the code** (deviation 1). The plan had each connection
  `SET LOCAL ROLE authenticated`. Membership with inherit already carries the
  privileges, and leaving the role alone keeps new code working against the
  old `postgres` URL during the switch-over, which made the deploy a
  two-step with no outage window.
- **The scope lives on the connection, not in a transaction** (deviation 2).
  The plan wrapped each request in one transaction with `SET LOCAL`. That
  would have held a solve of up to thirty seconds inside an open
  transaction. A session-level setting on a connection that is opened per
  request and closed at teardown cannot outlive its request either. Fix 7a's
  connection pool must reset it on return (`RESET ALL` or `DISCARD ALL`).

## Why

A boundary that depends on every future view remembering a check fails on
the one that forgets. With the policies running, that view returns a 404
instead of another owner's data, and a write for another owner is refused by
the database itself. `tests/test_rls.py` holds the proof: a scoped
connection *is* its owner to the database, an unscoped one sees and writes
nothing, and another owner's rows are unreachable by id even through a raw
insert that skips the store's own checks.

## Rejected alternatives

- **Direct grants to `app_user` instead of membership of `authenticated`** —
  the fallback if `postgres` could not grant membership on Postgres 17. It
  could (admin option confirmed on the production project), and membership
  keeps one set of grants for the API roles and the app alike.
- **Verifying the Supabase token on every request** — removes the signed
  cookie as the single point of trust; a separate, later round (decision 012).
- **Leaving RLS as documentation** — the state since June; see Context.
