# Build log — how the project was built

**Moved from `docs/build-plan.md` on 2026-10-10 (fix 8 of the architecture-fixes
plan).** This is the record of what was built and in what order: the engine
milestones M1–M11, the application layer A1–A4, the groundwork B1–B3, the web
interface W1–W4, the review-and-hardening pass, and the productization stages
P0–P6. Nothing below is current planning; `docs/build-plan.md` holds only what
is next. The text is kept exactly as it was written, dated notes and all, so
the decisions it records stay readable in their own time.

---

# Build Continuation Plan — M5 onwards

## Context

The engine was built through milestones **M1–M4**, but the plan that guided them was never
written to disk — the only trace was the `M1`–`M4` labels in the git log. This document
recovers and continues that plan so future sessions have a single, durable roadmap.

**Current state (verified on 2026-06-02):** M1–M4 are complete and green —
**24 tests pass**, and **black / ruff / mypy --strict** are all clean (Python 3.14.5 in `./venv`).

We are still inside the **T0** tier of `docs/production-quality-checklist.md` ("true from the
first commit") and working toward the **v1 definition of done**: *feed the engine the real
Aranos week and get a roster a nurse-in-charge would actually approve.* Four things stand
between us and that bar, and M5–M8 close them in dependency order.

**✅ Update (2026-06-02): M5–M8 are complete — every T0 gate is met and the v1 definition of
done is achieved (the engine turns the real Aranos week into an approved, legal roster).**

---

## Productization phase (P0–P6) — hosting, auth, multi-tenant

**Added 2026-06-09.** The engine (M1–M8) and a server-rendered web UI are done. This phase
turns the local single-user tool into a **hosted, multi-user, authenticated product** — the
T1 tier of `production-quality-checklist.md`. Sequenced so each stage ships something real;
no big-bang rewrite (the checklist's #1 warning for solo builders).

### Architecture decision (locked 2026-06-09, user-authorized)

**Evolve the existing Flask app** — do *not* rewrite the UI as a JavaScript SPA. Reuse the
server-rendered templates, EN/Afrikaans i18n, and PWA; add app-like polish with **htmx / light
JS** only where an interaction needs it. Rationale: fastest path to real nurses, reuses hardened
work, and a light server-rendered app suits cheap Android phones on weak Namibian networks better
than a heavy SPA. Drivers the user named: polished UX + ship fast + learn the real fundamentals
(they explicitly did *not* prioritise "trendy stack"). See [[hosting-infra]].

```
Flask app (UI + engine, one Python process)        ← hosted on a Python container host
  • templates, i18n, PWA, htmx polish                 (Render recommended)
  • imports engine/ in-process (no network hop)
        │ psycopg (SQL)            │ supabase-py (Auth)
        ▼                          ▼
  Supabase: Postgres (data, RLS per owner) + Auth (login, no DIY)
```

**Vercel:** connected to the repo but **unused** in this architecture (it hosts JS frontends).
Left parked; reserved for a future JS frontend only if the split is ever revisited.

### Stages

| Stage | Goal (becomes true) | Checklist gate | Status |
|---|---|---|---|
| **P0** | CLAUDE.md scope updated to T1; this plan recorded | process | ✅ done (2026-06-09) |
| **P1** | The 5 SQLite tables exist as a Supabase **Postgres migration**; `facility.owner_id` added; **RLS** enabled | §1, §5 (authz foundation) | ✅ done (2026-06-09) — validated on local Supabase (Colima): 5 tables, RLS on all, 5 owner policies |
| **P2** | `app/store.py` + `web/db.py` talk to **Postgres** (`psycopg`), same store API so `service`/`views`/templates are untouched | §1 layering | ✅ done (2026-06-10) — see P2 notes |
| **P3** | **Supabase Auth** login/signup in Flask; every route requires login; every query scoped to the owner; RLS enforced | §5 (no DIY auth, server-side authz) | ✅ done (2026-06-10) — see P3 notes |
| **P4** | DB URL, Supabase keys, Flask secret all from **env vars** (`.env` local, host secret store in prod) | §5 (no secrets in git) | ✅ done (2026-06-10) — see P4 notes |
| **P5** | App live on a Python host, HTTPS, **separate dev/prod** DBs, auto-deploy on push | §12 deployment | ✅ done — live on Render at off-on-duty.com, auto-deploy on push to `main`, hosted Supabase |
| **P6** | Structured logging, no stack traces to nurses, solver time-limit, confirmed Supabase backups, graceful weak-connectivity | §7, §8 reliability | ✅ done (branch `feat/10-10-hardening`) — see "10/10 hardening" below |

### 10/10 hardening pass (branch `feat/10-10-hardening`)

A three-workstream agent fleet closed the remaining [T2] gates, then one integration branch
merged + verified them (279 tests green; black/ruff/mypy clean):

- **CI + dependency scanning** (§3, §5) — `.github/workflows/ci.yml` (lint+type, full suite via
  the Supabase CLI in CI, coverage) + `.github/dependabot.yml` + a `pip-audit` job.
- **Observability + P6 reliability** (§7, §8, §11) — structured JSON logging to stdout with a
  PII allow-list, global friendly i18n error pages (404/403/500/catch-all — never a stack trace),
  opt-in Sentry (`SENTRY_DSN`), and a log-based audit trail of mutations. (Solver time-limit was
  already done; weak-connectivity is the PWA shell from W4.)
- **Account & data rights** (§6, §13, §14) — public Privacy + Terms (draft, pending legal review),
  data export (owner-scoped JSON), and in-app account deletion (typed-email + CSRF guard → delete
  app data → GoTrue admin delete of the auth user → sign out). New env var `SUPABASE_SERVICE_ROLE_KEY`.
- **Runbook** (§15) — `docs/runbook.md` (deploy / rollback / restore-a-backup / common breakages).

Integration bug fixed: the deletion agent's local `SUPABASE_SERVICE_ROLE_KEY` default had a
hallucinated JWT signature (403 `bad_jwt`), which left a "deleted" user still signed in — caught by
the deletion test, fixed to the genuine demo key.

**User-side actions before this reaches production** (outward-facing / prod — owner runs them):
set `SUPABASE_SERVICE_ROLE_KEY` (required) and optionally `SENTRY_DSN` in Render; confirm Supabase
Auth **Site URL** = `https://off-on-duty.com`; confirm backups are on and do one test-restore.

**Still deferred (unchanged):** payments/subscriptions, night-duty (v2), maternity rules,
mobile app-store packaging, pay calculation.

### UI elevation notes (done 2026-06-11)

The design pass between P4 and P5, executed with the ui-ux-pro-max design intelligence
(recommended system: "Accessible & Ethical" — WCAG-first, calm clinical, one primary CTA
per screen). Two deliberate deviations, because validated project constraints outrank the
generic recommendation: **system fonts stay** (no webfont import — pages must stay light on
weak networks and work offline) and the **shift-colour vocabulary stays** (the
nurse-in-charge approved it).

- **Design tokens** (`web/static/style.css`): primitives → semantic roles → legacy aliases;
  4px spacing rhythm, radius/shadow/motion/focus tokens; raw hex no longer appears outside
  the token block. Muted-text grey darkened to meet 4.5:1.
- **The facility hub** (brief 4.2, previously unbuilt): latest week as a compact preview
  (one shared `_grid.html` macro renders both the preview and the full roster — the visual
  language can't drift), an intentional empty state, and ONE big primary button labelled
  with the actual week it will generate.
- **Coverage at a glance** on the roster page: per-day morning/afternoon staff counts
  (pure counting via the engine's own `counts_morning/afternoon` — display facts, no rule
  duplication); a block at the configured floor is flagged by colour AND weight.
- **Print / share**: `window.print()` + a print stylesheet — chrome hidden, colour tags
  preserved (`print-color-adjust: exact`) so the printout slots into the paper approval
  workflow (checklist §11).
- **No emoji as icons**: one inline-SVG family (`_icons.html`, Lucide outlines, theme-able
  via currentColor) replaced 🏥/⚠️/✉️/➕ everywhere — emojis render differently on every
  cheap Android build.
- **Interaction quality**: visible `:focus-visible` rings, `prefers-reduced-motion`
  honoured, transform-only press feedback (~150ms), 44px+ touch targets, email/password
  inputs now full-width.
- Dev nicety: `python -m web` honours `PORT` (hosts and the preview harness set it) —
  useful for P5.
- 4 new tests (hub preview, dated CTA, hub empty state, coverage strip + print). One test
  updated: a removed nurse disappears from the *team list*, but the hub's latest-week
  preview legitimately still shows her (past rosters are a snapshot, B2). **214 green.**
- Verified visually in the browser preview at 375px: login, hub (preview + hero button),
  roster page (strip + print), all rendering as designed.

### P4 notes (secrets from env vars, done 2026-06-10)

P2/P3 already read every setting from the environment with local-stack defaults; P4 added
the remaining discipline:

- **`.env.example`** documents every variable (`DATABASE_URL`, `SUPABASE_URL`,
  `SUPABASE_ANON_KEY`, `SECRET_KEY`, `WEB_HOST`/`WEB_PORT`, `ENV`); `.env` was already
  gitignored. `python -m web` / `python -m app` call `load_dotenv()` at their entry points
  only — library code never reads `.env`, so a production WSGI host is untouched by it.
- **Production guard:** with `ENV=production`, `create_app` refuses to boot unless all
  four secrets are explicitly set, naming the missing ones — a deploy can never silently
  run on the publicly-known dev values (the local demo anon key, the dev session key).
  6 new tests (210 total): boots with all set, refuses on each missing one, and a fresh
  checkout still needs no environment at all locally.
- New dev-convenience dependency: python-dotenv.

### P3 notes (Supabase Auth login, done 2026-06-10)

- **Authorization model (user-decided 2026-06-10): app-scoped, RLS as backstop.** The app
  keeps one server DB connection and scopes every query by the logged-in owner's id (the
  P2 store API); RLS stays enabled for any non-app access path. The gold-plated
  alternative (per-request authenticated role carrying the user's JWT) was offered and
  declined as more moving parts than a solo-maintained server-rendered app needs.
  *Amended 2026-10-08 (architecture fix 6, decision 022):* the backstop now runs. The app
  connects as `app_user`, a role RLS applies to, and each request's connection is scoped
  to the signed-in owner; app-level scoping stays the working control.
- **`web/auth.py`** is a thin client over four GoTrue REST endpoints (sign-up, password
  sign-in, refresh, sign-out) via httpx — Supabase does all password handling; we never
  see a hash ("no DIY auth", checklist §5). Upstream errors map to `error.auth.*` i18n
  keys by GoTrue `error_code` — friendly, translatable, never leaking internals.
- **Sessions** live in Flask's signed cookie (30 days, `SECRET_KEY`): user id + access/
  refresh tokens. An expired access token is refreshed transparently on the next request —
  which also re-validates the account, so a revoked user is signed out within ~1 hour
  rather than keeping a forever-cookie. A garbage/rotated refresh token signs out cleanly.
- **The wall:** a `before_request` hook (after the CSRF guard, so login forms stay
  CSRF-protected) requires a signed-in user on every endpoint except the PWA shell
  (`/sw.js`, manifest, `/offline` — a service worker must install before login), the auth
  pages, and the language toggle. GETs remember `next` (same-site paths only — open
  redirect guarded). `views._owner()` now returns the per-request `g.owner_id` — the P2
  funnel swapped exactly as planned.
- **UI:** login/sign-up pages in the existing form style, a quiet Sign out in the top bar,
  all strings in EN + Afrikaans draft (`# review`-flagged).
- **CLI** stays a dev/admin tool: new global `--owner UUID` (default the dev owner) so
  admins/tests can act as a real account.
- **Tests (13 new, 204 total):** run against the *real* local GoTrue — anonymous walled
  out, PWA shell public, friendly wrong-password/existing-email errors, logout round-trip,
  open-redirect guard, transparent refresh, garbage-token sign-out, and the productized
  promise proven through two real sign-ups: owner B can neither list nor URL-reach owner
  A's facility. Existing web tests set `LOGIN_DISABLED` (mirrors `CSRF_PROTECT`).
- **Config:** `SUPABASE_URL` / `SUPABASE_ANON_KEY` / `SECRET_KEY` from env with local-stack
  dev defaults (the well-known demo anon key); P4 hardens production values. New runtime
  dependency: httpx. `pyproject.toml` tool targets aligned to py314 (closed the old "mixed
  py312/py314" open item).

### P2 notes (store → Postgres, done 2026-06-10)

- `app/store.py` now speaks **psycopg 3** to Supabase Postgres. The store API kept its
  shape, so `app/service.py` needed only annotation changes and the templates none at all.
  Mechanics: `%s` placeholders, `INSERT … RETURNING id` (no `lastrowid`), native
  `boolean`/`date` columns, `autocommit=True` with explicit `conn.transaction()` blocks for
  the multi-statement writes, and unique-violations mapped **by constraint name**
  (`facility_owner_id_name_key` etc.) — exact, unlike SQLite's message parsing.
- **Schema is owned by `supabase/migrations/`**: `store.connect()` *verifies* the five
  tables exist and refuses an unmigrated database with a clear message; it never creates
  schema (one source of truth — the store can't drift from the migration).
- **Owner threading (forced by the P1 schema):** `save_facility` / `load_facility_by_name` /
  `list_facilities` now take `owner_id` (facility names are unique per owner). Until P3,
  the CLI and web pass the fixed `store.DEV_OWNER_ID`; the web reads it from app config and
  funnels every use through one `_owner()` helper — the single place P3 swaps in the real
  logged-in user. `python -m app init-dev-owner` creates the local dev owner (local-only
  scaffolding: in production the app role can't write `auth.users`, so misuse fails loudly).
- **Tests run against the real local Supabase Postgres** (`colima start && supabase start`),
  truncated per test (`TRUNCATE facility RESTART IDENTITY CASCADE`); an unreachable database
  exits with a friendly hint instead of 60 cryptic failures. New tests: per-owner isolation
  (same facility name under two owners; list/lookup can't cross owners), unknown-owner error,
  unmigrated-database refusal, and the `init-dev-owner` smoke. The old SQLite
  `PRAGMA user_version` tests retired with the mechanism. **191 tests green.**
- New runtime dependency: `psycopg[binary]` (recorded in `requirements.txt`).
- **RLS still does not bite in P2** — the app connects as the local superuser. P3 must
  connect as an authenticated role carrying the user's JWT (the P1 note stands).

### P1 notes (schema → Postgres)

- `INTEGER PRIMARY KEY AUTOINCREMENT` → `bigint generated always as identity`.
- `is_midwife INTEGER` (0/1) → `boolean`.
- **Multi-tenancy fix:** `facility.name` is no longer *globally* unique — two different owners may
  each have an "Aranos". Uniqueness becomes **per-owner**: `UNIQUE (owner_id, name)`.
- `facility.owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE` — ties a facility
  to the logged-in user; deleting a user removes their data.
- **RLS** enabled on all five tables; policies scope every row to `auth.uid()` via the owning
  facility. *Enforcement mechanism* (connect as an authenticated role carrying the user's JWT, vs
  enforce `owner_id` in app SQL with RLS as a backstop) is decided in **P3** — note that a plain
  superuser/`postgres` connection bypasses RLS, so P3 must connect correctly for RLS to bite.
- The migration is authored on a branch; it reaches the real DB only when merged to `main` (the
  Supabase GitHub integration applies `supabase/migrations/` on push) **or** via `supabase db push`.

---

### What's done (M1–M4)

| Milestone | Delivered | Spec |
|---|---|---|
| M1 | Data model: `Nurse`, `ShiftState` (+ `paid_hours`/`counts_*`/`is_working`), `RosterInput`, `RosterOutput`, `InfeasibleResult`, `FacilityConfig` | §1, §2, §7 |
| M2 | Hard constraints H1–H7 (one function each); H6 documented no-op; H7 checks the week seam via `carry_over` | §3 |
| M3 | Soft objective S1–S4 + per-day infeasibility diagnosis | §4, §5, §6 |
| M4 | Warnings (floor / OT / Sunday / fairness) + per-day coverage summary | §7 |

### Gaps remaining for T0 / v1-done

1. **No golden Aranos regression test** — `tests/test_golden_aranos.py` does not exist. This is
   a T0 gate *and* the v1 definition of done.
2. **No human-readable rendering** — `solve_week` returns dataclasses; nothing prints a roster a
   nurse could read or approve, and there's no runnable example.
3. **One-source-of-truth violation** — the "map requests + leave → day cells" logic is written
   three times: `add_h2` (`engine/constraints.py`), `_collect_pinned` and `_build_pin_sets`
   (`engine/solver.py`). CLAUDE.md requires each rule in exactly one place. **(Resolved in M5.)**
4. **Engine can't feed itself** — it *reads* incoming `carry_over` but never *emits* each
   nurse's end-of-week streak, so week N+1 can't follow from week N. That seam is the product's
   core value. **(Resolved in M6.)**

---

## Milestones

Order is dependency-driven: clean the base → finalise the output shape → make it readable →
lock it with the golden test.

### M5 — Quality cleanup (single source of truth)

**Status — ✅ done (2026-06-02).** Pin-mapping consolidated into `engine/pins.py`;
`_collect_pinned` / `_build_pin_sets` removed; `NUM_DAYS` relocated to `engine/model.py` (the
leaf module) so `pins.py` stays import-cycle-free. All 24 tests pass, tooling clean. The
timeout-vs-infeasible hardening was deferred to T1.

**Goal.** Remove the duplicated pin-mapping and confirm the base is clean before we build on it.

**Why.** CLAUDE.md §"one source of truth per rule" and the checklist §1/§2. Three copies of the
same date-windowing logic is exactly the kind of drift that causes H2 and the output extraction
to disagree later.

**Approach.**
- New pure module **`engine/pins.py`** (no OR-Tools import) with one function that maps a week's
  requests + leave to day-index sets — returning *requested* and *on-leave* cells separately, so
  the output step can still tell `D(r)` from `Leave`.
- Rewrite three call sites to consume it: `add_h2` in `engine/constraints.py`, and
  `_diagnose_infeasibility` + `_extract_solution` in `engine/solver.py`.
- Delete `_collect_pinned` and `_build_pin_sets` (their logic moves into `engine/pins.py`).
- **Minor hardening (optional, borderline T1):** in `solve_week`, distinguish a solver *timeout*
  (`UNKNOWN`) from genuine *infeasibility* (`INFEASIBLE`) so a slow solve is never mislabelled
  "infeasible" — it returns a clearly different message. For v1's tiny models this never fires;
  cut it if you'd rather keep M5 strictly to the refactor.

**Critical files.** `engine/pins.py` (new), `engine/constraints.py`, `engine/solver.py`.

**Tests / done-when.** All 24 existing tests still pass unchanged; black/ruff/mypy clean. No new
behaviour — this is a structure-only change, proven by the unchanged suite.

### M6 — Emit ending carry-over (self-continuation)

**Status — ✅ done (2026-06-02).** `RosterOutput.ending_streak` added and computed via the
`_trailing_work_streak` helper; 6 new tests (30 total). Each nurse's end-of-week streak now
feeds straight into next week's `carry_over`.

**Goal.** Make the engine able to feed itself: output each nurse's trailing consecutive-work
streak as of Saturday, so week N+1's `carry_over` is just week N's output.

**Why.** The brief's central problem is the week seam (a nurse hitting 9 days straight because
weeks were built in isolation). H7 already *guards* the incoming seam; this closes the loop on
the *outgoing* side. Spec §10 / brief §7.

**Approach.**
- Add `ending_streak: dict[str, int]` to `RosterOutput` in `engine/model.py`.
- Compute it in `_extract_solution`: count consecutive working days backward from Saturday
  (index 6); if the whole week was worked, add the incoming `carry_over` for that nurse. The
  SRN rests Saturday, so her ending streak is 0.
- Do this *before* M7/M8 so the rendered output and the golden snapshot capture the final shape.

**Critical files.** `engine/model.py`, `engine/solver.py`.

**Tests / done-when.** New cases in `tests/test_output.py`: a nurse working the last N days has
`ending_streak == N`; the fully-worked-week edge adds the incoming carry-over; a nurse resting
Saturday has `ending_streak == 0`.

### M7 — Console renderer + runnable example

**Status — ✅ done (2026-06-02).** `engine/render.py` (`render_roster`) renders the grid +
coverage + hours + ending-streak + warnings; `samples/aranos.py` (draft) and
`examples/run_aranos.py` added; README updated; 2 smoke tests (32 total). Running it surfaced an
over-staffing finding — see *Open items* below.

**Goal.** Turn engine output into something a person can read and approve, and give a one-command
way to run a week.

**Why.** The v1 definition of done is "a roster I'd hand to my matron" — that needs a readable
roster. It's also how we'll eyeball-approve the golden baseline in M8. This renders engine
output only; it is **not** the product UI (still deferred).

**Approach.**
- New **`engine/render.py`** with `render_roster(result: RosterOutput | InfeasibleResult) -> str`:
  a text grid (nurse rows × Sun–Sat columns of shift codes, laid out like the paper register),
  then a per-day coverage line, the weekly-hours column, the ending-streak column, and the
  warnings list. For `InfeasibleResult`, render the reason + failing constraint/day.
- New **`samples/aranos.py`** with `aranos_input() -> RosterInput`, the one place the real-week
  inputs live — **reused by both** the example script and the M8 golden test (single source of
  truth for the sample data).
- New **`examples/run_aranos.py`** (or `python -m engine`): build the input, call `solve_week`,
  print `render_roster`.
- Update `README.md` so its "Running on a specific week" section matches the real command.

**Critical files.** `engine/render.py` (new), `samples/aranos.py` (new),
`examples/run_aranos.py` (new), `README.md`.

**Tests / done-when.** `render_roster` returns a non-empty string for both a `RosterOutput` and an
`InfeasibleResult` (smoke-level — formatting isn't a correctness rule); `python examples/run_aranos.py`
prints a readable roster.

### M8 — Aranos golden regression test (the T0 gate + v1 proof)

**Status — ✅ done (2026-06-02).** Real Aranos inputs confirmed with the nurse-in-charge and
encoded in `samples/aranos.py` (5 RNs incl. Eiman, 12 ENs; Sun/Mon requested-off + night-shift
returns; Dhlamini vacation; real carry-over streaks). Solver made deterministic (`num_workers=1`
+ fixed seed) so the baseline is stable. `tests/test_golden_aranos.py` asserts legality
(H2/H3/H4/H5/H7 re-derived from the grid), coverage, and a frozen snapshot approved 2026-06-02.
Full suite: **41 tests green.** This closes the last T0 gate and meets the v1 definition of done.
**(M9 superseded two parts of this: forced determinism was dropped for multi-worker speed, and
the exact-grid snapshot became a property-based test — see M9.)**

**Goal.** Feed the engine the real Aranos week and lock its legal output as the approved baseline.

**Why.** Last open T0 gate (checklist §3) and the v1 definition of done.

**Approach (chosen path: "I draft, you correct" + "legal + coverage + frozen snapshot").**
1. Transcribe the **day-duty** portion of the register photo into `samples/aranos.py` —
   nurses, ranks, midwife flags, `D(r)` requests, and leave — as a **draft for line-by-line
   correction**. (Night-duty staff are excluded; nights are v2.) Carry-over streaks, which a
   single week's photo can't show, are confirmed separately — proposed default is **all-zero
   (cold start)** unless specified otherwise.
2. New **`tests/test_golden_aranos.py`** asserts the output:
   - breaks **no hard rule** (re-derive H3/H4/H5/H7 post-hoc from the grid), and
   - meets coverage, and
   - **matches a frozen snapshot** of the grid + hours + ending-streak. The snapshot is generated
     once, eyeballed via M7's renderer, and locked. Future changes that alter it fail loudly.
   - The paper roster is the source of **inputs**, not the expected output — the engine
     legitimately finds a different valid arrangement (and the hand-drawn one may even contain
     the >6-days-straight bug we exist to prevent).

**Critical files.** `samples/aranos.py` (finalised), `tests/test_golden_aranos.py` (new).

**Tests / done-when.** The golden test passes; the rendered baseline has been reviewed and
approved as "a roster I'd hand to my matron."

#### ⚠ DRAFT transcription — day-duty roster (SUPERSEDED)

**Superseded (2026-06-02) — the confirmed roster now lives in `samples/aranos.py`.** The draft
below (which had A.F. Eiman as EN, not RN, among other misreads) is kept only as a record.

Read off the photo; **every cell needs checking**. Ranks especially (RN vs EN) are hard to read.

- **SRN** — A.M. Uukongo
- **RN** — J.P. Fillipus · P. Shetuyenga · N.K. Mupunga · V. Aochamus
- **EN** — A.F. Eiman · C.C. Saul · D.D. Dhlamini *(Vac leave this week)* · A. Martin ·
  R. Nambadi · S. Ashinangu · M.R. Atleka · H. Nekundi · M.T. Petersen · N.J. Festus ·
  F.B. Jano · N.S. Matuka · L. Kuhlenelua

≈ 1 SRN + 4 RN + 13 EN = **18 day-duty staff**. Per-cell shifts, the `D(r)` requests, exact leave
ranges, and carry-over are confirmed during M8 execution.

### M9 — Arrangement soft constraints (S5–S9) + robust golden

**Status — ✅ done (2026-06-02).** Added five soft rules the in-charge flagged as essential
(spec §4): **rest days consecutive (S5)** and **full shifts separated (S6)** — both very strong —
plus **Am-after-rest (S7)**, **Pm-before-rest (S8)**, and **Am-separator (S9)**. The priority was
corrected so the **2F/3H/2R count (S2) outranks the arrangement rules** — otherwise the engine
would avoid adjacent fulls by handing out *fewer* fulls (an unfair 1-full-4-half). Verified on the
Aranos week: 0 back-to-back fulls, rest days paired, every working nurse on exactly 2F/3H/2R.

Two supporting changes:
- **Solver runs multi-worker.** The richer objective is slow to *prove* optimal single-threaded
  (it made the suite take ~6 min), so forced determinism (`num_workers=1`) was dropped. Output is
  no longer byte-identical run-to-run, but every roster is provably legal and identical in
  quality. Real facilities still solve in <1s.
- **Golden test is property-based** (`tests/test_golden_aranos.py`): it asserts the rules hold for
  *any* optimal Aranos roster (legality + S5/S6/S2/coverage/SRN), not a frozen grid — robust to
  multi-worker non-determinism and to future solver/objective changes. **42 tests green.**

**Known follow-ups (not blocking):** test suite ~38s (artificial symmetric pools are slow to prove
optimal — sharing solves across tests would cut it); an optional "deterministic mode" if
reproducible output is wanted later.

### M10 — Input validation + honest results (T1)

**Status — ✅ done (2026-06-02).** New `engine/validation.py` (`validate_input`, raising
`InvalidRosterInput`) runs at the top of `solve_week` and reports **every** malformed thing at
once: unknown nurse in requests/leave/carry-over (previously a silent drop — a day off could just
vanish), `week_start` not a Sunday, duplicate names, empty pool, more than one SRN, leave ending
before it starts, carry-over outside 0–6, and config sanity (floor ≤ target, positive caps). Also:
a solver **timeout** now raises `SolverTimedOut` rather than being mislabelled "infeasible" — the
engine never claims a week is impossible when it merely ran out of time. 13 new tests (55 total).

### M11 — Edge-case coverage (T1)

**Status — ✅ done (2026-06-02).** Tests (`tests/test_edge_cases.py`) for the extreme-but-valid
weeks the checklist names: everyone off the same day, the whole team on leave, a single-nurse
facility, and a nurse entering on a 6-day streak. Each returns a legal roster or an honest
`InfeasibleResult` — never a crash or a wrong roster. 4 new tests (59 total); all passed first run
(no engine bugs surfaced). **This completes the T1 "bulletproof for real data" work.**

---

## Application layer — A1 onwards (started 2026-06-03)

**Decision (2026-06-03).** The engine met its v1 bar, so — on the user's explicit request (which
the CLAUDE.md v1 guardrails permit via "unless I explicitly ask") — we begin the **next layer**:
**persistence + a callable API around the engine, on SQLite, driven by a CLI.** Auth, payments,
and any web/mobile UI **remain deferred**. This is a deliberate, eyes-open step out of engine-only
v1, not scope drift.

**Governing rule.** Dependencies point one way: `engine/` stays standalone and knows nothing about
this layer; the new top-level **`app/`** package imports the engine, never the reverse (checklist
§1 T1: data model → engine → application → interface). Storage is Python's stdlib **`sqlite3`** —
no new dependency, offline-friendly, one file. The DB file is gitignored.

**The point of it.** Generating week N auto-loads week N−1's stored `ending_streak` as that week's
`carry_over` — solving the brief's central "weeks built in isolation → 9-day streak" problem by
*remembering* across runs. The engine already emits the number; this layer persists it.

**Nurse identity = name, unique within a facility** (matches the engine's string keys; confirmed
with the user 2026-06-03). Revisit only if a real facility has two nurses with the same name.

| Step | Delivers | Done-when |
|---|---|---|
| **A1** | `app/store.py`: SQLite schema + save/load a facility (config) and its team (nurses) | round-trip test: save a team, reload it, identical nurses back; tooling clean |
| **A2** | ✅ persist a generated roster (grid, hours, `ending_streak`, week_start) keyed by facility+week; load most-recent prior week | round-trip + stored ending_streak reloads correctly |
| **A3** | ✅ `app/service.py`: `generate_week(facility, week_start)` — load team, derive `carry_over` from prior stored week, call `solve_week`, persist result | seam test: store week N, generate N+1, its carry_over came from N's ending_streak |
| **A4** | ✅ `app/cli.py`: plain commands (`add-facility`, `add-nurse`, `list-facilities`, `team`, `generate`, `show`) printing via the renderer | smoke test each command runs and produces sensible output |

Each step is its own small commit with tests; the engine stays untouched (if a step seems to need
an engine change, stop and flag it first).

**Status — A1 ✅ done (2026-06-03).** `app/store.py` (stdlib `sqlite3`) persists a facility +
config + team; `StoredFacility` returns plain engine types so callers never touch SQL. Per-facility
name uniqueness and "facility name unique" are enforced (clear `ValueError`, not a raw DB error);
missing rows raise `KeyError`, never a silent `None`; saves are transactional (a duplicate nurse
rolls back the whole facility). `.gitignore` now excludes `*.db`/`*.sqlite*`. 10 new tests (69
total); black/ruff/mypy (`engine/ app/`) all clean. Engine untouched.

**Status — A2 ✅ done (2026-06-03).** `roster`/`roster_nurse`/`roster_cell` tables + `StoredRoster`
(leaner than `RosterOutput` — coverage/warnings are advisory/derivable, not stored, so the type
never claims data it lacks). `save_roster` is transactional and refuses to silently overwrite an
existing facility+week (`ValueError`); `load_roster` raises `KeyError` if absent;
`load_latest_roster_before` returns the most recent *strictly earlier* week (the seam loader),
`None` on cold start. `ending_streak` is stored as generated, never recomputed on load. 8 new tests
(77 total); tooling clean; engine untouched.

**Status — A3 ✅ done (2026-06-03).** `app/service.py` `generate_week(conn, facility_id, week_start,
requests?, leave?)` is the verb layer: loads team+config from storage, derives `carry_over` from the
most recent earlier stored week (filtering out nurses who have since left the team — an unknown name
would rightly fail engine validation), calls `solve_week`, and persists a `RosterOutput` (an
`InfeasibleResult` is returned but **not** stored). Refuses to overwrite an existing facility+week
and fails *before* solving. Per-week requests/leave are call inputs, not facility state. Wiring
proven with a stubbed engine (exact carry_over / persistence assertions) plus one real-engine
end-to-end across two weeks. 8 new tests (85 total); tooling clean; engine untouched.

**Status — A4 ✅ done (2026-06-03).** `app/cli.py` + `app/__main__.py` (`python -m app`): argparse
commands `add-facility`, `add-nurse`, `list-facilities`, `team`, `generate` (with `--off
NAME:DATE` and `--leave NAME:START:END[:TYPE]`), `show`. Facilities referenced by name; DB path via
`--db` (default `roster.db`). Errors surface as plain text, never a stack trace (exit 0 ok / 1
infeasible / 2 usage-or-data error). `generate` renders the live engine output (coverage +
warnings); `show` uses a small app-layer renderer for the leaner saved `StoredRoster`. 9 new tests
(94 total); README updated with a CLI walkthrough; tooling clean; engine untouched. **Verified by a
live two-week run: a nurse ending week 1 on a 6-day streak was forced to rest on the next Sunday —
the carry-over seam holding across a real save/reload.**

**Application layer A1–A4 complete (2026-06-03).** persistence + service + CLI on SQLite; the engine
remains standalone (imports nothing from `app/`). This is the foundation a future onboarding/UI and
accounts layer would sit on; those, plus auth and payments, stay deferred per the v1 guardrails.

---

## Settings groundwork — B1 (started 2026-06-03)

**Status — B1 ✅ done (2026-06-03).** Split the legal envelope out of `FacilityConfig` so no editing
path can weaken the law (brief §5 core trust property; closes the "lock the legal envelope" future
note below). New frozen **`LegalLimits`** (`weekly_hours_cap`, `max_consecutive_days`) + the
`STATUTORY_LIMITS` constant live in `engine/config.py`; `FacilityConfig` now holds only the editable
coverage settings. `RosterInput` gained `limits: LegalLimits = STATUTORY_LIMITS`, so every real
caller gets the law by default and only tests pass tighter limits (to exercise H5/H7). H5/H7 (and the
solver's diagnosis/`_carry_forces_rest`) now read `limits`; validation splits into config-checks vs
limits-checks.

The lock is **structural, not a runtime check**: the `facility` table dropped its two legal columns
and the CLI dropped `--cap`/`--max-days`, so there is no row, flag, or input that can store a weakened
law — it lives only in version-controlled code. Two new tests assert it (no legal columns; a reloaded
facility always yields `STATUTORY_LIMITS`), plus two for the moved limit-sanity checks. **98 tests
green**; black/ruff/mypy (`engine/ app/`) clean; engine still standalone. Verified by a live CLI run:
`--cap` is now rejected, and a generated week is bound to ≤60h / ≤6-day streaks with no legal setting
supplied. **Deliberate non-goal (deferred):** rejecting limits *weaker* than statutory in code — the
structural lock already covers real users; a "stricter-than-law is fine, weaker is rejected" check is
a separate optional hardening. DB note: the `facility` schema changed, so any pre-B1 local `roster.db`
must be deleted and recreated (gitignored, dev-only — no production data).

---

## Team management — B2 (2026-06-04)

**Status — B2 ✅ done (2026-06-04).** Made the team editable so the service's existing assumption —
`_carry_over_from_prior` already drops "a nurse who has since left" — is finally backed by a real way
to record departures, and so a mistyped rank can be corrected. Two new store functions:
`remove_nurse(conn, facility_id, name)` and `update_nurse(conn, facility_id, name, *, rank?,
is_midwife?)` — both transactional, both raising `KeyError` for an unknown facility/nurse (never a
silent no-op); `update_nurse` raises `ValueError` when given nothing to change. New CLI commands
`remove-nurse` and `update-nurse` (the latter with a tri-state `--midwife/--no-midwife` via
`BooleanOptionalAction`). Engine untouched.

**Key correctness fact:** roster rows store the nurse's *name* as a snapshot with no foreign key back
to the team, so removing/re-ranking a nurse leaves historical weeks intact — a test asserts a prior
roster still loads with the departed nurse. The seam end-to-end test removes a nurse between week N and
N+1 with the real engine: N+1 generates legally without them, the stored N still records them.

**Rename deliberately deferred to B3.** The week seam matches nurses by name, and historical roster
rows hold the old name — a naive rename would silently reset that nurse's carry-over streak to 0 (the
exact >6-day-run bug this product prevents). A correct rename must also migrate the name across stored
rosters; that is its own careful job. (A typo caught *before* any roster exists is fine via
remove + re-add.) **Deliberate boundary:** the store does not block a removal that would make next
week infeasible — feasibility stays the engine's call, surfaced as `InfeasibleResult` at generate
time; the store knows no scheduling rules. 12 new tests (**110 green**); black/ruff/mypy clean.

---

## AM/PM balance — B3 (2026-06-04)

**Status — B3 ✅ done (2026-06-04).** First feature driven by real validation feedback: the
nurse-in-charge looked at the generated Aranos sheet and flagged that mornings and afternoons were
wildly unbalanced (e.g. 12 staff AM / 4 PM) and that some nurses got *all* their half-days on one
block. Root cause: the spec had no AM/PM balance rule, and the existing arrangement rules were
structurally morning-biased (S7 Am-after-rest + S9 Am-separator both push Am; only S8 pushes Pm).

**Spec amended first (it is the source of truth):** two new soft rules in §4 + a revised §5 priority.
- **S10 — daily morning/afternoon balance:** minimise the gap each day; morning may carry the larger
  share but never the afternoon (afternoon-heavy penalised hardest — mornings are busier).
- **S11 — per-nurse spread:** a nurse's half-days split across Am/Pm (2:1 ideal), never all one side.

Both **soft** (the in-charge's choice — never makes an otherwise-legal week infeasible) and ranked
**below S2, above the arrangement rules (S5–S9)**. Key property: balance only chooses Am-vs-Pm among
the half-days the 2F/3H/2R count already fixes, so it is **orthogonal to S2** — "fair count stays
first" holds by construction, not just by weight. Implemented as two penalty terms in
`engine/objective.py` (weights 100/50/100, between S2's 200 and S5/S6's 60); no hard constraints, no
engine-structure change. Verified on the real Aranos week: every day now balances exactly
(8/8, 5/5, 6/6, 6/6, 7/7, 8/8, 16/16) with the morning never lighter and no nurse one-sided, while
S2/S5/S6 stay satisfied. 4 new tests (golden S10/S11 + focused `tests/test_balance.py`); **114 green**;
black/ruff/mypy clean. Suite is slower now (~72s — the richer objective takes longer to prove
optimal), consistent with the M9 note.

**Still deferred:** the *total* over-staffing (Saturday is 16/16 — balanced but high) is a separate
"over-target" lever (build-plan "over-staffing accepted for v1"), untouched here; B3 fixed the split,
not the totals. Rename (the old "B3") slides to a later letter — never urgent.

---

## Web interface — W1 (2026-06-04)

**Validation loop closed (2026-06-04):** the nurse-in-charge gave a green light on the balanced
Aranos roster ("yes, I'd post this"), so the engine is **validated-done**. Per the routing in the
old "Next" section that sends the work to **the interface**; B3 is also now merged (PR #4), closing
the prior loose end.

**New scope facts from the user (these shaped the design):** the nurses use **phones**, not computers
("most state computers are dead"), and many **read little English**. So the interface is a
**mobile-first web app** (used in a phone browser) — **not** native (the engine is Python + OR-Tools
and must run server-side regardless, so native would still need this backend plus an app-store
toolchain and a second codebase) and **not** a local PC app. The UI is **visual + minimal-text**: a
colour-coded shift grid like the paper register, an icon in every cell, big tap targets. This
deliberately crosses the v1 "no UI" guardrail, sanctioned by the user's explicit "proceed" — the same
eyes-open step as A1. It adds the **first new runtime dependency since OR-Tools: Flask 3.1**.

**Status — W1 ✅ done (2026-06-04).** New top-level **`web/`** package — the thinnest layer over
`app.service` / `app.store`, exactly as `app/cli.py` is (the dependency arrow holds: data model →
engine → app → web; nothing imports `web`). Flask + server-rendered Jinja; app-factory
`create_app(db_path)` (so each test gets its own throwaway DB, mirroring `cli --db`); a per-request
SQLite connection on Flask `g`, closed on teardown. Three **read-only** routes: facilities list, one
facility's team + saved weeks (`GET /facility/<name>`), and a single week's **visual roster grid**
(`GET /facility/<name>/week/<date>`). Bad input (unknown facility, malformed date, unsaved week) is a
clean **404**, never a stack trace. The shift→appearance mapping (CSS class + short label + icon)
lives once in **`web/display.py`** — the visual analogue of `engine/render.py`. One small app-layer
addition: read-only **`store.list_roster_weeks()`** (a `SELECT … ORDER BY`, no engine change). 8 new
tests (Flask test client, seeded via the CLI) + 2 store tests — **122 green**; black/ruff/mypy
(`engine/ app/ web/`) clean; engine untouched. Verified by a live `python -m web` boot (home / static
CSS / facility all 200, unknown facility 404) and by eyeballing the rendered Aranos grid.

**Web roadmap (W2–W4, each its own commit):**
- **W2 — generate a week** from the browser (form: Sunday + optional day-off/leave →
  `service.generate_week`; show the live roster with coverage + warnings, or the infeasible
  explanation). The nurse's core action — the first time the tool does real work without a terminal.
- **W3 — team management UI** (add facility, add/remove/update nurse — wrapping existing `store`).
- **W4 — real-phone access** (PWA "add to home screen", LAN/tunnel run notes). Hosting + accounts +
  payments stay separately deferred per the v1 guardrails.

## Web interface — progress (as of 2026-06-05)

All merged to `main` via the per-step PR pattern:
- **W1** (PR #5) — read-only browsing (facilities → team → roster grid).
- **Design + look** (PR #6) — `docs/ui-design-brief.md` + phone mockups (`web/static/mockups/`,
  rendered to PNG by `design/render-mockups.sh` — both removed 2026-09-30: the mockups carried
  real staff names and were publicly served); the approved roster look promoted into the live
  app: white cells with small tinted **colour tags** (Full/AM/PM/4-7/Leave, no emojis), rest
  receding, and **dated calendar headers** computed from the week. `CellStyle` dropped its icon field.
- **Polish** (PR #7) — the whole Sun–Sat week now fits one phone screen (fixed table layout, names
  wrap, no sideways scroll). Leave types: **keep all five** (Annual/Vacation/Sick/Compassionate/
  Workshop, matching the engine/spec); confirm her facility's real categories when W2b is built.
- **W2a** (PR #8) — **generate a week from the browser**: a *Generate next week* button → a week
  stepper (defaults to the next free Sunday) → `service.generate_week` → redirect to the saved
  roster, the honest infeasible screen, or a friendly "already done" note.
- **W2b** (PR #10) — the **"who's off" input**: an interactive tap-grid in the generate form (tap
  once = requested day off, twice = leave → a type sheet); the page serialises the marked cells into
  the POST, which `web/views.py` parses into `DayOffRequest`/`LeaveEntry` (a leave day → a single-day
  `LeaveEntry`) and passes to the same `generate_week`. Malformed input → a clean 400. **134 green.**
- **W3** (branch `feat/w3-team-management`) — the **team-management UI**, the thinnest layer over the
  existing `store` functions (no engine/store change). Three routes in `web/views.py`: create a
  facility (`/facility/new` — only coverage settings; the legal limits stay fixed in code, so no field
  can weaken the law, B1), add a nurse (`/facility/<name>/team/add` — name, rank, midwife flag), and
  edit/remove a nurse (`/facility/<name>/team/<nurse>/edit` — change rank/midwife via
  `update_nurse`, or remove via `remove_nurse` behind a confirm). Duplicate names and missing fields
  re-show the form with a friendly message; unknown facility/nurse → a clean 404 — never a 500.
  **Rename stays deferred** (the seam matches nurses by name; a correct rename must migrate stored
  rosters — B2 note). A test asserts removing a nurse leaves a *prior* saved week intact (the name is
  a snapshot). Two commits (add · edit/remove); 13 new web tests (**147 green**); black/ruff/mypy
  (`engine/ app/ web/`) clean; engine untouched.
  - **Bulk "mark all as midwives" — built, then removed (2026-06-05).** A one-tap bulk action +
    per-nurse 🤱 marker were added, then the nurse-in-charge flagged a real correctness bug:
    **"midwife" is a female title** — a male practising midwifery is an **accoucheur** — so labelling
    *everyone* (incl. men) "midwife" is wrong, and we don't collect gender yet to tell them apart. Per
    her call ("drop the marker/title for now"), the bulk button, the `team_midwife` route, the
    `store.set_all_midwife` helper, and the gendered team-list marker were all **removed**. What stays
    is the **gender-neutral data**: the *"Practises midwifery"* checkbox on the add/edit forms (the
    `is_midwife` boolean), which no view renders as a title. The proper **gendered-title feature
    (midwife/accoucheur)** stays deferred to its own **spec-first** milestone — it needs a `gender`
    field on the nurse + an `engine-spec.md` update + a derived `midwifery_title()` helper (see the
    "midwife vs accoucheur" Out-of-scope note). Another [[nurse-in-charge-validation]] loop: real
    feedback → corrected immediately. Net after removal: **147 green**; engine untouched.
  - W3 merged to `main` as **PR #12** (2026-06-06), closing out two stray `# type: ignore[import]`
    test edits first (verified unnecessary — mypy doesn't flag the pytest import, and `tests/` is
    outside the type-checked set).

- **W4** (branch `feat/w4-phone-access`, 2026-06-06) — **installable PWA + phone access**, the thinnest
  PWA over the existing app (no engine/store change). A `web/static/manifest.webmanifest` (standalone
  display, brand theme colour, 192/512 icons incl. a maskable) + a minimal `web/static/sw.js` (now a
  rendered template, `web/templates/sw.js` — decision 011, 2026-09-30) service
  worker (cache-first static assets, network-first navigations with an `/offline` fallback — honest:
  **install + app shell only, not offline roster generation**, which needs the server engine) + an
  on-brand icon set (an SVG master rendered to PNG by `design/render-icons.sh`, reusing the headless
  Chrome already used for the mockups — **no new dependency**). `base.html` gained the manifest /
  theme-color / apple-touch wiring + the service-worker registration; three root-scope routes
  (`/sw.js`, `/manifest.webmanifest`, `/offline`) so the worker's scope covers the whole app. `python
  -m web` now takes `WEB_HOST`/`WEB_PORT` (default loopback) and prints the phone URL when exposed —
  with the Werkzeug debugger **off whenever the server is bound off-loopback** (it is an RCE vector).
  README gained a "Using it on a phone" walkthrough (add-to-home-screen · LAN · tunnel). 5 new web
  tests (**155 green**); black/ruff/mypy clean; engine untouched. **W4 closes the web roadmap (W1–W4).**

**Design decision recorded (updated):** the two "who's off" mockups (tap-grid A vs wizard B) were a
*validation device*, not two shipped features — the product ships **one**. We initially leaned **B**
(wizard) for tap-accuracy, but **flipped to A (the tap-grid)** for the real build: A's interactive
mockup was already built, it mirrors the paper register, and it is the fastest way to put a working
version in the nurse-in-charge's hands (which is how A-vs-B is ultimately settled). B's mockup was
kept as a one-swap fallback until 2026-09-30, when all mockups were removed (real staff names,
publicly served); it survives in git history.

## Whole-app review & hardening — `fix/review-findings` (2026-06-06)

A senior-level review of the full project (engine, app, web, tests, docs) produced
**`docs/review-findings.md`** — a severity-tagged punch-list. Branch `fix/review-findings` then
fixed the well-scoped P0–P2 items, each its own small commit with tests:

- **Correctness (P0):** the SRN's own leave/D(r) is now honoured (she was silently pinned to `4-7`
  regardless — a wrong cell); the web no longer masks validation errors as "this week is already done"
  (dedicated `store.RosterExistsError`, so `InvalidRosterInput` reaches its own handler).
- **Robustness (P1):** the CLI never shows a traceback — locked-DB / timeout / unexpected errors map to
  clean exit codes (2/3/4); the new-facility form is de-splatted (no 500 on a colliding field) with a
  floor ≤ target guard; the W4 PWA routes `abort(500)` instead of an `-O`-stripped `assert` and serve
  `/sw.js` `no-cache`.
- **Data-integrity / security (P2):** WAL journal mode (the web layer's concurrent reads/writes);
  schema versioning (`PRAGMA user_version` + a migration scaffold that refuses a future-version DB);
  baseline security headers + a cross-origin write guard (the LAN/tunnel threat).
- **Process:** the CLAUDE.md `@`-imports pointed at non-existent files, so the "authoritative"
  spec/brief/checklist never auto-loaded — paths fixed.
- **Tests:** +16 net (**171 green**) — a seam test that *binds* (a stored 6-day streak forces the
  next week's Sunday rest through the real engine), an engine timeout test, an H6 check with teeth,
  and the always-green zombie test removed.

**Then completed on the user's explicit "complete the work" go-ahead:**
- **Safe `rename_nurse`** (review #3) — `store.rename_nurse` migrates the name across `nurse` +
  `roster_nurse` + `roster_cell` atomically, so the carry-over seam survives a rename (a remove +
  re-add would silently zero the streak). Exposed via CLI `rename-nurse` and the team edit form. This
  un-defers the B2 rename deferral, now that it is done correctly (with stored-roster migration).
- **Full CSRF** (review #8) — a stateless double-submit token on every mutating form, layered over
  the Origin check.
- **i18n / multilingual UI** (review product gap) — a dependency-free catalog (`web/i18n.py`) + a
  `t()` helper + a per-device **English / Afrikaans** language toggle; every UI surface translated
  (buttons, labels, messages, day names, shift tags). Language chosen: **Afrikaans** (southern-Namibia
  lingua franca); the Afrikaans is a **first draft for the nurse-in-charge to correct** — terms most
  worth a second look are flagged `# review` in the catalog. Remaining English (documented follow-ups):
  deep store/engine exception text and `strftime` date abbreviations.

**Still deferred (milestones, recorded in review-findings.md):**
- **Lexicographic objective (#11)** — investigated, deliberately not rushed: strict weights scale ~N⁴
  and multi-solve is ~7× slower, both risking the validated engine for a problem that can't occur at
  real facility sizes. Proper fix (hierarchical solve) scheduled for if/when a facility needs it.

---

## Next (as of 2026-06-06)

**The web roadmap (W1–W4) is complete** — the app installs to a phone home screen and runs the whole
job in a browser. The immediate next action is **no longer code:** put the live app on the
nurse-in-charge's phone (W4 LAN/tunnel) and run a real session — validate W2/W3 in her hands and
confirm her facility's actual leave categories (we kept all five engine types). That validation
decides what ships next; the [[nurse-in-charge-validation]] loop is authoritative.

**Deferred work, in rough priority once validation says so:**
- **Real leave categories** — trim/rename the five leave types to her facility's actual set
  (data-only, cheap) if she confirms a different list.
- **Over-staffing / over-target lever** — Saturday runs 16/16 (balanced but high); add an over-target
  penalty only if she wants surplus staff rested instead of all on a full 40h.
- **Clinical-SRN support** — a spec-first engine milestone (see the SRN-role Out-of-scope note); the
  current model only handles the office `4-7` SRN.
- **Midwife/accoucheur gendered title** — a spec-first milestone (needs a `gender` field + an
  `engine-spec.md` update + a derived `midwifery_title()` helper).
- **Hosting / accounts / payments** — still deferred per the v1 guardrails; needed before any
  unsupervised real-world use beyond a LAN/tunnel demo.
- **i18n — review the Afrikaans.** The English/Afrikaans toggle ships; the Afrikaans is my draft, so
  the next step is the nurse-in-charge correcting it (especially the `# review`-flagged leave terms,
  e.g. "compassionate"), and telling us any other language her staff need. Adding a language = one
  more column in `web/i18n.py`.
- **From the review (see review-findings.md):** the lexicographic objective (#11) remains investigated
  and deferred.

See [[nurse-in-charge-validation]] and [[decisive-recommendations]] in auto-memory.

---

## T0 gate status (checklist §"starting today")

| # | Gate | Status | Closed by |
|---|---|---|---|
| 1 | Git + remote + `.gitignore` | ✅ done | — |
| 2 | Engine is a standalone module | ✅ done | — |
| 3 | Each rule in one place; config is data | ✅ done | **M5** |
| 4 | Formatter + linter + type checker clean | ✅ verified | — |
| 5 | Per-hard-constraint tests + Aranos golden + infeasibility | ✅ done | **M8** |
| 6 | Engine never returns a wrong roster | ✅ (incl. timeout fix) | **M10** |
| 7 | README gets you from zero to running | ✅ done | **M7** |

---

## Verification

After **every** milestone (all must stay green):

```bash
source venv/bin/activate
black --check .
ruff check .
mypy engine/
pytest -q
```

Milestone-specific:
- **M7:** `python examples/run_aranos.py` prints a readable roster.
- **M8:** `pytest tests/test_golden_aranos.py` passes; rendered baseline reviewed and approved.

---

## Out of scope (v1 guardrails — unchanged)

Night duty (v2), maternity-specific midwife floor, any UI / accounts / payments, OCR import,
pay calculation.

**Decided (2026-06-02) — over-staffing accepted for v1.** With a large pool the engine staffs
blocks above target (e.g. 7–11 vs target 4), because the objective penalizes *under*-staffing
(S1) but not *over*-staffing, while S2 pushes every nurse to a full 40h week. Per the nurse-in-
charge's call, this is acceptable for v1 (extra staff on shift is safe, not illegal): **no
over-target penalty is added**, and the M8 golden baseline reflects high coverage. Revisit only
if a later facility wants surplus staff rested instead of worked to 40h.

**Future (onboarding/display) — midwife vs accoucheur label.** Decided (2026-06-03) to
*defer*. A male nurse practising midwifery is an **accoucheur**, a female a **midwife** — the
same clinical role, a gendered title. This is purely a *presentation* of two facts (does the
nurse practise midwifery + their gender), drives **no** scheduling rule, and isn't shown
anywhere in v1 (the renderer never prints midwife status, and `is_midwife` is currently inert
— read by no constraint/objective). When onboarding/display is built: collect `gender` there,
and **derive** the title with a pure helper (e.g. `midwifery_title(nurse)`) — do **not** store
the word or a second boolean (one source of truth). The engine-spec input table lists only
name/rank/midwife-flag, so adding `gender` must also update the spec to keep it authoritative.

**~~Future (settings UI) — lock the legal envelope.~~ ✅ Done in B1 (2026-06-03).** The legal limits
were split out of `FacilityConfig` into the fixed `LegalLimits` / `STATUTORY_LIMITS`, with no storage
column or CLI flag that can weaken them — so a user can never relax a legal rule (brief §5 core trust
property). See the B1 status section above.

**Future (engine + spec) — SRN role varies by facility (raised 2026-06-04, deferred).** Surfaced
when the W1 web grid showed the Aranos SRN at **0 weekly hours**. The spec hard-codes ONE SRN model:
a fixed `4-7` office schedule Mon–Fri, off weekends, outside coverage (spec §1–§2), and the solver
removes any `Rank.SRN` from the decision variables and force-pins that schedule
(`engine/solver.py` ~L60–62, L274–281). Real facilities differ in three ways:
- **(a) clinical SRN** — works normal `Am`/`Pm`/`7-7` shifts like everyone. **Not representable today**
  (the force-pin makes it impossible). This is the real gap.
- **(b) office-only `4-7` SRN** — the **current** model; matches Aranos. Works.
- **(c) no SRN at all** — **already works**: the SRN is only special-cased when present, nothing
  requires one (validation rejects *more than one*, not zero). Verified in `engine/solver.py`.

Generalising (a) is a **spec-first** change (amend the authoritative spec before the engine) and needs
the user's domain calls: is clinical-vs-office a **per-nurse flag or per-facility setting**? does a
clinical SRN **count toward the RN floor (H3) and coverage (S1)**? what are her **paid hours**, and the
default? **Sub-issue (smaller, presentation):** an office `4-7` SRN shows **0 paid hours** — the §2
hours table is silent on `4-7` and the solver sets it to 0 (`weekly_hours[srn] = 0`). Harmless for the
caps (she is not a solver variable), but misleading as a displayed figure on the visual roster; a
display-only fix (show "office"/"—" instead of "0") could land in the web phase without any engine
change. **Plan: finish the web phase, then do (a) as its own engine+spec milestone with the answers
above — do not wedge an engine-rule change into the UI phase.** Origin pattern matches B3 (real
nurse-in-charge feedback → spec amended → engine change). See [[nurse-in-charge-validation]].

**Future — small-team target guidance.** Coverage numbers are ward demand, set per facility —
deliberately *not* a headcount ratio. But for a small team, chasing target 4 can push toward 6-day
weeks, so such a team should set `target = floor`. Consider a heads-up warning when the configured
target is unrealistic for the team's sustainable supply. Not v1.

**Open item to confirm later:** S3 mentions *public-holiday* work for fairness,
but there's no public-holiday input in the model — propose deferring (the Aranos golden week has
no public holiday, so it's unaffected). Minor: `pyproject.toml` mixes `py312`/`py314` targets;
align during M5 if convenient.
