# Whole-app review — findings & punch-list (2026-06-06)

A senior-level review of the full project (engine, app, web, tests, docs). Each item
has a severity and a status. Items fixed on branch `fix/review-findings` are marked
**[fixed]**; deliberate deferrals are marked **[milestone]** with the reason.

Severity: **P0** correctness (breaks "never a wrong roster") · **P1** robustness /
process · **P2** security / data-integrity / architecture · **P3** tests / polish.

## P0 — correctness

| # | Finding | File(s) | Status |
|---|---------|---------|--------|
| 1 | **SRN's own D(r)/leave silently ignored** — she is hard-pinned to `4-7` Mon–Fri; her pins are dropped by `pinned_cells` and never enforced, and validation accepts them. Roster shows her working on a leave day. | `engine/solver.py`, `engine/pins.py` | **[fixed]** honour SRN pins in extraction (applies H2 to her row) |
| 2 | **Web masks every validation error as "this week is already done"** — `InvalidRosterInput` is a `ValueError`, caught by the duplicate-week handler first. Trigger: facility with floor>target. | `web/views.py`, `app/service.py`, `engine/config.py` | **[fixed]** dedicated `RosterExistsError` + floor≤target form guard |
| 3 | **Rename-by-remove+re-add zeroes carry-over** → can recreate the >6-day run the product prevents. | `app/store.py`, `app/cli.py`, `web/views.py` | **[fixed]** (user-authorized) `store.rename_nurse` migrates the name across `nurse` + `roster_nurse` + `roster_cell` atomically, so the carry-over seam survives a rename; exposed via CLI `rename-nurse` and the team edit form |

## P1 — robustness / error paths / process

| # | Finding | File(s) | Status |
|---|---------|---------|--------|
| 4 | `**request.form` splat → 500 on a form field named `error`/`name`/… | `web/views.py` | **[fixed]** |
| 5 | `sqlite3.OperationalError` ("database is locked") → CLI stack trace | `app/cli.py` | **[fixed]** caught + distinct exit codes |
| 6 | PWA routes 500 under `python -O` (`assert static_folder` stripped) | `web/views.py` | **[fixed]** abort(500) |
| 12 | **CLAUDE.md `@`-imports point at non-existent files** — the "authoritative" spec/brief/checklist never auto-load | `CLAUDE.md`, `engine/constraints.py` | **[fixed]** |

## P2 — security / data-integrity / architecture

| # | Finding | File(s) | Status |
|---|---------|---------|--------|
| 7 | No WAL journal mode — web layer hits "database is locked" under concurrency | `app/store.py` | **[fixed]** |
| 8 | No CSRF / security headers — risky once tunnelled (delete-nurse via cross-origin POST) | `web/__init__.py` | **[fixed]** security headers + Origin check + a stateless double-submit CSRF token on every mutating form |
| 9 | No schema migration (`CREATE TABLE IF NOT EXISTS`, no `user_version`) — a future column silently breaks existing DBs | `app/store.py` | **[fixed]** `user_version` + migration scaffold |
| 10 | `/sw.js` served without `Cache-Control: no-cache` — stale shell behind a proxy | `web/views.py` | **[fixed]** |
| 11 | Objective is a single weighted sum, not lexicographic — spec's "≫" priority only approximate; bites at large pool sizes; validated only on the 18-nurse Aranos week | `engine/objective.py` | **[milestone]** investigated: strict-lexicographic weights scale ~N⁴ (10¹⁰⁺ coefficients) and multi-solve is ~7× slower — both risk the validated engine for a problem that can't occur at real facility sizes. Documented in code; proper fix (hierarchical solve) scheduled, not rushed |

## P3 — tests

| # | Finding | Status |
|---|---------|--------|
| T1 | Zombie test for a deleted route (always green) | **[fixed]** removed |
| T2 | Seam never verified end-to-end for H7 legality through store→service→engine | **[fixed]** added |
| T3 | `SolverTimedOut` untested anywhere | **[fixed]** added |
| T4 | Hard-constraint tests positive-only / read derived structs not the grid | **[partly fixed]** tightened the weakest |

## Product-level — deferred milestones (not faked)

- **i18n / multilingual UI.** **[done]** Dependency-free catalog (`web/i18n.py`) + a
  `t()` helper + a per-device **English / Afrikaans** toggle; every UI surface
  translated. The **Afrikaans is a first draft for the nurse-in-charge to correct**
  (terms flagged `# review` in the catalog). Remaining English (follow-ups): deep
  store/engine exception text and `strftime` date abbreviations.
- **Clinical-SRN model + SRN `0` paid-hours display.** Already in build-plan as
  spec-first deferrals. **[milestone]**
- **Lexicographic objective** (see #11) — investigated and deliberately not rushed;
  proper fix is a hierarchical solve, scheduled for if/when a facility size needs it. **[milestone]**
