# Nurse Roster Generator

An engine that automatically generates a fair, legally-compliant weekly day-shift roster for a nurse-in-charge at a Namibian MoHSS health facility. It takes a nurse pool, requested days off, and approved leave as inputs, and returns either a complete 7-day roster that provably satisfies every hard rule, or a clear statement of which day is impossible and why.

**Status:** v1 engine complete (all seven T0 gates met), plus an application layer (A1–A4) that persists facilities and rosters to **Supabase Postgres** (productization P1–P2) and drives the engine from a command line — so each week automatically inherits the previous week's consecutive-day streaks. A mobile-first **web interface** (build-plan W1–W4) now does the whole job in a phone browser — build a team, generate a week (marking who is off), and read the colour-coded grid — and is an installable PWA you can add to a phone home screen. We are mid-productization (P0–P6): the database is Postgres with per-owner Row-Level Security, and the web app now requires a **Supabase Auth** sign-in — every nurse-in-charge has her own account and sees only her own facilities. Secrets via env vars (P4) and hosting (P5) come next. Payments remain deferred. See [docs/build-plan.md](docs/build-plan.md).

---

## Source-of-truth documents

| Document | What it covers |
|---|---|
| [docs/nurse-roster-project-brief.md](docs/nurse-roster-project-brief.md) | What the product is, who it's for, why |
| [docs/nurse-roster-engine-v1-spec_2.md](docs/nurse-roster-engine-v1-spec_2.md) | The exact scheduling rules the engine must enforce |
| [docs/production-quality-checklist.md](docs/production-quality-checklist.md) | The tiered quality bar (T0–T3) |
| [docs/rule-index.md](docs/rule-index.md) | **Start here to read the code.** Every rule H1–H10 / S3–S17 mapped to the function that implements it, plus the vocabulary and the two-phase solve |
| [docs/decisions/](docs/decisions/) | Why things are the way they are — one short file per decision |

---

## Prerequisites

- Python 3.14 (comes with the repo's `./venv`)
- Google OR-Tools 9.15 — already installed in `./venv`
- Flask 3.1 — the web interface; already installed in `./venv`
- psycopg 3 — the Postgres driver; already installed in `./venv`
- **A running local Supabase stack** for the database (used by the app, the CLI, and the test suite)

You do **not** need to create a new environment or install anything globally.

---

## Setup

```bash
# 1. Activate the virtual environment
source venv/bin/activate

# 2. (First time, or after pulling new changes) install / sync dev dependencies
pip install -r requirements-dev.txt

# 3. Start the local database (Supabase local stack; needs colima/Docker)
colima start
supabase start          # first run also applies supabase/migrations/

# 4. (First time only) create the local dev owner all data belongs to until
#    real logins land (P3)
python -m app init-dev-owner
```

---

## Daily commands

All commands assume the venv is active (`source venv/bin/activate`) **or** you prefix them with `./venv/bin/`.

```bash
# Format code (black rewrites files in place)
black .

# Lint (ruff checks style + import order; --fix applies safe auto-fixes)
ruff check .
ruff check . --fix

# Type-check the engine, application, and web layers
mypy engine/ app/ web/

# Run all tests
pytest

# Run tests with a coverage report
pytest --cov=engine --cov-report=term-missing
```

All four must pass clean before every commit.

---

## Project structure

```
nurse-roster/
├── engine/          # Standalone scheduling module — no UI, no DB, no payments
│   ├── __init__.py  # Public API: solve_week, render_roster, data types
│   ├── config.py    # LegalLimits: the statutory envelope (60h, 6 days, floor of 3)
│   ├── model.py     # Data types + NUM_DAYS: Nurse, ShiftState, RosterInput/Output
│   ├── pins.py      # One source of truth: requests + leave → pinned cells (H2)
│   ├── constraints.py  # Hard constraints H1–H10 (one function each)
│   ├── capacity.py     # Pre-solve refusal arithmetic + read-only team facts
│   ├── objective.py    # Soft constraints S3, S7–S17 + penalty weights
│   ├── validation.py   # Input validation: reject malformed weeks up front
│   ├── solver.py       # Orchestrator: two-phase CP-SAT solve + refusal diagnosis
│   ├── warnings.py     # Coverage summary + the warnings on a finished roster
│   └── render.py       # Plain-text roster renderer (presentation only)
├── app/             # Application layer — imports engine, never the reverse
│   ├── store.py     # Postgres persistence: facilities, teams, generated rosters
│   ├── service.py   # generate_week(): closes the week seam, then persists
│   ├── cli.py       # `python -m app` command-line interface
│   └── __main__.py  # Entry point for `python -m app`
├── web/             # Web interface — imports app, never the reverse
│   ├── __init__.py  # create_app(): the Flask app factory + login wall
│   ├── views.py     # Every page and endpoint (browse, generate, team, account)
│   ├── auth.py      # Supabase Auth (GoTrue) client + Flask session plumbing
│   ├── display.py   # One source of truth: ShiftState → cell colour/icon/label
│   ├── i18n.py      # English/Afrikaans catalog (no dependency)
│   ├── directory.py # Namibia's Master Facility List, for the name typeahead
│   ├── logging_config.py  # JSON structured logging + audit/solve events
│   ├── observability.py   # Request ids, friendly error pages, optional Sentry
│   ├── db.py        # Per-request Postgres connection (Flask g)
│   ├── templates/   # Jinja templates
│   └── static/      # Mobile-first stylesheet, icons, service worker (PWA)
├── samples/         # Real-facility input transcriptions
│   └── aranos.py    # aranos_input() — confirmed Aranos week (build-plan M8)
├── examples/
│   └── run_aranos.py  # `python -m examples.run_aranos` → solve + print a roster
├── scripts/
│   └── build_facility_directory.py  # Regenerate the bundled facility directory
├── supabase/        # Database schema: SQL migrations + local-stack config
├── tests/           # 539 tests: engine, persistence, service, CLI, web, auth
├── docs/            # Source-of-truth documents, rule-index.md, build-plan.md
├── pyproject.toml   # Tool config (black, ruff, mypy)
├── requirements.txt         # Runtime: ortools, flask, psycopg
└── requirements-dev.txt     # Dev: black, ruff, mypy, pytest, pytest-cov
```

**Reading order for a newcomer.** Start with [docs/rule-index.md](docs/rule-index.md)
for the vocabulary and where each rule lives, then `engine/model.py` (the shapes),
`engine/constraints.py` (the hard rules), and `engine/solver.py` (how a week is
actually solved). The dependency direction is strict and one-way:
`web/` → `app/` → `engine/`. The engine knows nothing about Flask, Postgres, or
accounts — you could delete both layers above it and it would still generate rosters.

---

## Using the tool (command line)

The application layer stores your facility and its rosters in Postgres
(default: the local Supabase stack; override with `--db URL` or `DATABASE_URL`)
and generates weeks from the command line. Set up the team once, then generate a week at a time — each week
automatically inherits the previous week's consecutive-day streaks.

```bash
# 1. Create a facility. There is nothing to configure: the staffing floor, the
#    hours cap, and the max consecutive days are all fixed law supplied by the
#    engine, not per-facility settings.
python -m app add-facility "Aranos HC"

# 2. Add the team (one SRN, the RNs, the ENs)
python -m app add-nurse "Aranos HC" "A.M. Uukongo" --rank SRN
python -m app add-nurse "Aranos HC" "J.P. Fillipus" --rank RN
python -m app add-nurse "Aranos HC" "C.C. Saul"     --rank EN
#   ... add the rest of the team ...

# Inspect what you've set up
python -m app list-facilities
python -m app team "Aranos HC"

# Keep the team current: fix a mistyped rank, rename, or remove someone who has left.
python -m app update-nurse "Aranos HC" "C.C. Saul" --rank RN
# Rename migrates the name across stored rosters, so the carry-over streak is kept.
python -m app rename-nurse "Aranos HC" "C.C. Saul" "C.C. Shaanika"
python -m app remove-nurse "Aranos HC" "C.C. Saul"

# 3. Generate a week (must start on a Sunday). Optional: pinned days off and leave.
python -m app generate "Aranos HC" --week 2026-05-31 \
    --off "C.C. Saul:2026-05-31" \
    --leave "A. Martin:2026-06-01:2026-06-05:annual"

# 4. Reprint a saved week any time
python -m app show "Aranos HC" --week 2026-05-31
```

`generate` prints the roster (or a plain-language "this week cannot be staffed
legally, and here is why") and saves a legal result.

Exit codes — a refused week is a *valid answer*, so it is kept distinct from an
error a script should retry or a bug:

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | The week cannot be staffed legally (a real answer, no roster produced) |
| `2` | Usage or data error the user can fix |
| `3` | The solver ran out of time — the week may still be solvable, so retry |
| `4` | Unexpected internal or database error |

A nurse never sees a Python traceback: every path above prints a plain sentence.

---

## Viewing and using rosters in a browser (web interface)

The web interface is a mobile-first view of the same data the CLI uses, rendered
as a colour-coded roster grid a nurse can read at a glance. From a phone browser
you can now do the whole job with no terminal (build-plan W1–W3): browse
facilities, build a team (add / edit / remove / rename nurses), generate a week
(marking who is off), and open any saved week as the grid. A language toggle in
the top bar switches the interface between **English and Afrikaans** (the
Afrikaans is a first-draft translation pending review); more languages are one
catalog column in `web/i18n.py`.

```bash
# Serves the same database the CLI uses (override via DATABASE_URL).
python -m web
# then open http://127.0.0.1:5000 in a browser
```

**Signing in (P3).** The web app requires a login: create an account on the
sign-up page (email + password, handled entirely by Supabase Auth — the app
never stores passwords). Each account sees only its own facilities. Locally the
auth service is part of `supabase start`. The CLI is a dev/admin tool and acts
as the fixed dev owner; pass `--owner UUID` to act as a real account (e.g. to
seed data for a user).

**Configuration (P4).** Every setting comes from environment variables with
safe local-stack defaults, so a fresh checkout runs with no setup. For local
overrides copy `.env.example` to `.env` (gitignored; `python -m web` /
`python -m app` load it automatically). Production sets `ENV=production` plus
`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`
and `SECRET_KEY` in the host's secret store — with `ENV=production` the app
refuses to boot unless all of them are explicitly set, so a deploy can never
silently run on dev defaults.

### Using it on a phone (build-plan W4)

The app is an installable PWA: open it in the phone's browser, then **Add to Home
Screen** to get an app icon that launches full-screen.

**On the same Wi-Fi (a supervised demo).** Bind the dev server to all interfaces
and open the address it prints on the phone:

```bash
WEB_HOST=0.0.0.0 python -m web
# prints, e.g.:  On a phone on the same Wi-Fi, open:  http://192.168.1.20:5000
```

- iPhone (Safari): Share → **Add to Home Screen**.
- Android (Chrome): ⋮ menu → **Install app** / **Add to Home screen**.

**Remotely (no shared Wi-Fi).** Put a temporary public URL in front of the local
server with a tunnel — for example, in a second terminal while the server runs:

```bash
cloudflared tunnel --url http://localhost:5000      # or:  ngrok http 5000
```

(Install the tunnel tool yourself — it is not a project dependency.)

> This is a single-process **development** server for putting the app in a real
> nurse's hands, not production hosting. The interactive debugger is disabled
> whenever the server is exposed (`WEB_HOST` is not loopback). Real hosting,
> accounts, and payments stay deferred (v1 guardrails).

---

## Deploying (P5)

Production runs on **Render** (Web Service) against the **hosted Supabase**
project — completely separate from local dev (which uses the local stack).

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `gunicorn -c gunicorn.conf.py "web:create_app()"` (binds
  Render's `PORT`; sets a 120s worker timeout so a legitimate ~30s solve is never
  killed mid-request — see `gunicorn.conf.py`)
- **Python version:** pinned by `.python-version`
- **Environment variables** (Render → service → Environment): `ENV=production`,
  `SECRET_KEY`, `DATABASE_URL` (the **Session pooler** URI — the direct
  connection is IPv6-only), `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
  `SUPABASE_SERVICE_ROLE_KEY`. With `ENV=production` the app refuses to boot
  unless all are set. Also set `SOLVER_WORKERS` (e.g. `2`) — not enforced at
  boot, but without it solve quality decays on a small host; see
  `docs/runbook.md` for the full table.
- **Custom domain:** `off-on-duty.com` (Namecheap DNS → Render). The apex is an
  `A` record to Render's IP; `www` is a `CNAME` to the service. Setting
  `CANONICAL_HOST=off-on-duty.com` makes the app 301-redirect `www` to the apex;
  the `*.onrender.com` URL is left serving (Render's health check uses it) with
  a `noindex` header, so search engines still index one address.
- **Schema:** applied to the hosted project with `supabase db push` (the
  project is linked; migrations live in `supabase/migrations/`).
- **Supabase Auth:** Site URL + Redirect URLs must include
  `https://off-on-duty.com` (Dashboard → Authentication → URL Configuration) or
  confirmation/reset emails point at the wrong host.
- Auto-deploy: Render redeploys on every push to `main`; a bad release rolls
  back from the service's **Events** tab (previous deploys are one click).

---

## Running the engine directly (no database)

Run the bundled sample (a confirmed transcription of a real Aranos week) and print the roster:

```bash
python -m examples.run_aranos
```

Or call the engine directly:

```python
from engine import render_roster, solve_week
from samples.aranos import aranos_input

result = solve_week(aranos_input())   # RosterOutput or InfeasibleResult
print(render_roster(result))
```

See `docs/nurse-roster-engine-v1-spec_2.md` for the full input/output specification.
