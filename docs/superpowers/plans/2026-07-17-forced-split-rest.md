# Forced Split Rest (Stack A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ruling D1 of `docs/superpowers/specs/2026-07-17-understaffing-rulings-design.md` — the engine may split a nurse's rest days **only when the week is otherwise infeasible**, provably minimal, warned by name; the PR #59 Monday-trap refusal becomes this generate-with-warning path.

**Architecture:** `add_h8` returns per-nurse split IntVars (mirroring `add_h9`'s pair vars). Phase A minimizes lexicographically `splits ≫ RN pairs` via exact big-M; both optima are locked as phase-B bounds (decay-proofing, spec §5). Split warnings are derived purely from the stored grid (REST vs REST_REQUESTED/LEAVE states), so view-time recompute needs no new inputs. The diagnosis day-1 "Monday trap" claim is rolled back (no longer provable) and the carry copy tightens to the still-true day-0/streak-6 case.

**Tech Stack:** Python 3.14, OR-Tools CP-SAT, pytest; gates: black, ruff, `mypy engine web app` (NOT `mypy .`).

## Global Constraints

- `./venv/bin/python` always; engine stays UI-agnostic; H10/H7/H5/H6 untouched (law tier).
- A split may NEVER appear on a week solvable without one (phase-A bound must hold under starved time limits — mirror tests/test_two_phase.py's starvation pattern).
- Branch `feat/split-rest` (off origin/main, already created). Commits end with `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`.

---

### Task 1: H8 exemption + two-phase extension

**Files:** Modify `engine/constraints.py` (add_h8), `engine/objective.py` (new weight), `engine/solver.py` (phases + `_solo_feasible`); Test `tests/test_h8_h9.py`, `tests/test_infeasibility.py`.

**Interfaces:** `add_h8(...) -> list[cp_model.IntVar]` (per-nurse split counts); `objective.FORCED_SPLIT_WEIGHT: int`; solver locks `splits_expr <= S*` and `pairs_expr <= P*` before phase B.

- [ ] Step 1 — failing tests (append to tests/test_h8_h9.py):

```python
def test_unforced_week_never_splits_rest(base_nurses: list[Nurse]) -> None:
    """A comfortably-staffed week must keep every nurse's off days in one
    block — the exemption may never fire for convenience (design D1)."""
    result = solve_week(make_input(base_nurses))
    assert isinstance(result, RosterOutput)
    for name, schedule in result.grid.items():
        assert _off_blocks(schedule) <= 1, f"{name} has split rest unforced"


def test_tired_rns_week_generates_with_minimal_splits() -> None:
    """The Onandjokwe class (3 RNs on streak 5) now GENERATES: one split
    frees Monday's RN (rest Sunday alone resets the streak)."""
    team = [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]
    result = solve_week(
        make_input(team, carry_over={"RN_1": 5, "RN_2": 5, "RN_3": 6})
    )
    assert isinstance(result, RosterOutput)
    splits = sum(max(0, _off_blocks(s) - 1) for s in result.grid.values())
    assert 1 <= splits <= 2  # provably >=1 (Monday needs a Sunday-rested RN)


def test_streak_plus_midweek_pin_generates_with_a_split(
    base_nurses: list[Nurse],
) -> None:
    """PR #55's solo-collision refusal (streak 6 + midweek pin) dissolves:
    rest Sunday forms a second block, now allowed because it is forced."""
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            base_nurses,
            carry_over={"EN_4": 6},
            requests=[DayOffRequest(nurse_name="EN_4", date=wednesday)],
        )
    )
    assert isinstance(result, RosterOutput)
    assert result.grid["EN_4"][0] == ShiftState.REST  # Sunday forced by law


def _off_blocks(schedule: list[ShiftState]) -> int:
    off = [not s.is_working for s in schedule]
    return sum(1 for d, o in enumerate(off) if o and (d == 0 or not off[d - 1]))
```

- [ ] Step 2 — run, expect FAIL (weeks 2 and 3 currently refuse).
- [ ] Step 3 — implement:

`engine/constraints.py` — add_h8 returns split vars; allowance becomes `allowance + split`:

```python
def add_h8(...) -> list[cp_model.IntVar]:
    """H8 ... (existing docstring) ...
    Forced-split exemption (design 2026-07-17): each nurse gets a split
    IntVar; the engine may open extra off-blocks only up to it. Phase A
    minimizes total splits lexicographically above RN pairs and the solver
    locks the optimum, so a split exists only when the week has no legal
    arrangement without one. One rest day still gives the legal 36h (H7);
    splits bend comfort, never law."""
    ...
    split_vars: list[cp_model.IntVar] = []
    for n_idx, nurse in enumerate(nurses):
        ... (starts as today) ...
        split = model.new_int_var(0, NUM_DAYS, f"h8_split_n{n_idx}")
        model.add(cp_model.LinearExpr.sum(starts) <= allowance + split)
        split_vars.append(split)
    return split_vars
```

`engine/objective.py` — below `_W_FORCED_PAIR`:

```python
# Splits rank above pairs inside the structural tier (design 2026-07-17 F1):
# rest is closer to the law's spirit than heavy days.
_W_FORCED_SPLIT: int = 50_000
FORCED_SPLIT_WEIGHT = _W_FORCED_SPLIT
```

`engine/solver.py` — capture `splits = add_h8(...)`; build exprs; phase A `model.minimize(splits_expr * _SPLIT_LEX_WEIGHT + pairs_expr)` with module const `_SPLIT_LEX_WEIGHT = 10_000` (exceeds any pairs sum; exact lexicographic); after phase A lock BOTH: `model.add(splits_expr <= round(solver_a.value(splits_expr)))`, same for pairs; phase B objective adds `splits_expr * objective.FORCED_SPLIT_WEIGHT`. `_solo_feasible`: `add_h8` now returns vars — probe stays feasibility-only (splits free there is correct: it must match the full model's semantics). Remove `"H8"` from `_SOLO_RELAXATIONS` and the H8 mechanism branch in `_solo_collision_reason` (H8 can no longer solo-collide).

- [ ] Step 4 — run tests: new ones PASS; run `tests/test_h8_h9.py tests/test_two_phase.py tests/test_forced_pairs.py tests/test_golden_aranos.py -q` — golden must be behaviourally unchanged (zero splits).
- [ ] Step 5 — commit `feat(engine): H8 forced-split exemption — split rest only when the week is otherwise impossible`.

### Task 2: split warning (grid-derived)

**Files:** Modify `engine/warnings.py`; Test `tests/test_output.py` (or warnings' existing test home — follow the file that tests _warn_full_pairs).

- [ ] Step 1 — failing test: tired-RNs week (Task 1 fixture) → `result.warnings` contains an entry naming the split nurse and "split"; unforced week → no split warning; a nurse whose OWN pins split (requests two separate days) → NOT warned (her choice, H2).
- [ ] Step 2 — implement `_warn_split_rest(warnings, grid)` called from `generate_warnings`: per non-SRN nurse, `off = {REST, REST_REQUESTED, LEAVE}` cells, `pin_blocks` from `{REST_REQUESTED, LEAVE}` cells only; if `blocks(off) > max(1, pin_blocks)`: warn — text: `f"{name}'s rest days are split this week ({', '.join(day_labels)}) — the only way to staff this week legally. Each single rest day still gives the legal 36 continuous hours (Labour Act)."` Mirror `_warn_full_pairs`' day-label formatting. No signature change (grid-derivable) — view-time recompute picks it up for free.
- [ ] Step 3 — run; commit `feat(engine): warn each forced rest split by name`.

### Task 3: diagnosis rollback + copy tightening

**Files:** Modify `engine/solver.py` (`_carry_forces_rest` back to 4 args, day-0 only; scan call site; `_no_rn_refusal`/`_floor_refusal` carry copy → "6 days in a row ... must rest on Sunday"), `web/i18n.py` (`no_rn_on_day_carry`/`floor_short_on_day_carry` EN+AF updated to match); Tests: flip `test_carry_forces_rest_knows_the_monday_trap` (day-1 claims removed), flip `test_tired_rns_refusal_names_monday_and_the_rns` + `test_nearly_all_tired_refusal_names_monday_floor_gap` (moved to Task 1 as generate-cases; keep ONE refusal case: all 10 nurses streak-6 → Sunday refusal, `no_rn_on_day_carry`, copy names Sunday + the 6-day law), flip `test_carry_streak_plus_midweek_pin_names_the_nurse` / `test_solo_collision_via_leave_names_the_nurse` / `test_every_solo_stuck_nurse_is_named` (these now generate — delete or repoint at a still-refusable collision: streak 6 + pins Sat+Thu leaves 0 engine rest and H7 collides via H10 — verify empirically; if none remains refusable, keep the tests as generate-assertions).
- [ ] Run full `tests/test_infeasibility.py tests/test_i18n.py tests/test_web.py`; commit `fix(engine): Monday-trap day-1 claim rolled back — splits make it untrue`.

### Task 4: spec amendment + ship

- [ ] Amend `docs/nurse-roster-engine-v1-spec_2.md`: H8 gains the forced-split exemption paragraph (mirroring H9's, referencing design doc + Primus approval 2026-07-17, splits-before-pairs precedence, warning contract); §5 phase-A description updated (lexicographic splits ≫ pairs); §7 warnings list gains forced splits. Do NOT touch the H10 "unpaid" sentence (overtime parked ruling).
- [ ] `git add` design doc + plan + spec; full gate: `./venv/bin/python -m pytest -q` (background the slow engine files), black/ruff/`mypy engine web app`.
- [ ] Commit `docs: H8 forced-split amendment + understaffing rulings design`; push; `gh pr create --base main --title "feat(engine): forced split rest — refused weeks become legal rosters with named warnings"`.

## Self-review
- D1 fully covered (T1 mechanism, T2 warning, T4 spec); refusal-copy truth maintained (T3); unforced-split impossibility tested under both normal and starved solves; golden week byte-stable. Stack B (short-staffed mode) is deliberately NOT here.
