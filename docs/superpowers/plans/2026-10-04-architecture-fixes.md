# Architecture Fixes Implementation Plan

**Goal:** Close the seams found in the 2026-10-04 whole-project review, one fix at a
time, each on its own branch and pull request, merged before the next starts.

**Refactor, not rebuild.** Every fix keeps the engine's rules, the product a nurse
sees, and the meaning of the stored data. The existing test suite is the safety
net; tests are rewritten only where the thing they test is being removed. Two fixes
change behaviour on purpose and say so: fix 2 retires superseded pages, fix 4
migrates the schema.

**Working method, every fix:**

1. Re-read the fix's section below, turn it into a step list, get approval.
2. Branch `fix/N-short-name` from the latest `main`.
3. Implement. `black .`, `ruff check .`, `mypy engine/ app/ web/`. Targeted tests.
4. Push, open a draft PR, let CI run, fix anything red.
5. Review, merge, start the next fix.

**Verification constraint for this session's container:** it has no Python 3.14, no
Docker and no Supabase CLI, so nothing can be run there. Verification is CI on the
PR plus a local run on the developer machine. Fix 1 exists partly to make that loop
short enough to live with.

**Baseline, measured from CI run 37181255268 (2026-10-04):**

| Area | Time |
|---|---|
| whole suite | 78 min, 1 failure |
| `tests/test_web.py` | 40 min |
| `tests/test_sheet.py` | 8 min |
| `tests/test_service.py` | 5 min |
| engine-only test files (15 files) | 24 min |
| store, auth, CLI, observability, i18n, display | under 1 min |

## Global constraints

- Engine layering stays strict: `engine/` never imports `app/` or `web/`; `app/`
  never imports `web/`.
- No scheduling rule changes anywhere in this plan. If a fix appears to need one,
  stop and ask.
- Every PR is green on CI before merge. A cancelled CI run is not green.
- Anything expensive to reverse gets a `docs/decisions/NNN` record in the same PR.
- `docs/rule-index.md`, `DEVELOPER.md` and the spec are updated in the PR that
  moves what they describe.

---

## Fix 0: make `main` green again

**Why first:** `tests/test_service.py::test_end_to_end_weekend_off_forms_across_real_weeks`
fails on every CI run since the deterministic-time change (PR #80 was merged with
its CI run cancelled). Every new PR inherits the red check, so a real failure in a
fix would be invisible.

**Facts.** The single-week sibling `test_completion_gives_sun_mon_off_after_a_teed_up_week`
failed under wall-clock budgets (2026-10-03) and passes under deterministic time
(2026-10-04). The end-to-end test fails under both. It solves two real weeks for a
10-nurse ward through `service.generate_week` with the defaults: a 30-unit budget
and 8 workers.

**Steps.**

- [ ] Reproduce locally:
  `ROSTER_SOLVER_DETERMINISTIC=1 pytest tests/test_service.py -k end_to_end_weekend_off -p no:cacheprovider -s`
  and print both weeks' `solve_stats` and `quality_note`.
- [ ] Decide which of two causes it is:
  - **Budget.** Week 0's phase B stopped early (FEASIBLE with a wide gap, or a
    quality note), so no due nurse was teed up on Fri+Sat and week 1 had nothing to
    complete. The engine is not wrong; the test asserts a *soft* outcome under a
    budget that does not reach it. Fix: store week 0 directly as a canned roster in
    which one nurse rests Fri+Sat, solve only week 1 for real, and assert that she
    gets Sun+Mon off. That asserts the *structural* promise (phase A's completion
    tie-break) instead of the soft tee-up, still runs the whole store → service →
    engine → store path, and halves the test's cost.
  - **Regression.** Week 0 reached OPTIMAL and still nobody teed up, or week 1
    received `prev_weekend_rest` and did not complete. Then S17 regressed in the
    engine: write the focused engine test first, fix, then re-run the end-to-end.
- [ ] PR, CI green, merge.
- [ ] Process note in the PR description: never merge with the CI run cancelled.

**Estimate:** 1 session. **Risk:** low.

---

## Fix 1: inject the solver, make the web tests fast

**Outcome.** `test_web.py` and `test_sheet.py` run in about two minutes instead of
48. The real solver is exercised by the engine suite and by a small, explicit set of
end-to-end tests. CI per PR drops from 78 billed minutes to roughly 30, and the
engine and application suites run as parallel jobs.

**Design.**

- `app/service.py`: declare `SolveWeek = Callable[[RosterInput], RosterOutput | InfeasibleResult]`
  and give `generate_week` a keyword-only `solve: SolveWeek = solve_week`. Remove
  the `num_workers` parameter: a worker cap is a solver setting, so the caller binds
  it with `functools.partial(solve_week, num_workers=n)`. The service stops knowing
  about CP-SAT settings at all.
- `web/__init__.py`: `app.config["SOLVE_WEEK"] = functools.partial(solve_week, num_workers=_solver_workers_from_env())`.
  `web/views.py` passes `solve=current_app.config["SOLVE_WEEK"]` at its one
  remaining call site (two until fix 2 lands).
- `app/cli.py`: keeps the real solver by default.
- `tests/fakes.py` (new):
  - `replay_solver`: returns the real engine's recorded answer for the seeded
    fixture team, with `week_start` taken from the input and `ending_streak`
    recomputed. The recording lives in `tests/fixtures/seeded_week.json`, produced
    once by a small script that runs the real engine in deterministic mode. Every
    existing assertion about the seeded week keeps holding because the grid is
    byte-identical to today's; when the engine's answer for the seed changes, the
    fixture is regenerated on purpose, which is a reviewable diff.
  - `template_solver`: a deterministic standard-week builder for any other team
    (2 fulls, 3 halves, 2 consecutive rests, SRN on 4-7 Mon–Fri), using the
    engine's own `coverage_summary` and `generate_warnings` for the derived fields.
    Covered by its own test so a template change is caught.
  - `refusing(result)` and `timing_out()` factories for the error paths.
- `tests/conftest.py`: the `db` fixture seeds the week through
  `service.generate_week(..., solve=replay_solver)` instead of the CLI; the `client`
  fixture's app gets `SOLVE_WEEK = replay_solver`. The CLI keeps its own tests.
- Tests that must run the real solver carry `@pytest.mark.real_solver` (registered
  in `pyproject.toml`): the seam tests in `test_service.py`, one CLI generate test,
  one web generate smoke test. The 21 tests in `test_service.py` that monkeypatch
  `service.solve_week` pass `solve=` instead.
- `.github/workflows/ci.yml`: split `test` into `test-engine` (no services, the
  pure engine files) and `test-app` (store, service, web, auth, with the Supabase
  stack). Push to `main`: lint plus `test-app` (about 5 minutes). Pull request: all
  jobs, in parallel. This supersedes decision 015 with a new decision record.

**Files.** `app/service.py`, `web/__init__.py`, `web/views.py`, `tests/conftest.py`,
`tests/fakes.py` (new), `tests/fixtures/seeded_week.json` (new),
`scripts/record_seeded_week.py` (new), `tests/test_service.py`, `tests/test_web.py`,
`tests/test_sheet.py`, `tests/test_cli.py`, `pyproject.toml`,
`.github/workflows/ci.yml`, `docs/decisions/016-*.md`, `DEVELOPER.md` §8.

**Proof.** Full suite green; `test_web.py` + `test_sheet.py` under 3 minutes locally;
the three `real_solver` end-to-end tests still pass with the real engine.

**Estimate:** 2 sessions, 2 PRs (1a seam, fakes and fixtures; 1b CI split and the
decision record). **Risk:** low. Two tests assert `"Sunday duty"` on the seeded week;
the replay fixture preserves that.

**Not in this fix:** the engine suite's own 24 minutes. It is many real solves at
up-to-30-unit budgets; trimming per-test budgets is a separate, later tuning job.

---

## Fix 2: one interface, one URL scheme

### 2a: retire the pages the register replaced

Decision 005 made the sheet the interface; the flow it replaced is still live, and a
ward with a team still lands on the old hub.

**Keep:** sheet (+ carry-over and generate), team (read-only, with the rotation
summary), team edit (+ confirm), team delete, weeks (+ bulk and per-week delete),
settings (+ short-staffed), facility and department creation and deletion, the home
facilities list, account, auth, legal and PWA pages.

**Retire:** the facility hub (`facility` becomes a redirect to the sheet, so the home
list and old bookmarks keep working), `generate` with `infeasible.html`, `roster`
(301 to `sheet?week=`), `carry_over`, `nurse_add`, `nurse_edit` (the team editor
already covers add, rename, rank, midwife and remove).

**Delete:** `facility.html`, `generate.html`, `infeasible.html`, `roster.html`,
`carry_over.html`, `nurse_add.html`, `nurse_edit.html`, `_grid.html` (only
`roster.html` used it), and any partial only they used. Prune the i18n keys only
those pages used, and add a test that every catalog key is referenced somewhere.

**Extract:** the generate orchestration (the five-branch error ladder, the solve and
refusal logging, the audit line, the quality-note flash) into one helper
`_run_generate(fac, week, off_values) -> _GenerateOutcome`, so the view is thin and
the ladder exists once.

**Tests.** About 97 tests in `test_web.py` and 19 in `test_sheet.py` target retired
pages. Delete those whose behaviour is gone; port any behaviour the sheet now owns
(carry-over gap, later-week stored, already generated, infeasible hint) to
`test_sheet.py` where it is not already covered; add redirect tests for the two
kept URLs.

**Check before deleting:** what `sw.js` precaches, and that `sitemap.xml` lists
public pages only.

**Estimate:** 2 sessions, 1 PR. **Risk:** low; the deletions are the point and need
sign-off on the retire list.

### 2b: one URL scheme, keyed by id

Every unit route is declared twice today (18 pairs) because a combined facility is
addressed flat and a departmental one nested, and URLs carry user-chosen names.

- Unit routes become `/d/<int:department_id>/...`; facility-level routes become
  `/f/<int:facility_id>/...`. Names are data; ids are addresses.
- `_resolve_department_or_404(department_id)` loads the department and its parent
  and checks the parent's owner against `_owner()`. The kind-versus-URL mismatch
  404s disappear with the duplication.
- `ResolvedUnit.url_kwargs` collapses to `{"department_id": id}`; `_unit_url` stays
  as the one helper; templates' `url_for` calls are updated mechanically.
- The old name-keyed URLs resolve and 301 to the new sheet URL for one release.

**Estimate:** 1 to 2 sessions, 1 PR. **Risk:** low; mechanical, well covered by the
remaining web tests.

---

## Fix 3: `WeekHistory`, one home for what stored weeks contribute

**Problem.** Nine of `RosterInput`'s fifteen fields are facts derived from stored
weeks, four of which only feed warnings. The service derives them at generate time
(`_seam_inputs_for`, `CadenceFacts`) and the web layer re-derives them at view time
(`_prev_saturday_full_for`, `service.cadence_facts_for`), with comments promising the
two agree.

**Design.**

- `engine/model.py`: `@dataclass(frozen=True) class WeekHistory` with the nine
  fields and cold-start defaults. `RosterInput` keeps `week_start`, `nurses`,
  `requests`, `leave`, `limits`, `allow_short_staffed` and gains
  `history: WeekHistory = WeekHistory()`.
- `engine/validation.py`: one `_history_problems(history, names, limits)`.
- `engine/solver.py` reads `roster_input.history.*`; the constraint and objective
  builders keep their signatures.
- `engine/warnings.py`: `generate_warnings(..., history: WeekHistory)` replaces the
  five keyword facts.
- `app/service.py`: one pure `derive_week_history(department, week_start, recent,
  entered_streaks, ever_rostered) -> WeekHistory` and one loader
  `week_history_for(conn, department, week_start)` that wraps it. `generate_week`
  loads the recent weeks once, applies the contiguity policy
  (`CarryOverGapError`) itself, then derives. The view calls the loader.
  `_SeamInputs` and `cadence_facts_for` go; `rotation_summary_for` keeps the
  internal cadence helpers.
- `web/views.py`: `_week_warnings` becomes three lines; `_prev_saturday_full_for`
  is deleted.
- `tests/conftest.py::make_input` builds a `WeekHistory` from its existing keyword
  arguments, so the engine tests barely change. New test: the generate-time and
  view-time paths produce an equal `WeekHistory` for a stored two-week fixture.
- Spec §1 gets one line saying these inputs are grouped as the week's history. No
  rule changes. Decision record.

**Estimate:** 2 sessions, 1 PR (the signature change crosses three layers, so it
cannot be split). **Risk:** low to moderate; wide but mechanical diff.

---

## Fix 4: nurse identity by id

**Problem.** Roster rows store names with no key to the nurse row. A rename rewrites
three tables through staged temporary names, and a departed nurse and a new hire
with the same name silently share one history.

**Migration** (one file, one transaction):

1. `nurse.active boolean not null default true`. Replace the unique constraint on
   `(department_id, name)` with a partial unique index on active rows, so a new hire
   may reuse a departed nurse's name without inheriting her rows.
2. Add `roster_nurse.nurse_id` and `roster_cell.nurse_id` referencing `nurse(id)`
   with `on delete restrict`; backfill by joining on the roster's department and the
   stored name.
3. Reconstruct an inactive `nurse` row for every stored name with no match (nurses
   removed before this migration), rank ~~`EN`~~ **unknown (`NULL`) — amended
   2026-10-07, see the open questions below.** Re-run the backfill.
4. `set not null`; primary keys become `(roster_id, nurse_id)` and
   `(roster_id, nurse_id, day_index)`; drop `nurse_name` from both tables. The name
   now comes from the nurse row, so history shows the current name, exactly what
   today's rename migration produced.
5. Drop the three dead columns: `department.coverage_target`,
   `department.coverage_floor`, `roster.planned_target`.

**Store.** `StoredDepartment.members: list[StoredNurse]` (`id`, engine `Nurse`,
`active`), with `nurses` staying the active engine list. `remove_nurse(s)`
deactivates (hard-deletes only a nurse no roster references). `rename_nurse` is one
UPDATE. `save_team_changes` keeps a staging step for swaps on the `nurse` table only.
`save_roster` maps grid names to ids through the active members and refuses an
unknown name. `_build_stored_roster` joins `nurse` for names.
`names_ever_rostered` becomes id-based; `StoredRoster` loses `planned_target`;
the export drops it and gains a `format` version.

**Engine:** untouched. Names are unique among active nurses, so keying one solve by
name stays sound. Follow-up, not in this plan: give the engine's `Nurse` an opaque id.

**Rollout.** Local `supabase db reset` plus the full suite. Dry run against a copy of
production data. Production: snapshot first, merge to `main` (the GitHub integration
applies the migration), verify row counts with the runbook steps. Rollback is the
snapshot. `test_migration_backfill.py` is rewritten for this migration: departed
names reconstructed, same-name new hire has a distinct history, rename touches one
row. Runbook section and decision record.

**Estimate:** 3 sessions plus a production window, 1 PR. **Risk:** highest in the
plan, because it is data; the snapshot and the dry run are the mitigation.

---

## Fix 5: solver tiers as data

**Problem.** `solve_week` runs up to five sequential solves by hand with four
near-identical status ladders. For a declared facility the tier budgets sum to 1.25
of the limit before phase B's floor, so the 30-second contract can run to about 38.
The diagnosis probes cap each probe but not the total.

**Design.**

- `_Tier(name, expr, tie_break=None)`; `_tiers_for(...)` returns
  `[rn_less, shortfall]` for declared facilities plus `[splits, pairs]`, the pairs
  tier carrying the S17 completion tie-break.
- `_Budget`: a ledger over one deadline. Each tier gets `min(fraction × total,
  remaining − reserve)`; phase B gets `max(remaining, 1.0)`. Spent time is measured
  in the units `_make_solver` limits by, so deterministic mode keeps working.
  Undeclared facilities keep today's slices (0.25 and 0.5) so their search
  trajectory is unchanged; only the declared overflow is fixed.
- `_lock_tiers(model, tiers, budget, num_workers)`: one loop. INFEASIBLE returns
  to the caller for diagnosis; UNKNOWN raises `SolverTimedOut`; otherwise lock
  `expr <= value(expr)`, carry hints forward, record each status. The quality note
  folds "every tier proven" from the recorded statuses.
- `_solo_collision_refusal` gets one overall deadline across all probes.
- `SolveStats` keeps `phase_a_status` as the folded status so the log line is
  unchanged.

**Proof.** The existing engine suite (`test_two_phase`, `test_short_staffed`,
`test_forced_pairs`, `test_h8_h9`, the golden week) passes unchanged. New pure
tests: the ledger's slices never exceed the limit for declared and undeclared
inputs; the probe path is bounded. Spec §5 and the rule index describe the same
order, so they need no change; one decision record for the ledger.

**Estimate:** 2 sessions, 1 PR. **Risk:** moderate; a changed trajectory would
show up in the golden test, which asserts quality rather than an exact grid.

---

## Fix 6: make Row-Level Security bite

**Problem.** Fifteen store functions take bare ids with ownership "enforced
upstream". The app connects as a role that bypasses RLS, so the policies never run.

**Design.**

- Migration: create role `app_user` with `LOGIN NOBYPASSRLS`, member of
  `authenticated`. Its password is set out of band (Supabase SQL editor in
  production; the local stack's seed for development), never committed.
- `store.connect(dsn)` gains `scoped(conn, owner_id)`: a context manager that opens
  a transaction and runs `SET LOCAL ROLE authenticated` and
  `SET LOCAL request.jwt.claims = '{"sub": "<owner>", "role": "authenticated"}'`.
  `auth.uid()` then resolves inside every policy. `web/db.py` wraps each request in
  it; the CLI's `--owner` does the same. The nested `conn.transaction()` blocks in
  the store become savepoints, which psycopg handles.
- `_resolve_department_or_404` keeps its explicit owner check; RLS is the backstop
  that catches a route that forgets it.
- `DATABASE_URL` in Render switches to the session pooler URL for `app_user`.

**Proof.** A two-owner test calls a bare-id store function under owner B's scope
for owner A's department and gets nothing. A test proves that a connection with no
scope set sees no rows (fail closed). The test DSN for the application suite uses
`app_user`; `conftest` keeps the superuser DSN for `TRUNCATE`.

**Estimate:** 1 to 2 sessions plus the production config step, 1 PR. **Risk:**
moderate on the ops side; the local stack reproduces the production roles, which
is the mitigation.

**Built 2026-10-08 (decision 022), with two approved deviations.** No
`SET LOCAL ROLE`: membership of `authenticated` with inherit already carries
the privileges, so the code only sets the owner claim — which also keeps new
code working against the old `postgres` URL while Render's variable is
switched. And the scope is set on the per-request connection rather than
inside a request-long transaction, so a thirty-second solve never sits in an
open transaction; fix 7a's pool must reset it on return. Migrations reach
production by `supabase db push` from the developer's Mac — the GitHub
integration is not on the free plan — pushed from the PR branch *before*
merging, because Render deploys on merge: the fix 4 migration was found
unapplied on 2026-10-08, a day after its code went live.

---

## Fix 7: per-request cost

### 7a: a connection pool

`psycopg_pool.ConnectionPool(min_size=1, max_size=4)` created in `create_app` and
kept on `app.extensions`; `web/db.py` checks a connection out per request, applies
the fix 6 scope, returns it at teardown. New dependency `psycopg[pool]` recorded in
`requirements.txt`.

**Built 2026-10-08 (decision 024), with one addition the plan did not say.**
The pool is built *closed* in `create_app` and opened by the first request of
each worker: Render runs gunicorn with `--preload`, so the factory runs in the
master, and a connection opened there would be shared by every forked worker.
The reset decision 022 deferred here is `RESET ALL` on every return
(`store.clear_scope`), run by `web/db.py` at teardown rather than as the
pool's `reset` hook (which defers the return to a worker thread and made
back-to-back requests open a second connection); proven by
`tests/test_db_pool.py`.

### 7b: batched reads

`load_recent_rosters_before` becomes three queries (rosters, all summaries with
`ANY(%s)`, all cells with `ANY(%s)`) instead of one plus two per week.
`_sheet_context` computes `names_ever_rostered` once. A test counts queries on a
sheet view with 26 stored weeks and asserts a ceiling (about 12, down from about
70).

**Built 2026-10-09.** One assembly path (`_build_stored_rosters`) serves the
single-week loaders and the history loader alike. Measured at the driver, a
sheet view of a stored week with a 26-week history runs 20 statements, down
from about 70: the plan's "about 12" did not count the store's existence
guards (one per `load_carry_over_streaks` / `names_ever_rostered` call, each
read twice: once by the sheet, once by the service's history loader) or the
pool's per-request plumbing (liveness check, owner scope, reset). The test's
ceiling is 24; a per-week read would add 26 and fail it at once.

### 7c: background solve, only on a trigger

Not built now. Revisit when any of these is measured: p95 generate latency above
15 seconds on Render, more than one generate in flight at once in the logs, or more
than 30 active facilities. The design to use then (a job row, a worker process on
Render, a polling page) is recorded in a decision record so it is not re-derived.

**Estimate:** 1 to 2 sessions, 2 PRs. **Risk:** low.

---

## Fix 8: de-narrate the code

**Rules.** A comment states the invariant, never the date it was decided. History
moves to `docs/decisions/NNN`, creating records for the most-cited rulings that lack
one. A docstring is one line of what, plus why only when it is not obvious, citing
spec rule ids and decision numbers. Comments that restate the code are deleted.

**Guard.** `tests/test_code_hygiene.py` fails if any source file under `engine/`,
`app/` or `web/` contains a date in `YYYY-MM-DD` form. Target: prose share from
38% of non-blank lines to about 20%, and zero dated citations (101 today).

**Order.** Engine (`objective`, `solver`, `constraints`, `warnings`, `model`), then
`app/` (`service`, `store`), then `web/` (`views`, `__init__`). One PR per layer,
comment-only diffs, so each is reviewable.

**Optional, separate PR:** `docs/build-plan.md` keeps only what is next; the M, P
and W history moves to `docs/history/build-log.md`; the README points at
`DEVELOPER.md`.

**Engine layer built 2026-10-10 (decision 025).** The guard
`tests/test_code_hygiene.py` scans `engine/` and matches real calendar dates
only, so the invalid example date in `app/cli.py` stays once `app/` joins.
Decision 003's "says so and dates it" is amended by 025; the rulings the
engine cited by date got records 026 (standard week), 027 (understaffing)
and 028 (plain refusals, quality note), and every citation now names a
decision number or spec rule id. Proven comment-only: the token stream with
comments and docstrings removed is identical before and after, for every
engine file. Dated citations in `engine/`: 54 to 0. Prose share: 35% to 29%,
not the 20% estimated above. Decision 003 requires a docstring on every
function, class and module, including one-line helpers, and that floor is
most of the gap; reaching 20% means relaxing 003, which is the user's call
before the `app/` and `web/` PRs.

**App layer built 2026-10-10.** The user kept decision 003 as is. The guard
now scans `app/` too. Dated citations in `app/`: 19 to 0; prose share 40% to
36%, the same token-stream proof as the engine layer. The one example in
`app/cli.py` that quoted a valid date beside the invalid one was reworded to
describe the message instead of showing it, since a valid date in prose is
exactly what the guard forbids. Rulings cited route to decisions 008 (the
joiner), 010 (the Team-page summary), 016 (the injected solver), 020, 026
and 027; two stale narratives (the CLI owner "until P3 logins", the
carry-over "read only for the first week") now state what the code does.

**Web layer built 2026-10-10; fix 8 complete.** The guard now scans every
source root. Dated citations in `web/`: 28 to 0; prose share 31% to 29%,
same token-stream proof. The security-audit and first-external-user notes
became plain invariant statements with no record of their own; the
sheet-design citations route to decisions 004, 005, 006, 007 and 008, the
solver-decay ones to 028, the standard-week and declaration ones to 026 and
027, and the logging ones to 002. Across all three layers: 101 dated
citations to 0, prose share 35% to 31%.

**The optional history split built 2026-10-10.** `docs/build-plan.md` now
holds only what is next, grouped by what each item waits on; the old plan
moved verbatim to `docs/history/build-log.md`. The README's status paragraph,
which still said hosting and secrets "come next", now describes the live
product and points at `DEVELOPER.md`.

**Estimate:** 3 sessions, 3 to 4 PRs. **Risk:** none to behaviour; review-heavy.

---

## Not in this plan

- The engine suite's own 24 minutes (per-test budget tuning).
- Giving the engine's `Nurse` an id (follows fix 4 naturally, later).
- Removing the `srn_name` sentinel threaded through `engine/warnings.py`.
- Re-verifying the Supabase token on every request instead of trusting the signed
  session cookie (decision 012 lists it as a later round).

## Decisions needed before fix 0 starts

1. **Branches.** One branch and PR per fix (`fix/0-green-main`,
   `fix/1-inject-solver`, ...) merged in order, or everything on the one designated
   branch in sequential commits. The first is recommended.
2. **A scratch environment in the cloud container** for running the engine tests
   there. CLAUDE.md says never to create a second environment; without one, nothing
   in this plan can be executed locally in that container, and CI plus your machine
   are the only verification.
3. **Fix 7c** now, or on the trigger.
4. **Fix 2a's retire list**, especially `nurse_add` and `nurse_edit` folding into
   the team editor and the roster page folding into the sheet.
5. **Fix 4's reconstruction rule** — *settled 2026-10-07 during the build*: departed
   nurses whose rows were deleted before the migration come back as inactive rows
   with rank **unknown (NULL)**, not `EN`. The plan's `EN` was rejected: the tool
   does not know a departed nurse's rank and must not invent one; inactive rows
   never reach the engine, so nothing needs the value.

**Total estimate:** 17 to 20 sessions across 13 to 15 PRs, in this order:
0, 1a, 1b, 2a, 2b, 3, 4, 5, 6, 7a, 7b, 8 (per layer).
