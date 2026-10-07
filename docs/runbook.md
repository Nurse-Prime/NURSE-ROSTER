# Operations Runbook

How to deploy, roll back, restore a backup, and fix the common breakages.
Closes production-quality-checklist §15 [T2]. Keep it true as the setup changes.

## Topology (what runs where)

| Piece | Where | Notes |
|---|---|---|
| Web app (Flask + engine, one process) | **Render** Web Service | Branch `main`, auto-deploy on push. Start command: `gunicorn -c gunicorn.conf.py "web:create_app()"`. Render also sets `GUNICORN_CMD_ARGS="--preload --access-logfile - --bind=0.0.0.0:10000"` and `WEB_CONCURRENCY` (1 on the current plan), and both **override `gunicorn.conf.py`** — so the config file can't switch the access log off or pick the worker count on its own (see decision 002 item 9). |
| Public domain | **off-on-duty.com** (Namecheap DNS) | Apex is canonical; `www` redirects to it. The `*.onrender.com` URL is deliberately *not* redirected (Render's health check rides on it) — it answers with `X-Robots-Tag: noindex` instead. Set `CANONICAL_HOST=off-on-duty.com` in Render. |
| Database + Auth | **Supabase** (hosted, London) | Postgres (RLS per owner) + GoTrue auth. Schema is owned by `supabase/migrations/`. |
| CI | **GitHub Actions** (`.github/workflows/ci.yml`) | Configured (lint+type, full test suite, pip-audit) but **has never run** — every Actions run fails at startup (suspected billing, unconfirmed as of 2026-09-30). Until it runs, the **local full suite is the only gate**. |

## Environment variables (Render production)

The app **refuses to boot** as a production deploy — `ENV=production`, **or** running on
Render (which always sets `RENDER`) — unless every required secret is set, and it refuses
the in-repo development `SECRET_KEY` outright (it names what's wrong — see
`_require_production_config` and decision 012).

| Variable | Required? | Purpose |
|---|---|---|
| `ENV=production` | yes | Declares production. Render is detected even without it, but keep it set — it is how every other host is told. |
| `SECRET_KEY` | yes | Signs the session cookie |
| `DATABASE_URL` | yes | Supabase Postgres connection string |
| `SUPABASE_URL` | yes | GoTrue base URL |
| `SUPABASE_ANON_KEY` | yes | Public client key |
| `SUPABASE_SERVICE_ROLE_KEY` | **yes (new)** | Admin key for in-app account deletion. Supabase → Settings → API → `service_role`. Secret; server-side only. |
| `CANONICAL_HOST` | yes | `off-on-duty.com` — single-host canonicalisation |
| `SOLVER_WORKERS` | yes (e.g. `2`) | Caps CP-SAT's parallel search workers. Left unset on a ~1-CPU host, the library default thrashes the core and roster quality visibly decays (measured 2026-07-16). Not enforced at boot — a missing value degrades silently, so check it when recreating the service. |
| `SENTRY_DSN` | optional (new) | If set, enables Sentry error tracking. Inert when unset. |
| `RENDER_GIT_COMMIT` | set by Render | The running commit, recorded as the Sentry `release` so an alert names the deploy that broke. Nothing to configure — Render injects it. |

Secrets live **only** in Render's secret store, never in the repo (`.env.example` documents each).

## Deploy

Auto-deploy on push to `main`. To ship:

1. Run the full test suite locally and confirm it passes (`colima start && supabase start`,
   then `./venv/bin/python -m pytest -q`, ~40 min) — CI does not run yet (see above).
   Then merge the PR to `main`.
2. **If the change includes a new DB migration** in `supabase/migrations/`, apply it to the
   hosted database **before** the app code that needs it goes live:
   `supabase db push` (the CLI is linked + logged in).
   Gotcha: changing the Render **Start Command** redeploys *current* `main` immediately —
   merge the code first, then touch settings.
3. Watch Render → Events for a green deploy. Free tier cold-starts (~50s) after inactivity — expected, not a bug.

## Roll back a bad release

Render → the service → **Events** → find the last good deploy → **Rollback** (or Redeploy).
A roll back does not revert a migration — if a release included a destructive migration,
restore from a database backup (below) instead.

## Restore a database backup (§6 — an untested backup is not a backup)

1. Confirm backups are **on**: Supabase → Database → **Backups** (managed daily / PITR
   depending on plan). Encryption at rest is on by default — confirm it.
2. **Test a restore at least once** so you know the procedure works:
   restore the latest backup into a *scratch* Supabase project (never over production),
   point a local `DATABASE_URL` at it, and confirm a known facility + roster loads.
3. Record here the date you last successfully test-restored: _<fill in after first test>_.

## Ship a migration that rewrites stored data

Most migrations add a column. A few **transform rows the owner already has**
(2026-07-09 facilities → departments; 2026-10-07 nurse identity by id). Those are
forward-only and have no down file, so the backup is the rollback. Before merging one:

1. **Prove it on data shaped like production.** `tests/test_migration_backfill.py`
   replays every earlier migration on a scratch database, inserts legacy-shaped rows,
   and applies the new file as one transaction (the way Supabase does). It must pass —
   it is what caught the 2026-10-07 file failing only on a database *with* rows.
2. **Take a snapshot you can restore.** Supabase → Database → Backups: note the time of
   the latest backup (or trigger one / take a PITR point on a plan that has it). If the
   project has no backup on its plan, run `pg_dump` against `DATABASE_URL` from a
   machine with the Supabase CLI and keep the file until the migration has been
   verified. Write the backup time in the PR before merging.
3. **Merge; the migration applies** (`supabase db push`, as in *Deploy*).
4. **Verify the counts right away**, from the SQL editor:

   ```sql
   select count(*) from roster_nurse where nurse_id is null;   -- must be 0
   select count(*) from roster_cell  where nurse_id is null;   -- must be 0
   select department_id, name, rank, is_midwife
   from nurse where not active order by department_id, name;  -- the reconstructed departed nurses
   ```

   Then open a facility's oldest stored week: every row still shows, a departed nurse
   in the label-less band after the current ranks, a renamed nurse under her current
   name.
5. If anything is wrong, **restore the snapshot** (above) and roll the app back
   (*Roll back a bad release*); do not patch rows by hand.

## Common breakages

- **`ENV=production` boot failure naming a variable** → that secret is missing in Render. Set it.
- **Generate returns a 500 but the roster is saved on reload** → the gunicorn worker timeout
  collided with the solver. Fixed by `gunicorn.conf.py` (120s). Confirm the Start Command uses `-c gunicorn.conf.py`.
- **Login/confirmation/reset emails point at the wrong host** → set Supabase Auth **Site URL**
  to `https://off-on-duty.com` and add it to Redirect URLs.
- **Account deletion fails ("data removed but account couldn't be deleted")** → `SUPABASE_SERVICE_ROLE_KEY`
  is unset or wrong in Render. The data delete already ran; fix the key and the user can retry the account delete.
- **The redesign "isn't showing"** → almost always the PWA service worker serving a cached shell
  (hard-refresh / unregister SW) or a local checkout on an old branch — not a deploy problem.

## Local development

```bash
colima start && supabase start      # Postgres + GoTrue on 127.0.0.1
source venv/bin/activate
python -m web                        # http://127.0.0.1:5000
```

Run the checks before every commit:

```bash
black --check . && ruff check . && mypy engine/ app/ web/ && pytest -q
```

The full suite truncates the local DB per test — it will wipe any facility you seeded for a
manual preview. Run a manual session and the suite in separate windows/databases.
