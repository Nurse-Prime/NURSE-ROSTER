# Short-Staffed Mode (Understaffing Stack B) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A standing facility-level "short-staffed mode" that lets provably-understaffed wards (the 5–8-nurse MoHSS default customer) generate a legal roster with every RN-less or below-minimum block structurally minimized and seriously warned — never on by default, subtly suggested only to teams whose arithmetic needs it.

**Architecture:** One boolean flows `facility.short_staffed` (DB) → `StoredFacility` → `service.generate_week` → `RosterInput.allow_short_staffed` (engine). When set, H3/H4 relax into phase-A-minimized shortfall counts, locked as hard bounds before phase B — the same decay-proof lexicographic pattern as splits (H8) and RN pairs (H9). Warnings derive from the grid alone, so stored declared weeks warn correctly forever without persisting the mode. The web adds a settings toggle, an arithmetic-gated nudge, and a refusal-time discovery hint.

**Tech Stack:** Python + OR-Tools CP-SAT, Flask/Jinja2, psycopg + Supabase Postgres (local stack for tests), pytest.

## Global Constraints

- **Primus's rulings (2026-07-17 design + 2026-07-18 refinements):** (1) never default — DB column `default false`, engine default `False`, no per-week button; (2) the suggestion is *subtle and targeted* — settings nudge only when `team_size < min_team (6)` or `rn_count < 2`; refusal hint only on H3/H4-class refusals of undeclared facilities; (3) every RN-less block carries the **indirect-supervision instruction** (on call / matron / senior RN nearby) — in the block warning AND the settings copy shown before enabling.
- **Hard even when declared:** ≥ 1 staff per block (flag F2), ≥ 1 RN on the team, the whole law tier (H5/H6/H7/H10) and EN adjacent-full ban (H9). Splits/pairs exemptions unchanged.
- **Zero behaviour change when off:** `tests/test_golden_aranos.py` must pass untouched; a declared but fully-staffed week proves 0 shortfall in the new tiers and solves identically.
- Lexicographic tier order (design §3): `rn_less_blocks` ≫ `staff_shortfall` ≫ `splits` ≫ `rn_pairs`.
- Always `./venv/bin/python -m pytest` etc. — never global python. black + ruff + mypy clean. New AF strings carry `# review`. Engine warning text stays English (shipped pattern — refusals i18n via `reason_key`, warnings don't).
- Commit after every task; branch `feat/short-staffed-mode` off current `main`.

---

### Task 1: The standing declaration — migration + store

**Files:**
- Create: `supabase/migrations/20260718150000_add_short_staffed.sql`
- Modify: `app/store.py` (StoredFacility ~line 103, `load_facility` ~550, `load_facility_by_name` ~563)
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `StoredFacility.short_staffed: bool`, `store.set_short_staffed(conn, facility_id: int, enabled: bool) -> None` (raises `KeyError` on unknown id).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_store.py`)

```python
def test_short_staffed_defaults_false(conn: store.Connection) -> None:
    department_id = _save_unit(conn)
    dept = store.load_department(conn, department_id)
    assert store.load_facility(conn, dept.facility_id).short_staffed is False


def test_set_short_staffed_round_trip(conn: store.Connection) -> None:
    department_id = _save_unit(conn)
    dept = store.load_department(conn, department_id)
    store.set_short_staffed(conn, dept.facility_id, True)
    assert store.load_facility(conn, dept.facility_id).short_staffed is True
    assert store.load_facility_by_name(conn, OWNER, "Aranos HC").short_staffed is True
    store.set_short_staffed(conn, dept.facility_id, False)
    assert store.load_facility(conn, dept.facility_id).short_staffed is False


def test_set_short_staffed_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.set_short_staffed(conn, 999_999, True)
```

- [ ] **Step 2: Write the migration**

```sql
-- Short-staffed mode (understaffing rulings D2/D3, approved 2026-07-17;
-- refined 2026-07-18: never default, subtly suggested, serious warning).
-- A STANDING facility-level declaration — never a per-week button (alarm
-- fatigue). Off by default for every facility, existing and new.
alter table public.facility
    add column short_staffed boolean not null default false;
```

- [ ] **Step 3: Apply to the local stack and verify tests fail for the right reason**

Run: `supabase db reset` (rebuilds the local test stack from migrations), then `./venv/bin/python -m pytest tests/test_store.py -k short_staffed -v`
Expected: FAIL with `AttributeError: ... 'short_staffed'` / `has no attribute 'set_short_staffed'` (column exists, code doesn't).

- [ ] **Step 4: Implement.** `StoredFacility` gains a defaulted field; both loaders select it; new setter follows `set_carry_over_streaks`' style:

```python
# in StoredFacility (docstring: note the D2/D3 standing declaration, default off)
    short_staffed: bool = False
```

Both `load_facility` and `load_facility_by_name`: `SELECT id, name, kind, short_staffed FROM facility ...` and construct with `short_staffed=bool(row[3])`.

```python
def set_short_staffed(conn: Connection, facility_id: int, enabled: bool) -> None:
    """Flip the facility's standing short-staffed declaration (rulings D2/D3).

    Facility-level and standing by design — never per-week. Raises KeyError
    for an unknown facility so a stale id can never silently no-op.
    """
    cur = conn.execute(
        "UPDATE facility SET short_staffed = %s WHERE id = %s",
        (enabled, facility_id),
    )
    if cur.rowcount == 0:
        raise KeyError(f"no facility with id {facility_id}")
```

- [ ] **Step 5: Run** `./venv/bin/python -m pytest tests/test_store.py -v` → all PASS. Commit: `feat(store): facility short_staffed declaration (rulings D2/D3)`

**Note for merge day:** the prod migration is applied at merge (Supabase MCP `apply_migration`, as with planned-target on 2026-07-14) — additive with a default, so it is safe on live data.

---

### Task 2: Engine vocabulary — the input flag and below-floor coverage fact

**Files:**
- Modify: `engine/model.py` (RosterInput ~137, BlockCoverage ~200, REASON_KEYS ~254), `engine/warnings.py` (`coverage_summary` ~21)
- Test: `tests/test_short_staffed.py` (new), `tests/test_i18n.py` check

**Interfaces:**
- Produces: `RosterInput.allow_short_staffed: bool = False`; `BlockCoverage.below_floor: bool = False` (True when `staff_count < floor`); REASON_KEYS gains `"no_rn_on_team"`, `"supply_short_declared"`.

- [ ] **Step 1: Failing tests** (create `tests/test_short_staffed.py`)

```python
"""Short-staffed mode (understaffing rulings D2/D3, design 2026-07-17).

A standing facility declaration relaxes H3/H4 into phase-A-minimized,
warned shortfalls. Law tier untouched; never default.
"""

import datetime

from engine.model import Nurse, Rank, RosterInput, ShiftState
from engine.warnings import coverage_summary

_WEEK = datetime.date(2026, 7, 19)  # a Sunday


def _input(**kwargs: object) -> RosterInput:
    base: dict[str, object] = dict(
        week_start=_WEEK,
        nurses=[Nurse(name="R.N. Amakali", rank=Rank.RN)],
        carry_over={},
        requests=[],
        leave=[],
    )
    base.update(kwargs)
    return RosterInput(**base)  # type: ignore[arg-type]


def test_short_staffed_is_never_the_default() -> None:
    assert _input().allow_short_staffed is False


def test_coverage_summary_flags_below_floor_blocks() -> None:
    # RN on the morning half only, EN on the afternoon half only — so the
    # afternoon is genuinely RN-less (a FULL would cover both blocks).
    grid = {
        "R.N. Amakali": [ShiftState.AM] + [ShiftState.REST] * 6,
        "E.N. Beukes": [ShiftState.PM] + [ShiftState.REST] * 6,
    }
    coverage = coverage_summary(grid, {"R.N. Amakali"}, "", 3)
    morning, afternoon = coverage[0]
    assert morning.staff_count == 1 and morning.below_floor and not morning.at_floor
    assert morning.rn_present
    assert afternoon.staff_count == 1 and afternoon.below_floor
    assert not afternoon.rn_present  # the RN-less fact task 5 warns on
```

- [ ] **Step 2: Run** `./venv/bin/python -m pytest tests/test_short_staffed.py -v` → FAIL (`unexpected keyword`/`no attribute below_floor`).

- [ ] **Step 3: Implement.** `RosterInput` gains (after `weekend_off_history`, with a why-comment citing D2/D3 and "never default"):

```python
    # Standing short-staffed declaration (rulings D2/D3, 2026-07-17): relaxes
    # H3/H4 into phase-A-minimized warned shortfalls. NEVER defaults on — the
    # facility opts in once, in settings, after reading the indirect-
    # supervision condition (2026-07-18 ruling).
    allow_short_staffed: bool = False
```

`BlockCoverage` gains `below_floor: bool = False` (defaulted so existing literal constructors stand). `coverage_summary` passes `below_floor=morning_count < floor` / `afternoon_count < floor`. REASON_KEYS adds the two new keys with the same comment style:

```python
        "no_rn_on_team",  # declared precheck: zero RNs — refused even declared
        "supply_short_declared",  # declared precheck: supply < 14 (1/block)
```

- [ ] **Step 4: Run** `./venv/bin/python -m pytest tests/test_short_staffed.py tests/test_output.py tests/test_i18n.py -v` → new tests PASS; if `test_i18n.py` enumerates REASON_KEYS it now fails — add the two keys' EN/AF entries to `web/i18n.py`'s infeasible-reason table in this task (AF `# review`):

```python
    "infeasible.no_rn_on_team": {
        "en": (
            "Even in short-staffed mode, the roster needs at least one "
            "Registered Nurse on the team — an all-EN ward cannot be "
            "rostered. Escalate to your matron."
        ),
        "af": (  # review
            "Selfs in onderbeman-modus benodig die rooster minstens een "
            "geregistreerde verpleegkundige in die span — 'n saal met net "
            "ingeskrewe verpleegkundiges kan nie geroosterd word nie. "
            "Verwys na jou matrone."
        ),
    },
    "infeasible.supply_short_declared": {
        "en": (
            "Even at one nurse per shift, the team can staff only {supply} "
            "of the 14 half-day blocks in a week. The ward cannot open "
            "every day: escalate."
        ),
        "af": (  # review
            "Selfs met een verpleegkundige per skof kan die span net "
            "{supply} van die 14 halfdag-blokke in 'n week beman. Die saal "
            "kan nie elke dag oopmaak nie: eskaleer."
        ),
    },
```

(Wire them wherever `infeasible_reason` maps `reason_key` → template — mirror the existing `supply_short` entry exactly, including params formatting.)

- [ ] **Step 5:** Full quick check `./venv/bin/python -m pytest tests/test_i18n.py tests/test_short_staffed.py -q` → PASS. Commit: `feat(engine): short-staffed vocabulary — input flag, below-floor fact, refusal keys`

---

### Task 3: Precheck — declared facilities get the relaxed arithmetic

**Files:**
- Modify: `engine/capacity.py` (`precheck_week` ~48)
- Test: `tests/test_capacity.py` (append)

**Interfaces:**
- Consumes: REASON_KEYS from Task 2.
- Produces: `precheck_week(..., allow_short_staffed: bool = False)`. Declared: only two refusals remain — zero RNs (`no_rn_on_team`, H3) and `supply < 14` (`supply_short_declared`, H4). Undeclared path byte-identical.

- [ ] **Step 1: Failing tests** (append to `tests/test_capacity.py`, mirroring its existing imports)

```python
def _tiny_team() -> list[Nurse]:
    return [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]


def test_declared_small_team_passes_precheck() -> None:
    assert precheck_week(_tiny_team(), 3, allow_short_staffed=True) is None


def test_declared_zero_rn_still_refused() -> None:
    team = [n for n in _tiny_team() if n.rank is not Rank.RN]
    result = precheck_week(team, 3, allow_short_staffed=True)
    assert result is not None
    assert result.reason_key == "no_rn_on_team"
    assert result.failing_constraint == "H3"


def test_declared_supply_below_14_refused() -> None:
    result = precheck_week(_tiny_team()[:1], 3, allow_short_staffed=True)
    assert result is not None
    assert result.reason_key == "supply_short_declared"
    assert result.reason_params["supply"] == 7


def test_undeclared_small_team_refusal_unchanged() -> None:
    result = precheck_week(_tiny_team(), 3)
    assert result is not None
    assert result.reason_key == "team_too_small"
```

- [ ] **Step 2: Run** `./venv/bin/python -m pytest tests/test_capacity.py -k declared -v` → FAIL (`unexpected keyword argument`).

- [ ] **Step 3: Implement.** Add the keyword-only param; hoist the `presences` closure above the first check; insert the declared branch before the undeclared checks:

```python
    if allow_short_staffed:
        # Rulings D2/D3: the declaration relaxes H3/H4, so only two
        # certainties remain. (1) Zero-RN facilities: refused, always —
        # declaration or not (design §0). (2) Fewer than 14 block-presences
        # cannot put even one body on every block — the F2 absolute floor
        # (>= 1 staff, a ward open 07:00-19:00 is never scheduled empty).
        if not any(n.rank is Rank.RN for n in floor_nurses):
            return InfeasibleResult(
                reason=(
                    "Even in short-staffed mode, the roster needs at least "
                    "one Registered Nurse on the team — an all-EN ward "
                    "cannot be rostered. Escalate to your matron."
                ),
                failing_constraint="H3",
                failing_day=None,
                reason_key="no_rn_on_team",
                reason_params={},
            )
        supply = sum(presences(n) for n in floor_nurses)
        if supply < _BLOCKS_PER_WEEK:
            return InfeasibleResult(
                reason=(
                    f"Even at one nurse per shift, the team can staff only "
                    f"{supply} of the 14 half-day blocks in a week. The "
                    "ward cannot open every day: escalate."
                ),
                failing_constraint="H4",
                failing_day=None,
                reason_key="supply_short_declared",
                reason_params={"supply": supply},
            )
        return None
```

- [ ] **Step 4: Run** `./venv/bin/python -m pytest tests/test_capacity.py -v` → PASS (existing tests prove the undeclared path unchanged). Commit: `feat(engine): declared-mode precheck — zero-RN and sub-14-supply refusals only`

---

### Task 4: Constraints + solver — relaxed H3/H4 behind two new structural tiers

**Files:**
- Modify: `engine/constraints.py` (`add_h3` ~62, `add_h4` ~93), `engine/objective.py` (weights block ~51-63), `engine/solver.py` (`solve_week` ~71-292, `_diagnose_infeasibility` ~314)
- Test: `tests/test_short_staffed.py` (append)

**Interfaces:**
- Consumes: `RosterInput.allow_short_staffed` (Task 2), relaxed precheck (Task 3).
- Produces: `add_h3(model, shift_vars, nurses, *, allow_short: bool = False) -> list[cp_model.IntVar]` (14 rn-less bools when relaxed, else `[]`); `add_h4(model, shift_vars, nurses, limits, *, allow_short: bool = False) -> list[cp_model.IntVar]` (14 shortfall ints when relaxed, else `[]`, hard `>= 1` remnant always applied when relaxed); `objective.FORCED_RN_LESS_WEIGHT`, `objective.FORCED_SHORT_WEIGHT`; solve_week runs tiers rn_less → shortfall → splits → pairs → phase B.

- [ ] **Step 1: Failing tests** (append to `tests/test_short_staffed.py`; add imports `RosterOutput`, `InfeasibleResult`, `solve_week` from `engine`)

```python
def _tiny_team() -> list[Nurse]:
    return [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]


def _declared_input() -> RosterInput:
    return _input(nurses=_tiny_team(), allow_short_staffed=True)


def test_declared_tiny_team_generates() -> None:
    assert isinstance(solve_week(_declared_input()), RosterOutput)


def test_declared_rn_less_blocks_are_the_arithmetic_minimum() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    rn_less = sum(1 for day in result.coverage for b in day if not b.rn_present)
    assert rn_less == 7  # one RN's standard week covers exactly 7 of 14 blocks


def test_declared_never_schedules_an_empty_block() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    assert all(b.staff_count >= 1 for day in result.coverage for b in day)


def test_declared_law_tier_still_holds() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    for name, hours in result.weekly_hours.items():
        assert hours <= 60
    for states in result.grid.values():  # H10: standard week untouched
        fulls = sum(s is ShiftState.FULL for s in states)
        halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in states)
        assert (fulls, halves) == (2, 3)


def test_undeclared_tiny_team_still_refused() -> None:
    result = solve_week(_input(nurses=_tiny_team()))
    assert isinstance(result, InfeasibleResult)
    assert result.reason_key == "team_too_small"


def test_declared_minimality_survives_a_starved_budget() -> None:
    # Mirrors test_two_phase: the structural counts must not depend on the
    # time limit (the decay-proofing this architecture exists for).
    result = solve_week(_declared_input(), time_limit_s=3.0, num_workers=1)
    assert isinstance(result, RosterOutput)
    assert sum(1 for day in result.coverage for b in day if not b.rn_present) == 7


def test_declared_fully_staffed_week_has_zero_shortfall(
    base_nurses: list[Nurse],
) -> None:
    # The mode costs a healthy team nothing: tiers prove 0 and pin.
    result = solve_week(
        _input(nurses=base_nurses, allow_short_staffed=True)
    )
    assert isinstance(result, RosterOutput)
    assert all(
        b.rn_present and not b.below_floor for day in result.coverage for b in day
    )
```

- [ ] **Step 2: Run** `./venv/bin/python -m pytest tests/test_short_staffed.py -v` → new tests FAIL (undeclared refusal path passes; declared generates nothing yet — `add_h3` signature error or INFEASIBLE).

- [ ] **Step 3: Relax the constraints** (each keeps its single source of truth — the relaxed branch lives inside the same function as the hard rule):

```python
def add_h3(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    *,
    allow_short: bool = False,
) -> list[cp_model.IntVar]:
    """H3: >= 1 RN per block — hard, unless the facility's standing
    short-staffed declaration relaxes it (ruling D2, 2026-07-17).

    Relaxed: each block gets an rn_less indicator that MUST be 1 when no RN
    covers the block (sum + indicator >= 1); the solver tiers minimise and
    lock the count (spec §5), so an RN-less block exists only when forced.
    Warnings read the grid, never these vars.  Returns the indicators
    (empty when hard) for the solver's structural tier.
    """
    rn_indices = [i for i, n in enumerate(nurses) if n.rank == Rank.RN]
    rn_less: list[cp_model.IntVar] = []
    for d in range(NUM_DAYS):
        for states in (
            (ShiftState.AM, ShiftState.FULL),
            (ShiftState.PM, ShiftState.FULL),
        ):
            presence = sum(shift_vars[n][d][s] for n in rn_indices for s in states)
            if allow_short:
                slack = model.new_bool_var(f"rn_less_d{d}_{states[0].value}")
                model.add(presence + slack >= 1)
                rn_less.append(slack)
            else:
                model.add(presence >= 1)
    return rn_less


def add_h4(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    limits: LegalLimits,
    *,
    allow_short: bool = False,
) -> list[cp_model.IntVar]:
    """H4: >= coverage_floor staff per block — hard, unless declared
    short-staffed (ruling D3).  Relaxed: per-block shortfall in
    [0, floor-1], minimised and locked by the solver tier; the absolute
    remnant >= 1 staff per block NEVER bends (flag F2 — a ward open
    07:00-19:00 is never scheduled empty). Returns shortfalls ([] when hard).
    """
    num_nurses = len(nurses)
    shortfalls: list[cp_model.IntVar] = []
    for d in range(NUM_DAYS):
        for states in (
            (ShiftState.AM, ShiftState.FULL),
            (ShiftState.PM, ShiftState.FULL),
        ):
            presence = sum(
                shift_vars[n][d][s] for n in range(num_nurses) for s in states
            )
            if allow_short:
                slack = model.new_int_var(
                    0, limits.coverage_floor - 1, f"short_d{d}_{states[0].value}"
                )
                model.add(presence + slack >= limits.coverage_floor)
                model.add(presence >= 1)  # F2: the absolute floor
                shortfalls.append(slack)
            else:
                model.add(presence >= limits.coverage_floor)
    return shortfalls
```

(The hard branches produce exactly today's constraints — same expressions, same order — so undeclared models are unchanged.)

- [ ] **Step 4: Add the weights** (`engine/objective.py`, directly below `FORCED_SPLIT_WEIGHT`):

```python
# Declared-mode shortfalls sit ABOVE the comfort exemptions: an RN-less or
# below-minimum block bends the SAFETY tier (H3/H4, design §1), worse than
# any rest split or heavy pair. RN-less outranks body-short (D2 above D3:
# supervision is the sharper risk). Like the tiers below, phase A locks the
# proven minima as hard bounds — these weights only let phase B keep
# reducing an unproven incumbent, never trade tiers against each other.
_W_FORCED_SHORT: int = 1_000_000
FORCED_SHORT_WEIGHT = _W_FORCED_SHORT
_W_FORCED_RN_LESS: int = 20_000_000
FORCED_RN_LESS_WEIGHT = _W_FORCED_RN_LESS
```

- [ ] **Step 5: Extend the solver.** In `solve_week`:

1. Pass the flag through: `refusal = precheck_week(..., allow_short_staffed=roster_input.allow_short_staffed)`; `rn_less = add_h3(model, shift_vars, nurses, allow_short=roster_input.allow_short_staffed)`; `shortfalls = add_h4(model, shift_vars, nurses, roster_input.limits, allow_short=roster_input.allow_short_staffed)`.
2. Below `pairs_expr`, add the declared tiers (before phase A0), using a helper:

```python
def _lock_structural_minimum(
    model: cp_model.CpModel,
    expr: cp_model.LinearExpr,
    time_limit_s: float,
    num_workers: int | None,
) -> tuple[cp_model.CpSolver, CpSolverStatus]:
    """Minimise one structural count alone and lock its incumbent as a hard
    bound (spec §5): a small objective proven fast, so 'only when forced'
    never depends on the full search finishing (the H8/H9 tier pattern)."""
    model.minimize(expr)
    solver = _make_solver(time_limit_s, num_workers)
    status = solver.solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        model.add(expr <= round(solver.objective_value))
    return solver, status
```

```python
    rn_less_expr = cp_model.LinearExpr.sum(rn_less)
    shortfall_expr = cp_model.LinearExpr.sum(shortfalls)

    # --- Declared tiers (rulings D2/D3): RN-less blocks, then staff
    # shortfall, each proven minimal and locked before anything else — the
    # safety tier outranks the comfort tier (design §3). Skipped entirely
    # (empty exprs, no solve) for undeclared facilities: their model and
    # trajectory are byte-identical to today's.
    declared_wall = 0.0
    declared_proofs_complete = True
    if roster_input.allow_short_staffed:
        for tier_expr in (rn_less_expr, shortfall_expr):
            solver_t, status_t = _lock_structural_minimum(
                model, tier_expr, time_limit_s * _PHASE_A0_FRACTION, num_workers
            )
            declared_wall += solver_t.wall_time
            if status_t == cp_model.INFEASIBLE:
                return _diagnose_infeasibility(
                    nurses,
                    roster_input.requests,
                    roster_input.leave,
                    roster_input.carry_over,
                    roster_input.prev_saturday_full,
                    roster_input.limits,
                    roster_input.week_start,
                    allow_short_staffed=True,
                )
            if status_t == cp_model.UNKNOWN:
                raise SolverTimedOut(
                    f"No roster found within {time_limit_s:.0f}s, and the week "
                    "was not proven impossible — it may be solvable. "
                    "Try again or simplify."
                )
            if status_t not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                raise RuntimeError(
                    f"Solver returned an unexpected status: "
                    f"{solver_t.status_name(status_t)}"
                )
            if status_t != cp_model.OPTIMAL:
                declared_proofs_complete = False
```

3. Phase B objective gains the two terms (harmless constants when undeclared): `rn_less_expr * objective.FORCED_RN_LESS_WEIGHT + shortfall_expr * objective.FORCED_SHORT_WEIGHT + ...existing terms`.
4. Bookkeeping: `wall_time = declared_wall + solver_a0.wall_time + ...`; `note_status_a = status_a if (status_a0 == cp_model.OPTIMAL and declared_proofs_complete) else cp_model.FEASIBLE`; `remaining = max(time_limit_s - declared_wall - solver_a0.wall_time - solver_a.wall_time, _PHASE_B_MIN_SECONDS)`.
5. `_diagnose_infeasibility` gains keyword-only `allow_short_staffed: bool = False`; inside the per-day loop, guard the two scans:

```python
        if allow_short_staffed:
            # H3/H4 aren't hard for a declared facility — only a day with NO
            # available staff at all is a per-day certainty (F2 remnant).
            if not available:
                return _floor_refusal(date, 0, 1, sorted(carry_blocked))
            continue
```

- [ ] **Step 6: Run** `./venv/bin/python -m pytest tests/test_short_staffed.py -v` → all PASS.

- [ ] **Step 7: Prove nothing else moved.** Run: `./venv/bin/python -m pytest tests/ -q`
Expected: full suite green — especially `test_golden_aranos.py`, `test_two_phase.py`, `test_h8_h9.py`, `test_forced_pairs.py` untouched. Commit: `feat(engine): short-staffed mode — relaxed H3/H4 behind locked structural tiers`

---

### Task 5: Warnings — the serious block marks

**Files:**
- Modify: `engine/warnings.py` (`generate_warnings` ~75)
- Test: `tests/test_short_staffed.py` (append)

**Interfaces:**
- Consumes: `BlockCoverage.below_floor` / `.rn_present` (Task 2).
- Produces: two new warners, listed FIRST (most serious lead): RN-less blocks carry the indirect-supervision instruction verbatim; below-minimum blocks name the count. Derivable from the grid → stored declared weeks warn at every view, and the print sheet shows them (roster.html's warnings section already prints).

- [ ] **Step 1: Failing tests**

```python
def test_rn_less_block_warning_names_indirect_supervision() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    rn_less_warnings = [w for w in result.warnings if "NO REGISTERED NURSE" in w]
    assert len(rn_less_warnings) == 7
    assert all("indirect supervision" in w for w in rn_less_warnings)


def test_below_minimum_block_warning_names_the_count() -> None:
    result = solve_week(_declared_input())
    assert isinstance(result, RosterOutput)
    assert any("below the legal staffing minimum" in w for w in result.warnings)


def test_fully_staffed_week_gets_no_short_staffed_warnings(
    base_nurses: list[Nurse],
) -> None:
    result = solve_week(_input(nurses=base_nurses, allow_short_staffed=True))
    assert isinstance(result, RosterOutput)
    assert not any("NO REGISTERED NURSE" in w for w in result.warnings)
    assert not any("below the legal staffing minimum" in w for w in result.warnings)
```

- [ ] **Step 2: Run** → FAIL (no such warnings yet).

- [ ] **Step 3: Implement** (in `generate_warnings`, insert the two calls FIRST; module-level `_BLOCK_NAMES = ("morning", "afternoon")`):

```python
def _warn_rn_less_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Every block with no RN — possible only for a declared short-staffed
    facility (H3 is hard otherwise). The instruction names what the
    in-charge must ARRANGE, not just the gap — Primus's approval condition
    (rulings D2, 2026-07-17/18); it must reach the printed sheet."""
    for d, day in enumerate(coverage):
        for block, cov in zip(_BLOCK_NAMES, day):
            if cov.staff_count and not cov.rn_present:
                warnings.append(
                    f"{_DAY_NAMES[d]} {block}: NO REGISTERED NURSE on this "
                    "block — before this shift runs, make sure a registered "
                    "nurse is in indirect supervision (on call, the matron, "
                    "or a senior RN of a nearby department)"
                )


def _warn_short_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Every block below the legal floor — again only reachable via the
    standing declaration (ruling D3). Counts, not judgement."""
    for d, day in enumerate(coverage):
        for block, cov in zip(_BLOCK_NAMES, day):
            if cov.below_floor:
                warnings.append(
                    f"{_DAY_NAMES[d]} {block}: {cov.staff_count} staff — "
                    "below the legal staffing minimum (short-staffed mode)"
                )
```

- [ ] **Step 4: Run** `./venv/bin/python -m pytest tests/test_short_staffed.py tests/test_output.py -v` → PASS. Commit: `feat(engine): serious warnings for RN-less and below-minimum blocks`

---

### Task 6: Service plumbing — the declaration reaches the engine

**Files:**
- Modify: `app/service.py` (`generate_week` ~86-100)
- Test: `tests/test_service.py` (append)

**Interfaces:**
- Consumes: `StoredFacility.short_staffed` (Task 1), `RosterInput.allow_short_staffed` (Task 2).
- Produces: `generate_week` loads the parent facility and passes the flag; nothing else changes.

- [ ] **Step 1: Failing test** (append to `tests/test_service.py`, using its existing save/generate helpers and the 4-nurse team pattern from `tests/test_short_staffed.py`; team must include an SRN only if the file's helpers do)

```python
def test_generate_respects_the_standing_declaration(
    conn: store.Connection, week_start: datetime.date
) -> None:
    team = [
        Nurse(name="R.N. Amakali", rank=Rank.RN),
        Nurse(name="E.N. Beukes", rank=Rank.EN),
        Nurse(name="E.N. Cloete", rank=Rank.EN),
        Nurse(name="E.N. Dausab", rank=Rank.EN),
    ]
    _fid, department_id = store.save_combined_facility(
        conn, OWNER, "Tiny Clinic", team
    )
    refused = service.generate_week(conn, department_id, week_start)
    assert isinstance(refused, InfeasibleResult)  # undeclared: refused

    store.set_short_staffed(conn, _fid, True)
    result = service.generate_week(conn, department_id, week_start)
    assert isinstance(result, RosterOutput)  # declared: generates + persists
    assert store.load_roster(conn, department_id, week_start)
```

- [ ] **Step 2: Run** → FAIL (undeclared refusal passes, declared branch still refused).

- [ ] **Step 3: Implement** in `generate_week`, after `department = store.load_department(...)`:

```python
    # The standing short-staffed declaration lives on the parent facility
    # (rulings D2/D3): one load, passed through verbatim — the service adds
    # no scheduling judgement of its own.
    facility = store.load_facility(conn, department.facility_id)
```

and `allow_short_staffed=facility.short_staffed` in the `RosterInput(...)` construction.

- [ ] **Step 4: Run** `./venv/bin/python -m pytest tests/test_service.py -v` → PASS. Commit: `feat(service): pass the facility's short-staffed declaration to the engine`

---

### Task 7: Settings toggle — quiet card, serious copy, targeted nudge

**Files:**
- Modify: `web/views.py` (`settings` ~959, new POST route below it), `web/templates/settings.html`, `web/i18n.py`
- Test: `tests/test_web.py` (append)

**Interfaces:**
- Consumes: `store.set_short_staffed` (Task 1), `TeamSummary` (existing: `team_size`, `rn_count`, `min_team`).
- Produces: endpoint `pages.settings_short_staffed` (POST only); settings view passes `short_staffed=fac.parent.short_staffed`, `needs_mode=summary.team_size < summary.min_team or summary.rn_count < 2`.

- [ ] **Step 1: Failing tests** (append to `tests/test_web.py`, mirroring its client/login fixtures and URL helpers — read neighbouring tests first)

```python
def test_settings_toggle_flips_short_staffed(client: FlaskClient) -> None:
    page = client.get("/facility/Aranos/settings")
    assert b"short-staffed" in page.data.lower()
    resp = client.post(
        "/facility/Aranos/settings/short-staffed",
        data={"enabled": "1", "csrf_token": _csrf(client)},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "aan" in resp.get_data(as_text=True).lower() or "on" in resp.get_data(
        as_text=True
    ).lower()


def test_short_staffed_toggle_is_owner_scoped(client: FlaskClient) -> None:
    # another owner's facility name must 404 through the resolver, same as
    # every unit route (tenant-isolation pattern, security audit 2026-07-13)
    resp = client.post(
        "/facility/NotMine/settings/short-staffed",
        data={"enabled": "1", "csrf_token": _csrf(client)},
    )
    assert resp.status_code == 404


def test_nudge_appears_only_for_teams_that_need_it(client: FlaskClient) -> None:
    # the fixture team (>= 6 nurses, >= 2 RNs) must NOT see the nudge;
    # a 4-nurse unit must. Follow the fixture-building pattern used by the
    # existing settings/team tests to create the small unit.
    page = client.get("/facility/Aranos/settings")
    assert i18n.TABLE["short_staffed.nudge"]["en"][:30] not in page.get_data(
        as_text=True
    )
```

(Adapt helper names — `_csrf`, fixture facility name, i18n table access — to what `tests/test_web.py` actually uses; the assertions are the contract.)

- [ ] **Step 2: Run** → FAIL (404 on the POST route).

- [ ] **Step 3: Implement the view changes.**

```python
@bp.route("/facility/<name>/settings/short-staffed", methods=["POST"])
@bp.route("/facility/<name>/d/<department>/settings/short-staffed", methods=["POST"])
def settings_short_staffed(name: str, department: str | None = None) -> ResponseReturnValue:
    """Flip the standing short-staffed declaration (rulings D2/D3).

    A settings-page form, POST-only — deliberately NOT a per-week button
    (alarm-fatigue ruling). The resolver's owner scoping is the authz."""
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    enabled = request.form.get("enabled") == "1"
    store.set_short_staffed(conn, fac.parent.id, enabled)
    _audit("facility.short_staffed", fac.parent.id, enabled)
    flash(
        i18n.translate(
            "flash.short_staffed_on" if enabled else "flash.short_staffed_off",
            g.lang,
        ),
        "success",
    )
    return redirect(_unit_url("pages.settings", fac))
```

`settings()` passes the two extra context values (`short_staffed`, `needs_mode` as defined in Interfaces).

- [ ] **Step 4: Template** — insert before the danger-zone section of `settings.html`:

```jinja
  {# Short-staffed mode (rulings D2/D3): a standing declaration, never a
     default and never per-week. The card is quiet by design; the nudge
     line appears only when the team's own arithmetic cannot meet the
     legal floor (subtle suggestion — 2026-07-18 ruling). #}
  <section class="card">
    <h2>{{ t('short_staffed.title') }}</h2>
    {% if needs_mode and not short_staffed %}
      <p>{{ t('short_staffed.nudge') }}</p>
    {% endif %}
    <p class="muted">{{ t('short_staffed.explain') }}</p>
    <p><strong>{{ t('short_staffed.condition') }}</strong></p>
    <form method="post"
          action="{{ url_for('pages.settings_short_staffed', **facility.url_kwargs) }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      {% if short_staffed %}
        <input type="hidden" name="enabled" value="0">
        <p>{{ t('short_staffed.state_on') }}</p>
        <button class="btn" type="submit">{{ t('short_staffed.turn_off') }}</button>
      {% else %}
        <input type="hidden" name="enabled" value="1">
        <button class="btn" type="submit">{{ t('short_staffed.turn_on') }}</button>
      {% endif %}
    </form>
  </section>
```

(Mirror the csrf hidden-input exactly as an existing POST form does — check `carry_over.html`.)

- [ ] **Step 5: i18n** (EN final, AF `# review`):

```python
    "short_staffed.title": {"en": "Short-staffed mode", "af": "Onderbeman-modus"},  # review
    "short_staffed.nudge": {
        "en": (
            "This team is too small to meet the legal minimum of 3 staff "
            "and a registered nurse on every shift. If your ward truly "
            "runs short-staffed, this mode is for you."
        ),
        "af": (  # review
            "Hierdie span is te klein om die wetlike minimum van 3 "
            "personeel en 'n geregistreerde verpleegkundige op elke skof "
            "te haal. As jou saal werklik onderbeman is, is hierdie modus "
            "vir jou."
        ),
    },
    "short_staffed.explain": {
        "en": (
            "For wards that cannot staff the legal minimums. The roster "
            "generates with as few gaps as legally possible, and every "
            "shift below 3 staff or without a registered nurse is clearly "
            "marked — on screen and on the printed sheet."
        ),
        "af": (  # review
            "Vir sale wat nie die wetlike minimums kan beman nie. Die "
            "rooster genereer met so min gapings as wetlik moontlik, en "
            "elke skof onder 3 personeel of sonder 'n geregistreerde "
            "verpleegkundige word duidelik gemerk — op die skerm en op die "
            "gedrukte blad."
        ),
    },
    "short_staffed.condition": {
        "en": (
            "You must make sure a registered nurse is in indirect "
            "supervision of every marked shift — on call, the matron, or a "
            "senior RN nearby."
        ),
        "af": (  # review
            "Jy moet seker maak 'n geregistreerde verpleegkundige hou "
            "indirekte toesig oor elke gemerkte skof — op bystand, die "
            "matrone, of 'n senior GV naby."
        ),
    },
    "short_staffed.state_on": {
        "en": "Short-staffed mode is ON for this facility.",
        "af": "Onderbeman-modus is AAN vir hierdie fasiliteit.",  # review
    },
    "short_staffed.turn_on": {
        "en": "Turn on short-staffed mode",
        "af": "Skakel onderbeman-modus aan",  # review
    },
    "short_staffed.turn_off": {
        "en": "Turn off short-staffed mode",
        "af": "Skakel onderbeman-modus af",  # review
    },
    "flash.short_staffed_on": {
        "en": (
            "Short-staffed mode is on — every marked shift needs a "
            "registered nurse in indirect supervision."
        ),
        "af": (  # review
            "Onderbeman-modus is aan — elke gemerkte skof benodig 'n "
            "geregistreerde verpleegkundige in indirekte toesig."
        ),
    },
    "flash.short_staffed_off": {
        "en": "Short-staffed mode is off.",
        "af": "Onderbeman-modus is af.",  # review
    },
```

- [ ] **Step 6: Run** `./venv/bin/python -m pytest tests/test_web.py tests/test_i18n.py -v` → PASS. Commit: `feat(web): short-staffed settings toggle with serious copy and targeted nudge`

---

### Task 8: Discovery hint on refusals + declared weeks render their marks

**Files:**
- Modify: `web/views.py` (`generate` infeasible render ~597), `web/templates/infeasible.html`, `web/i18n.py`
- Test: `tests/test_web.py` (append)

**Interfaces:**
- Consumes: `InfeasibleResult.failing_constraint`, `fac.parent.short_staffed` (Task 1), Task 7's settings endpoint.
- Produces: the refusal page shows a one-line settings link **only when** the refusal is H3/H4-class AND the facility is undeclared — the "suggestion at the exact moment of need" that covers 6-nurse teams on heavy-leave weeks.

- [ ] **Step 1: Failing tests**

```python
def test_refusal_hints_short_staffed_mode_for_undeclared_h4(client: FlaskClient) -> None:
    # generate for a 4-nurse undeclared unit (build via the small-unit
    # fixture pattern from task 7's nudge test) -> refusal page carries the
    # hint and links to settings
    ...
    assert "short-staffed mode" in page_text.lower()
    assert "/settings" in page_text


def test_refusal_shows_no_hint_when_already_declared(client: FlaskClient) -> None:
    # declared unit whose refusal is law-tier (e.g. zero RNs) -> no hint
    ...
    assert "short-staffed mode in settings" not in page_text.lower()


def test_declared_roster_page_shows_the_block_marks(client: FlaskClient) -> None:
    # declared 4-nurse unit, generate via POST, follow to the roster page:
    # the RN-less warnings (with the indirect-supervision wording) render
    assert "indirect supervision" in page_text.lower()
```

(Flesh the `...` out with the file's existing fixture-building helpers — the three assertions are the contract; the roster-page test needs no new rendering code, it proves Task 5's warnings flow through the existing warnings section.)

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement.** In `generate()`'s infeasible render, add to the context:

```python
            # The discovery hint (design §3, "subtle suggestion" ruling
            # 2026-07-18): only at the exact moment of need — an H3/H4-class
            # refusal — and only for a facility that hasn't declared yet.
            show_short_staffed_hint=(
                result.failing_constraint in ("H3", "H4")
                and not fac.parent.short_staffed
            ),
```

`infeasible.html`, after the `nothing_saved` line:

```jinja
  {% if show_short_staffed_hint %}
    <p class="muted">
      {{ t('infeasible.short_staffed_hint') }}
      <a href="{{ url_for('pages.settings', **facility.url_kwargs) }}">{{ t('settings.title') }}</a>
    </p>
  {% endif %}
```

i18n:

```python
    "infeasible.short_staffed_hint": {
        "en": (
            "If your facility genuinely runs short-staffed, you can turn on "
            "short-staffed mode — the roster will then generate with every "
            "gap clearly marked:"
        ),
        "af": (  # review
            "As jou fasiliteit werklik onderbeman is, kan jy onderbeman-"
            "modus aanskakel — die rooster genereer dan met elke gaping "
            "duidelik gemerk:"
        ),
    },
```

- [ ] **Step 4: Run** `./venv/bin/python -m pytest tests/test_web.py -v` → PASS. Commit: `feat(web): refusal-time discovery hint + declared weeks render their marks`

---

### Task 9: Spec + docs amendments, full gates

**Files:**
- Modify: `docs/nurse-roster-engine-v1-spec_2.md` (H3, H4, §1 inputs, §5 tier paragraph, §7 warnings), `docs/nurse-roster-project-brief.md` (§6 coverage rule note), `docs/superpowers/specs/2026-07-17-understaffing-rulings-design.md` (addendum)
- Test: full suite + gates

- [ ] **Step 1: Spec H3/H4** — append to each, in H9-exemption style: a **Declared-facility exemption (ruling 2026-07-17, built 2026-07-18)** paragraph stating: relaxation exists only behind the standing facility declaration (never default, never per-week); counts minimized in their own phase-A tiers (rn-less above shortfall, both above splits/pairs) and locked before phase B; hard remnants ≥ 1 staff per block (F2) and ≥ 1 RN on the team; every realized gap is a durable warning, the RN-less one carrying the indirect-supervision instruction (Nursing Act 2004 + 2014 scope regs: direct **or** indirect supervision). §1 inputs table gains a "Short-staffed declaration" row (facility-level, standing, default off). §5's forced-exemptions paragraph extends the lexicographic list. §7's warnings list adds the two new marks.

- [ ] **Step 2: Brief §6** — one sentence after the floor bullet: the floor stays fixed law; a facility that provably cannot meet it may **declare** short-staffed mode, which generates with every gap marked and an indirect-supervision instruction instead of refusing (rulings 2026-07-17/18).

- [ ] **Step 3: Design-doc addendum** (top of the 2026-07-17 file, under Status):

```markdown
**Addendum 2026-07-18 (Stack B build rulings):** (1) never a default — the
mode is a quiet standing setting; (2) the suggestion is targeted by the
team's own arithmetic: a settings nudge only when team_size < 6 or
rn_count < 2 (teams that cannot meet H3/H4 even at full attendance —
min_team = 2 x floor; 2 RNs = 14 RN-presences = the 14 blocks), while
6-nurse teams on heavy-leave weeks are caught by the refusal-time hint
instead; (3) the RN-less warning's indirect-supervision instruction is
re-affirmed as the approval condition and must reach the printed sheet.
F1 was resolved in Stack A (splits above pairs). F2 (absolute floor = 1
staff per block) confirmed at plan approval. F3 (landing copy) remains
open, post-ship.
```

- [ ] **Step 4: Gates.**

```bash
./venv/bin/black engine/ app/ web/ tests/ && ./venv/bin/ruff check engine/ app/ web/ tests/ && ./venv/bin/mypy engine/ app/ web/
./venv/bin/python -m pytest tests/ -q
```

Expected: all clean, full suite green.

- [ ] **Step 5: Commit** `docs(spec): declared-facility exemptions for H3/H4 + 2026-07-18 rulings addendum`, then push the branch and open the PR (body: rulings summary, test counts, the never-default guarantee, prod-migration note from Task 1).

---

## Self-review notes

- Spec coverage: design §3 data ✓ (T1), engine ✓ (T2–T4), precheck ✓ (T3), warnings ✓ (T5), discovery hint ✓ (T8), settings UI ✓ (T7), spec amendment ✓ (T9), tenant isolation ✓ (T7), golden unchanged ✓ (T4 step 7). Design §6-B headline cases all have tasks.
- The nudge range (2026-07-18 "teams of 4–6?" question) is answered by arithmetic, not a magic number: `team_size < min_team (= 2 × floor = 6) or rn_count < 2` — the teams that cannot meet H3/H4 even at full attendance. Teams of exactly 6 are viable on normal weeks and are caught by the refusal-time hint precisely when a heavy-leave week breaks them.
- Warnings derive from the grid/coverage only → stored declared weeks keep their marks at every view with zero persistence changes.
