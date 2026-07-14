# Standard-Week Law Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every nurse works exactly the standard legal week (2 fulls + 3 halves + 2 consecutive rest days = 40h, pro-rated on leave weeks) or the engine refuses with reasons; the coverage target and all its machinery are removed.

**Architecture:** Promote soft S2 to hard constraint H10 and delete S1 + the configured target; repurpose the existing two-phase lexicographic solve so phase A minimizes forced RN adjacent-full pairs (the 2-RN exemption) instead of S1+S2; repurpose `engine/capacity.py` from advisory arithmetic to pre-solve refusal checks; sweep target/floor configuration out of store, service, web, templates, and i18n (the staffing floor becomes fixed law: `LegalLimits.coverage_floor = 3`).

**Tech Stack:** Python 3.14, OR-Tools CP-SAT, Flask + Jinja, psycopg/Postgres (local Supabase stack for tests), pytest.

**Spec:** `docs/superpowers/specs/2026-07-14-standard-week-law-design.md` (approved). Engine rule source: `docs/nurse-roster-engine-v1-spec_2.md`.

## Global Constraints

- Always use `./venv/bin/python` / `./venv/bin/pytest` — never the system Python, never a new environment.
- Tests need the local Supabase stack: `colima start && supabase start` (conftest exits with a friendly hint if it's down).
- Code must pass `./venv/bin/black .`, `./venv/bin/ruff check .`, and the type checker clean; type hints everywhere.
- One source of truth per rule; comment the *why* for domain rules with spec references (e.g. "spec H10").
- No dead or commented-out code committed. When this plan deletes a feature, delete its tests, templates, and i18n keys in the same task.
- Branch: `feat/standard-week-law` (already created; spec committed as c946c2d). Small commits, meaningful messages, each ending with `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`.
- The full suite must be green at the end of Tasks 3 and 4. Tasks 1–2 are engine-internal; the one deliberately-deferred red is the golden snapshot (explicitly skipped in Task 1, re-blessed in Task 4) — nothing else may be left failing.
- Legacy DB columns (`department.coverage_target`, `department.coverage_floor`, `roster.planned_target`) are **kept, not migrated**: inserts write the old defaults (4, 3) and constant 3 respectively, with a comment naming this design doc; physical drop is a later housekeeping migration. **No new migration in this plan.**

---

### Task 1: Engine — H10 hard counts, RN-pair phase, S1/S2 removal

**Files:**
- Modify: `engine/constraints.py` (add `add_h10`, rewrite `add_h9`)
- Modify: `engine/solver.py` (call H10, new phase A/B objectives, quality note, extraction)
- Modify: `engine/objective.py` (delete `count_terms`/`_s1_coverage_deficit`/`_s2_pattern_deviation`, add `_W_FORCED_PAIR`, update docstrings)
- Modify: `engine/warnings.py` (floor wording, pair warnings, shortened-week wording, `rn_names` param)
- Create: `tests/test_h10.py`
- Create: `tests/test_forced_pairs.py`
- Modify: `tests/test_two_phase.py`, `tests/test_golden_aranos.py`, plus any suite test asserting >40h scarcity behavior (known suspects: `tests/test_service.py` 2-RN regression, `tests/test_edge_cases.py`, `tests/test_spread.py`)

**Interfaces:**
- Consumes: existing `ShiftVars`, `pinned_cells`, `RosterInput` (`.config` stays for now — `coverage_target` becomes unread, `coverage_floor` still feeds H4).
- Produces: `add_h10(model, shift_vars, nurses, requests, leave, week_start) -> None`; `add_h9(...) -> list[cp_model.IntVar]` (RN pair indicator vars); `H10_COUNTS_BY_WORKABLE_DAYS: dict[int, tuple[int, int]]`; `generate_warnings(grid, weekly_hours, coverage, config, srn_name, rn_names: set[str] | None = None)` (keyword default keeps web callers compiling until Task 3).

- [ ] **Step 1: Write the failing H10 tests** — `tests/test_h10.py`:

```python
"""H10 — the standard week is hard law (spec H10, design 2026-07-14).

Every nurse works exactly the counts her workable days allow: 2F+3H on a free
week, pro-rated by the H10 table when pins/leave shorten it. No week exceeds
40 paid hours, ever.
"""

import datetime

from engine.config import FacilityConfig
from engine.model import (
    DayOffRequest,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week

WEEK = datetime.date(2026, 7, 19)  # a Sunday

# 8 nurses (3 RN + 5 EN): comfortably feasible at floor 3 with zero slack drama.
TEAM = [
    Nurse("Anna", Rank.RN),
    Nurse("Beata", Rank.RN),
    Nurse("Cecilia", Rank.RN),
    Nurse("Dora", Rank.EN),
    Nurse("Elina", Rank.EN),
    Nurse("Frieda", Rank.EN),
    Nurse("Gisela", Rank.EN),
    Nurse("Hilma", Rank.EN),
]


def _solve(requests=(), leave=()) -> RosterOutput:
    result = solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=TEAM,
            carry_over={},
            requests=list(requests),
            leave=list(leave),
            config=FacilityConfig(),
        )
    )
    assert isinstance(result, RosterOutput), getattr(result, "reason", result)
    return result


def _counts(schedule: list[ShiftState]) -> tuple[int, int]:
    fulls = sum(s is ShiftState.FULL for s in schedule)
    halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in schedule)
    return fulls, halves


def test_free_week_is_exactly_standard_for_everyone() -> None:
    out = _solve()
    for name, schedule in out.grid.items():
        assert _counts(schedule) == (2, 3), name
        assert out.weekly_hours[name] == 40, name


def test_no_week_ever_exceeds_40_hours() -> None:
    # One nurse pinned off two days: everyone else still standard, nobody >40h.
    reqs = [
        DayOffRequest("Dora", WEEK + datetime.timedelta(days=2)),
        DayOffRequest("Dora", WEEK + datetime.timedelta(days=3)),
    ]
    out = _solve(requests=reqs)
    assert all(h <= 40 for h in out.weekly_hours.values())


def test_prorated_counts_by_workable_days() -> None:
    # Leave Mon–Wed leaves Elina 4 workable days -> 2F + 2H = 34h (spec H10 table).
    leave = [
        LeaveEntry(
            "Elina",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=3),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Elina"]) == (2, 2)
    assert out.weekly_hours["Elina"] == 34


def test_one_workable_day_is_a_single_full() -> None:
    # Leave Mon–Sat leaves Frieda only Sunday -> 1 full, 11h (spec H10 table).
    leave = [
        LeaveEntry(
            "Frieda",
            WEEK + datetime.timedelta(days=1),
            WEEK + datetime.timedelta(days=6),
            LeaveType.ANNUAL,
        )
    ]
    out = _solve(leave=leave)
    assert _counts(out.grid["Frieda"]) == (1, 0)
    assert out.weekly_hours["Frieda"] == 11
```

- [ ] **Step 2: Run to verify they fail**

Run: `./venv/bin/pytest tests/test_h10.py -q`
Expected: FAIL — under soft S2 a scarcity-free week likely already gives 2F/3H, so at minimum `test_no_week_ever_exceeds_40_hours` and the pro-rated tests fail (soft S2 permits other mixes; nothing pro-rates today). If any test passes by luck, keep it — it pins the law.

- [ ] **Step 3: Implement `add_h10` in `engine/constraints.py`** (below `add_h9`):

```python
# H10 exact weekly counts by workable days (spec H10, promoted from soft S2 on
# 2026-07-14). Derived from 11f + 6h <= 40 and f + h <= min(workable, 5) at
# maximum presence — the same table engine/capacity.py used as advice before
# the promotion. (fulls, halves) per workable-day count.
H10_COUNTS_BY_WORKABLE_DAYS: dict[int, tuple[int, int]] = {
    0: (0, 0),
    1: (1, 0),
    2: (1, 1),
    3: (2, 1),
    4: (2, 2),
    5: (2, 3),
    6: (2, 3),
    7: (2, 3),
}


def add_h10(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
) -> None:
    """H10: each nurse works exactly the standard week her workable days allow.

    2F + 3H (40h) on a free week, pro-rated by the table above when D(r) pins
    or leave shorten it. Hard on purpose: extra hours at an MoHSS facility are
    unpaid, so the engine may never trade anyone's standard count against
    coverage (spec H10; design doc 2026-07-14). Understaffing surfaces as an
    honest refusal instead (engine/capacity.py precheck + solver diagnosis).
    """
    pins = pinned_cells(requests, leave, nurses, week_start)
    for n_idx, nurse in enumerate(nurses):
        pinned_days = {d for (name, d) in pins.all if name == nurse.name}
        fulls, halves = H10_COUNTS_BY_WORKABLE_DAYS[NUM_DAYS - len(pinned_days)]
        model.add(
            sum(shift_vars[n_idx][d][ShiftState.FULL] for d in range(NUM_DAYS))
            == fulls
        )
        model.add(
            sum(
                shift_vars[n_idx][d][s]
                for d in range(NUM_DAYS)
                for s in (ShiftState.AM, ShiftState.PM)
            )
            == halves
        )
```

- [ ] **Step 4: Rewrite `add_h9` in `engine/constraints.py`** (replace the whole function; it now returns the RN pair vars):

```python
def add_h9(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    prev_saturday_full: dict[str, bool],
) -> list[cp_model.IntVar]:
    """H9: no 7-7 on adjacent days — absolute for ENs, minimized for RNs.

    The adjacency ban is our comfort rule, not the Labour Act (19:00 -> 07:00
    is exactly the 12h legal rest). Under hard H10 a 2-RN ward has no legal
    week without RN pairs: covering the other RN's consecutive rest days takes
    two adjacent fulls. Ruling 2026-07-14 (spec H9 amendment): EN pairs stay
    hard-banned; RN pairs become indicator variables that phase A minimizes to
    their forced minimum — provably 0 whenever RN supply has slack — and every
    realized pair is warned on the roster. The seam case (stored previous
    Saturday full, this Sunday full) counts as a pair the same way. Returns
    the RN pair vars for the solver's phase A objective.
    """
    pair_vars: list[cp_model.IntVar] = []
    for n_idx, nurse in enumerate(nurses):
        if nurse.rank is not Rank.RN:
            if prev_saturday_full.get(nurse.name, False):
                model.add(shift_vars[n_idx][0][ShiftState.FULL] == 0)
            for d in range(NUM_DAYS - 1):
                model.add(
                    shift_vars[n_idx][d][ShiftState.FULL]
                    + shift_vars[n_idx][d + 1][ShiftState.FULL]
                    <= 1
                )
            continue
        if prev_saturday_full.get(nurse.name, False):
            # Sunday full after a stored Saturday full IS the seam pair.
            pair_vars.append(shift_vars[n_idx][0][ShiftState.FULL])
        for d in range(NUM_DAYS - 1):
            pair = model.new_bool_var(f"h9_pair_n{n_idx}_d{d}")
            # Lower bound only (same trick as H8's block-starts): minimization
            # and the phase-B bound drive spurious 1s to 0.
            model.add(
                pair
                >= shift_vars[n_idx][d][ShiftState.FULL]
                + shift_vars[n_idx][d + 1][ShiftState.FULL]
                - 1
            )
            pair_vars.append(pair)
    return pair_vars
```

- [ ] **Step 5: Rework `engine/objective.py`** — delete `count_terms`, `_s1_coverage_deficit`, `_s2_pattern_deviation`, the `_W_S1`/`_W_S2` weights, and the `_TARGET_FULL/_TARGET_HALF/_TARGET_REST` constants (H10 owns the counts now; `FacilityConfig` import goes too). Add near the top of the weights block:

```python
# Phase B keeps the phase-A tier in its objective so the solver may still
# REDUCE forced RN pairs below the locked bound while polishing; the weight
# dominates every arrangement tier so no cosmetic gain ever buys a pair.
_W_FORCED_PAIR: int = 5000
```

Export it (`arrangement_terms` callers don't need it; the solver does): add `FORCED_PAIR_WEIGHT = _W_FORCED_PAIR` at module level. Update the module docstring's priority order to the spec §4 post-ruling order (S14 ≫ S13 ≫ S10+S11+S12 > S15+S16+S17 ≫ S7–S9 > S3) and note S1/S2 left the objective on 2026-07-14 (S2 is hard H10; S1 deleted with the target).

- [ ] **Step 6: Rewire `engine/solver.py`** — in `solve_week`:
  - After the `add_h8(...)` call, replace `add_h9(...)` and the phase setup (lines 109–130) with:

```python
    rn_pairs = add_h9(model, shift_vars, nurses, roster_input.prev_saturday_full)
    add_h10(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )

    # Two-phase lexicographic solve (spec §5): phase A minimises forced RN
    # adjacent-full pairs alone (provably 0 on any ward with RN slack), phase B
    # locks that in and polishes the arrangement. Structural, not weighted, so
    # "only when forced" holds no matter when a slow host stops the search —
    # the same decay-proofing that hardened H8/H9 and split S1+S2 before it.
    arrangement = objective.arrangement_terms(
        model,
        shift_vars,
        nurses,
        roster_input.sunday_history,
        roster_input.prev_weekend_rest,
        roster_input.weekend_off_history,
    )
    pairs_expr = cp_model.LinearExpr.sum(rn_pairs)

    model.minimize(pairs_expr)
```

  - Import `add_h10` alongside `add_h9`; keep the `counts`/`count_terms` import gone.
  - Phase-A status handling (INFEASIBLE → `_diagnose_infeasibility`, UNKNOWN → `SolverTimedOut`, unexpected → `RuntimeError`) stays exactly as is.
  - Phase B block becomes:

```python
    model.add(pairs_expr <= round(solver_a.objective_value))
    for n_idx in range(len(nurses)):
        for d in range(NUM_DAYS):
            for var in shift_vars[n_idx][d].values():
                model.add_hint(var, solver_a.value(var))
    model.minimize(
        pairs_expr * objective.FORCED_PAIR_WEIGHT
        + cp_model.LinearExpr.sum(arrangement)
    )
```

  - `_quality_note` texts change to the new tiers (same shape, new words):

```python
    if status_a == cp_model.FEASIBLE:
        return (
            "The solver ran out of time proving the fewest possible "
            "back-to-back full days. The roster is legal and every hard rule "
            "holds; generating again may remove a back-to-back pair."
        )
    if status_b == cp_model.UNKNOWN:
        return (
            "The solver ran out of time arranging this week's shifts. The "
            "roster is legal, every hard rule holds, and back-to-back full "
            "days are already at their minimum; generating again may improve "
            "the arrangement."
        )
    return None
```

  - In `_extract_solution`, pass `rn_names` to `generate_warnings` (it already computes `rn_names` for the coverage summary): `generate_warnings(grid, weekly_hours, coverage, config, srn_name, rn_names)`.

- [ ] **Step 7: Rework `engine/warnings.py`:**
  - `generate_warnings` gains a trailing keyword param `rn_names: set[str] | None = None` and calls `_warn_full_pairs(warnings, grid, rn_names or set())` after `_warn_floor_blocks`. (Default `None` keeps the web's positional call compiling until Task 3 swaps it.)
  - `_warn_floor_blocks`: remove the `floor >= target` guard and the target text — the messages become `f"{_DAY_NAMES[d]} morning: {morning.staff_count} staff (at the legal minimum)"` (same for afternoon). The `config` param stays this task (floor still lives there).
  - New function:

```python
def _warn_full_pairs(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    rn_names: set[str],
) -> None:
    """Name every RN back-to-back full pair (spec H9 amendment, 2026-07-14).

    Pairs exist only when the RN floor forced them (phase A minimises them to
    the provable minimum), so each one is a fact the in-charge must see: this
    nurse carries two 11h days in a row because no other legal cover existed.
    In-week pairs only — a seam pair shows on the week that contains its
    Sunday, via the previous week's grid at solve time, and is not derivable
    from this grid alone.
    """
    for name in sorted(rn_names & grid.keys()):
        schedule = grid[name]
        for d in range(NUM_DAYS - 1):
            if schedule[d] is ShiftState.FULL and schedule[d + 1] is ShiftState.FULL:
                warnings.append(
                    f"{name}: full days {_DAY_NAMES[d]}+{_DAY_NAMES[d + 1]} "
                    "back-to-back — the only legal arrangement with this "
                    "week's RN cover"
                )
```

  - `_warn_nonstandard_week`: under H10 a deviating mix is always pin/leave-forced, so reword the message to informational: `f"{name}: {fulls} full + {halves} half shifts this week — shortened by requested days off or leave"` and update the docstring accordingly.

- [ ] **Step 8: Write the failing forced-pairs tests** — `tests/test_forced_pairs.py`:

```python
"""The H9 amendment: RN adjacent-full pairs exist only when forced (design 2026-07-14)."""

import datetime

from engine.config import FacilityConfig
from engine.model import Nurse, Rank, RosterInput, RosterOutput, ShiftState
from engine.solver import solve_week

WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _solve(team: list[Nurse]) -> RosterOutput | object:
    return solve_week(
        RosterInput(
            week_start=WEEK,
            nurses=team,
            carry_over={},
            requests=[],
            leave=[],
            config=FacilityConfig(),
        )
    )


def _pairs(schedule: list[ShiftState]) -> int:
    return sum(
        schedule[d] is ShiftState.FULL and schedule[d + 1] is ShiftState.FULL
        for d in range(6)
    )


def test_three_rn_ward_has_zero_pairs() -> None:
    team = [Nurse(f"RN{i}", Rank.RN) for i in range(3)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput), getattr(out, "reason", out)
    assert all(_pairs(s) == 0 for s in out.grid.values())


def test_two_rn_ward_generates_at_standard_hours_with_pair_warnings() -> None:
    # The first external user's shape: 2 RN + 4 EN. Impossible without pairs;
    # must generate WITH pairs, everyone at exactly 40h, and warn each pair.
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput), getattr(out, "reason", out)
    assert all(h == 40 for h in out.weekly_hours.values())
    rn_pairs = _pairs(out.grid["RNa"]) + _pairs(out.grid["RNb"])
    assert rn_pairs >= 1  # forced by construction on a 2-RN ward
    assert sum("back-to-back" in w for w in out.warnings) == rn_pairs


def test_en_pairs_stay_hard_banned() -> None:
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(4)
    ]
    out = _solve(team)
    assert isinstance(out, RosterOutput)
    for name, schedule in out.grid.items():
        if name.startswith("EN"):
            assert _pairs(schedule) == 0, name
```

- [ ] **Step 9: Run the new suites**

Run: `./venv/bin/pytest tests/test_h10.py tests/test_forced_pairs.py -q`
Expected: PASS (all).

- [ ] **Step 10: Repair the rest of the engine suite.** Run `./venv/bin/pytest tests/ -q -x --ignore=tests/test_web.py --ignore=tests/test_auth.py` and fix what the law change legitimately moved:
  - `tests/test_two_phase.py`: it asserts phase A optimizes S1+S2 under starvation. Rewrite its assertions to the new phase-A meaning: under a starved time limit (`num_workers=1`, tiny `time_limit_s`), a solved 2-RN week still has the *minimum* pair count and all hours == 40 (H10 is hard — starvation can no longer decay counts at all; that's the point). Keep the test names describing decay-proofing.
  - `tests/test_golden_aranos.py`: decorate the snapshot-comparison test(s) with `@pytest.mark.skip(reason="golden re-blessed under the standard-week law in this branch's final task — plan 2026-07-14")`. Keep every legality assertion running. Task 4 removes the skip.
  - `tests/test_service.py`: the 2-RN regression (docstring proof of ~51h RN weeks) now expects 40h + pairs — update its assertions to match `test_two_rn_ward_generates_at_standard_hours_with_pair_warnings` semantics through the service path.
  - Any other failure: judge against spec H10/H9 — expected-roster assertions move to the new law; genuine logic errors get fixed, not accommodated.

Run: `./venv/bin/pytest tests/ -q --ignore=tests/test_web.py` then the full `./venv/bin/pytest tests/ -q`
Expected: all green except the one skipped golden snapshot (web tests still pass — the banner protocol still functions mechanically; `coverage_target` is simply unread by the engine).

- [ ] **Step 11: Format, lint, type-check, commit**

```bash
./venv/bin/black engine/ tests/ && ./venv/bin/ruff check engine/ tests/
git add -A && git commit -m "feat(engine): standard week is hard law (H10); RN pairs minimized, S1/S2 removed"
```

---

### Task 2: Engine — pre-solve refusal checks (the front door)

**Files:**
- Modify: `engine/capacity.py` (add `precheck_week`; existing advisory API untouched until Task 3)
- Modify: `engine/solver.py` (call precheck first; floor-message wording in `_diagnose_infeasibility`)
- Test: `tests/test_infeasibility.py` (add refusal cases)

**Interfaces:**
- Consumes: `InfeasibleResult` from `engine.model`; `_presences`/`_off_days_in_week` already in `engine/capacity.py`.
- Produces: `precheck_week(nurses, floor, week_start, requests=(), leave=()) -> InfeasibleResult | None` — `floor: int` (callers pass `config.coverage_floor` now, `limits.coverage_floor` after Task 3, so this signature never churns).

- [ ] **Step 1: Write the failing refusal tests** (append to `tests/test_infeasibility.py`, reusing its existing helpers/fixtures for building `RosterInput`; adapt naming to the file's local style):

```python
def test_five_nurse_team_is_refused_with_min_team_message() -> None:
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(3)
    ]
    result = solve_week(_input(team))  # use this file's existing input builder
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H4"
    assert "at least 6" in result.reason


def test_single_rn_week_is_refused_with_rn_message() -> None:
    team = [Nurse("RNa", Rank.RN)] + [Nurse(f"EN{i}", Rank.EN) for i in range(5)]
    result = solve_week(_input(team))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H3"
    assert "2 RNs" in result.reason


def test_leave_crushed_week_is_refused_with_supply_message() -> None:
    # 6 nurses, three on full-week leave: supply 21 < the 42 required slots.
    team = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN), Nurse("RNc", Rank.RN)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(3)
    ]
    leave = [
        LeaveEntry(f"EN{i}", WEEK, WEEK + datetime.timedelta(days=6), LeaveType.ANNUAL)
        for i in range(3)
    ]
    result = solve_week(_input(team, leave=leave))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H4"
    assert "leave" in result.reason.lower()
```

- [ ] **Step 2: Run to verify current behavior fails the assertions**

Run: `./venv/bin/pytest tests/test_infeasibility.py -q`
Expected: the new tests FAIL — today these weeks reach CP-SAT and come back with `_diagnose_infeasibility`'s generic per-day or unknown reasons, not the named messages.

- [ ] **Step 3: Implement `precheck_week` in `engine/capacity.py`** (module docstring updates from "advice" to "refusal checks + advisory team facts"; the advisory API is deleted in Task 3):

```python
def precheck_week(
    nurses: Sequence[Nurse],
    floor: int,
    week_start: datetime.date | None = None,
    requests: Iterable[DayOffRequest] = (),
    leave: Iterable[LeaveEntry] = (),
) -> InfeasibleResult | None:
    """Refuse provably-impossible weeks before the solver runs (design §6).

    Necessary-condition arithmetic only — every message here is a certainty,
    phrased so the in-charge can forward it to HR/matron. Anything subtler
    (arrangement collisions) stays the solver's job via its own diagnosis.
    """
    off = _off_days_in_week(week_start, requests, leave)
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    min_team = 2 * floor  # 7N >= 14 x floor
    if len(floor_nurses) < min_team:
        return InfeasibleResult(
            reason=(
                f"A ward legally needs at least {floor} staff on every shift, "
                f"morning and afternoon — that takes a team of at least "
                f"{min_team} nurses on standard weeks. This unit has "
                f"{len(floor_nurses)}. Understaffing is an HR problem the "
                "roster cannot absorb: escalate to your matron."
            ),
            failing_constraint="H4",
            failing_day=None,
        )

    def presences(nurse: Nurse) -> int:
        return _presences(_DAYS_PER_WEEK - len(off.get(nurse.name, set())))

    rns = [n for n in floor_nurses if n.rank is Rank.RN]
    if len(rns) < 2:
        return InfeasibleResult(
            reason=(
                "Every shift legally needs a Registered Nurse, morning and "
                "afternoon — covering all 14 shift-blocks takes at least "
                f"2 RNs. This team has {len(rns)}."
            ),
            failing_constraint="H3",
            failing_day=None,
        )
    rn_supply = sum(presences(n) for n in rns)
    if rn_supply < _BLOCKS_PER_WEEK:
        return InfeasibleResult(
            reason=(
                f"After this week's leave, the RNs can cover only {rn_supply} "
                "of the 14 shift-blocks that each need a Registered Nurse. "
                "The week cannot be staffed legally without another RN."
            ),
            failing_constraint="H3",
            failing_day=None,
        )
    supply = sum(presences(n) for n in floor_nurses)
    required = floor * _BLOCKS_PER_WEEK
    if supply < required:
        return InfeasibleResult(
            reason=(
                f"Too much leave this week: the team can staff {supply} of "
                f"the {required} shift-slots the legal minimum of {floor} "
                "per shift requires. Escalate: borrow staff or refer."
            ),
            failing_constraint="H4",
            failing_day=None,
        )
    return None
```

Add the needed imports (`InfeasibleResult` joins the `engine.model` import). Note `floor_nurses < min_team` is checked before supply so a fundamentally-small team gets the team-size message, not the leave message.

- [ ] **Step 4: Call it first in `solve_week`** (`engine/solver.py`, right after `validate_input(roster_input)`):

```python
    refusal = precheck_week(
        roster_input.nurses,
        roster_input.config.coverage_floor,
        roster_input.week_start,
        roster_input.requests,
        roster_input.leave,
    )
    if refusal is not None:
        return refusal
```

Import `precheck_week` from `engine.capacity`.

- [ ] **Step 5: Run and repair**

Run: `./venv/bin/pytest tests/test_infeasibility.py tests/test_capacity.py -q`
Expected: new tests PASS. Existing infeasibility tests whose fixtures now get pre-empted with different (better) messages: update their expected `failing_constraint`/reason substrings to the precheck's. `tests/test_capacity.py` still passes untouched (advisory API unchanged this task).

Then full: `./venv/bin/pytest tests/ -q` — green except the skipped golden.

- [ ] **Step 6: Format, lint, commit**

```bash
./venv/bin/black engine/ tests/ && ./venv/bin/ruff check engine/ tests/
git add -A && git commit -m "feat(engine): pre-solve refusals — min team, RN count, leave-crushed supply"
```

---

### Task 3: The sweep — floor becomes law; target machinery deleted end-to-end

This is one interlocked change: deleting `FacilityConfig` breaks every layer at once, so store, service, CLI, web, templates, i18n, and their tests move together. Mechanical, but wide. **The suite must be fully green (minus the golden skip) at the end.**

**Files:**
- Modify: `engine/config.py`, `engine/model.py`, `engine/constraints.py` (H4), `engine/solver.py`, `engine/warnings.py`, `engine/capacity.py`, `engine/validation.py` (if it validates config — check), `engine/__init__.py` (exports)
- Modify: `app/store.py`, `app/service.py`, `app/cli.py`
- Modify: `web/views.py`, `web/i18n.py`
- Modify: `web/templates/facility_new.html`, `web/templates/department_new.html`, `web/templates/settings.html`, `web/templates/generate.html`, `web/templates/roster.html`
- Modify: `tests/conftest.py`, `tests/test_config.py`, `tests/test_capacity.py`, `tests/test_store.py`, `tests/test_service.py`, `tests/test_cli.py`, `tests/test_web.py`, plus every test constructing `FacilityConfig`

**Interfaces:**
- Produces: `LegalLimits.coverage_floor: int = 3`; `RosterInput` without `config`; `coverage_summary(grid, rn_names, srn_name, floor: int)`; `generate_warnings(grid, weekly_hours, coverage, srn_name, rn_names: set[str])` (config param dropped, rn_names now required); `precheck_week` called with `roster_input.limits.coverage_floor`; `capacity.team_summary(nurses) -> TeamSummary`; store: `save_facility(conn, owner, name, kind=...)`, `save_combined_facility(conn, owner, name, nurses)`, `save_department(conn, facility_id, name, nurses)`, `save_roster(conn, department_id, output)`; service: `generate_week(conn, department_id, week_start, requests=None, leave=None)`.

- [ ] **Step 1: Engine config.** In `engine/config.py`: delete `FacilityConfig`; add to `LegalLimits`:

```python
    # Staffing floor: >= 3 staff per block, every day (H4). Fixed law since the
    # 2026-07-14 standard-week ruling — there is no configurable demand left;
    # a team that cannot sustain 3 is refused, never worked harder (spec H4).
    coverage_floor: int = 3
```

Sweep `FacilityConfig` out of `engine/model.py` (delete `RosterInput.config`), `engine/constraints.py` (`add_h4(model, shift_vars, nurses, limits: LegalLimits)` reading `limits.coverage_floor`), `engine/solver.py` (H4 call, precheck floor from `roster_input.limits.coverage_floor`, `coverage_summary(..., config.coverage_floor)` → `(..., roster_input.limits.coverage_floor)`, and `_extract_solution`'s call becomes `generate_warnings(grid, weekly_hours, coverage, srn_name, rn_names)`), `engine/warnings.py` (`coverage_summary` takes `floor: int`; `generate_warnings(grid, weekly_hours, coverage, srn_name, rn_names)` — config param deleted, `rn_names` made required positional), `engine/validation.py` (delete any config checks it holds), `engine/__init__.py` exports.

- [ ] **Step 2: Capacity module.** Delete `CapacityAdvice`, `CapacityState`, `advise_capacity`, and the `FacilityConfig` import from `engine/capacity.py`. Add the settings-card fact:

```python
@dataclass(frozen=True)
class TeamSummary:
    """The read-only team facts the settings card shows (design §6)."""

    team_size: int  # floor nurses, SRN excluded
    rn_count: int
    sustainable: int  # supply // 14 on standard weeks — what full attendance staffs
    min_team: int  # 2 x floor


def team_summary(nurses: Sequence[Nurse], floor: int) -> TeamSummary:
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    return TeamSummary(
        team_size=len(floor_nurses),
        rn_count=sum(1 for n in floor_nurses if n.rank is Rank.RN),
        sustainable=len(floor_nurses) * _STANDARD_PRESENCES // _BLOCKS_PER_WEEK,
        min_team=2 * floor,
    )
```

- [ ] **Step 3: Store.** In `app/store.py`: `Department` dataclass loses `config` (delete the field and the `FacilityConfig` construction at ~line 852; SELECTs at 242/298/608/776 drop the coverage columns — **except** the INSERT, which keeps writing the legacy columns their old defaults):

```python
                # coverage_target/coverage_floor are legacy columns — unread
                # since the 2026-07-14 standard-week ruling (floor is law:
                # LegalLimits.coverage_floor). Kept with their old defaults
                # until a later housekeeping migration drops them.
                "INSERT INTO department (facility_id, name, coverage_target, "
                "coverage_floor) VALUES (%s, %s, 4, 3) RETURNING id",
```

Delete `update_department_config`. `save_facility`/`save_combined_facility`/`save_department` lose their `config` params. `save_roster` loses `planned_target`; its INSERT writes the constant:

```python
                # planned_target is a legacy column: the per-week target choice
                # was retired 2026-07-14 (standard-week ruling). New weeks
                # record the fixed floor so the NOT NULL history stays honest.
                "INSERT INTO roster (department_id, week_start, planned_target) "
                "VALUES (%s, %s, 3) RETURNING id",
```

`StoredRoster.planned_target` and its SELECTs stay (old weeks' honest export at line ~804 keeps working).

- [ ] **Step 4: Service + CLI.** `app/service.py`: delete `target_override` param and the `effective_target`/`replace(...)` logic (lines 90–96, 105–109); `RosterInput` built without `config`; `store.save_roster(conn, department_id, result)`. Remove the now-unused `replace` import if nothing else uses it. `app/cli.py`: grep `target\|floor\|FacilityConfig` and delete those flags/paths; `tests/test_cli.py` follows.

- [ ] **Step 5: Web views.** In `web/views.py`:
  - `generate()` POST: delete lines 416–456 (advice fetch, `target_choice` parsing, the three-state protocol) — the body becomes: parse week + off-entries, call `service.generate_week(conn, fac.id, week, requests, leave)`, with the existing `except` ladder and success/infeasible handling unchanged. Delete the `planned_target=effective` kwarg from `_audit` (keep `_audit("roster.generate", fac.id, week)`; the `planned_target` param of `_audit` at ~1320 goes too).
  - Delete `_capacity_advice` (~1209) and the `extra.setdefault("advice", ...)` line in `_generate_context` (~1236).
  - `roster()` (~340–361): delete the `replace`/`effective_config`/`planned_below` lines; call `coverage_summary(stored.grid, rn_names, srn_name, STATUTORY_LIMITS.coverage_floor)` and `generate_warnings(stored.grid, stored.weekly_hours, coverage, srn_name, rn_names)`; `floor=STATUTORY_LIMITS.coverage_floor` in the render context.
  - `facility()` (~294): `floor=STATUTORY_LIMITS.coverage_floor`.
  - `facility_new()` / `department_new()`: drop `target`/`floor` form reads, `_parse_coverage` calls, and the config args to `store.save_*`; `reshow` helpers lose those fields. Delete `_parse_coverage` entirely.
  - `settings()`: becomes GET-only (`methods` list gone). Render the law card + team fact:

```python
@bp.route("/facility/<name>/settings")
@bp.route("/facility/<name>/d/<department>/settings")
def settings(name: str, department: str | None = None) -> str:
    """The department's standing facts — all read-only since the 2026-07-14
    standard-week ruling. The legal envelope is fixed in code; staffing per
    shift follows team size (everyone works the standard 40h week), so there
    is deliberately nothing to edit here (design §6)."""
    fac = _resolve_department_or_404(name, department)
    summary = team_summary(fac.nurses, STATUTORY_LIMITS.coverage_floor)
    return render_template("settings.html", facility=fac, summary=summary)
```

  - Imports: drop `advise_capacity`, `CapacityAdvice`, `CapacityState`, `FacilityConfig`, `replace` (if now unused); add `team_summary`, `STATUTORY_LIMITS`.
- [ ] **Step 6: Templates.**
  - `facility_new.html` (~lines 60–80) and `department_new.html` (lines 35–55): delete the STAFF PER SHIFT section (heading, legal-limits line, both fields). The forms keep name (+ kind on facility_new) and buttons only.
  - `settings.html`: replace the form with a read-only card — the fixed limits line (reuse the existing legal-limits copy key) plus `{{ t('settings.team_fact').format(n=summary.team_size, rn=summary.rn_count, s=summary.sustainable, min=summary.min_team) }}`; no `<form>`, no submit.
  - `generate.html`: delete the two capacity-banner blocks (lines ~97–120) and every `target_choice` reference in markup and JS (grep the file); the single plain submit + overlay behavior from PR #50 stays.
  - `roster.html`: grep `planned_below` and delete that note block.
- [ ] **Step 7: i18n.** In `web/i18n.py`: delete `new_facility.staff_per_shift`, `field.aim_for`, `field.at_least`, every `capacity.*` key (banner texts, `generate_at`, `generate_anyway`, `generate_unavoidable`), `settings.capacity_hint`, and the coverage-validation errors (`error.floor_min`, `error.floor_gt_target`; delete `error.numbers_whole` **only if** `grep -rn "numbers_whole" web/ tests/` shows no other user — the carry-over form may share it). Add (AF drafts tagged `# review` per house style):

```python
    "settings.team_fact": {
        "en": (
            "Your team of {n} nurses ({rn} RNs) staffs about {s} per shift on "
            "standard 40-hour weeks. A ward needs at least {min} nurses, "
            "including at least 2 RNs."
        ),
        "af": (  # review
            "Jou span van {n} verpleegsters ({rn} GVs) beman ongeveer {s} per "
            "skof op standaard 40-uur weke. 'n Saal benodig minstens {min} "
            "verpleegsters, insluitend minstens 2 GVs."
        ),
    },
```

- [ ] **Step 8: Tests sweep.** `grep -rln "FacilityConfig\|coverage_target\|target_override\|advise_capacity\|CapacityState\|target_choice\|planned_target" tests/` and fix every hit:
  - `tests/conftest.py`: fixtures drop config construction; small-team fixtures that relied on `coverage_floor=1` construct `LegalLimits(coverage_floor=1)` instead and pass it as `RosterInput(limits=...)` (the documented test-only override path).
  - `tests/test_config.py`: `FacilityConfig` tests become `LegalLimits` tests (floor default 3, statutory instance).
  - `tests/test_capacity.py`: advisory-API tests replaced by `team_summary` tests (team of 10 → sustainable 5, min_team 6; SRN excluded; rn_count).
  - `tests/test_web.py`: delete banner-protocol tests (`target_choice` greps); creation-form tests post name-only; settings tests assert GET renders the team fact and that POST now 405s; roster-view tests drop `planned_below` expectations.
  - `tests/test_store.py` / `tests/test_service.py`: new signatures; assert a freshly saved roster row reads back `planned_target == 3`.
  - `tests/test_migration_backfill.py`: unchanged (it tests the historical migration; the column still exists).
- [ ] **Step 9: Full verification**

```bash
grep -rn "coverage_target\|FacilityConfig\|advise_capacity\|target_choice\|target_override" engine/ app/ web/ | grep -v Binary
```
Expected: **no hits** except the two commented legacy-column INSERTs in `app/store.py`.

Run: `./venv/bin/pytest tests/ -q`
Expected: all green except the one skipped golden snapshot.

- [ ] **Step 10: Format, lint, type-check, commit**

```bash
./venv/bin/black . && ./venv/bin/ruff check .
git add -A && git commit -m "feat!: floor is law, target machinery removed end-to-end (standard-week ruling)"
```

---

### Task 4: Golden re-bless (Primus gate), spec/docs, PR

**Files:**
- Modify: `tests/test_golden_aranos.py` (+ its golden data file — locate via the test's own imports/fixtures)
- Modify: `docs/nurse-roster-engine-v1-spec_2.md`, `docs/nurse-roster-project-brief.md`, `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md`

**Interfaces:** none new — this task closes the loop.

- [ ] **Step 1: Regenerate the Aranos golden.** Read `tests/test_golden_aranos.py` to find how the approved output is stored; re-run the real Aranos week through `solve_week` under the new law and produce the candidate golden.
- [ ] **Step 2: STOP — present the candidate roster grid to Primus in the conversation** (rendered as a readable table: nurse × day, hours column, warnings). **Do not bless it yourself.** The bar is his: "a roster I'd hand to my matron." Only on his explicit approval:
- [ ] **Step 3: Bless + unskip.** Store the approved output as the new golden, remove the `@pytest.mark.skip` from Task 1.

Run: `./venv/bin/pytest tests/test_golden_aranos.py -q`
Expected: PASS, no skips.

- [ ] **Step 4: Spec edits** (`docs/nurse-roster-engine-v1-spec_2.md`) — the spec is law; make it match the shipped rules:
  - §3: add **H10** (standard week hard, the workable-days table, promotion note dated 2026-07-14 with the unpaid-overtime rationale); amend **H9** with the forced-RN-pairs exemption (EN absolute, RN minimized in phase A, seam pair included, warning contract); note in **H4** that the floor is now fixed law (3), not configuration.
  - §4: mark **S1** and **S2** *removed/promoted 2026-07-14* in the same style as S5/S6's promotion notes; delete S12's sizing caveat (targets no longer exist).
  - §5: rewrite the priority line without S1/S2; replace the "S1+S2 lexicographic" paragraph with the pairs-minimizing phase A description.
  - §1 inputs: facility config row drops target/floor (floor is statutory).
  - §7: warnings contract per design §7 (at-legal-minimum, forced pairs, Sunday tallies, leave-shortened weeks; planned-target note removed).
  - §9 parked list: add "configurable weekly hours and overtime counting/pay — future paid tier (ruling 2026-07-14)".
- [ ] **Step 5: Brief + supersession.** `docs/nurse-roster-project-brief.md` §6: rewrite the "4 staff is the target" paragraph — staffing above the fixed floor of 3 follows team size on standard 40-hour weeks. Add atop `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md`: `> **Superseded 2026-07-14** by 2026-07-14-standard-week-law-design.md — the coverage target was removed entirely.`
- [ ] **Step 6: Final gates and PR**

```bash
./venv/bin/black . && ./venv/bin/ruff check . && ./venv/bin/pytest tests/ -q
git add -A && git commit -m "docs(spec): H10 + H9 amendment recorded; Aranos golden re-blessed"
git push -u origin feat/standard-week-law
```

Open the PR with `gh pr create` (title: "Standard-week law: 40h weeks are hard law, target machinery removed"), body summarizing the ruling, the 2-RN exemption, and the retired features; ending with the standard generated-with footer. **Deploy note for the PR body:** no DB migration; safe to deploy in any order.
