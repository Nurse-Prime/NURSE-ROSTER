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

**Future (settings UI) — lock the legal envelope.** `FacilityConfig` currently bundles facility
settings (coverage target/floor) with legal limits (weekly hours cap, max consecutive days). When
the onboarding/settings UI is built, the legal fields must be read-only — or split into a separate
fixed object — so a user can never weaken a legal rule. That a user *cannot* relax the law is the
core trust property (brief §5, three-layer model).

**Future — small-team target guidance.** Coverage numbers are ward demand, set per facility —
deliberately *not* a headcount ratio. But for a small team, chasing target 4 can push toward 6-day
weeks, so such a team should set `target = floor`. Consider a heads-up warning when the configured
target is unrealistic for the team's sustainable supply. Not v1.

**Open item to confirm later:** S3 mentions *public-holiday* work for fairness,
but there's no public-holiday input in the model — propose deferring (the Aranos golden week has
no public holiday, so it's unaffected). Minor: `pyproject.toml` mixes `py312`/`py314` targets;
align during M5 if convenient.
