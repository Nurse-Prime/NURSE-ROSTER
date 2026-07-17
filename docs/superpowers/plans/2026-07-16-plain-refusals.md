# Plain-Language Refusals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the jargon "generic infeasible" screen into sharp, plain-language, bilingual refusals — teach the diagnosis the carry-over "Monday trap", translate refusal copy EN/AF in the web layer, and log refusals so production failures are visible.

**Architecture:** Three stacked PRs. PR 1 (engine): `InfeasibleResult` gains a machine-readable `reason_key` + `reason_params`; the per-day diagnosis scan learns that a pin-free nurse with a carry-over streak ≥ 5 can never work Monday (H7 + H8 + H10), and refusal messages name the carry-blocked nurses in plain language (no H-codes in prose). PR 2 (web): a translation helper renders known `reason_key`s from the i18n catalog (EN/AF), falling back to the engine's English `reason`. PR 3 (web): structured `log_infeasible` / `log_solve_timeout` events so refusals are queryable in production.

**Tech Stack:** Python 3.14, OR-Tools CP-SAT, Flask, pytest, black/ruff/mypy (line length 88).

## Global Constraints

- Always use `./venv/bin/python` — never global python (CLAUDE.md).
- The engine stays UI-agnostic: no Flask/i18n imports in `engine/` (CLAUDE.md, checklist §1 [T0]).
- `failing_constraint` keeps H-codes (machine field); H-codes must NOT appear in `reason` prose for the rewritten messages (PR 1 scope: per-day scan + generic fallback; the four capacity messages and the solo story are already plain and keep their wording).
- Diagnosis claims must be provable: the scan may only mark a nurse unavailable when no legal schedule could have her work that day (core trust guarantee, checklist §7 [T0]).
- Logs record identifiers, never identities: no nurse names in any log field — `reason` text contains names and must never be logged (logging_config module contract, §8).
- Every change lands with tests; run the full gate before each PR: `./venv/bin/python -m pytest -q && ./venv/bin/python -m black --check engine web app tests && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy .`
- Branches: `feat/refusal-monday-trap` (base `main`) → `feat/refusal-i18n` (base PR 1) → `feat/refusal-logging` (base PR 2). Never commit to `main`.
- AF copy is a draft for Primus's review — say so in PR 2's body.
- Commit messages end with `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`.

---

## PR 1 — engine: Monday-trap diagnosis + structured, plain-language refusals

### Task 1: `InfeasibleResult` gains `reason_key` + `reason_params`

**Files:**
- Modify: `engine/model.py` (class `InfeasibleResult`, ~line 251)
- Modify: `engine/__init__.py` (export `REASON_KEYS` if the package re-exports model names)
- Test: `tests/test_infeasibility.py`

**Interfaces:**
- Produces: `InfeasibleResult(reason, failing_constraint, failing_day, reason_key: str = "generic", reason_params: dict[str, object] = {})` and `REASON_KEYS: frozenset[str]` in `engine.model`. Later tasks construct results with explicit keys; PR 2's drift test iterates `REASON_KEYS`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_infeasibility.py`)

```python
def test_infeasible_result_defaults_to_generic_key() -> None:
    """Existing constructors (and hand-built test fixtures) stay valid."""
    result = InfeasibleResult(reason="x", failing_constraint="H3", failing_day=None)
    assert result.reason_key == "generic"
    assert result.reason_params == {}


def test_infeasible_result_rejects_unknown_reason_key() -> None:
    """reason_key is machine-read by the web layer — typos must fail loudly."""
    with pytest.raises(ValueError):
        InfeasibleResult(
            reason="x",
            failing_constraint="H3",
            failing_day=None,
            reason_key="not_a_real_key",
        )
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/python -m pytest tests/test_infeasibility.py -q -k "generic_key or rejects_unknown"`
Expected: FAIL (`reason_key` unexpected keyword / no ValueError).

- [ ] **Step 3: Implement** — in `engine/model.py`, above `InfeasibleResult`:

```python
# The machine-readable refusal vocabulary. The web layer translates these keys
# (EN/AF); the engine's own ``reason`` stays the English fallback, so the two
# layers can never disagree about *which* refusal happened, only phrase it.
REASON_KEYS: frozenset[str] = frozenset(
    {
        "team_too_small",  # precheck: fewer than 2 x floor nurses
        "too_few_rns",  # precheck: fewer than 2 RNs on the floor
        "rn_supply_short",  # precheck: RN block-supply < 14 after leave
        "supply_short",  # precheck: total block-supply < floor x 14
        "no_rn_on_day",  # scan: a day where no RN can work (pins/leave)
        "no_rn_on_day_carry",  # scan: ... because of carry-over streaks
        "floor_short_on_day",  # scan: a day below the staffing floor
        "floor_short_on_day_carry",  # scan: ... because of carry-over streaks
        "solo_collision",  # one nurse's own rules collide (probe)
        "generic",  # honest team-level fallback
    }
)
```

and extend the dataclass (keep existing fields; add these two + `__post_init__`):

```python
    reason_key: str = "generic"  # one of REASON_KEYS — the web layer's i18n handle
    reason_params: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.reason_key not in REASON_KEYS:
            raise ValueError(f"Unknown reason_key: {self.reason_key!r}")
```

(`field` is already imported in model.py for `RosterInput`; verify.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/bin/python -m pytest tests/test_infeasibility.py tests/test_render.py -q`
Expected: PASS (test_render builds an `InfeasibleResult` without the new fields — defaults keep it valid).

- [ ] **Step 5: Commit**

```bash
git add engine/model.py tests/test_infeasibility.py
git commit -m "feat(engine): InfeasibleResult carries a machine-readable reason_key"
```

### Task 2: precheck refusals carry keys + params

**Files:**
- Modify: `engine/capacity.py:64-113` (the four `InfeasibleResult` sites)
- Test: `tests/test_capacity.py`

**Interfaces:**
- Consumes: `REASON_KEYS` vocabulary from Task 1.
- Produces: the four precheck results with `reason_key`/`reason_params`: `team_too_small {floor, min_team, team_size}`, `too_few_rns {rn_count}`, `rn_supply_short {rn_supply}`, `supply_short {supply, required, floor}`. Wording unchanged (already plain).

- [ ] **Step 1: Write the failing test** (append to `tests/test_capacity.py`)

```python
def test_precheck_refusals_carry_reason_keys() -> None:
    """Each precheck refusal names its kind and the facts the web copy needs."""
    floor = STATUTORY_LIMITS.coverage_floor

    small = [Nurse("RNa", Rank.RN), Nurse("RNb", Rank.RN)]
    result = precheck_week(small, floor)
    assert result is not None
    assert result.reason_key == "team_too_small"
    assert result.reason_params == {"floor": floor, "min_team": 6, "team_size": 2}

    one_rn = [Nurse("RNa", Rank.RN)] + [Nurse(f"EN{i}", Rank.EN) for i in range(5)]
    result = precheck_week(one_rn, floor)
    assert result is not None
    assert result.reason_key == "too_few_rns"
    assert result.reason_params == {"rn_count": 1}
```

(Import `STATUTORY_LIMITS` from `engine.config` at the top of the file if not present. `rn_supply_short` and `supply_short` need leave plumbing already exercised by existing tests — extend those two existing tests with one assert each on `reason_key` instead of new scenarios: `test_leave_crushed_week_is_refused_with_supply_message` in `tests/test_infeasibility.py` gains `assert result.reason_key == "supply_short"`; find the capacity test covering RN supply after leave and add `assert result.reason_key == "rn_supply_short"`.)

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_capacity.py -q`
Expected: FAIL (`reason_key == "generic"`).

- [ ] **Step 3: Implement** — add to each site in `capacity.py`, e.g. the first:

```python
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
            reason_key="team_too_small",
            reason_params={
                "floor": floor,
                "min_team": min_team,
                "team_size": len(floor_nurses),
            },
        )
```

and analogously: `too_few_rns` → `{"rn_count": len(rns)}`; `rn_supply_short` → `{"rn_supply": rn_supply}`; `supply_short` → `{"supply": supply, "required": required, "floor": floor}`.

- [ ] **Step 4: Run tests**

Run: `./venv/bin/python -m pytest tests/test_capacity.py tests/test_infeasibility.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add engine/capacity.py tests/test_capacity.py tests/test_infeasibility.py
git commit -m "feat(engine): precheck refusals carry reason_key + params"
```

### Task 3: the Monday trap — scan knows streak ≥ 5 blocks Monday, and refusals name the tired nurses

**Files:**
- Modify: `engine/solver.py` (`_carry_forces_rest` ~line 493, `_diagnose_infeasibility` ~line 252, plus two new message builders; generic fallback ~line 311; solo site ~line 386)
- Test: `tests/test_infeasibility.py`

**Interfaces:**
- Consumes: Task 1's fields.
- Produces: `_carry_forces_rest(nurse_name, day_idx, carry_over, limits, has_pins: bool) -> bool` (new keyword-only-style 5th arg); scan refusals with keys `no_rn_on_day[_carry]` / `floor_short_on_day[_carry]`; solo refusal keyed `solo_collision {nurse, others}`; generic fallback keyed `generic` with rewritten plain copy.

**Why this is provable (must go in a code comment, referencing the spec):** a nurse with no pinned day this week has exactly 2 rest days (H10, 7 workable days), which must form one consecutive block (H8, no pins → exactly one block). With a carry-over streak of 5: working Sunday makes 6 consecutive days, so H7 forces Monday rest; resting Sunday forces the block to be Sun+Mon (Sunday is the week edge). Either way Monday is rest. A streak of 6 forces Sunday rest (H7) and the same block logic gives Monday too. Any pin changes her H10 count and her block structure, so the scan claims nothing then (conservative — the trust guarantee never rests on a heuristic).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_infeasibility.py`)

```python
# ---------------------------------------------------------------------------
# The Monday trap (Onandjokwe finding, 2026-07-16): a pin-free nurse entering
# the week on a 5+ day streak can never work Monday — H7 forces rest by Monday
# and H8 glues her two rest days around it. The scan must know this, so the
# refusal names the day and the tired nurses instead of the generic paragraph.
# ---------------------------------------------------------------------------


def _ten_nurse_team() -> list[Nurse]:
    return [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]


def test_carry_forces_rest_knows_the_monday_trap() -> None:
    from engine.config import STATUTORY_LIMITS
    from engine.solver import _carry_forces_rest

    limits = STATUTORY_LIMITS
    # Streak 5, no pins: Monday (day 1) is forced rest; Sunday is not.
    assert _carry_forces_rest("A", 1, {"A": 5}, limits, has_pins=False)
    assert not _carry_forces_rest("A", 0, {"A": 5}, limits, has_pins=False)
    # Streak 6, no pins: both Sunday and Monday are forced rest.
    assert _carry_forces_rest("A", 0, {"A": 6}, limits, has_pins=False)
    assert _carry_forces_rest("A", 1, {"A": 6}, limits, has_pins=False)
    # A pin anywhere in the week changes her rest structure: claim nothing
    # beyond the pin-independent Sunday rule.
    assert not _carry_forces_rest("A", 1, {"A": 5}, limits, has_pins=True)
    assert _carry_forces_rest("A", 0, {"A": 6}, limits, has_pins=True)
    # Below the trap threshold or beyond Monday: never claimed.
    assert not _carry_forces_rest("A", 1, {"A": 4}, limits, has_pins=False)
    assert not _carry_forces_rest("A", 2, {"A": 5}, limits, has_pins=False)


def test_tired_rns_refusal_names_monday_and_the_rns() -> None:
    """All RNs entered on a 5-day streak → no RN can work Monday, and the
    refusal must say exactly that, naming them — the Onandjokwe screen."""
    result = solve_week(
        make_input(_ten_nurse_team(), carry_over={"RN_1": 5, "RN_2": 5, "RN_3": 6})
    )
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H3"
    assert result.failing_day == TEST_WEEK_START + datetime.timedelta(days=1)
    assert result.reason_key == "no_rn_on_day_carry"
    for name in ("RN_1", "RN_2", "RN_3"):
        assert name in result.reason
    assert "H3" not in result.reason  # plain language, no spec codes in prose


def test_nearly_all_tired_refusal_names_monday_floor_gap() -> None:
    """9 of 10 on a streak (one fresh RN): Monday has an RN but not 3 staff."""
    team = _ten_nurse_team()
    carry = {n.name: 5 for n in team if n.name != "RN_1"}
    result = solve_week(make_input(team, carry_over=carry))
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H4"
    assert result.failing_day == TEST_WEEK_START + datetime.timedelta(days=1)
    assert result.reason_key == "floor_short_on_day_carry"
    assert "EN_1" in result.reason


def test_tired_ens_with_fresh_rns_still_solves() -> None:
    """The boundary: 7 tired ENs but fresh RNs — Monday still staffable, so
    the diagnosis change must never have turned this solvable week away."""
    team = _ten_nurse_team()
    carry = {n.name: 5 for n in team if n.rank == Rank.EN}
    result = solve_week(make_input(team, carry_over=carry))
    assert not isinstance(result, InfeasibleResult)


def test_streak_five_alone_is_never_a_refusal(base_nurses: list[Nurse]) -> None:
    """One streak-5 nurse, no pins: a normal week (rest Sun+Mon or Mon+Tue)."""
    result = solve_week(make_input(base_nurses, carry_over={"EN_4": 5}))
    assert not isinstance(result, InfeasibleResult)


def test_generic_fallback_speaks_plain_language(base_nurses: list[Nurse]) -> None:
    """When no sharper layer fires the fallback must still carry no H-codes
    and must not blame the retired H5 hours cap."""
    # Mixed streaks that pass the scan (fresh RNs cover Monday's RN need but
    # the combination still collides team-wide) are hard to construct
    # deterministically; assert on the message constants instead.
    from engine.solver import _generic_refusal

    result = _generic_refusal()
    assert result.reason_key == "generic"
    assert "H5" not in result.reason
    assert "H7" not in result.reason
    assert "H8" not in result.reason
    assert "H9" not in result.reason
    assert "6 days" in result.reason
```

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_infeasibility.py -q`
Expected: FAIL (`_carry_forces_rest` takes 4 args; keys are "generic"; `_generic_refusal` missing).

- [ ] **Step 3: Implement in `engine/solver.py`**

Replace `_carry_forces_rest`:

```python
def _carry_forces_rest(
    nurse_name: str,
    day_idx: int,
    carry_over: dict[str, int],
    limits: LegalLimits,
    has_pins: bool,
) -> bool:
    """True when carry-over provably forces this nurse to rest on day_idx.

    Two provable claims only (spec H7/H8/H10; the trust guarantee never rests
    on a heuristic):

    * Day 0 when streak >= 6: a full streak entering the week cannot legally
      work Sunday (H7). Pin-independent.
    * Day 1 when streak >= 5 AND she has no pinned day this week — the
      "Monday trap" (Onandjokwe, 2026-07-16): with no pins she has exactly two
      rest days (H10) forming one block (H8). Working Sunday makes 6 straight,
      so H7 forces Monday rest; resting Sunday pins the block to Sun+Mon
      (Sunday is the week edge). Either way Monday is rest. Any pin changes
      her count and block structure, so nothing is claimed then.
    """
    streak = carry_over.get(nurse_name, 0)
    if day_idx == 0 and streak >= limits.max_consecutive_days:
        return True
    return (
        day_idx == 1
        and not has_pins
        and streak >= limits.max_consecutive_days - 1
    )
```

Rewrite the scan loop body in `_diagnose_infeasibility` (keep the function head; replace from `pinned = ...` through the two `if` refusals):

```python
    pinned = pinned_cells(requests, leave, nurses, week_start).all
    pinned_names = {name for name, _ in pinned}

    for d in range(NUM_DAYS):
        date = week_start + datetime.timedelta(days=d)

        carry_blocked = {
            n.name
            for n in nurses
            if (n.name, d) not in pinned
            and _carry_forces_rest(
                n.name, d, carry_over, limits, has_pins=n.name in pinned_names
            )
        }
        available = [
            n
            for n in nurses
            if (n.name, d) not in pinned and n.name not in carry_blocked
        ]
        available_rns = [n for n in available if n.rank == Rank.RN]

        if len(available_rns) == 0:
            blocked_rns = sorted(
                n.name
                for n in nurses
                if n.rank == Rank.RN and n.name in carry_blocked
            )
            return _no_rn_refusal(date, blocked_rns)

        if len(available) < limits.coverage_floor:
            return _floor_refusal(
                date, len(available), limits.coverage_floor, sorted(carry_blocked)
            )
```

Add the two builders + the generic refusal (module level, after `_diagnose_infeasibility`); note prose carries no H-codes — `failing_constraint` is the machine field:

```python
def _no_rn_refusal(date: datetime.date, blocked_rns: list[str]) -> InfeasibleResult:
    """A day no Registered Nurse can work — named plainly, tired RNs first."""
    day = date.strftime("%A %d %b %Y")
    if blocked_rns:
        names = ", ".join(blocked_rns)
        reason = (
            f"No Registered Nurse can work on {day}: {names} came into this "
            "week on a run of 5 or more days in a row, so the rest rules "
            "(at most 6 days in a row, and rest days together) force them "
            "to rest at the start of the week. If those last-week duty "
            "numbers are wrong, correct them on the team page; if they are "
            "right, this day needs a Registered Nurse from elsewhere."
        )
        return InfeasibleResult(
            reason=reason,
            failing_constraint="H3",
            failing_day=date,
            reason_key="no_rn_on_day_carry",
            reason_params={"nurses": blocked_rns},
        )
    return InfeasibleResult(
        reason=(
            f"No Registered Nurse can work on {day}, and every shift needs "
            "at least one by law. Check Registered Nurses' leave and "
            "requested days off for this day."
        ),
        failing_constraint="H3",
        failing_day=date,
        reason_key="no_rn_on_day",
        reason_params={},
    )


def _floor_refusal(
    date: datetime.date, available: int, floor: int, blocked: list[str]
) -> InfeasibleResult:
    """A day below the legal staffing floor — tired nurses named when they
    are what empties it."""
    day = date.strftime("%A %d %b %Y")
    if blocked:
        names = ", ".join(blocked)
        reason = (
            f"Only {available} nurse(s) can work on {day}, but every shift "
            f"legally needs at least {floor}: {names} came into this week "
            "on a run of 5 or more days in a row and must rest at the start "
            "of the week. If those last-week duty numbers are wrong, correct "
            "them on the team page."
        )
        return InfeasibleResult(
            reason=reason,
            failing_constraint="H4",
            failing_day=date,
            reason_key="floor_short_on_day_carry",
            reason_params={"available": available, "floor": floor, "nurses": blocked},
        )
    return InfeasibleResult(
        reason=(
            f"Only {available} nurse(s) can work on {day}, but every shift "
            f"legally needs at least {floor}. Check leave and requested "
            "days off for this day."
        ),
        failing_constraint="H4",
        failing_day=date,
        reason_key="floor_short_on_day",
        reason_params={"available": available, "floor": floor},
    )


def _generic_refusal() -> InfeasibleResult:
    """The honest team-level fallback, in the in-charge's language.

    Never blames the hours cap: since hard H10 (spec, 2026-07-14) every week
    is exactly the 40h standard, so the 60h cap cannot be what failed.
    """
    return InfeasibleResult(
        reason=(
            "No legal arrangement exists for this week, even though the "
            "team's numbers add up. This usually means several nurses' "
            "last-week duty runs, requested days off, and leave collide "
            "with the rest rules (at most 6 days in a row; rest days "
            "together; no back-to-back full days). Check the last-week "
            "duty numbers on the team page, move a requested day off, or "
            "escalate to borrow staff."
        ),
        failing_constraint="unknown",
        failing_day=None,
        reason_key="generic",
        reason_params={},
    )
```

Replace the old generic `return InfeasibleResult(...)` at the end of `_diagnose_infeasibility` with `return _generic_refusal()`.

In `_solo_collision_refusal`, extend the final construction:

```python
    return InfeasibleResult(
        # "H10" when no single relaxation frees her: the fixed weekly count is
        # what makes a nurse's week rigid enough to be unsatisfiable at all.
        failing_constraint="+".join(involved) if involved else "H10",
        failing_day=None,
        reason=reason,
        reason_key="solo_collision",
        reason_params={
            "nurse": first_nurse.name,
            "others": [nurse.name for nurse, _ in stuck[1:]],
        },
    )
```

- [ ] **Step 4: Run the engine suite**

Run: `./venv/bin/python -m pytest tests/ -q -x --ignore=tests/test_web.py && ./venv/bin/python -m pytest tests/test_web.py -q`
Expected: PASS (existing scan-wording tests don't pin the old strings; if any assertion on old copy surfaces, update it to the new copy in the same commit).

- [ ] **Step 5: Commit, gate, push, open PR 1**

```bash
git add engine/solver.py tests/test_infeasibility.py
git commit -m "feat(engine): Monday-trap diagnosis + plain-language refusals

A pin-free nurse entering the week on a 5+ day streak can never work
Monday (H7 forces rest by Monday; H8 glues her rest block around it;
H10 fixes the count) — the per-day scan now knows, so the Onandjokwe
class of refusal names the day and the tired nurses instead of the
generic paragraph. Generic fallback rewritten without H-codes and
without blaming the retired H5 cap."
./venv/bin/python -m pytest -q && ./venv/bin/python -m black --check engine web app tests && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy .
git push -u origin feat/refusal-monday-trap
gh pr create --base main --title "feat(engine): Monday-trap diagnosis + plain-language refusals" --body "..."
```

---

## PR 2 — web: EN/AF refusal copy (branch `feat/refusal-i18n`, base PR 1)

### Task 4: i18n catalog entries + `infeasible_reason()` / `format_day()` helpers

**Files:**
- Modify: `web/i18n.py` (catalog entries near the existing `infeasible.*` keys; helpers at the bottom near `translate`)
- Test: `tests/test_i18n.py`

**Interfaces:**
- Consumes: `InfeasibleResult.reason_key/reason_params/failing_day` and `engine.model.REASON_KEYS` (Task 1).
- Produces: `i18n.infeasible_reason(result: InfeasibleResult, lang: str) -> str` and `i18n.format_day(date: datetime.date, lang: str) -> str` for Task 5's view wiring.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_i18n.py`)

```python
def test_every_engine_reason_key_has_translations() -> None:
    """Drift guard: a new engine refusal kind must land with EN+AF copy.
    solo_collision is the documented exception — its story is composed
    clause-by-clause in the engine and falls back to English for now."""
    from engine.model import REASON_KEYS

    for key in REASON_KEYS - {"solo_collision"}:
        entry = i18n._CATALOG.get(f"infeasible.reason.{key}")
        assert entry is not None, f"missing catalog entry for {key}"
        assert entry.get("en"), f"missing EN copy for {key}"
        assert entry.get("af"), f"missing AF copy for {key}"


def test_infeasible_reason_renders_params_in_both_languages() -> None:
    import datetime

    from engine.model import InfeasibleResult

    result = InfeasibleResult(
        reason="engine english",
        failing_constraint="H3",
        failing_day=datetime.date(2026, 7, 20),  # a Monday
        reason_key="no_rn_on_day_carry",
        reason_params={"nurses": ["RN_1", "RN_2"]},
    )
    en = i18n.infeasible_reason(result, "en")
    assert "RN_1, RN_2" in en
    assert "Mon" in en  # day rendered via day_names, not left as a placeholder
    af = i18n.infeasible_reason(result, "af")
    assert "RN_1, RN_2" in af
    assert af != en


def test_infeasible_reason_falls_back_to_engine_english() -> None:
    from engine.model import InfeasibleResult

    result = InfeasibleResult(
        reason="the engine's composed story",
        failing_constraint="H7+H8",
        failing_day=None,
        reason_key="solo_collision",
        reason_params={"nurse": "EN_4", "others": []},
    )
    assert i18n.infeasible_reason(result, "af") == "the engine's composed story"


def test_format_day_uses_localised_day_name() -> None:
    import datetime

    monday = datetime.date(2026, 7, 20)
    assert i18n.format_day(monday, "en").startswith(i18n.day_names("en")[1])
    assert i18n.format_day(monday, "af").startswith(i18n.day_names("af")[1])
```

(Check how `tests/test_i18n.py` imports the module — follow its existing import style.)

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_i18n.py -q`
Expected: FAIL (missing catalog entries / helpers).

- [ ] **Step 3: Implement** — catalog entries (place beside the existing `infeasible.*` keys; `{day}`, `{nurses}`, `{available}`, `{floor}`, etc. are `str.format` fields; AF drafts flagged for Primus's review in the PR body):

```python
    # --- refusal reasons (engine reason_key -> nurse-facing copy) ---
    # EN mirrors the engine's own reason for the same key (the engine string
    # is the fallback, so the pair must tell the same story); AF is a draft
    # for owner review. {day} is pre-formatted by infeasible_reason().
    "infeasible.reason.team_too_small": {
        "en": (
            "A ward legally needs at least {floor} staff on every shift, "
            "morning and afternoon — that takes a team of at least {min_team} "
            "nurses on standard weeks. This unit has {team_size}. "
            "Understaffing is an HR problem the roster cannot absorb: "
            "escalate to your matron."
        ),
        "af": (
            "'n Saal benodig regtens minstens {floor} personeellede op elke "
            "skof, oggend en middag — dit verg 'n span van minstens "
            "{min_team} verpleegkundiges in standaardweke. Hierdie eenheid "
            "het {team_size}. Onderbemanning is 'n MH-probleem wat die "
            "rooster nie kan opvang nie: eskaleer na jou matrone."
        ),
    },
    "infeasible.reason.too_few_rns": {
        "en": (
            "Every shift legally needs a Registered Nurse, morning and "
            "afternoon — covering all 14 shift-blocks takes at least 2 RNs. "
            "This team has {rn_count}."
        ),
        "af": (
            "Elke skof benodig regtens 'n Geregistreerde Verpleegkundige, "
            "oggend en middag — om al 14 skofblokke te dek verg minstens "
            "2 RN's. Hierdie span het {rn_count}."
        ),
    },
    "infeasible.reason.rn_supply_short": {
        "en": (
            "After this week's leave, the RNs can cover only {rn_supply} of "
            "the 14 shift-blocks that each need a Registered Nurse. The week "
            "cannot be staffed legally without another RN."
        ),
        "af": (
            "Ná hierdie week se verlof kan die RN's slegs {rn_supply} van "
            "die 14 skofblokke dek wat elk 'n Geregistreerde Verpleegkundige "
            "benodig. Die week kan nie wettig beman word sonder nog 'n RN nie."
        ),
    },
    "infeasible.reason.supply_short": {
        "en": (
            "Too much leave this week: the team can staff {supply} of the "
            "{required} shift-slots the legal minimum of {floor} per shift "
            "requires. Escalate: borrow staff or refer."
        ),
        "af": (
            "Te veel verlof hierdie week: die span kan {supply} van die "
            "{required} skofplekke beman wat die wetlike minimum van {floor} "
            "per skof vereis. Eskaleer: leen personeel of verwys."
        ),
    },
    "infeasible.reason.no_rn_on_day": {
        "en": (
            "No Registered Nurse can work on {day}, and every shift needs at "
            "least one by law. Check Registered Nurses' leave and requested "
            "days off for this day."
        ),
        "af": (
            "Geen Geregistreerde Verpleegkundige kan op {day} werk nie, en "
            "elke skof benodig regtens minstens een. Kontroleer Geregistreerde "
            "Verpleegkundiges se verlof en aangevraagde afdae vir hierdie dag."
        ),
    },
    "infeasible.reason.no_rn_on_day_carry": {
        "en": (
            "No Registered Nurse can work on {day}: {nurses} came into this "
            "week on a run of 5 or more days in a row, so the rest rules (at "
            "most 6 days in a row, and rest days together) force them to rest "
            "at the start of the week. If those last-week duty numbers are "
            "wrong, correct them on the team page; if they are right, this "
            "day needs a Registered Nurse from elsewhere."
        ),
        "af": (
            "Geen Geregistreerde Verpleegkundige kan op {day} werk nie: "
            "{nurses} het hierdie week begin met 'n reeks van 5 of meer dae "
            "aaneen, en die rusreëls (hoogstens 6 dae aaneen, en rusdae "
            "bymekaar) dwing hulle om aan die begin van die week te rus. As "
            "daardie verlede-week-diensgetalle verkeerd is, stel dit reg op "
            "die spanblad; as hulle reg is, benodig hierdie dag 'n "
            "Geregistreerde Verpleegkundige van elders."
        ),
    },
    "infeasible.reason.floor_short_on_day": {
        "en": (
            "Only {available} nurse(s) can work on {day}, but every shift "
            "legally needs at least {floor}. Check leave and requested days "
            "off for this day."
        ),
        "af": (
            "Slegs {available} verpleegkundige(s) kan op {day} werk, maar "
            "elke skof benodig regtens minstens {floor}. Kontroleer verlof "
            "en aangevraagde afdae vir hierdie dag."
        ),
    },
    "infeasible.reason.floor_short_on_day_carry": {
        "en": (
            "Only {available} nurse(s) can work on {day}, but every shift "
            "legally needs at least {floor}: {nurses} came into this week on "
            "a run of 5 or more days in a row and must rest at the start of "
            "the week. If those last-week duty numbers are wrong, correct "
            "them on the team page."
        ),
        "af": (
            "Slegs {available} verpleegkundige(s) kan op {day} werk, maar "
            "elke skof benodig regtens minstens {floor}: {nurses} het hierdie "
            "week begin met 'n reeks van 5 of meer dae aaneen en moet aan die "
            "begin van die week rus. As daardie verlede-week-diensgetalle "
            "verkeerd is, stel dit reg op die spanblad."
        ),
    },
    "infeasible.reason.generic": {
        "en": (
            "No legal arrangement exists for this week, even though the "
            "team's numbers add up. This usually means several nurses' "
            "last-week duty runs, requested days off, and leave collide with "
            "the rest rules (at most 6 days in a row; rest days together; no "
            "back-to-back full days). Check the last-week duty numbers on "
            "the team page, move a requested day off, or escalate to borrow "
            "staff."
        ),
        "af": (
            "Geen wettige indeling bestaan vir hierdie week nie, al klop die "
            "span se getalle. Dit beteken gewoonlik dat verskeie "
            "verpleegkundiges se verlede-week-diensreekse, aangevraagde afdae "
            "en verlof bots met die rusreëls (hoogstens 6 dae aaneen; rusdae "
            "bymekaar; geen opeenvolgende voldae nie). Kontroleer die "
            "verlede-week-diensgetalle op die spanblad, skuif 'n aangevraagde "
            "afdag, of eskaleer om personeel te leen."
        ),
    },
```

Helpers at the bottom of `web/i18n.py` (add `import datetime` and `from engine.model import InfeasibleResult` at the top):

```python
def format_day(date: datetime.date, lang: str) -> str:
    """A date with its day name in the reader's language.

    Month abbreviations stay English-strftime for now — that is the app-wide
    date convention (every template's strftime); localising months is a
    separate, whole-app decision.
    """
    day_name = day_names(lang)[(date.weekday() + 1) % 7]  # weekday(): Mon=0; grid is Sun-first
    return f"{day_name} {date.strftime('%d %b %Y')}"


def infeasible_reason(result: InfeasibleResult, lang: str) -> str:
    """The refusal reason in the reader's language, engine English as fallback.

    The engine composes ``reason`` in English only (it is UI-agnostic); the
    web layer re-renders known ``reason_key``s from the catalog. Any gap —
    an unknown key, a params mismatch, or solo_collision's composed story —
    falls back to the engine string, so the nurse always gets a reason
    (checklist §7: no operation fails silently).
    """
    entry = _CATALOG.get(f"infeasible.reason.{result.reason_key}")
    template = entry.get(lang) or entry.get(DEFAULT_LANG) if entry else None
    if template is None:
        return result.reason
    params = dict(result.reason_params)
    nurses = params.get("nurses")
    if isinstance(nurses, list):
        params["nurses"] = ", ".join(str(n) for n in nurses)
    if result.failing_day is not None:
        params["day"] = format_day(result.failing_day, lang)
    try:
        return template.format(**params)
    except (KeyError, IndexError):
        return result.reason
```

- [ ] **Step 4: Run tests**

Run: `./venv/bin/python -m pytest tests/test_i18n.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/i18n.py tests/test_i18n.py
git commit -m "feat(web): EN/AF copy for engine refusal reasons"
```

### Task 5: wire the refusal page through the helper

**Files:**
- Modify: `web/views.py` (~line 577, the `infeasible.html` render)
- Modify: `web/templates/infeasible.html` (lines 14-19)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `i18n.infeasible_reason` / `i18n.format_day` (Task 4).
- Produces: template context vars `reason_text: str`, `failing_day_text: str | None`.

- [ ] **Step 1: Write the failing test** (append near `test_generate_infeasible_shows_honest_screen` in `tests/test_web.py`, reusing its `_run`/`client` fixtures and `_SUNDAY`):

```python
def test_infeasible_reason_is_translated(db: str, client: FlaskClient) -> None:
    """The refusal reason renders from the i18n catalog in the reader's
    language — an AF reader must not get the engine's English paragraph."""
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    client.set_cookie("lang", "af")
    resp = client.post("/facility/Tiny/generate", data={"week": _SUNDAY})
    assert resp.status_code == 200
    # One EN < 2 RNs → precheck's too_few_rns; AF copy from the catalog:
    assert "Geregistreerde Verpleegkundige".encode() in resp.data
```

(Match the cookie-setting idiom used elsewhere in `tests/test_web.py` for AF pages — search for `lang` there and copy it.)

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_web.py -q -k translated`
Expected: FAIL (page shows engine English).

- [ ] **Step 3: Implement** — in `web/views.py`, the infeasible render becomes:

```python
        return render_template(
            "infeasible.html",
            facility=fac,
            week=week,
            result=result,
            reason_text=i18n.infeasible_reason(result, g.lang),
            failing_day_text=(
                i18n.format_day(result.failing_day, g.lang)
                if result.failing_day is not None
                else None
            ),
            off_values=off_values,
        )
```

and in `web/templates/infeasible.html`:

```html
  <p>{{ reason_text }}</p>
  {% if failing_day_text %}
    <p class="muted">
      {{ t('infeasible.first_day') }} {{ failing_day_text }}
    </p>
  {% endif %}
```

(Confirm `views.py` imports `i18n` and `g` already — it does for the carry-over-gap error path.)

- [ ] **Step 4: Run web tests**

Run: `./venv/bin/python -m pytest tests/test_web.py tests/test_i18n.py -q`
Expected: PASS.

- [ ] **Step 5: Commit, gate, push, open PR 2**

```bash
git add web/views.py web/templates/infeasible.html tests/test_web.py
git commit -m "feat(web): refusal page renders reasons in the reader's language"
./venv/bin/python -m pytest -q && ./venv/bin/python -m black --check engine web app tests && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy .
git push -u origin feat/refusal-i18n
gh pr create --base feat/refusal-monday-trap --title "feat(web): EN/AF refusal reasons" --body "... (AF strings are drafts for Primus review; solo_collision falls back to engine English — documented in tests)"
```

---

## PR 3 — web: refusal observability (branch `feat/refusal-logging`, base PR 2)

### Task 6: `log_infeasible` + `log_solve_timeout` + view wiring

**Files:**
- Modify: `web/logging_config.py` (`_ALLOWED_EXTRA_FIELDS` ~line 47; new functions after `log_solve`)
- Modify: `web/views.py` (the generate POST: split the `SolverTimedOut` except; call `log_infeasible` before rendering the refusal)
- Test: `tests/test_observability.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `InfeasibleResult.reason_key/failing_constraint/failing_day` (Task 1).
- Produces: log events `"infeasible"` (fields: facility_id, week, failing_constraint, reason_key, failing_day) and `"solve_timeout"` (facility_id, week). Never the `reason` text — it contains nurse names.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_observability.py`, mirroring `test_log_solve_emits_stats_and_identifiers_only`'s captured-records fixture):

```python
def test_log_infeasible_emits_identifiers_never_names(
    captured_records: list[logging.LogRecord],
) -> None:
    logging_config.log_infeasible(
        facility_id=7,
        week="2026-07-19",
        failing_constraint="H3",
        reason_key="no_rn_on_day_carry",
        failing_day="2026-07-20",
    )
    record = captured_records[-1]
    payload = json.loads(logging_config.JsonFormatter().format(record))
    assert payload["event"] == "infeasible"
    assert payload["facility_id"] == 7
    assert payload["failing_constraint"] == "H3"
    assert payload["reason_key"] == "no_rn_on_day_carry"
    assert payload["failing_day"] == "2026-07-20"
    # The reason text (which names nurses) must not be loggable at all.
    assert "reason" not in payload


def test_log_solve_timeout_emits_event(
    captured_records: list[logging.LogRecord],
) -> None:
    logging_config.log_solve_timeout(facility_id=7, week="2026-07-19")
    record = captured_records[-1]
    payload = json.loads(logging_config.JsonFormatter().format(record))
    assert payload["event"] == "solve_timeout"
    assert payload["week"] == "2026-07-19"
```

(Adopt the file's actual fixture/formatter names — read the two existing log tests first and mirror them exactly.)

And in `tests/test_web.py`:

```python
def test_infeasible_generate_emits_structured_log(
    db: str, client: FlaskClient, captured_records: list[logging.LogRecord]
) -> None:
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    client.post("/facility/Tiny/generate", data={"week": _SUNDAY})
    events = [getattr(r, "event", None) for r in captured_records]
    assert "infeasible" in events
```

(If `tests/test_web.py` has no record-capture fixture, import/replicate the one `tests/test_observability.py` uses.)

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_observability.py tests/test_web.py -q -k "infeasible_log or timeout or structured_log"`
Expected: FAIL (functions missing).

- [ ] **Step 3: Implement** — `web/logging_config.py`: add to `_ALLOWED_EXTRA_FIELDS`:

```python
        "failing_constraint",  # infeasible: which rule refused (H3/H4/unknown)
        "reason_key",  # infeasible: machine-readable refusal kind
        "failing_day",  # infeasible: ISO date of the first failing day, if known
```

then after `log_solve`:

```python
def log_infeasible(
    *,
    facility_id: int,
    week: str,
    failing_constraint: str,
    reason_key: str,
    failing_day: str | None,
) -> None:
    """Emit one structured line per refused week (§8; Onandjokwe 2026-07-16).

    Refusals were invisible in production — log_solve only fires on success,
    so the first external refusal arrived as a screenshot, not a log line.
    Identifiers and rule codes only; the reason *text* names nurses and must
    never be logged.
    """
    logger.info(
        "infeasible",
        extra={
            "event": "infeasible",
            "facility_id": facility_id,
            "week": week,
            "failing_constraint": failing_constraint,
            "reason_key": reason_key,
            "failing_day": failing_day,
        },
    )


def log_solve_timeout(*, facility_id: int, week: str) -> None:
    """Emit one structured line when the solver ran out of time (§8).

    Distinct from ``infeasible``: a timeout proves nothing about the week
    (engine trust guarantee), but a host that times out repeatedly is decaying
    and must be visible without a user report.
    """
    logger.info(
        "solve_timeout",
        extra={
            "event": "solve_timeout",
            "facility_id": facility_id,
            "week": week,
        },
    )
```

`web/views.py` — split the combined except and log the refusal:

```python
        except SolverTimedOut as exc:
            # A timeout is not a refusal (the week may be solvable) but a host
            # that times out repeatedly is decaying — make it queryable (§8).
            log_solve_timeout(facility_id=fac.id, week=week.isoformat())
            return render_template(
                "generate.html",
                **_generate_context(
                    fac, week, error=str(exc), off_map=_off_map(off_values)
                ),
            )
        except InvalidRosterInput as exc:
            # A ValueError subclass, so it MUST be caught here and not above —
            # otherwise a real validation error (e.g. a bad input) is
            # mis-shown to the nurse as "this week is already done".
            return render_template(
                "generate.html",
                **_generate_context(
                    fac, week, error=str(exc), off_map=_off_map(off_values)
                ),
            )
```

and before the `infeasible.html` render:

```python
        log_infeasible(
            facility_id=fac.id,
            week=week.isoformat(),
            failing_constraint=result.failing_constraint,
            reason_key=result.reason_key,
            failing_day=(
                result.failing_day.isoformat()
                if result.failing_day is not None
                else None
            ),
        )
```

(Update the `from web.logging_config import ...` line to include the two new names.)

- [ ] **Step 4: Run the gate**

Run: `./venv/bin/python -m pytest -q && ./venv/bin/python -m black --check engine web app tests && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy .`
Expected: all green.

- [ ] **Step 5: Commit, push, open PR 3**

```bash
git add web/logging_config.py web/views.py tests/test_observability.py tests/test_web.py
git commit -m "feat(web): log refused weeks and solver timeouts

log_solve only fired on success, so the first external refusal
(Onandjokwe, 2026-07-16) arrived as a screenshot instead of a log line.
Refusals and timeouts now emit structured events — identifiers and rule
codes only, never the reason text (it names nurses)."
git push -u origin feat/refusal-logging
gh pr create --base feat/refusal-i18n --title "feat(web): refusal + timeout observability" --body "..."
```

---

## Self-review notes

- Spec coverage: fix 1 (Tasks 1-3), fix 2 (Tasks 4-5), fix 3 (Task 6) — all three approved fixes have tasks; the Onandjokwe screenshot scenario is pinned as a regression test (`test_tired_rns_refusal_names_monday_and_the_rns`).
- Types consistent: `reason_key: str`, `reason_params: dict[str, object]` used identically in Tasks 1-6; `format_day(date, lang)` matches Task 5's call.
- Known limitation (documented in tests + PR 2 body): `solo_collision` reasons fall back to engine English; month abbreviations stay English app-wide.
- Line numbers cited are as of `main` @ post-#56; re-locate by content if drifted.
