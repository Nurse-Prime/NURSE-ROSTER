# The first roster is a handover — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A unit's first roster generates even when the paper roster left nurses past 6 days in a row: an inherited run may continue only as far as staffing forces, proven minimal, warned per nurse; from the second roster on H7 is absolute.

**Architecture:** One derived fact, `WeekHistory.handover` (no stored week before this one), set by `app/service.derive_week_history` and read by both the solve and the view-time warnings (decision 019). In handover mode `add_h7` drops only the seam windows (those containing carried-in days) and returns per-day "inherited-overrun" indicators; the solver adds them as a phase-A tier between the declared tiers and rest splits. The diagnosis stops treating carry-over as forcing rest. A new warning walks the grid and names each overrun.

**Tech Stack:** Python 3.14, OR-Tools CP-SAT, Flask, pytest (local Supabase for `db` tests).

**Spec:** `docs/nurse-roster-engine-v1-spec_2.md` — H7 "Handover exemption", §5 "first roster carries one more tier", §7 warning order, §10 "The first week is a handover". Decision: `docs/decisions/040-the-first-roster-is-a-handover.md`.

## Global Constraints

- Handover = **no stored week precedes `week_start`** (`prior is None` in `derive_week_history`). Never a setting, never user-toggled.
- Windows wholly inside the week stay hard in every mode: the engine never creates a run over `limits.max_consecutive_days`.
- An overrun day = a worked day `d` of the carried-in run (Sun..d all worked) with `streak + d + 1 > limits.max_consecutive_days`. Never write a literal 6.
- Tier order: `rn_less` (declared) ≫ `shortfall` (declared) ≫ `overrun` (handover) ≫ `splits` ≫ `pairs`. A tier exists only where it applies; a non-handover week builds no new variables (byte-identical).
- `objective.FORCED_OVERRUN_WEIGHT = 200_000` (between short 1_000_000 and split 50_000). `_OVERRUN_FRACTION = 0.25`.
- Transfer-ins in later weeks are **not** covered (spec H7).
- Warning copy (exact): `f"{name}: works {days} past the legal 6 days in a row — a run carried in from the previous roster, continued only because this week could not be staffed otherwise; first day off: {rest}"` where `days` is `", ".join` of `_DAY_NAMES`, `rest` the `_DAY_NAMES` entry of her first non-working day. Raised **first** in `generate_warnings`. (The "6" in the copy is display text; the logic reads `max_consecutive_days`.)
- Venv only (`venv/bin/…`). black, ruff, mypy clean. No new dependencies. No DB migration.

## Review Focus

1. **A first week that is coverable without extending anyone** (one nurse at 6, a full team). Expected: she rests Sunday exactly as today, zero overrun warnings. *(Task 3 test; the existing `test_onboarding_streak_forces_rest_in_first_week` must also stay green.)*
2. **The second roster after a handover.** Expected: `handover` is False and a nurse ending week 1 on a long run is forced to rest — H7 absolute. *(Task 1 test.)*
3. **A pinned Sunday (D(r) or leave) for a nurse at 6.** Expected: the pin wins, she is off, no overrun counted or warned. *(Task 3 test.)*
4. **Viewing the stored first week later** (re-render, print). Expected: the overrun warning still shows, because view time re-derives `handover` from the same loader. *(Task 4 test.)*
5. **Declared facility on its first roster.** Expected: tiers run `rn_less, shortfall, overrun, splits, pairs` — a short block is minimised before an extension. *(Task 3 test on `_tiers_for` names.)*

---

### Task 1: `WeekHistory.handover`, derived by the service

**Files:**
- Modify: `engine/model.py` (`WeekHistory`, ~line 150)
- Modify: `app/service.py` (`derive_week_history`, ~line 255–330)
- Test: `tests/test_service.py`

**Interfaces:**
- Produces: `WeekHistory.handover: bool = False` — comment: `# True when no stored week precedes this one: the unit's first roster (H7 handover exemption, decision 040).`

- [ ] **Step 1: Write the failing tests** (db tests, use the file's `_save_unit`, `_output`, `_week`, `solo_facility`):

```python
def test_the_first_roster_is_a_handover(conn, solo_facility) -> None:
    seen: dict[str, RosterInput] = {}
    def fake(ri):  seen["ri"] = ri; return _output(ri.week_start, {"A": 1})
    service.generate_week(conn, solo_facility, _week(0), solve=fake)
    assert seen["ri"].history.handover is True

def test_the_second_roster_is_not_a_handover(conn, solo_facility) -> None:
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 6}))
    # ...generate _week(1) with fake...
    assert seen["ri"].history.handover is False
    assert seen["ri"].history.carry_over == {"A": 6}

def test_the_stored_first_week_is_still_viewed_as_a_handover(conn, solo_facility) -> None:
    store.save_roster(conn, solo_facility, _output(_week(0), {"A": 1}))
    department = store.load_department(conn, solo_facility)
    assert service.week_history_for(conn, department, _week(0)).handover is True
    assert service.week_history_for(conn, department, _week(1)).handover is False
```

- [ ] **Step 2: Run, expect FAIL** — `venv/bin/pytest tests/test_service.py -k handover -v` → `AttributeError: ... 'handover'`.
- [ ] **Step 3: Implement** — add the field; in `derive_week_history` pass `handover=prior is None` to `WeekHistory(...)`. Add one docstring sentence: "With no stored week before it the week is a handover (decision 040)."
- [ ] **Step 4: Run, expect PASS**, plus `venv/bin/pytest tests/test_service.py -k "cold_start or generation_and_the_view" -v` still green.
- [ ] **Step 5: Commit** — `feat: derive WeekHistory.handover for a unit's first roster (decision 040)`

---

### Task 2: `add_h7` handover mode returns inherited-overrun indicators

**Files:**
- Modify: `engine/constraints.py` (`add_h7`, line 155)
- Create: `tests/test_handover.py` (engine-only tests; module docstring cites decision 040)

**Interfaces:**
- Produces: `add_h7(model, shift_vars, nurses, carry_over, limits, *, handover: bool = False) -> list[cp_model.IntVar]` — one indicator per (nurse, overrun-eligible day); `[]` when `handover` is False.

- [ ] **Step 1: Write the failing tests** — build a one-nurse model with `_make_vars`/`add_h1` style helpers (copy the pattern `_solo_feasible` uses in `engine/solver.py`), then:
  - `test_without_handover_a_capped_streak_still_forces_sunday_rest`: streak 6, `handover=False`, add `work[0] == 1` → INFEASIBLE; return value `== []`.
  - `test_handover_lets_a_capped_streak_work_sunday_and_counts_it`: streak 6, `handover=True`, force Sun worked, Mon rest → FEASIBLE and `sum(indicators) == 1`.
  - `test_handover_never_allows_a_new_run_inside_the_week`: streak 0, `handover=True`, force all 7 days worked → INFEASIBLE.
  - `test_handover_counts_only_days_beyond_the_limit`: streak 4, `handover=True`, force Sun–Wed worked, Thu rest → `sum(indicators) == 2` (Tue is day 7, Wed day 8).
- [ ] **Step 2: Run, expect FAIL** — `venv/bin/pytest tests/test_handover.py -v`.
- [ ] **Step 3: Implement.** In the window loop, `if handover and fixed > 0: continue` (seam windows only). Then, when `handover and streak > 0`, build the leading-run indicators exactly:

```python
lead = model.new_bool_var(f"lead_n{n_idx}_d{d}")
for k in range(d + 1):
    model.add(lead <= is_working[k])
model.add(lead >= sum(is_working[: d + 1]) - d)
if streak + d + 1 > max_consec:
    overruns.append(lead)
```

  Comment the why in one line: `# Handover (decision 040): a carried-in run may continue, counted and minimised; in-week windows stay hard.` Update the docstring.
- [ ] **Step 4: Run, expect PASS**; also `venv/bin/pytest tests/test_hard_constraints.py -k h7 -v`.
- [ ] **Step 5: Commit** — `feat(engine): H7 handover mode counts inherited-overrun days`

---

### Task 3: The overrun tier, phase B weight, and the diagnosis

**Files:**
- Modify: `engine/objective.py` (add `FORCED_OVERRUN_WEIGHT` beside the other forced weights, with a one-line why)
- Modify: `engine/solver.py` — `solve_week` (pass `handover=roster_input.history.handover` to `add_h7`, keep its return), `_tiers_for`, phase-B `model.minimize`, `_diagnose_infeasibility`, `_carry_forces_rest`, `_solo_feasible`, `_solo_collision_refusal`; add `_OVERRUN_FRACTION = 0.25`.
- Test: `tests/test_handover.py`

**Interfaces:**
- Consumes: `add_h7(..., handover=...) -> list[IntVar]` (Task 2), `WeekHistory.handover` (Task 1).
- Produces: `_tiers_for(declared: bool, rn_less_expr, shortfall_expr, overrun_expr: cp_model.LinearExpr | None, splits_expr, pairs_expr, completion_misses) -> list[_Tier]` — inserts `_Tier("overrun", overrun_expr, _OVERRUN_FRACTION)` after the declared tiers when `overrun_expr is not None`. `_diagnose_infeasibility(..., *, allow_short_staffed: bool = False, handover: bool = False)`. `_carry_forces_rest(nurse_name, day_idx, carry_over, limits, handover: bool) -> bool` returns False under handover.

- [ ] **Step 1: Write the failing tests** (real solver, `samples.aranos.aranos_input`, `dataclasses.replace` on `history`):
  - `test_a_handover_week_with_the_floor_at_the_limit_generates`: every floor EN at 6, `handover=True` → `RosterOutput`; assert every in-week 7-day window legal and the number of capped ENs working Sunday equals the forced minimum (3 − Sunday-available non-capped staff, computed in the test from the input).
  - `test_the_same_week_without_handover_is_still_refused`: same input, `handover=False` → `InfeasibleResult` with `reason_key == "floor_short_on_day_carry"`.
  - `test_a_coverable_handover_week_extends_nobody`: one RN at 6, `handover=True` → her Sunday is not working.
  - `test_a_pinned_sunday_beats_the_handover`: one EN at 6 with a `DayOffRequest` on Sunday, `handover=True` → her Sunday is `REST_REQUESTED`.
  - `test_tier_order_on_a_declared_first_roster`: `[t.name for t in _tiers_for(True, e, e, e, e, e, [])] == ["rn_less", "shortfall", "overrun", "splits", "pairs"]`, and with `overrun_expr=None` the `"overrun"` name is absent.
- [ ] **Step 2: Run, expect FAIL** — `venv/bin/pytest tests/test_handover.py -v`.
- [ ] **Step 3: Implement** the interfaces above. `overrun_expr = cp_model.LinearExpr.sum(overruns) if roster_input.history.handover else None`; phase B adds `overrun_expr * objective.FORCED_OVERRUN_WEIGHT` only when not None. Thread `handover` into the solo probe's `add_h7` call. Update `_tiers_for`'s docstring with the new order. `_quality_note` stays unchanged.
- [ ] **Step 4: Run, expect PASS**; then `venv/bin/pytest tests/test_two_phase.py tests/test_short_staffed.py tests/test_infeasibility.py tests/test_solver_budget.py tests/test_golden_aranos.py -v` green (non-handover byte-identical).
- [ ] **Step 5: Commit** — `feat(engine): inherited-overrun phase-A tier on a handover week`

---

### Task 4: The warning, on screen and on the printed sheet

**Files:**
- Modify: `engine/warnings.py` (new `_warn_inherited_overrun`, called first in `generate_warnings` when `history.handover`)
- Modify: `docs/rule-index.md` (H7 row: add "handover exemption, decision 040"; tier table: new row "Inherited-overrun days (H7) — a unit's first roster only" between rows 2 and 3, renumber)
- Test: `tests/test_handover.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `WeekHistory.handover`, `WeekHistory.carry_over`.
- Produces: `_warn_inherited_overrun(warnings: list[str], grid: dict[str, list[ShiftState]], srn_name: str, carry_over: dict[str, int], max_consecutive: int) -> None` — pass `STATUTORY_LIMITS.max_consecutive_days` from `generate_warnings`.

- [ ] **Step 1: Write the failing tests:**
  - `test_overrun_warning_names_days_and_first_day_off`: grid `{"E": [PM, AM, REST, REST, FULL, AM, FULL]}`, carry `{"E": 6}`, `handover=True` → warnings[0] equals the exact copy with `days="Sun, Mon"`, `rest="Tue"`.
  - `test_no_overrun_warning_outside_a_handover`: same grid, `handover=False` → no line contains `"past the legal 6 days"`.
  - `test_no_overrun_warning_when_she_rests_sunday`: carry 6, Sunday REST, `handover=True` → none.
  - In `tests/test_web.py`, following `test_the_overdue_sunday_warning_reaches_the_sheet`: `test_the_handover_warning_reaches_the_sheet` — store a first week whose grid works a capped nurse on Sunday (last-off answer "longer ago"), GET the sheet and the print view, assert the copy appears in both.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** — walk each non-SRN nurse with `streak = carry_over.get(name, 0) > 0`: for `d` while `grid[name][d].is_working`, collect `d` when `streak + d + 1 > max_consecutive`; if any, append the copy. Update the rule index.
- [ ] **Step 4: Run, expect PASS** — `venv/bin/pytest tests/test_handover.py tests/test_web.py -k "handover or overdue" -v`.
- [ ] **Step 5: Commit** — `feat: warn each inherited run a handover week continues`

---

### Task 5: Docs, gates, full suite

**Files:** `docs/nurse-roster-engine-v1-spec_2.md`, `docs/decisions/040-the-first-roster-is-a-handover.md` (both already drafted with this plan — commit them here if not yet committed).

- [ ] **Step 1:** `venv/bin/black --check . && venv/bin/ruff check . && venv/bin/mypy .` → all clean.
- [ ] **Step 2:** Full suite in the background (≈3–4 h): `venv/bin/pytest -q` → 0 failures. Report the actual tail of the output.
- [ ] **Step 3:** Re-run the Aranos probe that reproduced the bug (all 12 ENs at 6 → previously refused): through `service.generate_week` on a fresh unit it now returns a roster with overrun warnings.
- [ ] **Step 4: Commit** — `docs: H7 handover exemption (spec + decision 040)`; push and open the PR only when Primus says so.
