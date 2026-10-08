# 023 — A deploy ahead of its migration fails at boot

- **Date:** 2026-10-08
- **Owner:** Claude, approved by the user (follow-up to fix 6, proposed after
  the 2026-10-07 outage)

## Context

On 2026-10-07 the nurse-identity migration (fix 4) was merged and Render
deployed the code within minutes, but the migration never reached the
hosted database. The start-up check only looked for the six table names, so
the app booted, Render marked the deploy healthy, and every signed-in page
failed for about a day while the public pages stayed fine. The code was ahead
of the schema and nothing said so.

## Decision

- **The store declares the shape it reads.** `store._SCHEMA` lists every
  table and column the queries touch. `store.connect()` compares it with
  `information_schema.columns` and refuses a database missing any of it,
  naming what is missing and the fix (`supabase db push` from `main`).
- **The app checks once at boot.** `web.create_app()` calls
  `store.verify_database()` before wiring anything else. Under gunicorn's
  `--preload` that runs in the master process, so a refusal fails the deploy
  and Render keeps the previous version serving.
- **Opting out is explicit.** `create_app(dsn, verify_database=False)` exists
  for tests that build an app around an unreachable address on purpose. A
  real run never passes it.

## Why

A check that passes while the code cannot run is worse than no check: it
tells the host the deploy is healthy. Checking columns catches exactly the
class of mismatch that happened, and failing at boot moves the failure from
every nurse's screen to the one place a deploy is watched. The runbook's
deploy order (push the migration from the PR branch, then merge) prevents
the mismatch; this makes the failure loud if the order is ever skipped.

## Rejected alternatives

- **Checking the migration history table instead** — it records what the CLI
  applied, not what the code needs, and it was itself out of step with the
  repo on 2026-10-08 (a renamed file).
- **Checking per request only** — `connect()` already runs on every request,
  so the message would have reached the logs, but the deploy would still
  have been marked healthy.
- **Running the migration from the app at boot** — the schema is owned by
  the migrations and applied deliberately, with a backup first (runbook);
  an app that migrates on start-up would turn a deploy into a data change.
