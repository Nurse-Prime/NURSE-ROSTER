# Rotation Fairness (Sunday & Weekend-Off) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix S17's weekend-off rotation so it scales with team size instead of capping at one nurse per week, and add "overdue" warnings for both Sunday and weekend-off rotation, self-calibrated from each team's own observed history.

**Architecture:** Two independent changes to the existing `engine`/`app` layering (`web` → `app` → `engine`, engine never touches storage). (1) `engine/objective.py`'s S17 tee-up facet changes from a single OR-flag to a per-nurse penalty sum, letting S13 (even daily presence) be the sole counterweight — no new capacity math. (2) New self-calibrated cadence facts (`sunday_cycle_weeks`, `weekend_off_cycle_weeks`, per-nurse `weeks_since_*`) are derived in `app/service.py` from stored weeks, threaded through `RosterInput` the same way `sunday_history` already is, and turned into two new warning types in `engine/warnings.py`.

**Tech Stack:** Python 3.14, Google OR-Tools CP-SAT, Postgres (via `app/store.py`), pytest.

**Spec:** [docs/superpowers/specs/2026-09-09-rotation-fairness-design.md](../specs/2026-09-09-rotation-fairness-design.md)

## Global Constraints

- Engine layering is strict: `engine/` never imports from `app/` or touches the database. All new facts arrive on `RosterInput` as plain data (dicts / `int | None`), exactly like existing `sunday_history` and `weekend_off_history`.
- No facility-level configuration or dial for any of this (spec decision, design doc §2) — every new number is derived, never entered.
- `RosterOutput.warnings` stays `list[str]` — no new warning type/dataclass, matching every existing warning.
- Full test suite takes 35-40 minutes (real CP-SAT solves) — run targeted test files during development, the full suite only before the final commit of the plan.
- `black .`, `ruff check .`, and `mypy engine/ app/ web/` must stay clean after every task (project standard, CLAUDE.md).

---

### Task 1: Fix S17's tee-up mechanism — per-nurse sum instead of a single OR flag

**Files:**
- Modify: `engine/objective.py:297-349` (`_s17_weekend_off`)
- Test: `tests/test_weekend_off.py`

**Interfaces:**
- Consumes: nothing new — `_s17_weekend_off`'s existing signature
  (`model, shift_vars, nurses, prev_weekend_rest, weekend_off_history`) is
  unchanged; `arrangement_terms` in the same file still calls it exactly as
  today.
- Produces: no new symbols. Behavior only: the tee-up facet can now credit
  more than one due nurse per week.

This is the bug behind the reported complaint: today, a team of 5 and a team
of 25 both get exactly one nurse rotated onto a weekend-off per week, because
the tee-up facet is a single shared miss-flag satisfied by *any one* due
nurse. Fixing it lets bigger teams rotate faster, bounded only by S13's
existing even-presence penalty — no new target number is computed anywhere.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_weekend_off.py` (after the existing
`test_tee_up_steers_a_due_nurse_to_rest_fri_sat`):

```python
def test_tee_up_scales_with_team_size() -> None:
    """S17(i) fix (design 2026-09-09-rotation-fairness-design.md §4): teeing
    up is a per-nurse sum now, not a single shared OR flag — a large team
    where everyone is due (cold-start history) should see MORE than one
    nurse rotated onto Fri+Sat rest, not always exactly one.
    """
    team = _team(5, 15)  # 20 nurses, cold start: weekend_off_history empty
    result = solve_week(
        make_input(team),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    teed = [
        n.name
        for n in team
        if not result.grid[n.name][5].is_working
        and not result.grid[n.name][6].is_working
    ]
    assert len(teed) > 1, f"expected more than one nurse teed up, got {teed}"
```

Also add the `make_input` import already present isn't affected — this file
already imports it (see top of file).

- [ ] **Step 2: Run test to verify it fails**

Run: `./venv/bin/pytest tests/test_weekend_off.py::test_tee_up_scales_with_team_size -v`
Expected: FAIL — `assert len(teed) > 1` fails (today's code produces at most
one nurse resting Fri+Sat purely from the tee-up facet).

- [ ] **Step 3: Replace the tee-up facet with a per-nurse sum**

In `engine/objective.py`, replace the block inside `_s17_weekend_off`
(currently lines ~328-338, the `# (i) tee-up...` comment through
`terms.append(_W_S17_TEE * tee_miss)`) with:

```python
    # (i) tee-up: each due nurse gets her own miss term, mirroring facet (ii)
    # below — no shared "any one" flag, so the solver can tee up as many due
    # nurses as the week can actually afford. S13's even-presence penalty is
    # the sole counterweight (design 2026-09-09-rotation-fairness-design.md
    # §4): a weekend-off moves WHERE a nurse's already-fixed rest days land,
    # never adds rest, so clustering — not headcount — is the only real
    # cost, and S13 already prices exactly that, self-calibrated to this
    # team's own numbers. No target percentage is computed anywhere.
    for i in sorted(due):
        end = model.new_bool_var(f"s17_tee_end_n{i}")
        model.add(end <= shift_vars[i][fri][ShiftState.REST])
        model.add(end <= shift_vars[i][sat][ShiftState.REST])
        tee_miss = model.new_bool_var(f"s17_tee_miss_n{i}")
        model.add(tee_miss >= 1 - end)
        terms.append(_W_S17_TEE * tee_miss)
```

Also update the function's docstring — replace the sentence *"Facet (i)
tee-up: penalise once when NO due nurse ends this week resting Fri+Sat — an
OR, so steering one nurse satisfies it and the rule never pushes the whole
team to the weekend."* with:

```
    Facet (i) tee-up: penalise, per due nurse, when she does NOT end this
    week resting Fri+Sat — a per-nurse sum, mirroring facet (ii), so the
    solver can tee up as many due nurses as S13's even-presence penalty
    allows (design 2026-09-09-rotation-fairness-design.md §4).
```

- [ ] **Step 4: Run the test again**

Run: `./venv/bin/pytest tests/test_weekend_off.py::test_tee_up_scales_with_team_size -v`
Expected: PASS. If it still fails (S13's counterweight dominates
`_W_S17_TEE` too strongly to tee up more than one), this is expected tuning
work flagged in the design doc §4 — increase `_W_S17_TEE` in
`engine/objective.py` (try doubling it, from `25` to `50`) and rerun this
step until it passes. Record the final value in the commit message if it
changed.

- [ ] **Step 5: Run the full weekend-off and Sunday test files**

Run: `./venv/bin/pytest tests/test_weekend_off.py tests/test_sunday_rotation.py -v`
Expected: PASS — the existing facet-(ii) completion tests and the original
single-due tee-up test (`test_tee_up_steers_a_due_nurse_to_rest_fri_sat`,
which only asserts *at least* one nurse gets teed up) are unaffected by this
change.

- [ ] **Step 6: Run the golden Aranos regression and review the diff by hand**

Run: `./venv/bin/pytest tests/test_golden_aranos.py -v`

This is very likely to **change**, not stay byte-identical: Aranos's
`samples/aranos.py` input has no `weekend_off_history` (cold start), so
every one of its 17 floor nurses is currently tied at "most due" — meaning
the old OR mechanism arbitrarily picked one, and the new per-nurse sum may
now tee up several at once. **Do not edit the golden fixture to make this
test pass without review.** If it fails:
1. Print the new roster (`engine.render.render_roster` or inspect
   `result.grid` in a scratch script) and confirm every hard rule still
   holds and the extra weekend-offs look reasonable (not concentrated in a
   way that thins any block below S13's healthy band).
2. Show the before/after diff to Primus for explicit sign-off before
   updating `tests/test_golden_aranos.py`'s expected values — this project's
   testing discipline treats the golden test as an *approved* reference, not
   just a snapshot (CLAUDE.md: "asserts the output ... matches an approved
   result").

- [ ] **Step 7: Format, lint, type-check**

Run: `source venv/bin/activate && black engine/objective.py tests/test_weekend_off.py && ruff check engine/objective.py tests/test_weekend_off.py --fix && mypy engine/`
Expected: clean.

- [ ] **Step 8: Commit**

```bash
git add engine/objective.py tests/test_weekend_off.py
git commit -m "$(cat <<'EOF'
fix: S17 tee-up scales with team size instead of capping at one

The tee-up facet was a single OR flag satisfied by any one due nurse,
so a 5-person ward and a 25-person ward both rotated exactly one
weekend-off per week. Now it's a per-nurse sum, same shape as the
completion facet, bounded only by S13's existing even-presence
penalty — no new target number.
EOF
)"
```

(If the golden Aranos fixture needed updating per Step 6, include
`tests/test_golden_aranos.py` in this commit too, with Primus's review noted
in the commit body.)

---

### Task 2: Thread self-calibrated overdue-rotation facts through the engine

**Files:**
- Modify: `engine/model.py` (`RosterInput`)
- Modify: `engine/warnings.py` (`generate_warnings` + two new private functions)
- Modify: `engine/solver.py:918-925` (`_extract_solution`'s `generate_warnings` call)
- Modify: `tests/conftest.py` (`make_input`)
- Test: `tests/test_sunday_rotation.py`, `tests/test_weekend_off.py`

**Interfaces:**
- Consumes: nothing from Task 1 — independent change (though both touch
  `engine/objective.py`/`engine/warnings.py`'s neighborhood; no function
  signature collision).
- Produces: `RosterInput` gains four new fields —
  `sunday_cycle_weeks: int | None = None`,
  `weeks_since_full_sunday: dict[str, int] = field(default_factory=dict)`,
  `weekend_off_cycle_weeks: int | None = None`,
  `weeks_since_weekend_off: dict[str, int] = field(default_factory=dict)`.
  Task 3 populates these from real stored-week history; this task only
  proves the plumbing and warning text with literal test values.

This task builds the *visibility* layer (design §3-§4): given a cadence
number and a per-nurse "weeks since" count (computed however the caller
likes), produce a durable warning naming the overdue nurse. No history
derivation yet — that's Task 3.

- [ ] **Step 1: Write the failing test (Sunday)**

Add to `tests/test_sunday_rotation.py`:

```python
def test_overdue_sunday_warning_names_the_nurse() -> None:
    """A nurse past this team's own Sunday cadence (with margin) is flagged
    by name (design 2026-09-09-rotation-fairness-design.md §3)."""
    result = solve_week(
        make_input(
            _POOL,
            sunday_cycle_weeks=2,
            weeks_since_full_sunday={"EN_3": 5},
        )
    )
    assert isinstance(result, RosterOutput)
    if result.grid["EN_3"][0] != ShiftState.FULL:
        assert any(
            "EN_3" in w and "hasn't had a full Sunday" in w
            for w in result.warnings
        ), result.warnings


def test_no_overdue_sunday_warning_below_the_margin() -> None:
    """A nurse only slightly behind cadence (at, not past, the 1.5x margin)
    is not flagged."""
    result = solve_week(
        make_input(
            _POOL,
            sunday_cycle_weeks=4,
            weeks_since_full_sunday={"EN_3": 4},
        )
    )
    assert isinstance(result, RosterOutput)
    assert not any("hasn't had a full Sunday" in w for w in result.warnings)
```

- [ ] **Step 2: Run to verify both fail**

Run: `./venv/bin/pytest tests/test_sunday_rotation.py::test_overdue_sunday_warning_names_the_nurse tests/test_sunday_rotation.py::test_no_overdue_sunday_warning_below_the_margin -v`
Expected: both FAIL — `make_input` does not yet accept `sunday_cycle_weeks`
or `weeks_since_full_sunday` (`TypeError: unexpected keyword argument`).

- [ ] **Step 3: Add the new fields to `RosterInput`**

In `engine/model.py`, inside `RosterInput` (after the existing
`weekend_off_history` field, before `allow_short_staffed`), add:

```python
    # Self-calibrated overdue-rotation facts (design 2026-09-09-rotation-
    # fairness-design.md §3-§4): derived from stored weeks, feeding only the
    # two overdue warnings below — never the solve itself. None/empty are
    # the documented cold-start states (no basis yet to judge "overdue").
    sunday_cycle_weeks: int | None = None
    weeks_since_full_sunday: dict[str, int] = field(default_factory=dict)
    weekend_off_cycle_weeks: int | None = None
    weeks_since_weekend_off: dict[str, int] = field(default_factory=dict)
```

- [ ] **Step 4: Thread the new fields through `make_input`**

In `tests/conftest.py`, add four parameters to `make_input` (after
`weekend_off_history`) and pass them through to `RosterInput`:

```python
def make_input(
    nurses: list[Nurse],
    week_start: datetime.date = TEST_WEEK_START,
    carry_over: dict[str, int] | None = None,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
    limits: LegalLimits | None = None,
    prev_saturday_full: dict[str, bool] | None = None,
    sunday_history: dict[str, SundayHistory] | None = None,
    prev_weekend_rest: dict[str, bool] | None = None,
    weekend_off_history: dict[str, int] | None = None,
    sunday_cycle_weeks: int | None = None,
    weeks_since_full_sunday: dict[str, int] | None = None,
    weekend_off_cycle_weeks: int | None = None,
    weeks_since_weekend_off: dict[str, int] | None = None,
) -> RosterInput:
    """Construct a RosterInput with sensible defaults for tests.

    limits defaults to the statutory envelope; pass a custom LegalLimits only to
    exercise the legal rules (H5 hours cap, H7 consecutive days) or a lower
    ``coverage_floor`` for a small-team edge case — the documented test-only
    override path (2026-07-14 standard-week ruling: the floor is fixed law
    everywhere else, so this is the only place a test may relax it).
    """
    return RosterInput(
        week_start=week_start,
        nurses=nurses,
        carry_over=carry_over or {n.name: 0 for n in nurses},
        requests=requests or [],
        leave=leave or [],
        limits=limits or STATUTORY_LIMITS,
        prev_saturday_full=prev_saturday_full or {},
        sunday_history=sunday_history or {},
        prev_weekend_rest=prev_weekend_rest or {},
        weekend_off_history=weekend_off_history or {},
        sunday_cycle_weeks=sunday_cycle_weeks,
        weeks_since_full_sunday=weeks_since_full_sunday or {},
        weekend_off_cycle_weeks=weekend_off_cycle_weeks,
        weeks_since_weekend_off=weeks_since_weekend_off or {},
    )
```

- [ ] **Step 5: Add the two new warning functions**

In `engine/warnings.py`, add a new constant near the top (after
`_FAIRNESS_THRESHOLD`):

```python
# How far past a team's own derived cadence a nurse must be before she's
# flagged overdue (design 2026-09-09-rotation-fairness-design.md §3) — a
# proposed default; validate against real stored data and adjust if it
# fires too eagerly or too rarely in practice.
_OVERDUE_MARGIN: float = 1.5
```

Then add two new private functions (near the end of the file, after
`_warn_short_blocks`):

```python
def _warn_overdue_sunday(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    cycle_weeks: int | None,
    weeks_since: dict[str, int],
) -> None:
    """Flag a nurse who has gone well past this team's own Sunday rotation
    cadence without a full Sunday (design 2026-09-09-rotation-fairness-
    design.md §3).

    ``cycle_weeks`` is None when there's no basis to judge yet (cold start,
    or no full Sundays ever observed) — nothing is flagged. A nurse getting
    a full Sunday THIS week is never flagged even if she was overdue walking
    in: ``weeks_since`` reflects prior weeks only, so her own grid is
    checked directly to catch that reset.
    """
    if cycle_weeks is None:
        return
    threshold = cycle_weeks * _OVERDUE_MARGIN
    for name in sorted(weeks_since):
        if name == srn_name:
            continue
        schedule = grid.get(name)
        if schedule is not None and schedule[0] == ShiftState.FULL:
            continue  # she's getting one this week — no longer overdue
        weeks = weeks_since[name]
        if weeks > threshold:
            warnings.append(
                f"{name}: hasn't had a full Sunday in {weeks} weeks "
                f"(expected roughly every {cycle_weeks})"
            )


def _warn_overdue_weekend_off(
    warnings: list[str],
    srn_name: str,
    cycle_weeks: int | None,
    weeks_since: dict[str, int],
) -> None:
    """Flag a nurse who has gone well past this team's own weekend-off
    rotation cadence without a completed weekend off (design 2026-09-09-
    rotation-fairness-design.md §4).

    Same cadence/suppression rules as ``_warn_overdue_sunday``, but a
    completed block can never be confirmed from THIS week's grid alone (it
    needs next week's Sun+Mon too, per S17), so unlike the Sunday warning
    there is no this-week reset check here — ``weeks_since`` is trusted as
    computed.
    """
    if cycle_weeks is None:
        return
    threshold = cycle_weeks * _OVERDUE_MARGIN
    for name in sorted(weeks_since):
        if name == srn_name:
            continue
        weeks = weeks_since[name]
        if weeks > threshold:
            warnings.append(
                f"{name}: hasn't had a weekend off in {weeks} weeks "
                f"(expected roughly every {cycle_weeks})"
            )
```

Update `generate_warnings`'s signature and body to accept and use the four
new facts:

```python
def generate_warnings(
    grid: dict[str, list[ShiftState]],
    weekly_hours: dict[str, int],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
    srn_name: str,
    rn_names: set[str],
    *,
    prev_saturday_full: dict[str, bool] | None = None,
    sunday_cycle_weeks: int | None = None,
    weeks_since_full_sunday: dict[str, int] | None = None,
    weekend_off_cycle_weeks: int | None = None,
    weeks_since_weekend_off: dict[str, int] | None = None,
) -> list[str]:
    """Produce human-readable advisory messages from a solved roster. See spec §7.

    ``rn_names`` is required (not defaulted): every caller knows its RN set,
    and a silently-empty set would suppress the H9 pair warnings without
    saying so (Task 3 of the 2026-07-14 standard-week-law plan dropped the
    old ``config`` param and the previous ``None`` default with it).

    ``prev_saturday_full`` is the H9 seam input (spec H9 amendment): True per
    RN when the *previous* week's Saturday was a 7-7, needed to warn a seam
    pair. The four ``sunday_cycle_weeks``/``weeks_since_*`` facts are the
    self-calibrated overdue-rotation inputs (design 2026-09-09-rotation-
    fairness-design.md §3-§4) — all trailing and defaulted so existing
    callers need no change.
    """
    warnings: list[str] = []
    _warn_rn_less_blocks(warnings, coverage)
    _warn_short_blocks(warnings, coverage)
    _warn_floor_blocks(warnings, coverage)
    _warn_split_rest(warnings, grid, srn_name)
    _warn_full_pairs(warnings, grid, rn_names, prev_saturday_full or {})
    _warn_ot(warnings, weekly_hours, srn_name)
    _warn_nonstandard_week(warnings, grid, srn_name)
    _warn_sunday_duty(warnings, grid, srn_name)
    _warn_fairness(warnings, grid, srn_name)
    _warn_overdue_sunday(
        warnings, grid, srn_name, sunday_cycle_weeks, weeks_since_full_sunday or {}
    )
    _warn_overdue_weekend_off(
        warnings, srn_name, weekend_off_cycle_weeks, weeks_since_weekend_off or {}
    )
    return warnings
```

- [ ] **Step 6: Thread the facts through `engine/solver.py`**

In `engine/solver.py`, in `_extract_solution` (around line 918), update the
`generate_warnings` call:

```python
    warnings = generate_warnings(
        grid,
        weekly_hours,
        coverage,
        srn_name,
        rn_names,
        prev_saturday_full=roster_input.prev_saturday_full,
        sunday_cycle_weeks=roster_input.sunday_cycle_weeks,
        weeks_since_full_sunday=roster_input.weeks_since_full_sunday,
        weekend_off_cycle_weeks=roster_input.weekend_off_cycle_weeks,
        weeks_since_weekend_off=roster_input.weeks_since_weekend_off,
    )
```

- [ ] **Step 7: Run the new tests**

Run: `./venv/bin/pytest tests/test_sunday_rotation.py -v`
Expected: PASS.

- [ ] **Step 8: Write, then pass, the weekend-off equivalent**

Add to `tests/test_weekend_off.py`:

```python
def test_overdue_weekend_off_warning_names_the_nurse() -> None:
    """A nurse past this team's own weekend-off cadence is flagged by name
    (design 2026-09-09-rotation-fairness-design.md §4)."""
    result = solve_week(
        make_input(
            _team(3, 7),
            weekend_off_cycle_weeks=3,
            weeks_since_weekend_off={"EN_5": 6},
        ),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert any(
        "EN_5" in w and "hasn't had a weekend off" in w for w in result.warnings
    ), result.warnings


def test_no_overdue_weekend_off_warning_below_the_margin() -> None:
    """A nurse only slightly behind cadence is not flagged."""
    result = solve_week(
        make_input(
            _team(3, 7),
            weekend_off_cycle_weeks=4,
            weeks_since_weekend_off={"EN_5": 4},
        ),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert not any("hasn't had a weekend off" in w for w in result.warnings)
```

Run: `./venv/bin/pytest tests/test_weekend_off.py -v`
Expected: PASS (all tests in the file, including Task 1's and the
pre-existing ones).

- [ ] **Step 9: Format, lint, type-check**

Run: `source venv/bin/activate && black engine/model.py engine/warnings.py engine/solver.py tests/conftest.py tests/test_sunday_rotation.py tests/test_weekend_off.py && ruff check engine/ tests/ --fix && mypy engine/`
Expected: clean.

- [ ] **Step 10: Run the full engine test directory to confirm nothing else broke**

Run: `./venv/bin/pytest tests/test_sunday_rotation.py tests/test_weekend_off.py tests/test_forced_pairs.py tests/test_h8_h9.py tests/test_output.py tests/test_golden_aranos.py -v`
Expected: PASS (golden Aranos should already reflect whatever Task 1 settled
on — this task adds no new warnings for Aranos since `sunday_cycle_weeks`/
`weekend_off_cycle_weeks` stay `None` when nothing populates them, which
`samples/aranos.py` doesn't, until Task 3).

- [ ] **Step 11: Commit**

```bash
git add engine/model.py engine/warnings.py engine/solver.py tests/conftest.py tests/test_sunday_rotation.py tests/test_weekend_off.py
git commit -m "$(cat <<'EOF'
feat: overdue-rotation warnings for Sunday and weekend-off (plumbing)

RosterInput gains four self-calibrated facts (sunday_cycle_weeks,
weeks_since_full_sunday, weekend_off_cycle_weeks,
weeks_since_weekend_off) and two new warnings that fire when a nurse
falls meaningfully behind her own team's observed rotation cadence.
Derivation from real stored history lands in the next commit — this
proves the plumbing with literal test values.
EOF
)"
```

---

### Task 3: Derive the cadence facts from stored weeks in `app/service.py`

**Files:**
- Modify: `app/service.py`
- Test: `tests/test_service.py`

**Interfaces:**
- Consumes: `RosterInput.sunday_cycle_weeks` / `weeks_since_full_sunday` /
  `weekend_off_cycle_weeks` / `weeks_since_weekend_off` (Task 2);
  `store.load_recent_rosters_before`, `store.names_ever_rostered` (existing,
  unchanged); `ShiftState.is_working`, `ShiftState.FULL` (existing).
- Produces: nothing new for later tasks — this is the last engine-facing
  task. `generate_week` now populates the four new `RosterInput` fields for
  real.

This is where the design doc's self-calibration actually happens: reading
the same stored-week history the existing `sunday_history`/
`weekend_off_history` already read, but computing a wider-window average
rate and a per-nurse "how long has it been" fact.

- [ ] **Step 1: Write the failing test — cycle-weeks arithmetic**

Add to `tests/test_service.py`, after the existing `# S16 Sunday history`
test block (after `test_sunday_history_drops_departed_nurses`, before the
`# S17 weekend-off seam` section header):

```python
def test_sunday_cycle_weeks_derived_from_observed_rate(
    conn: store.Connection, trio_facility: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 floor nurses, 1 full Sunday observed every week for 4 weeks ->
    ceil(3 / 1.0) = 3 weeks expected per cycle (design 2026-09-09-rotation-
    fairness-design.md §3)."""
    for n in range(4):
        store.save_roster(
            conn,
            trio_facility,
            _output_with_sundays(
                _week(n),
                {"A": ShiftState.FULL, "B": ShiftState.REST, "C": ShiftState.REST},
            ),
        )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput, **_kw: object) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_sundays(
            ri.week_start, dict.fromkeys(("A", "B", "C"), ShiftState.REST)
        )

    monkeypatch.setattr(service, "solve_week", fake_solve)
    service.generate_week(conn, trio_facility, _week(4))

    assert seen["ri"].sunday_cycle_weeks == 3


def test_weeks_since_full_sunday_flags_the_overdue_nurse(
    conn: store.Connection, trio_facility: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A has a full Sunday every week (weeks_since = 1, the most recent
    week); B and C never do across the 4-week read, so both get the
    lower-bound estimate of len(recent) + 1 = 5."""
    for n in range(4):
        store.save_roster(
            conn,
            trio_facility,
            _output_with_sundays(
                _week(n),
                {"A": ShiftState.FULL, "B": ShiftState.REST, "C": ShiftState.REST},
            ),
        )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput, **_kw: object) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_sundays(
            ri.week_start, dict.fromkeys(("A", "B", "C"), ShiftState.REST)
        )

    monkeypatch.setattr(service, "solve_week", fake_solve)
    service.generate_week(conn, trio_facility, _week(4))

    assert seen["ri"].weeks_since_full_sunday == {"A": 1, "B": 5, "C": 5}


def test_never_rostered_nurse_not_flagged_as_overdue(
    conn: store.Connection, trio_facility: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nurse who has never been rostered has no basis to be judged overdue
    (design §3) — she must not appear in weeks_since_full_sunday at all."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_sundays(
            _week(0),
            {"A": ShiftState.FULL, "B": ShiftState.REST, "C": ShiftState.REST},
        ),
    )
    store.add_nurse(conn, trio_facility, Nurse("D", Rank.EN))
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput, **_kw: object) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_sundays(
            ri.week_start, dict.fromkeys(("A", "B", "C", "D"), ShiftState.REST)
        )

    monkeypatch.setattr(service, "solve_week", fake_solve)
    service.generate_week(conn, trio_facility, _week(1))

    assert "D" not in seen["ri"].weeks_since_full_sunday
```

- [ ] **Step 2: Run to verify all three fail**

Run: `./venv/bin/pytest tests/test_service.py::test_sunday_cycle_weeks_derived_from_observed_rate tests/test_service.py::test_weeks_since_full_sunday_flags_the_overdue_nurse tests/test_service.py::test_never_rostered_nurse_not_flagged_as_overdue -v`
Expected: all FAIL — `seen["ri"].sunday_cycle_weeks` raises `AttributeError`
(the field doesn't get populated by `_seam_inputs_for` yet, so it stays the
`RosterInput` default of `None`/`{}` regardless — the first test's equality
assertion fails: `None == 3` is False; the other two similarly fail on
value, not attribute — `AttributeError` only if Task 2 wasn't merged first).

- [ ] **Step 3: Add the derivation helpers**

In `app/service.py`, add `import math` to the imports at the top, and add
`Rank` to the existing `from engine import (...)` tuple:

```python
from engine import (
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    SundayHistory,
    solve_week,
)
```

Then add these functions after `_weekend_off_history_from` (before
`_ensure_week_free`):

```python
def _expected_cycle_weeks(
    floor_nurse_count: int, avg_per_week: float | None
) -> int | None:
    """How many weeks it should take, at this team's own observed rate, for
    every floor nurse to get one turn (design 2026-09-09-rotation-fairness-
    design.md §3-§4 — the S13/S14-style self-calibrated target, shared by
    both Sunday and weekend-off). None when there's no observed rate to
    derive from (cold start, or a rate of exactly zero)."""
    if not avg_per_week:
        return None
    return math.ceil(floor_nurse_count / avg_per_week)


def _avg_full_sundays_per_week(recent: list[store.StoredRoster]) -> float | None:
    """Mean full-Sunday count per week across ``recent`` (up to
    ``_WEEKEND_OFF_WEEKS`` stored weeks — a wider read than S16's own 4-week
    ranking window, for a more stable average). None when there is no stored
    week to measure from."""
    if not recent:
        return None
    total = sum(
        1
        for week in recent
        for schedule in week.grid.values()
        if schedule[0] == ShiftState.FULL
    )
    return total / len(recent)


def _weeks_since_last_full_sunday(
    name: str, recent: list[store.StoredRoster], ever_rostered: set[str]
) -> int | None:
    """Weeks since ``name``'s most recent full Sunday, or None to suppress
    the warning (she's never been rostered — too new to judge as overdue).

    ``recent`` is newest-first. A nurse rostered before but with no full
    Sunday anywhere in the read window returns a lower-bound estimate
    (``len(recent) + 1``) rather than claiming false precision beyond what
    was actually read.
    """
    if name not in ever_rostered:
        return None
    for i, week in enumerate(recent):
        schedule = week.grid.get(name)
        if schedule is not None and schedule[0] == ShiftState.FULL:
            return i + 1
    return len(recent) + 1


def _avg_weekend_off_completions_per_week(
    recent: list[store.StoredRoster], current: set[str]
) -> float | None:
    """Mean completed weekend-offs per week, across the same seam pairs
    ``_weekend_off_history_from`` already checks. None when fewer than two
    stored weeks exist to form even one seam pair."""
    pairs = [
        (later, earlier)
        for later, earlier in zip(recent, recent[1:])
        if earlier.week_start == later.week_start - datetime.timedelta(days=7)
    ]
    if not pairs:
        return None
    total = sum(
        1
        for later, earlier in pairs
        for name, states in earlier.grid.items()
        if name in current
        and name in later.grid
        and not states[5].is_working
        and not states[6].is_working
        and not later.grid[name][0].is_working
        and not later.grid[name][1].is_working
    )
    return total / len(pairs)


def _weeks_since_last_weekend_off(
    name: str,
    recent: list[store.StoredRoster],
    current: set[str],
    ever_rostered: set[str],
) -> int | None:
    """Weeks since ``name``'s most recently COMPLETED weekend-off, or None to
    suppress the warning (never rostered). Scans the same adjacent seam
    pairs as ``_weekend_off_history_from``, newest first, tolerating the
    same gaps. A nurse rostered before but with no completion in the window
    returns a lower-bound estimate (``checked + 1``, where ``checked`` is
    the number of seam pairs actually examined), same reasoning as
    ``_weeks_since_last_full_sunday``.
    """
    if name not in ever_rostered:
        return None
    checked = 0
    for later, earlier in zip(recent, recent[1:]):
        if earlier.week_start != later.week_start - datetime.timedelta(days=7):
            continue
        states = earlier.grid.get(name)
        later_states = later.grid.get(name)
        if (
            name in current
            and states is not None
            and later_states is not None
            and not states[5].is_working
            and not states[6].is_working
            and not later_states[0].is_working
            and not later_states[1].is_working
        ):
            return checked + 1
        checked += 1
    return checked + 1
```

- [ ] **Step 4: Extend `_SeamInputs` and wire the new facts into `_seam_inputs_for`**

In `app/service.py`, extend the `_SeamInputs` dataclass:

```python
@dataclass(frozen=True)
class _SeamInputs:
    """Everything the stored weeks contribute to one week's solve (spec §1)."""

    carry_over: dict[str, int]
    prev_saturday_full: dict[str, bool]
    sunday_history: dict[str, SundayHistory]
    prev_weekend_rest: dict[str, bool]
    weekend_off_history: dict[str, int]
    sunday_cycle_weeks: int | None
    weeks_since_full_sunday: dict[str, int]
    weekend_off_cycle_weeks: int | None
    weeks_since_weekend_off: dict[str, int]
```

Update the cold-start return inside `_seam_inputs_for` (the `if not recent:`
branch) to add the four new fields as `None`/`{}`:

```python
    if not recent:
        # Cold start: the streaks entered at onboarding. Zero is the engine's
        # default for an absent name, so drop zeros — carry_over stays minimal and
        # a never-onboarded department hands over an empty map, exactly as before.
        cold = store.load_carry_over_streaks(conn, department.id)
        return _SeamInputs(
            carry_over={name: s for name, s in cold.items() if name in current and s},
            prev_saturday_full={},
            sunday_history={},
            prev_weekend_rest={},
            weekend_off_history={},
            sunday_cycle_weeks=None,
            weeks_since_full_sunday={},
            weekend_off_cycle_weeks=None,
            weeks_since_weekend_off={},
        )
```

Then update the function's final `return _SeamInputs(...)` (replacing the
existing return statement) to compute and include the new facts, scoped to
floor nurses only (the SRN never works Sundays or weekends):

```python
    floor_names = {n.name for n in department.nurses if n.rank != Rank.SRN}
    ever_rostered = store.names_ever_rostered(conn, department.id)
    avg_full = _avg_full_sundays_per_week(recent)
    avg_weekend = _avg_weekend_off_completions_per_week(recent, current)
    return _SeamInputs(
        carry_over=carry_over,
        prev_saturday_full=prev_saturday_full,
        sunday_history=_sunday_history_from(recent[:_SUNDAY_HISTORY_WEEKS], current),
        prev_weekend_rest=prev_weekend_rest,
        weekend_off_history=_weekend_off_history_from(recent, current),
        sunday_cycle_weeks=_expected_cycle_weeks(len(floor_names), avg_full),
        weeks_since_full_sunday={
            name: weeks
            for name in floor_names
            if (weeks := _weeks_since_last_full_sunday(name, recent, ever_rostered))
            is not None
        },
        weekend_off_cycle_weeks=_expected_cycle_weeks(len(floor_names), avg_weekend),
        weeks_since_weekend_off={
            name: weeks
            for name in floor_names
            if (
                weeks := _weeks_since_last_weekend_off(
                    name, recent, current, ever_rostered
                )
            )
            is not None
        },
    )
```

- [ ] **Step 5: Wire `_SeamInputs` into `generate_week`'s `RosterInput` construction**

In `app/service.py`'s `generate_week`, extend the `RosterInput(...)` call:

```python
    roster_input = RosterInput(
        week_start=week_start,
        nurses=department.nurses,
        carry_over=seam.carry_over,
        requests=requests or [],
        leave=leave or [],
        prev_saturday_full=seam.prev_saturday_full,
        sunday_history=seam.sunday_history,
        prev_weekend_rest=seam.prev_weekend_rest,
        weekend_off_history=seam.weekend_off_history,
        sunday_cycle_weeks=seam.sunday_cycle_weeks,
        weeks_since_full_sunday=seam.weeks_since_full_sunday,
        weekend_off_cycle_weeks=seam.weekend_off_cycle_weeks,
        weeks_since_weekend_off=seam.weeks_since_weekend_off,
        allow_short_staffed=facility.short_staffed,
    )
```

- [ ] **Step 6: Run the three new tests**

Run: `./venv/bin/pytest tests/test_service.py::test_sunday_cycle_weeks_derived_from_observed_rate tests/test_service.py::test_weeks_since_full_sunday_flags_the_overdue_nurse tests/test_service.py::test_never_rostered_nurse_not_flagged_as_overdue -v`
Expected: PASS.

- [ ] **Step 7: Write and pass the weekend-off equivalents**

Add to `tests/test_service.py`, after the existing weekend-off seam tests
(after `test_end_to_end_weekend_off_forms_across_real_weeks`):

```python
def test_weekend_off_cycle_weeks_derived_from_observed_rate(
    conn: store.Connection, trio_facility: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 floor nurses, 1 completed weekend-off observed across the only seam
    pair -> ceil(3 / 1.0) = 3 weeks expected per cycle."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {"A": [_W, _W, _W, _W, _W, _R, _R], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {"A": [_R, _R, _W, _W, _W, _W, _W], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput, **_kw: object) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_W] * 7 for n in ("A", "B", "C")})

    monkeypatch.setattr(service, "solve_week", fake_solve)
    service.generate_week(conn, trio_facility, _week(2))

    assert seen["ri"].weekend_off_cycle_weeks == 3


def test_weeks_since_weekend_off_flags_the_overdue_nurse(
    conn: store.Connection, trio_facility: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completed a weekend-off at the most recent seam pair (weeks_since =
    1); B and C never did, so both get the lower-bound estimate of
    checked + 1 = 2 (one seam pair examined)."""
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(0),
            {"A": [_W, _W, _W, _W, _W, _R, _R], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    store.save_roster(
        conn,
        trio_facility,
        _output_with_grid(
            _week(1),
            {"A": [_R, _R, _W, _W, _W, _W, _W], "B": [_W] * 7, "C": [_W] * 7},
        ),
    )
    seen: dict[str, RosterInput] = {}

    def fake_solve(ri: RosterInput, **_kw: object) -> RosterOutput:
        seen["ri"] = ri
        return _output_with_grid(ri.week_start, {n: [_W] * 7 for n in ("A", "B", "C")})

    monkeypatch.setattr(service, "solve_week", fake_solve)
    service.generate_week(conn, trio_facility, _week(2))

    assert seen["ri"].weeks_since_weekend_off == {"A": 1, "B": 2, "C": 2}
```

Run: `./venv/bin/pytest tests/test_service.py -v -k "cycle_weeks or weeks_since or overdue"`
Expected: PASS (all five new tests).

- [ ] **Step 8: Format, lint, type-check**

Run: `source venv/bin/activate && black app/service.py tests/test_service.py && ruff check app/ tests/test_service.py --fix && mypy app/`
Expected: clean.

- [ ] **Step 9: Run the full service and engine test suites**

Run: `./venv/bin/pytest tests/test_service.py tests/test_sunday_rotation.py tests/test_weekend_off.py tests/test_golden_aranos.py -v`
Expected: PASS. Aranos's golden test should be unaffected by this task
specifically — the new `_expected_cycle_weeks`/`_weeks_since_*` values now
populate for real, but Aranos's own solve doesn't consume them for
anything except warning text, and a fresh cold-start Aranos run has no
stored history to derive a cadence from (`sunday_cycle_weeks` stays `None`,
same as before this task), unless the golden fixture already carries stored
prior weeks — if it does and a new overdue warning appears, treat it the
same way as Task 1 Step 6 (review before updating the golden expectation).

- [ ] **Step 10: Commit**

```bash
git add app/service.py tests/test_service.py
git commit -m "$(cat <<'EOF'
feat: derive Sunday/weekend-off overdue facts from stored history

app/service.py now computes each team's own observed full-Sunday and
completed-weekend-off rate, derives an expected rotation cycle length
from it (S13/S14-style self-calibration, no facility dial), and feeds
per-nurse "weeks since her last one" into the warnings added in the
previous commit. A nurse never rostered before is never flagged.
EOF
)"
```

---

### Task 4: Spec doc amendment

**Files:**
- Modify: `docs/nurse-roster-engine-v1-spec_2.md`

**Interfaces:**
- Consumes: nothing (docs only).
- Produces: nothing (terminal task).

- [ ] **Step 1: Update S16's description**

In `docs/nurse-roster-engine-v1-spec_2.md`, find the S16 bullet (search for
`**S16 — Sunday rotation`) and add a sentence at the end of its paragraph:

```
 A companion overdue warning (design 2026-09-09-rotation-fairness-design.md)
 fires when a nurse falls meaningfully behind this team's own observed
 full-Sunday rate — self-calibrated per facility, never a configured value.
```

- [ ] **Step 2: Update S17's description**

Find the S17 bullet (search for `**S17 — Weekend-off rotation`). Replace the
sentence *"Volume: ~1 per week by construction — the tee-up asks for
*someone due*, not everyone, and weights below S13 stop a second block from
unbalancing the days."* with:

```
 **Volume:** scales with team size (amended 2026-09-09, design 2026-09-09-
 rotation-fairness-design.md) — the tee-up costs each due nurse who doesn't
 land Fri+Sat independently (a per-nurse sum, not a single "someone due"
 flag), so a bigger team can rotate more concurrently, bounded only by S13's
 even-presence penalty. A companion overdue warning fires when a nurse falls
 meaningfully behind this team's own observed completed-weekend-off rate.
```

- [ ] **Step 3: Add the two new warning types to §7's output contract**

In `docs/nurse-roster-engine-v1-spec_2.md` §7 ("Output"), find the
"Warnings" paragraph (the long sentence listing every warning type in
order) and add, after "...per-nurse Sunday/public-holiday tallies (S3
fairness accounting)":

```
, overdue-rotation flags for a nurse meaningfully behind her team's own
observed Sunday or weekend-off cadence (design 2026-09-09-rotation-
fairness-design.md)
```

- [ ] **Step 4: Commit**

```bash
git add docs/nurse-roster-engine-v1-spec_2.md
git commit -m "docs: spec amendment for self-calibrated rotation fairness"
```

---

## Final check

- [ ] Run the full test suite once, in the background (35-40 minutes):
  `./venv/bin/pytest 2>&1 | tee /tmp/full-test-run.log` — confirm 0 failures
  before considering this plan done.
- [ ] Run `black . && ruff check . && mypy engine/ app/ web/` one final time
  across the whole tree.
