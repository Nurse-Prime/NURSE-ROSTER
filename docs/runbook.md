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
| `DATABASE_URL` | yes | Supabase Postgres, **session pooler** (port 5432), **as the app role**: `postgresql://app_user.<project ref>:<password>@aws-1-<region>.pooler.supabase.com:5432/postgres`. Never the `postgres` role — it bypasses Row-Level Security (decision 022; set-up below). |
| `SUPABASE_URL` | yes | GoTrue base URL |
| `SUPABASE_ANON_KEY` | yes | Public client key |
| `SUPABASE_SERVICE_ROLE_KEY` | **yes (new)** | Admin key for in-app account deletion. Supabase → Settings → API → `service_role`. Secret; server-side only. |
| `CANONICAL_HOST` | yes | `off-on-duty.com` — single-host canonicalisation |
| `SOLVER_WORKERS` | yes (e.g. `2`) | Caps CP-SAT's parallel search workers. Left unset on a ~1-CPU host, the library default thrashes the core and roster quality visibly decays (measured 2026-07-16). Not enforced at boot — a missing value degrades silently, so check it when recreating the service. |
| `SENTRY_DSN` | optional (new) | If set, enables Sentry error tracking. Inert when unset. |
| `RENDER_GIT_COMMIT` | set by Render | The running commit, recorded as the Sentry `release` so an alert names the deploy that broke. Nothing to configure — Render injects it. |

Secrets live **only** in Render's secret store, never in the repo (`.env.example` documents each).

## The app's database role (one-time; decision 022)

The app connects as `app_user`, a role that cannot bypass Row-Level Security and gets its
table access by membership of `authenticated`. The migration
`20261008120000_app_user_role.sql` creates the role **without a password**; the password is
set once, by hand, and never committed:

1. Generate it on your Mac: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Supabase → SQL Editor: `alter role app_user with password '<generated>';`
3. Prove RLS bites before switching. From the Mac, with the new URL (the current one with
   `app_user` in place of `postgres` in the username, same project ref, and the new password):

   ```bash
   ./venv/bin/python -c "import psycopg; c = psycopg.connect('<new url>'); print(c.execute('select current_user, (select count(*) from facility)').fetchone())"
   ```

   It must print `app_user` and `0` even though facilities exist — an unscoped connection
   sees nothing. Anything else: stop, the role is not set up as the migration intends.
4. Render → Environment → `DATABASE_URL` = the new URL. Render redeploys on its own.
5. Log in and open a facility.

Rollback is the previous `DATABASE_URL`: the `postgres` role still works with this code.
Rotating the password is steps 2 and 4 again.

## Deploy

Auto-deploy on push to `main`: Render builds the moment `main` changes, so anything the new
code needs in the database must already be there. To ship:

1. CI must be green on the PR — lint, application tests, engine tests. Never merge with a
   cancelled run.
2. **If the change includes a new DB migration** in `supabase/migrations/`, push it to the
   hosted database **from the PR branch, before merging**:

   ```bash
   git checkout <the PR branch> && git pull
   supabase db push --remote --dry-run     # must list exactly the new file(s), nothing else
   supabase db push --remote
   ```

   The CLI on your Mac is linked to the project and logged in. Since CLI 3.x a plain
   `supabase db push` targets the *local* stack; `--remote` is what reaches production (its
   output names the target: `project nurse-roster … production`). The free plan has no GitHub
   integration, so this push is the only way a migration reaches production. Merging first
   deploys code against the old schema: on 2026-10-07 the nurse-identity migration was merged
   without this push and every signed-in page failed until it was pushed the next day. A
   migration that *drops* something the running code still reads costs a short outage either
   way — push, then merge straight away.
   Gotcha: changing the Render **Start Command** redeploys *current* `main` immediately —
   merge the code first, then touch settings.
3. Merge the PR. Watch Render → Events for a green deploy. Free tier cold-starts (~50s) after
   inactivity — expected, not a bug.

If `supabase db push` refuses with **"Remote migration versions not found in local migrations
directory"**, the hosted history table names a version the repo does not have — a file that
was renamed after it was pushed. Repair the bookkeeping, never the schema:
`supabase migration repair --status reverted <remote version>` for the orphan entry,
`supabase migration repair --status applied <local version>` for the file in git that made the
same change (check with the SQL editor that its columns exist first), then
`supabase db push --dry-run` must list only what is genuinely new. Done once, 2026-10-08, for
the short-staffed migration.

## Roll back a bad release

Render → the service → **Events** → find the last good deploy → **Rollback** (or Redeploy).
A roll back does not revert a migration — if a release included a destructive migration,
restore from a database backup (below) instead.

## Restore a database backup (§6 — an untested backup is not a backup)

1. Confirm backups are **on**: Supabase → Database → **Backups** (managed daily / PITR
   depending on plan). Encryption at rest is on by default — confirm it.
   **On the free plan (decision 036) Supabase makes no automatic backups:** until the
   upgrade, a backup exists only if someone exports one.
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
   the latest backup (or trigger one / take a PITR point on a plan that has it). On the
   free plan, dump from the Mac (Colima running) and keep the files **outside the repo**
   until the migration has been verified:

   ```bash
   supabase db dump --data-only -f ~/Desktop/nurse-roster-<date>-data.sql
   supabase db dump -f ~/Desktop/nurse-roster-<date>-schema.sql
   ```

   Write the backup time in the PR before merging.
3. **Push the migration from the PR branch, then merge** (*Deploy*, step 2). Render deploys
   the code the moment `main` changes, so the schema must be there first.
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

- **Sign-in says "Could not reach the sign-in service", or every deploy fails at boot with
  `tenant/user … not found`** → the free-plan database is paused (2026-12-01).
  `dig <project-ref>.supabase.co` answers NXDOMAIN. Supabase → the project → **Resume
  project**, then Render → **Manual Deploy**. The keep-alive (decision 036) exists to prevent
  this; if it happened anyway, check the Actions tab for failed "Database keep-alive" runs.

- **`supabase` prints nothing and exits 137** (even `supabase --version`) → macOS is killing a
  binary whose code signature broke. `brew reinstall supabase`.
- **`ENV=production` boot failure naming a variable** → that secret is missing in Render. Set it.
- **A deploy fails to start with `this database is missing <table.column> …`** → the code is
  ahead of the schema: a migration was merged but never pushed. From `main`:
  `supabase db push --remote` (*Deploy*, step 2), then redeploy. Render keeps the previous version
  serving meanwhile (decision 023). Before that check existed this showed instead as
  "something went wrong" on every signed-in page while public pages stayed fine — 2026-10-07.
- **Signed-in pages list no facilities, or a write fails with "violates row-level security
  policy"** → the request's connection is not scoped to its owner. Every connection must go
  through `store.connect(dsn, owner=...)` — the web layer does this in `web/db.py` (decision
  022). An unscoped connection sees nothing by design.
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
