# Developer Guide

Everything you need to understand this codebase and run it on your machine.

If you read one other file, make it [`docs/rule-index.md`](docs/rule-index.md) —
it maps every scheduling rule to the function that implements it.

---

## Contents

1. [What this is, in 60 seconds](#1-what-this-is-in-60-seconds)
2. [Architecture](#2-architecture)
3. [The engine](#3-the-engine)
4. [How the frontend talks to the backend](#4-how-the-frontend-talks-to-the-backend)
5. [Route reference](#5-route-reference)
6. [The database](#6-the-database)
7. [Running it locally](#7-running-it-locally)
8. [Testing](#8-testing)
9. [Configuration reference](#9-configuration-reference)
10. [Deployment](#10-deployment)
11. [How do I…](#11-how-do-i)
12. [Things that will surprise you](#12-things-that-will-surprise-you)

---

## 1. What this is, in 60 seconds

A nurse-in-charge at a Namibian MoHSS health facility draws her ward's staff
roster by hand every week, on a paper off-duty register. She has to hold in her
head: enough staff on every shift, at least one Registered Nurse present at all
times, the Labour Act's rest rules, everyone's requested days off and leave, and
rough fairness about weekends.

It goes wrong in a predictable way. Because each week is drawn in isolation,
nobody checks the join between the end of one week and the start of the next —
so a nurse quietly ends up working 8 or 9 days straight, which is illegal.

This app replaces that. It takes the team, this week's days off and leave, and
returns **either** a complete 7-day roster that provably breaks no hard rule,
**or** a plain-language statement of which day cannot be staffed and why.

That "either/or" is the whole product. The engine must never return a
wrong-but-plausible roster. A refusal is a feature — it tells the in-charge to
escalate (borrow staff, refer patients) instead of unknowingly signing off
something illegal.

**Scope today:** day shifts only, one facility/department unit per roster. Night
duty is v2 and deliberately not built.

---

## 2. Architecture

Four layers, and dependencies point **one way only**:

```
┌──────────────────────────────────────────────────────────┐
│  web/          Flask: pages, forms, auth, i18n, logging  │
│                Knows about HTTP. No SQL, no rules.       │
└───────────────────────────┬──────────────────────────────┘
                            │ imports
┌───────────────────────────▼──────────────────────────────┐
│  app/          Persistence + the "generate a week" verb   │
│                Knows about Postgres. No rules.            │
└───────────────────────────┬──────────────────────────────┘
                            │ imports
┌───────────────────────────▼──────────────────────────────┐
│  engine/       The scheduling rules + CP-SAT solver       │
│                Knows nothing about HTTP, DB, or accounts. │
└──────────────────────────────────────────────────────────┘
```

`app/cli.py` sits beside `web/` at the top layer — a second interface over the
same `app/` functions. Both read and write the same database.

**The rule is enforced, not just aspirational.** `engine/` imports neither `app`
nor `web`; `app/` does not import `web`. You can delete both upper layers and the
engine still generates rosters (`python -m examples.run_aranos` does exactly
that, with no database at all).

### Why engine-first

The valuable, hard, defensible part is the engine. Web interfaces are
well-trodden work. Keeping the rules in a module that knows nothing about Flask
means:

- the rules are testable in isolation, at speed, with no fixtures;
- a rule has exactly one implementation, so it cannot drift between the CLI and
  the web app;
- swapping the entire front end changes no scheduling behaviour.

### Module map

| Module | Responsibility |
|---|---|
| `engine/config.py` | `LegalLimits` — the statutory envelope (60h/week, 6 consecutive days, floor of 3). Fixed law, not settings. |
| `engine/model.py` | Data types: `Nurse`, `Rank`, `ShiftState`, `RosterInput`, `WeekHistory`, `RosterOutput`, `InfeasibleResult`. |
| `engine/pins.py` | Requests + leave → the (nurse, day) cells no shift may go on. |
| `engine/constraints.py` | Hard rules H1–H10, one function each. |
| `engine/objective.py` | Soft rules S3, S7–S17 as weighted penalty terms. |
| `engine/capacity.py` | Pre-solve arithmetic that refuses provably impossible weeks. |
| `engine/solver.py` | Builds the CP-SAT model, runs the two-phase solve, diagnoses refusals. |
| `engine/warnings.py` | Coverage summary + the warnings shown on a finished roster. |
| `engine/validation.py` | Rejects malformed input with one complete message. |
| `engine/render.py` | Plain-text roster output. |
| `app/store.py` | All SQL. Facilities, departments, teams, stored weeks. |
| `app/service.py` | `generate_week()` — closes the week seam, calls the engine, persists. |
| `app/cli.py` | The `python -m app` command line. |
| `web/__init__.py` | `create_app()` — the Flask factory, middleware chain, security headers. |
| `web/views.py` | Every page and endpoint. |
| `web/auth.py` | Supabase Auth (GoTrue) client + Flask session plumbing. |
| `web/db.py` | One Postgres connection per request, drawn from the app's pool onto Flask's `g`, scoped to the signed-in owner for RLS and unscoped on return. |
| `web/display.py` | `ShiftState` → cell colour and label. |
| `web/i18n.py` | English/Afrikaans catalog. No dependency. |
| `web/directory.py` | Namibia's Master Facility List, for the facility-name typeahead. |
| `web/logging_config.py` | JSON structured logging, audit/solve events, PII redaction. |
| `web/observability.py` | Request ids, friendly error pages, optional Sentry. |

---

## 3. The engine

### It is a constraint solver, not scheduling logic

Nothing in the codebase "decides" who works Tuesday. Instead:

1. `engine/solver.py` creates a boolean variable for every
   **(nurse, day, shift-state)** combination. `x_n3_d5_Am = 1` means "nurse 3
   works the morning of day 5."
2. Each **hard rule** becomes arithmetic those booleans must satisfy.
   `sum(RN booleans on this block) >= 1` *is* the Registered-Nurse rule.
3. Each **soft rule** becomes a penalty term added to a score.
4. Google OR-Tools CP-SAT searches for an assignment satisfying every hard
   constraint while driving the penalty score as low as it can.

So a hard rule is not checked after the fact — it is **impossible to violate by
construction**. That is where the correctness guarantee comes from.

### Vocabulary you need

| Term | Meaning |
|---|---|
| **block** | A half-day. The ward is open 07:00–19:00, so each day has a morning and an afternoon block. 7 days = **14 blocks**. Coverage is always counted per block. |
| **presence** | One body in one block. A `7-7` full day supplies 2; a half supplies 1. |
| **the seam** | The join between last week's Saturday and this week's Sunday. Where hand-drawn rosters go wrong. |
| **pin** | A (nurse, day) cell the engine may not put work on — a requested day off `D(r)` or a leave day. |
| **carry-over streak** | How many days in a row a nurse had already worked coming into the week. Protects the seam. |
| `SRN` / `RN` / `EN` | Senior Registered Nurse (fixed 4-7 office schedule, outside coverage counts) / Registered Nurse (satisfies the legal RN floor) / Enrolled Nurse (counts as staff, cannot run a shift alone). |

Days are indices, not dates: `Sun=0 … Sat=6`. That is why you see `schedule[0]`
for Sunday throughout.

### The two-phase solve

The rules H8 (rest days together) and H9 (no back-to-back full days) have
exemptions — they may bend, but **only when the week is otherwise impossible**.
"Only when forced" has to be *proven*, not merely made expensive: a weighted
penalty would let a search that ran out of time hand out a bend that a healthier
search would have avoided. That is not hypothetical — it happened in production
on 2026-07-04.

So the solve runs in tiers. Each proves its own minimum and locks it as a hard
bound before the next begins:

```
Phase A ─┬─ 1. RN-less blocks (H3)        ─┐ declared short-staffed
         ├─ 2. staff shortfall  (H4)       ─┘ facilities only
         ├─ 3. rest splits      (H8)        ┐ everyone
         └─ 4. RN back-to-back  (H9)        ┘
                    │  each minimum locked as a hard bound
                    ▼
Phase B ─── 5. minimise the full soft objective, warm-started from phase A
```

Safety outranks comfort; rest outranks heavy days. Whenever the search stops,
tiers 1–4 are already provably optimal — only the polish in phase B can decay.
For an **undeclared** facility (the default) tiers 1 and 2 do not exist at all:
no variables, no solve step.

Total wall clock is capped at 30 seconds (`_SOLVER_TIME_LIMIT_SECONDS`). The
tiers are a table (`_tiers_for`) run by one loop (`_lock_tiers`) against one
ledger (`_Budget`, decision 021): each tier takes its share of the limit but
never more than what is left after phase B's one-second floor, and phase B
takes the rest. So a declared facility's four tiers can no longer add up past
the limit, and an undeclared facility's two tiers get exactly the slices they
always did. The infeasibility diagnosis probes share a ledger of their own.

### The three possible outcomes

| Outcome | Type | Meaning |
|---|---|---|
| A roster | `RosterOutput` | Provably satisfies every hard rule. |
| A refusal | `InfeasibleResult` | This week cannot be staffed legally, with the reason and failing day. |
| A timeout | `SolverTimedOut` (raised) | Ran out of time **without** proving impossibility. Deliberately distinct from a refusal — the week may well be solvable, so we never tell a nurse it is impossible when we merely ran out of time. |

---

## 4. How the frontend talks to the backend

**There is no API, and no client-side framework.** This is a server-rendered
Flask app: the browser submits an HTML form, the server does the work and returns
a complete new page.

- 19 forms across the app, all `method="post"` except the two selection forms
  (saved weeks, team), which submit as GET.
- No `fetch`, no `XMLHttpRequest`, no JSON endpoints for the UI, no htmx, no
  React. The only `fetch()` in the codebase is inside the service worker,
  implementing its cache strategy.
- JavaScript is **progressive enhancement only**. Every page works with JS
  disabled. The largest script (`sheet.js`, the marking grid on the register)
  toggles cell state client-side, then serialises the marked cells into hidden
  `off` inputs on submit — but the same marks can arrive as ordinary form fields.

This is deliberate. The users are on cheap Android phones on weak facility data
connections. A page that renders server-side and posts a form degrades far better
than an SPA that must boot before showing anything.

Two endpoints do return JSON, neither of them for the UI: `/healthz` (a
deployment probe) and `/account/export` (a file download).

### The middleware chain

Every request passes through these, in order, before reaching a view:

```
request
   │
   ├─ 1. _canonical_host_redirect   301 www/onrender → the canonical host (GET/HEAD only)
   ├─ 2. _origin_and_csrf_guard     Origin check + double-submit CSRF token on writes
   ├─ 3. _require_login             redirect to /login unless the endpoint is public
   ├─ 4. _start_request             mint a request id, start the latency clock
   │
   ▼  view function  ──────────────────────────────────────────────────────────
   │
   ├─ 5. _log_request               one structured JSON line: method, path, status, ms
   └─ 6. _security_headers          CSRF cookie, HSTS, CSP, nosniff, frame options
   │
response
```

CSRF is the double-submit pattern: the form carries a token that is also set as
a cookie. An attacker can neither read the victim's cookie nor forge a matching
field, and it needs no server-side session store.

### What happens when a nurse presses "Generate"

```
POST /facility/Aranos/sheet/generate
  │
  ▼
web/views.py: sheet_generate() → _run_generate()
  │  parse the "off" grid into DayOffRequest + LeaveEntry pins
  ▼
app/service.py: generate_week()
  │  load the team from the database
  │  derive the week's history from the stored weeks → carry-over streaks,
  │     Saturday-full flags, Sunday history, weekend-off history (WeekHistory;
  │     the sheet re-derives the same object to show a stored week's warnings)
  ▼
engine/solver.py: solve_week()
  │  validate input → precheck arithmetic → build the CP-SAT model
  │  phase A (prove and lock the exemption minimums) → phase B (polish)
  ▼
  ├─ RosterOutput ──► persisted, then 302 redirect to the sheet on that week
  ├─ InfeasibleResult ─► the sheet re-renders with the honest refusal, nothing saved
  └─ SolverTimedOut ──► the sheet re-renders with "try again", nothing saved
```

`_run_generate()` is the one place the web layer calls the engine: every
outcome, the solve/refusal/timeout log lines and the audit line live there, and
`sheet_generate()` only maps its result onto the page.

Note the redirect on success (POST/redirect/GET): the sheet is the single render
path for a week, whether you just generated it or opened it a month later. A
refresh can never re-submit a generate.

**The generate request is synchronous and can take up to 30 seconds.** There is
no job queue. The page shows a full-screen progress overlay and disables the
submit button (one tick late, deliberately — a button disabled during form-data
construction gets dropped from the POST). This is why gunicorn's worker timeout
is raised to 120s.

---

## 5. Route reference

32 routed endpoints. Public ones need no session; everything else redirects to
`/login`.

### Public

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Landing page when logged out; your facilities when logged in |
| GET | `/healthz` | Readiness probe — returns `{"status": "ok"}` |
| GET | `/healthz/db` | Keep-alive probe — one real database read; `{"status": "ok"}`, or 503 `{"status": "unavailable"}` (decision 036) |
| GET/POST | `/login` | Email + password sign-in (checked at Supabase) |
| GET/POST | `/signup` | Create an account |
| GET | `/login/google` | Start Google OAuth (PKCE) |
| GET | `/auth/callback` | OAuth return leg — exchange code for a session |
| GET | `/language/<code>` | Switch EN/AF (cookie), return to referrer |
| GET | `/privacy`, `/terms` | Legal pages |
| GET | `/account/delete-info` | Public deletion info (Google Play requirement) |
| GET | `/sw.js`, `/manifest.webmanifest`, `/offline` | PWA shell |
| GET | `/robots.txt`, `/sitemap.xml` | Crawler directives |

### Signed in

Pages are addressed by **id**, never by name (decision 018): a roster unit by
its department id, a facility (the building) by its facility id.

```
/d/<department_id>/...    a roster unit — a clinic's one department, or one ward
/f/<facility_id>/...      the building — the departments landing, add a ward, delete
```

`_resolve_department_or_404()` is the one funnel behind every unit view: it
loads the department and its facility and 404s unless the facility belongs to
the signed-in owner. The name-keyed URLs of earlier releases (`/facility/<name>/…`)
still resolve, owner-scoped, as permanent redirects onto the register.

| Method | Path | Purpose |
|---|---|---|
| GET | `/f/<id>` | Departments landing (departmental), else a redirect to the register |
| GET/POST | `…/sheet` | **The register** — the one screen: team entry, adding nurses, marks, the generated week (`?week=` opens a stored one; redirects to the last-off page while a nurse to be planned is unanswered, decision 034) |
| GET/POST | `…/last-off` | **The last-off page** — one card per asked nurse, saved as dates; `?change=1` reopens it to change answers for never-rostered nurses (decisions 034, 035) |
| POST | `…/sheet/carry-over` | Redirect-only onto the last-off page; writes nothing (kept for old forms) |
| POST | `…/sheet/generate` | **The main job** — generate and persist a week, back onto the sheet |
| GET | `…/week/<week>` | 301 to the register on that week (old bookmarks and printed links) |
| GET | `/facility/<name>/…` | 301 onto the register or landing (the pre-018 URLs, one release) |
| GET | `…/team` | The team, grouped by rank (`?select=1` for bulk-remove mode) |
| GET/POST | `…/team/edit` | Add, rename, re-rank, flag or remove members, after a review step |
| GET/POST | `…/team/delete` | Bulk remove, after confirm |
| GET | `…/weeks` | Every saved week (`?select=1` for bulk-delete mode) |
| GET | `…/settings` | Standing facts (read-only) |
| POST | `…/settings/short-staffed` | Flip the short-staffed declaration |
| GET/POST | `…/week/<week>/delete`, `…/weeks/delete` | Delete week(s), after confirm; `redo=1` is "Redo this week", which lands back on that week (decision 031) |
| GET/POST | `/facility/new`, `/f/<id>/departments/new` | Create facility / department |
| GET/POST | `/f/<id>/delete`, `/d/<id>/delete` | Delete a facility / a ward, typed-name confirm |
| GET | `/account`, `/account/export` | Account home, data export (JSON) |
| GET/POST | `/account/delete` | Irreversible deletion, typed-email confirm |
| POST | `/logout` | Sign out |

Destructive actions are graded: deleting a **week** needs a confirm page (it is
regenerable in one tap); deleting a **facility** or an **account** additionally
requires typing its name or email back.

---

## 6. The database

Supabase Postgres, accessed with psycopg 3. Schema lives in
`supabase/migrations/` and is **owned by the migrations** — `store.connect()`
verifies that every table *and column* the store reads exists (`store._SCHEMA`,
declared once) and refuses a database a migration has not reached, naming what
is missing; it never creates schema itself. `create_app()` runs that check once
at boot, so a deploy whose migration was never pushed fails to start and Render
keeps the previous version serving (decision 023). A test that builds an app
around an unreachable address passes `verify_database=False`.

The web app does not open a connection per request. `create_app()` builds one
connection pool per process (`store.open_pool`, one connection kept, at most
four) and `web/db.py` checks a connection out on a request's first use and
returns it at teardown. The pool is built **closed** and opened on the first
request, never in the factory: Render preloads the app in the gunicorn master,
and a socket opened there would be inherited by every forked worker. At
teardown `web/db.py` runs `store.clear_scope` (`RESET ALL`) before returning
the connection, so the owner scope below never outlives its request
(decision 024). The CLI still opens one connection per command with
`store.connect`.

### Shape

```
auth.users (Supabase Auth)
     │ owner_id
     ▼
  facility            the building/organisation
     │   kind = 'combined'     → a clinic: one implicit department
     │   kind = 'departmental' → a hospital: several, rostered separately
     │   short_staffed         → the standing declaration (default false)
     ▼
  department          THE ROSTER UNIT: one team, one stream of weeks
     ├──────────────► nurse         name, rank, is_midwife, carry_over_streak, active
     └──────────────► roster        one generated week (unique per week_start)
                          ├───────► roster_nurse   nurse_id → nurse; weekly_hours, ending_streak
                          └───────► roster_cell    nurse_id → nurse; the grid: (nurse, day) → shift
```

Everything cascades on delete: removing a facility removes its departments,
their teams, and every stored week. (The `nurse_id` keys are deferred
`NO ACTION`, so the cascade goes through, but a stray delete of one nurse row
that a stored week references is refused.)

### The tables

| Table | Key | Notes |
|---|---|---|
| `facility` | `(owner_id, name)` unique | The building. Owns `short_staffed`. |
| `department` | `(facility_id, name)` unique | The roster unit. Everything else hangs off this. |
| `nurse` | `id`; `(department_id, name)` unique **among active rows** | The row is the identity — see below. `active` is false for a nurse who left. |
| `roster` | `(department_id, week_start)` unique | One row per generated week. |
| `roster_nurse` | `(roster_id, nurse_id)` | Per-nurse summary. `ending_streak` is what next week reads as `carry_over`. |
| `roster_cell` | `(roster_id, nurse_id, day_index)` | The grid. `shift` stores `ShiftState.value`. |

### Things worth knowing

**Nurse identity is the row, not the name** (decision 020). A stored week
references `nurse.id`; the name is read off the row when the week is loaded.
Consequences:

- *Renaming* a nurse (`store.rename_nurse()`, or the team editor) is one
  UPDATE; every week she appears in shows the new name at once. Her
  carry-over streak lives on the stored week by her id, so no rename can
  reset it.
- *Removing* a nurse **deactivates** her row when any stored week references
  it (`active = false`); only a never-rostered nurse is deleted. Past rosters
  are untouched — history the matron already signed is never rewritten.
  `StoredDepartment.members` lists every row, `.nurses` only the active team
  as engine `Nurse` objects — the engine never sees an inactive row.
- *A namesake* may be added after a nurse left (the unique index covers active
  rows only). She is a new row with no history: the service matches stored
  weeks to the current team by id (`StoredRoster.for_members`), and
  `names_ever_rostered` is id-based, so she is asked her carry-over like any
  newcomer. One guard follows: an active nurse may not be *renamed* to a
  departed colleague's name while the two share a stored week (that week would
  show two rows under one name).
- *Reconstructed rows.* Nurses removed before the 2026-10-07 migration had
  their rows deleted outright; the migration rebuilt them from the names their
  weeks still held, as inactive rows with `rank` and `is_midwife` **NULL**
  (unknown — the tool does not invent a rank). A check constraint keeps both
  NOT NULL on every active row.

**The legal envelope is not in the database.** No table stores the hours cap,
the rest rules, or the staffing floor. Those live in `engine/config.py` as
version-controlled code, specifically so no user and no row can weaken them.

**What is stored vs. derived.** Coverage summaries and warnings are **not**
persisted. They are recomputed from the stored grid every time a week is viewed
(`coverage_summary()` / `generate_warnings()`). This means a week saved before a
warning existed still gets it, and the display can never disagree with the grid.
The solve-quality note is different again — it describes the *run*, not the
roster, so it is shown once at generation and never stored.

### Row-Level Security

RLS is enabled on every table, with policies scoping rows to
`owner_id = auth.uid()` through the facility — and since fix 6 (decision 022)
it is enforced. The app connects as `app_user`, a role that cannot bypass RLS,
and **every connection is scoped to one owner**: `store.connect(dsn, owner=...)`
sets the `request.jwt.claims` setting that `auth.uid()` reads, the same channel
Supabase's own API fills from a user's token. `web/db.py` scopes each request's
pooled connection to `g.owner_id` and refuses to take one without an owner,
and unscopes it again before returning it (`tests/test_db_pool.py` proves two
owners served by one connection each see only their own rows); the CLI scopes
to `--owner`.

**Two layers, one boundary.** Application-level scoping stays the working
control and the only one that can answer with a friendly 404: every query that
could cross accounts goes through `web/views.py::_owner()`, the single
authorization funnel, and the id-keyed resolvers check the facility's owner
explicitly. If you add a store function that takes an `owner_id`, route it
through `_owner()` — do not trust a value from the client. RLS is the backstop
that now actually runs: a store function handed another owner's id returns
nothing (`KeyError`), a write for her is refused by the database
(`InsufficientPrivilege`), and an unscoped connection sees no rows at all — even
if a view forgot its check. `tests/test_rls.py` holds the proof.

What the app role may not do — write Supabase's `auth.users`, create
databases, truncate tables — goes through the stack's admin role
(`store.LOCAL_ADMIN_DSN`): `init-dev-owner` defaults to it, and the test suite
uses it for the truncation between tests and for its second account
(`ROSTER_TEST_ADMIN_DSN`). The app role's local password comes from
`supabase/seed.sql`; a stack started before that file existed needs
`supabase db reset`.

### Migrations

Forward-only, matching Supabase's model — there are no down files.

```bash
supabase migration new my_change     # creates a timestamped file
supabase db reset                    # local: rebuild from scratch, re-apply all
supabase db push --remote            # apply to the linked hosted project
```

---

## 7. Running it locally

### Prerequisites

- **Python 3.14** (pinned in `.python-version`)
- **Docker or colima** — the local Supabase stack runs in containers
- **Supabase CLI** — `brew install supabase/tap/supabase`

### First-time setup

```bash
git clone <repo> && cd nurse-roster

# 1. The virtual environment (already present in this repo; create if missing)
python3.14 -m venv venv
source venv/bin/activate

# 2. Dependencies
pip install -r requirements-dev.txt      # runtime + black/ruff/mypy/pytest

# 3. Start the database + auth service.
#    This brings up Postgres on 54322 and GoTrue (auth) on 54321,
#    and applies every migration in supabase/migrations/ automatically.
colima start          # or: open -a Docker
supabase start

# 4. Create the local dev owner the CLI acts as
python -m app init-dev-owner
```

You do **not** need to configure anything. Every setting has a safe local
default pointing at the local stack. For local overrides, copy `.env.example` to
`.env` — both `python -m web` and `python -m app` load it automatically.

### Run the web app

```bash
python -m web
# → http://127.0.0.1:5000
```

Sign up on the sign-up page — locally, email confirmation is off, so you land
straight in.

### Run the CLI

```bash
python -m app add-facility "Aranos HC"
python -m app add-nurse "Aranos HC" "J.P. Fillipus" --rank RN
python -m app add-nurse "Aranos HC" "C.C. Saul"     --rank EN
python -m app team "Aranos HC"
python -m app generate "Aranos HC" --week 2026-05-31
python -m app show "Aranos HC" --week 2026-05-31
```

Exit codes: `0` success · `1` week cannot be staffed legally (a real answer) ·
`2` usage/data error · `3` solver timed out, retry · `4` internal error.

### Run the engine alone — no database at all

```bash
python -m examples.run_aranos
```

This solves a real transcribed Aranos week and prints the roster. It is the
fastest way to confirm the core works, and it touches neither Postgres nor Flask.

### On a phone

```bash
WEB_HOST=0.0.0.0 python -m web
# prints the LAN address to open on the phone
```

The app is an installable PWA — *Add to Home Screen* on iOS, *Install app* on
Android.

---

## 8. Testing

```bash
pytest                                   # everything
pytest tests/test_h10.py                 # one file
pytest -k "rn_floor"                     # by name
pytest -m "not real_solver" tests/test_service.py   # skip the real searches
pytest --cov=engine --cov-report=term-missing
```

**The engine tests take minutes, not seconds.** Everything under `engine/` is
tested against real CP-SAT solves rather than a mock of the solver — mocking
the solver would test the mock. Budget for it, and run a targeted file while
iterating.

**The layers above the engine do not solve.** `generate_week` takes the solver
as a parameter, and the web and service tests pass a double from
`tests/fakes.py`: the seeded fixture week replays the real engine's recorded
answer (`tests/fixtures/seeded_week.json`), any other input gets a
deterministic standard-week template, and the refusal and timeout paths have
factories. Every double still runs the engine's own validation and capacity
precheck, so refusal pages are tested against the real messages. The few
tests that must search for real carry the `real_solver` marker. To refresh
the recording after an engine change that alters the seed's answer, run
`python scripts/record_seeded_week.py` and review the diff (decision 016).

**Some tests need the local Supabase stack running.** Anything under
`test_store`, `test_service`, `test_web`, `test_auth` talks to real Postgres, and
`test_auth` exercises the real GoTrue service. Every such test is marked `db`
automatically from the fixtures it uses, so `pytest -m "not db"` runs everything
that needs nothing but the venv and `pytest -m db` runs the rest. If the
database is unreachable the suite exits early with a message telling you to run
`supabase start`.

Each test gets a clean database: the `dsn` fixture truncates the app tables and
restarts identity sequences, keeping only the dev owner.

Point the suite at a different database with `ROSTER_TEST_DSN`.

### What the suite is protecting

| Concern | Where |
|---|---|
| Each hard rule rejects a violating roster | `test_hard_constraints`, `test_h8_h9`, `test_h10` |
| Exemptions fire only when forced | `test_forced_pairs`, `test_short_staffed` |
| An impossible week returns a reason, never a broken roster | `test_infeasibility` |
| The real Aranos week stays legal | `test_golden_aranos` |
| Quality does not decay when the solver is starved | `test_two_phase` |
| The week seam carries across stored weeks | `test_service` |
| Source comments cite decisions, never dates (decision 025) | `test_code_hygiene` |

### Before every commit

```bash
black . && ruff check . && mypy engine/ app/ web/ && pytest
```

All four must pass. `mypy` runs in **strict** mode; type hints are used
throughout and are not optional.

> **Note on CI:** lint, type-check, the dependency audit and the database-backed
> tests (`-m db`) run on every push; the engine tests (`-m "not db"`, real
> solves) run on pull requests, in parallel (decision 017). A cancelled run is
> not a green one: merge only on a completed, passing run.

---

## 9. Configuration reference

Everything comes from environment variables, with local-stack defaults so a
fresh checkout runs with no setup.

| Variable | Default | Purpose |
|---|---|---|
| `ENV` | `development` | Set to `production` to enable the boot guard and secure cookies |
| `DATABASE_URL` | local stack as `app_user` (`app_user:app_user@127.0.0.1:54322/postgres`) | Postgres connection, always as the app role (decision 022) |
| `SECRET_KEY` | a known dev value | Signs the session cookie |
| `SUPABASE_URL` | `http://127.0.0.1:54321` | Auth service base URL |
| `SUPABASE_ANON_KEY` | local demo key | Public key for sign-in/sign-up |
| `SUPABASE_SERVICE_ROLE_KEY` | local demo key | **Elevated.** Account deletion only |
| `CANONICAL_HOST` | unset | e.g. `off-on-duty.com` — 301s www/platform hosts to it |
| `SOLVER_WORKERS` | unset (library default) | Cap CP-SAT's parallel workers |
| `SENTRY_DSN` | unset | Enables Sentry. Completely inert when unset |
| `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `5000` | Dev server binding |
| `WEB_CONCURRENCY` | `2` | Gunicorn workers |
| `PORT` | `8000` | Gunicorn bind port (Render injects this) |
| `ROSTER_TEST_DSN` | local stack as `app_user` | Database the test suite uses, as the app role |
| `ROSTER_TEST_ADMIN_DSN` | local stack as `postgres` | The suite's admin role: truncation between tests, `auth.users` rows |

**With `ENV=production`, the app refuses to boot** unless `SECRET_KEY`,
`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and
`SUPABASE_SERVICE_ROLE_KEY` are all explicitly set. A deploy can never silently
run on the publicly-known demo keys.

**Set `SOLVER_WORKERS` in production.** On a ~1-CPU host, CP-SAT's many-worker
default thrashes the core and search quality visibly decays — measured on
2026-07-16 at ≥29% worse than a healthy search, costing real fairness (repeated
Sunday full shifts, dropped weekends off). A small cap (2) fixes it.

---

## 10. Deployment

Production runs on **Render** against the **hosted Supabase** project, entirely
separate from local development.

| Setting | Value |
|---|---|
| Build | `pip install -r requirements.txt` |
| Start | `gunicorn -c gunicorn.conf.py "web:create_app()"` |
| Python | pinned by `.python-version` |
| Schema | `supabase db push --remote` (project is linked) |

`gunicorn.conf.py` raises the worker timeout to **120s**. This matters: the
default is 30s, the solver alone is allowed 30s, and adding the database
round-trip means a legitimate generate can overrun — gunicorn would then SIGKILL
the worker mid-request and the nurse would see a 500 for a roster that had
already been saved.

Supabase Auth's **Site URL and Redirect URLs must include the production host**,
or confirmation and OAuth emails point at the wrong place.

Render auto-deploys on every push to `main`; roll back from the service's
**Events** tab.

### Observability

- **Logs** — one JSON object per line to stdout (Render captures it). Events:
  `request`, `audit`, `solve`, `infeasible`, `solve_timeout`.
- **Never logged:** nurse names, emails, tokens, cookies, query strings. The
  formatter uses an allow-list, so a field nobody vetted is dropped by default.
  One route carries a nurse's name in the URL and is explicitly redacted.
- **Sentry** — opt-in via `SENTRY_DSN`. Exceptions are sent by an explicit
  `capture_exception` call, *not* by the Flask integration: Flask does not emit
  `got_request_exception` when a catch-all error handler is registered, and this
  app registers one so a nurse never sees a stack trace. See
  [`docs/decisions/002`](docs/decisions/002-error-reporting-and-logging.md).
- **Request ids** — one short id joins the error page's "Reference:", the JSON
  log line, and the Sentry event.

---

## 11. How do I…

**…change a scheduling rule?**
Don't, without checking the spec. `docs/nurse-roster-engine-v1-spec_2.md` is
authoritative and the code follows it, not the reverse. If a rule genuinely needs
to change, the spec changes first. Then:
`docs/rule-index.md` → the function → its test.

**…add a soft preference?**
Write `_sNN_your_rule()` in `engine/objective.py` returning penalty terms, add a
weight constant near the others (respecting the priority ordering documented at
the top of the file), and call it from `arrangement_terms()`. Add a test that
proves it changes the outcome it is supposed to.

**…add a page?**
Add a handler in `web/views.py` and a template. Load data via `app.store` — never
write SQL in a view. Address it by id (`/d/<int:department_id>/…` or
`/f/<int:facility_id>/…`, decision 018) and resolve through
`_resolve_department_or_404()` or `_load_facility_or_404()` so ownership is
enforced for you; a test fails the build if a route takes a name. If it mutates,
call `_audit()`.

**…add a database column?**
`supabase migration new <name>`, write the SQL, `supabase db reset` to test
locally, then add the read/write in `app/store.py`. Nothing outside
`app/store.py` writes SQL.

**…add a user-facing string?**
`web/i18n.py` — add the key with **both** English and Afrikaans. A test asserts
every catalog entry has all supported languages, so a missing translation fails
the build rather than shipping.

**…debug a week that refuses to generate?**
`InfeasibleResult.failing_constraint` names the rule and `failing_day` the date.
`solver._diagnose_infeasibility()` works in three layers, sharpest first: a
per-day scan, then a per-nurse probe that isolates one nurse's colliding rules,
then an honest generic fallback. Reproduce it without the web layer by building a
`RosterInput` and calling `solve_week()` directly.

**…see what the engine did?**
`render_roster(result)` prints the grid, hours, coverage and warnings as text —
the same information the web grid shows.

---

## 12. Things that will surprise you

**A refusal is a success.** `InfeasibleResult` is not an error path. Do not
"handle" it by falling back to a partial roster — returning a
wrong-but-plausible roster is the one failure this product cannot have.

**A timeout is not a refusal.** `SolverTimedOut` means we ran out of time
*without proving anything*. Never render it as "this week is impossible."

**Coverage numbers are not configurable.** There is no coverage-target setting
anywhere, and the staffing floor is fixed law in `engine/config.py`. If you find
a `coverage_target` column, it is dead (see §6).

**Weeks must be generated in order.** Each week reads the previous week's ending
streaks. Generating across a gap raises `CarryOverGapError` rather than trusting
a stale streak — which would re-open the >6-consecutive-days bug the product
exists to close. The web layer catches it and points the form at the first
contiguous week.

**`black`, `ruff`, and strict `mypy` are enforced, not suggested.**

**Every production function has a docstring.** 316 of 316, verified
mechanically. Tests are documented selectively — fixtures, helpers, and
regression guards, but not tests whose names already say everything. That is a
deliberate convention, recorded in
[`docs/decisions/003`](docs/decisions/003-documentation-conventions.md); please
follow it rather than "fixing" it.

**Decisions are written down.** `docs/decisions/` holds one short numbered file
per decision, with the reasoning and the alternatives that were rejected. If you
make a decision that would be expensive to reverse or is invisible in the code,
add one.

---

## Where to read next

| If you want to… | Read |
|---|---|
| Understand the product and its users | [`docs/nurse-roster-project-brief.md`](docs/nurse-roster-project-brief.md) |
| Know exactly what a rule requires | [`docs/nurse-roster-engine-v1-spec_2.md`](docs/nurse-roster-engine-v1-spec_2.md) |
| Find the code for a rule | [`docs/rule-index.md`](docs/rule-index.md) |
| Know why something is the way it is | [`docs/decisions/`](docs/decisions/) |
| Know what is next | [`docs/build-plan.md`](docs/build-plan.md) |
| Know how it was built, and in what order | [`docs/history/build-log.md`](docs/history/build-log.md) |
| Know the quality bar | [`docs/production-quality-checklist.md`](docs/production-quality-checklist.md) |
| Handle an incident | [`docs/runbook.md`](docs/runbook.md) |
