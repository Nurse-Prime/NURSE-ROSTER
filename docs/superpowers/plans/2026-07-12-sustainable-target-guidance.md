# Sustainable-Target Guidance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a department's coverage target exceeds what its team can staff on standard 40-hour weeks, the generate page says so in plain language and offers an explicit choice — never a silent 51-hour week.

**Architecture:** One new pure module (`engine/capacity.py`) owns all the arithmetic (spec: `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md`). The service gains a per-week `target_override`; the web layer renders a three-state banner and validates the chosen target server-side. No engine constraint or objective changes.

**Tech Stack:** Python 3, Flask + Jinja2, pytest (local Supabase Postgres for web/service tests), dataclasses.

## Global Constraints

- Always use `./venv/bin/...` — never a global Python (project law).
- Gate on every task: `./venv/bin/black --check .` && `./venv/bin/ruff check .` && `./venv/bin/mypy engine/` all clean.
- DB-backed tests (test_service.py, test_web.py) need `colima start && supabase start` once, and must NEVER run concurrently with another pytest — the `dsn` fixture truncates the shared test DB.
- The full suite takes ~12–13 min (solver tests); run only the named test files per task, full suite once at the end.
- New i18n Afrikaans strings are first drafts: mark each with `# review` (existing convention in `web/i18n.py`).
- One source of truth per rule: the web layer must never re-derive capacity arithmetic — it calls `engine.advise_capacity`.
- Work on branch `feat/sustainable-target` (already exists, spec committed as c25eeff).

---

### Task 1: `engine/capacity.py` — the arithmetic

**Files:**
- Create: `engine/capacity.py`
- Modify: `engine/__init__.py` (exports)
- Test: `tests/test_capacity.py`

**Interfaces:**
- Consumes: `engine.model.Nurse`, `Rank`, `DayOffRequest`, `LeaveEntry`; `engine.config.FacilityConfig`.
- Produces (later tasks rely on these exact names):
  `advise_capacity(nurses: Sequence[Nurse], config: FacilityConfig, week_start: datetime.date | None = None, requests: Iterable[DayOffRequest] = (), leave: Iterable[LeaveEntry] = ()) -> CapacityAdvice`;
  `CapacityAdvice` frozen dataclass with fields `team_size, supply, sustainable, target, floor, state, deficit, overtime_estimate, min_team` (all `int` except `state: CapacityState`);
  `CapacityState` enum with members `OK`, `ABOVE_SUSTAINABLE`, `BELOW_FLOOR`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_capacity.py`:

```python
"""Unit tests for engine/capacity.py — the sustainable-target arithmetic.

Pure tests, no database. The numbers mirror the design doc
(docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md §3)
and the live 2026-07-12 find it was written from.
"""

import datetime

import pytest

from engine import (
    CapacityAdvice,
    CapacityState,
    DayOffRequest,
    FacilityConfig,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    advise_capacity,
)

_WEEK = datetime.date(2026, 5, 31)  # a Sunday


def _team(n_rn: int, n_en: int) -> list[Nurse]:
    return [Nurse(name=f"RN{i}", rank=Rank.RN) for i in range(n_rn)] + [
        Nurse(name=f"EN{i}", rank=Rank.EN) for i in range(n_en)
    ]


# --- the presences table (design §3): w workable days -> best <=40h presences


@pytest.mark.parametrize(
    ("off_days", "expected_supply"),
    [(0, 7), (1, 7), (2, 7), (3, 5), (4, 3), (5, 2), (6, 0), (7, 0)],
)
def test_presences_follow_the_leave_shortened_week_table(
    off_days: int, expected_supply: int
) -> None:
    # One nurse; off_days pinned as single-day leave entries. w = 7 - off_days;
    # table: w>=5 -> 7 (standard), 4 -> 6, 3 -> 5, 2 -> 3, 1 -> 2, 0 -> 0.
    nurse = Nurse(name="RN0", rank=Rank.RN)
    leave = [
        LeaveEntry(
            nurse_name="RN0",
            start=_WEEK + datetime.timedelta(days=i),
            end=_WEEK + datetime.timedelta(days=i),
            leave_type=LeaveType.ANNUAL,
        )
        for i in range(off_days)
    ]
    advice = advise_capacity(
        [nurse], FacilityConfig(coverage_target=1, coverage_floor=1), _WEEK, (), leave
    )
    assert advice.supply == expected_supply


def test_six_nurses_sustain_three_per_block() -> None:
    # The live find: 6 floor nurses x 7 presences = 42 -> 42 // 14 = 3.
    advice = advise_capacity(_team(2, 4), FacilityConfig())
    assert advice.team_size == 6
    assert advice.supply == 42
    assert advice.sustainable == 3


def test_srn_is_excluded_from_the_floor_count() -> None:
    team = [Nurse(name="Matron", rank=Rank.SRN), *_team(2, 4)]
    advice = advise_capacity(team, FacilityConfig())
    assert advice.team_size == 6  # SRN sits outside coverage (spec section 2)
    assert advice.supply == 42


def test_sixteen_nurses_sustain_eight() -> None:
    advice = advise_capacity(
        _team(5, 11), FacilityConfig(coverage_target=6, coverage_floor=4)
    )
    assert advice.sustainable == 8
    assert advice.state is CapacityState.OK


def test_state_above_sustainable_with_the_live_find_numbers() -> None:
    # 6 nurses, target 4, floor 3: demand 56 vs supply 42 -> deficit 14,
    # estimate 70h (observed live: 71h above standard).
    advice = advise_capacity(_team(2, 4), FacilityConfig())
    assert advice.state is CapacityState.ABOVE_SUSTAINABLE
    assert advice.deficit == 14
    assert advice.overtime_estimate == 70


def test_state_below_floor_names_the_needed_team_size() -> None:
    # 5 nurses supply 35 < floor 3 x 14 = 42: no target avoids overtime.
    advice = advise_capacity(_team(2, 3), FacilityConfig())
    assert advice.state is CapacityState.BELOW_FLOOR
    assert advice.min_team == 6  # 2 x floor


def test_leave_awareness_drops_the_sustainable_number() -> None:
    # 8 nurses sustain 4 -- but with two on full-week leave, supply is
    # 6 x 7 = 42 -> 3 (the design's leave-awareness example).
    team = _team(3, 5)
    leave = [
        LeaveEntry(
            nurse_name=name,
            start=_WEEK,
            end=_WEEK + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
        for name in ("RN0", "EN0")
    ]
    week_only = advise_capacity(team, FacilityConfig(), _WEEK, (), leave)
    assert week_only.sustainable == 3
    assert advise_capacity(team, FacilityConfig()).sustainable == 4


def test_requests_and_leave_on_the_same_day_count_once() -> None:
    nurse = Nurse(name="RN0", rank=Rank.RN)
    day = _WEEK + datetime.timedelta(days=2)
    advice = advise_capacity(
        [nurse],
        FacilityConfig(coverage_target=1, coverage_floor=1),
        _WEEK,
        [DayOffRequest(nurse_name="RN0", date=day)],
        [LeaveEntry(nurse_name="RN0", start=day, end=day, leave_type=LeaveType.SICK)],
    )
    assert advice.supply == 7  # one off day still fits the standard week


def test_dates_outside_the_week_are_ignored() -> None:
    nurse = Nurse(name="RN0", rank=Rank.RN)
    advice = advise_capacity(
        [nurse],
        FacilityConfig(coverage_target=1, coverage_floor=1),
        _WEEK,
        [DayOffRequest(nurse_name="RN0", date=_WEEK - datetime.timedelta(days=1))],
        [
            LeaveEntry(
                nurse_name="RN0",
                start=_WEEK + datetime.timedelta(days=7),
                end=_WEEK + datetime.timedelta(days=9),
                leave_type=LeaveType.ANNUAL,
            )
        ],
    )
    assert advice.supply == 7


def test_off_entries_without_a_week_start_are_rejected() -> None:
    with pytest.raises(ValueError):
        advise_capacity(
            _team(1, 0),
            FacilityConfig(),
            None,
            [DayOffRequest(nurse_name="RN0", date=_WEEK)],
        )
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_capacity.py -v`
Expected: FAIL at import — `ImportError: cannot import name 'CapacityAdvice' from 'engine'`.

- [ ] **Step 3: Write the implementation**

Create `engine/capacity.py`:

```python
"""Pre-solve capacity advice: what this team can staff without overtime.

The single source of truth for the sustainable-target rule (design doc
docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md).
Advisory arithmetic only — a deliberately simple upper bound that ignores RN
mix and day alignment. Feasibility remains the solver's job; this module can
never make a week legal or infeasible by itself, and the web layer must never
re-derive these numbers.
"""

import datetime
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from engine.config import FacilityConfig
from engine.model import DayOffRequest, LeaveEntry, Nurse, Rank

# Best achievable block-presences on a <=40h, rule-respecting week with w
# workable days, derived from 11f + 6h <= 40, f + h <= w, and no adjacent
# fulls (H9). Converges to the standard 2F+3H week (S2) at w = 5 — this IS
# the standard week, generalised to leave-shortened ones (design doc §3).
_PRESENCES_BY_WORKABLE_DAYS = {0: 0, 1: 2, 2: 3, 3: 5, 4: 6}
_STANDARD_PRESENCES = 7  # 2 fulls (2 blocks each) + 3 halves
_BLOCKS_PER_WEEK = 14
_DAYS_PER_WEEK = 7
# An extra presence beyond the sustainable supply is roughly a half->full
# upgrade (+5 paid hours). Validated against the live 2026-07-12 find:
# predicted 70h, observed 71h above standard.
_OVERTIME_HOURS_PER_EXTRA_PRESENCE = 5


class CapacityState(Enum):
    """How the configured target relates to this week's sustainable supply."""

    OK = "ok"  # target <= sustainable: standard weeks can meet demand
    ABOVE_SUSTAINABLE = "above_sustainable"  # floor <= sustainable < target
    BELOW_FLOOR = "below_floor"  # even the floor forces overtime


@dataclass(frozen=True)
class CapacityAdvice:
    """The numbers the guidance banner needs — all derived, none stored."""

    team_size: int  # floor nurses (SRN excluded, as in all coverage)
    supply: int  # achievable standard-week presences this week
    sustainable: int  # supply // 14 — per-block target without overtime
    target: int  # the configured demand, echoed for the banner
    floor: int  # the configured hard minimum (H4), echoed
    state: CapacityState
    deficit: int  # presences short of target demand (0 when OK)
    overtime_estimate: int  # ~ deficit x 5 paid hours across the team
    min_team: int  # smallest team sustaining the floor: 2 x floor


def advise_capacity(
    nurses: Sequence[Nurse],
    config: FacilityConfig,
    week_start: datetime.date | None = None,
    requests: Iterable[DayOffRequest] = (),
    leave: Iterable[LeaveEntry] = (),
) -> CapacityAdvice:
    """Advise on the target-vs-team fit for one week.

    ``week_start`` is only needed to clip off-day pins to the week; callers
    with no pins (the settings hint) may omit it for a team-only estimate.
    """
    off_by_nurse = _off_days_in_week(week_start, requests, leave)
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    supply = sum(
        _presences(_DAYS_PER_WEEK - len(off_by_nurse.get(n.name, set())))
        for n in floor_nurses
    )
    sustainable = supply // _BLOCKS_PER_WEEK
    if config.coverage_target <= sustainable:
        state = CapacityState.OK
    elif config.coverage_floor <= sustainable:
        state = CapacityState.ABOVE_SUSTAINABLE
    else:
        state = CapacityState.BELOW_FLOOR
    deficit = max(0, config.coverage_target * _BLOCKS_PER_WEEK - supply)
    return CapacityAdvice(
        team_size=len(floor_nurses),
        supply=supply,
        sustainable=sustainable,
        target=config.coverage_target,
        floor=config.coverage_floor,
        state=state,
        deficit=deficit,
        overtime_estimate=deficit * _OVERTIME_HOURS_PER_EXTRA_PRESENCE,
        min_team=2 * config.coverage_floor,  # 7N >= 14 x floor
    )


def _presences(workable_days: int) -> int:
    return _PRESENCES_BY_WORKABLE_DAYS.get(workable_days, _STANDARD_PRESENCES)


def _off_days_in_week(
    week_start: datetime.date | None,
    requests: Iterable[DayOffRequest],
    leave: Iterable[LeaveEntry],
) -> dict[str, set[datetime.date]]:
    """Distinct pinned-off dates per nurse, clipped to the week; a request and
    a leave day on the same date count once."""
    requests = list(requests)
    leave = list(leave)
    if week_start is None:
        if requests or leave:
            raise ValueError("week_start is required when passing off-day pins")
        return {}
    week = {week_start + datetime.timedelta(days=i) for i in range(_DAYS_PER_WEEK)}
    off: dict[str, set[datetime.date]] = {}
    for request in requests:
        if request.date in week:
            off.setdefault(request.nurse_name, set()).add(request.date)
    for entry in leave:
        day = entry.start
        while day <= entry.end:
            if day in week:
                off.setdefault(entry.nurse_name, set()).add(day)
            day += datetime.timedelta(days=1)
    return off
```

Modify `engine/__init__.py`: add to the imports block

```python
from engine.capacity import CapacityAdvice, CapacityState, advise_capacity
```

and add `"CapacityAdvice", "CapacityState", "advise_capacity",` to `__all__` (keep the list alphabetical as it is now).

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/bin/pytest tests/test_capacity.py -v`
Expected: all PASS.

- [ ] **Step 5: Gate and commit**

```bash
./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/
git add engine/capacity.py engine/__init__.py tests/test_capacity.py
git commit -m "feat(engine): capacity advice — sustainable target from team + week pins"
```

---

### Task 2: service — per-week target override (+ the healed-screenshot regression)

**Files:**
- Modify: `app/service.py:61-101` (`generate_week`)
- Test: `tests/test_service.py` (append)

**Interfaces:**
- Consumes: `store.load_department` (existing), `dataclasses.replace`.
- Produces: `service.generate_week(conn, department_id, week_start, requests=None, leave=None, target_override: int | None = None)` — Task 4's views call this exact signature.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_service.py` (follow its existing imports; add any of these that are missing: `from app import cli, store`, `from engine import RosterOutput`, `from tests.conftest import OWNER`):

```python
def test_target_override_heals_the_small_team_trap(
    dsn: str, conn: store.Connection
) -> None:
    """The 2026-07-12 live find, healed (design doc §7): a 6-nurse ward
    configured at target 4 generates STANDARD weeks when the per-week
    override lowers demand to the sustainable 3. 40h is provably the
    standard mix — 11f + 6h = 40 has exactly one solution (f=2, h=3) —
    so asserting hours asserts the 2F+3H count too."""
    assert cli.main(["--db", dsn, "add-facility", "Trap"]) == 0  # default 4/3
    for name, rank in [
        ("RN1", "RN"), ("RN2", "RN"),
        ("EN1", "EN"), ("EN2", "EN"), ("EN3", "EN"), ("EN4", "EN"),
    ]:
        assert cli.main(["--db", dsn, "add-nurse", "Trap", name, "--rank", rank]) == 0

    fac = store.load_facility_by_name(conn, OWNER, "Trap")
    dept_id = store.list_departments(conn, fac.id)[0][0]
    result = service.generate_week(
        conn, dept_id, datetime.date(2026, 5, 31), target_override=3
    )

    assert isinstance(result, RosterOutput)
    assert set(result.weekly_hours.values()) == {40}  # everyone standard
    assert not any("above 40h" in w for w in result.warnings)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./venv/bin/pytest tests/test_service.py::test_target_override_heals_the_small_team_trap -v`
Expected: FAIL — `TypeError: generate_week() got an unexpected keyword argument 'target_override'`.

- [ ] **Step 3: Implement the override**

In `app/service.py`, add `from dataclasses import dataclass, replace` (extend the existing dataclass import), change the signature and config line:

```python
def generate_week(
    conn: store.Connection,
    department_id: int,
    week_start: datetime.date,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
    target_override: int | None = None,
) -> RosterOutput | InfeasibleResult:
```

Extend the docstring with one paragraph:

```
    ``target_override`` lowers the coverage demand for THIS week only (the
    guided choice on the generate page — design doc 2026-07-12): the stored
    department config is the standing demand and is never mutated here. The
    caller (web layer) validates the value against the advice's allowed set.
```

and where `roster_input` is built, replace `config=department.config,` with:

```python
        config=(
            department.config
            if target_override is None
            else replace(department.config, coverage_target=target_override)
        ),
```

- [ ] **Step 4: Run test to verify it passes**

Run: `./venv/bin/pytest tests/test_service.py -v`
Expected: all PASS (existing service tests must stay green — the default `None` changes nothing).

- [ ] **Step 5: Gate and commit**

```bash
./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/
git add app/service.py tests/test_service.py
git commit -m "feat(service): per-week coverage-target override, config never mutated"
```

---

### Task 3: i18n strings + GET banner (three states on the generate page)

**Files:**
- Modify: `web/i18n.py` (new keys), `web/views.py` (`_generate_context` + new `_capacity_advice` helper, near line 1137), `web/templates/generate.html` (banner + submit area + JS button guard)
- Test: `tests/test_web.py` (append)

**Interfaces:**
- Consumes: `engine.advise_capacity`, `CapacityAdvice`, `CapacityState` (Task 1).
- Produces: `_capacity_advice(facility, week, requests=(), leave=()) -> CapacityAdvice` in `web/views.py`; `_generate_context` always includes `"advice"`; template markers `id="capacityBanner"` and submit buttons `name="target_choice"` — Task 4's POST protocol and tests rely on all three.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_web.py`:

```python
def _seed_trap_ward(db: str) -> None:
    """The live 2026-07-12 find: six floor nurses at the default target 4."""
    assert _run(db, "add-facility", "Trap") == 0  # CLI defaults: target 4, floor 3
    for name, rank in _TEAM[1:]:  # skip the SRN: six floor nurses exactly
        assert _run(db, "add-nurse", "Trap", name, "--rank", rank) == 0


def test_generate_page_offers_the_guided_choice_when_target_is_unsustainable(
    db: str, client: FlaskClient
) -> None:
    _seed_trap_ward(db)
    page = client.get("/facility/Trap/generate").get_data(as_text=True)
    assert "capacityBanner" in page
    assert "can staff 3 per block" in page  # 6 nurses -> sustainable 3
    assert "about 70 hours of overtime" in page  # deficit 14 x 5
    assert 'name="target_choice" value="3"' in page  # recommended
    assert 'name="target_choice" value="4"' in page  # generate anyway


def test_generate_page_escalates_when_even_the_floor_is_out_of_reach(
    db: str, client: FlaskClient
) -> None:
    assert _run(db, "add-facility", "Small") == 0
    for name, rank in [("RN1", "RN"), ("EN1", "EN"), ("EN2", "EN")]:
        assert _run(db, "add-nurse", "Small", name, "--rank", rank) == 0
    page = client.get("/facility/Small/generate").get_data(as_text=True)
    assert "cannot staff the legal minimum of 3" in page
    assert "at least 6 nurses" in page  # 2 x floor
    assert 'name="target_choice" value="4"' in page  # the only button
    assert 'name="target_choice" value="3"' not in page  # no recommended option


def test_generate_page_stays_quiet_for_a_sustainable_target(
    client: FlaskClient,
) -> None:
    # Aranos is seeded at target 3 with six floor nurses: state OK, no banner.
    page = client.get("/facility/Aranos/generate").get_data(as_text=True)
    assert "capacityBanner" not in page
    assert "target_choice" not in page
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py -k "guided_choice or floor_is_out_of_reach or stays_quiet" -v`
Expected: first two FAIL (`"capacityBanner" not in page` / missing text); the third PASSES already (nothing rendered yet) — it is the regression guard.

- [ ] **Step 3: Add the i18n keys**

In `web/i18n.py`, after the `flash.department_deleted` block (keep neighbourhood grouping), add:

```python
    # --- Sustainable-target guidance (design doc 2026-07-12). All Afrikaans
    # below are first drafts awaiting Primus's review. ---
    "capacity.banner.above": {
        "en": (
            "Your team of {n} can staff {s} per block on standard 40-hour weeks. "
            "Aiming for your target of {t} will cost about {hours} hours of "
            "overtime spread across the team."
        ),
        "af": (  # review
            "Jou span van {n} kan {s} per blok dek op standaard 40-uur weke. "
            "Om jou teiken van {t} te haal sal sowat {hours} uur oortyd oor "
            "die span kos."
        ),
    },
    "capacity.banner.below": {
        "en": (
            "A team of {n} cannot staff the legal minimum of {floor} per block "
            "without permanent overtime. This ward needs at least {needed} "
            "nurses for standard weeks."
        ),
        "af": (  # review
            "'n Span van {n} kan nie die wettige minimum van {floor} per blok "
            "dek sonder permanente oortyd nie. Hierdie saal het minstens "
            "{needed} verpleegsters nodig vir standaard weke."
        ),
    },
    "capacity.generate_at": {
        "en": "Generate at {s} (recommended)",
        "af": "Genereer teen {s} (aanbeveel)",  # review
    },
    "capacity.generate_anyway": {
        "en": "Generate at {t} anyway",
        "af": "Genereer tog teen {t}",  # review
    },
    "capacity.generate_unavoidable": {
        "en": "Generate anyway — overtime is unavoidable",
        "af": "Genereer in elk geval — oortyd is onvermydelik",  # review
    },
    "settings.capacity_hint": {
        "en": "Your current team of {n} sustains {s} per block on standard weeks.",
        "af": (  # review
            "Jou huidige span van {n} kan {s} per blok volhou op standaard weke."
        ),
    },
```

- [ ] **Step 4: Compute the advice in the views**

In `web/views.py`: extend the engine import line to include `CapacityState` and `advise_capacity` (match the module's existing import style), then add next to `_generate_context` (~line 1137):

```python
def _capacity_advice(
    facility: ResolvedUnit,
    week: datetime.date,
    requests: list[DayOffRequest] | None = None,
    leave: list[LeaveEntry] | None = None,
) -> CapacityAdvice:
    """The target-vs-team advice for one week (engine owns the arithmetic —
    design doc 2026-07-12; the web layer never re-derives these numbers)."""
    return advise_capacity(
        facility.nurses, facility.config, week, requests or [], leave or []
    )
```

(also import `CapacityAdvice` for the annotation) and in `_generate_context`, before the `return`, default the advice so every render path — GET, error re-renders, already-exists — carries it:

```python
    extra.setdefault("advice", _capacity_advice(facility, week))
```

- [ ] **Step 5: Render the banner and the choice buttons**

In `web/templates/generate.html` replace the action-bar block (lines 93–97) with:

```jinja
    {% if advice.state.value == 'above_sustainable' %}
      <div class="banner-warn" id="capacityBanner">
        <span class="ico">{{ icon("alert", 22) }}</span>
        <span>{{ t('capacity.banner.above').format(n=advice.team_size, s=advice.sustainable, t=advice.target, hours=advice.overtime_estimate) }}</span>
      </div>
      <div class="action-bar">
        <button type="submit" class="btn btn-primary" name="target_choice" value="{{ advice.sustainable }}">
          <span aria-hidden="true">✨</span> {{ t('capacity.generate_at').format(s=advice.sustainable) }}
        </button>
        <button type="submit" class="btn" name="target_choice" value="{{ advice.target }}">
          {{ t('capacity.generate_anyway').format(t=advice.target) }}
        </button>
      </div>
    {% elif advice.state.value == 'below_floor' %}
      <div class="banner-warn" id="capacityBanner">
        <span class="ico">{{ icon("alert", 22) }}</span>
        <span>{{ t('capacity.banner.below').format(n=advice.team_size, floor=advice.floor, needed=advice.min_team) }}</span>
      </div>
      <div class="action-bar">
        <button type="submit" class="btn btn-primary" name="target_choice" value="{{ advice.target }}">
          {{ t('capacity.generate_unavoidable') }}
        </button>
      </div>
    {% else %}
      <div class="action-bar">
        <button type="submit" class="btn btn-primary">
          <span aria-hidden="true">✨</span> {{ t('generate.title') }}
        </button>
      </div>
    {% endif %}
```

In the same template's script, the double-submit guard grabs only the first button. Replace

```javascript
      const submitBtn = form.querySelector('button[type="submit"]');
```

with

```javascript
      const submitBtns = form.querySelectorAll('button[type="submit"]');
```

and update the two usages: in the submit handler `submitBtn.disabled = true;` becomes

```javascript
        submitBtns.forEach(function (b) { b.disabled = true; });
```

— **but only after** the browser has captured the clicked button's value; disabling the submitter inside the `submit` event is safe (the form data set is built at dispatch), so keep it in the same place. In the `pageshow` handler, `submitBtn.disabled = false;` becomes

```javascript
        submitBtns.forEach(function (b) { b.disabled = false; });
```

- [ ] **Step 6: Run the tests**

Run: the three named tests from Step 2, plus `./venv/bin/pytest tests/test_i18n.py -v` (EN/AF parity for the new keys).
Expected: all PASS.

- [ ] **Step 7: Gate and commit**

```bash
./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/
git add web/i18n.py web/views.py web/templates/generate.html tests/test_web.py
git commit -m "feat(web): capacity banner + guided-choice buttons on generate (GET)"
```

---

### Task 4: POST protocol — validate the choice, intercept stale weeks, preserve entries

**Files:**
- Modify: `web/views.py:385-441` (`generate`), `web/templates/generate.html` (cell rehydration), `tests/test_web.py:362-368` (the Tiny test), `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md` (§4 refinement)
- Test: `tests/test_web.py` (append)

**Interfaces:**
- Consumes: `_capacity_advice` (Task 3), `service.generate_week(..., target_override=...)` (Task 2), template markers from Task 3.
- Produces: the POST contract — `target_choice` optional; on a stressed week an invalid/missing choice re-renders the form (HTTP 200, banner, entries preserved); a non-integer is HTTP 400.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_web.py`:

```python
def test_post_with_the_recommended_choice_generates_a_standard_week(
    db: str, client: FlaskClient, conn: store.Connection
) -> None:
    _seed_trap_ward(db)
    resp = client.post(
        "/facility/Trap/generate",
        data={"week": _SUNDAY, "target_choice": "3"},
    )
    assert resp.status_code == 302  # generated and saved
    fac = store.load_facility_by_name(conn, OWNER, "Trap")
    dept_id = store.list_departments(conn, fac.id)[0][0]
    roster = store.load_roster(conn, dept_id, datetime.date.fromisoformat(_SUNDAY))
    assert set(roster.weekly_hours.values()) == {40}  # the healed live find


def test_post_without_a_choice_on_a_stressed_week_re_renders_the_banner(
    db: str, client: FlaskClient
) -> None:
    # A bare POST (state ABOVE, no target_choice) must never silently pick:
    # it re-shows the form with the leave-aware banner and keeps the entries.
    _seed_trap_ward(db)
    resp = client.post(
        "/facility/Trap/generate",
        data={"week": _SUNDAY, "off": [f"RN1|{_SUNDAY}|requested"]},
    )
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert "capacityBanner" in page
    assert f'data-nurse="RN1"' in page
    assert 'data-state="requested"' in page  # the entry survived the round-trip


def test_post_with_a_forged_choice_re_renders_instead_of_obeying(
    db: str, client: FlaskClient
) -> None:
    _seed_trap_ward(db)
    resp = client.post(
        "/facility/Trap/generate",
        data={"week": _SUNDAY, "target_choice": "2"},  # below floor: not offered
    )
    assert resp.status_code == 200
    assert b"capacityBanner" in resp.data  # re-render, no roster saved


def test_post_with_a_malformed_choice_is_a_clean_400(
    db: str, client: FlaskClient
) -> None:
    _seed_trap_ward(db)
    resp = client.post(
        "/facility/Trap/generate",
        data={"week": _SUNDAY, "target_choice": "lots"},
    )
    assert resp.status_code == 400
```

Also update the existing Tiny test (tests/test_web.py:366) — its POST now needs an explicit choice to reach the engine's honest infeasible screen (Tiny is state BELOW_FLOOR):

```python
    resp = client.post(
        "/facility/Tiny/generate", data={"week": _SUNDAY, "target_choice": "4"}
    )
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py -k "target_choice or stressed_week or forged_choice or malformed_choice or infeasible" -v`
Expected: the four new tests FAIL (302 where 200 expected, missing banner, 200 where 400 expected); the updated Tiny test still PASSES (extra form fields are ignored today).

- [ ] **Step 3: Implement the POST protocol**

In `web/views.py` `generate()` (line 399), after `requests, leave = _parse_off_entries(...)`, insert the choice resolution before the `try:` block:

```python
        advice = _capacity_advice(fac, week, requests, leave)  # leave-aware
        raw_choice = request.form.get("target_choice")
        if raw_choice is not None:
            try:
                choice = int(raw_choice)
            except ValueError:
                abort(400, "malformed target choice")
        else:
            choice = None
        configured = fac.config.coverage_target
        if advice.state is CapacityState.OK:
            # Overtime-free at the configured demand; a stale lower choice
            # (banner numbers changed after entries were edited) is safely
            # superseded — generating at the configured target costs nothing.
            effective = configured
        else:
            allowed = (
                {advice.sustainable, configured}
                if advice.state is CapacityState.ABOVE_SUSTAINABLE
                else {configured}
            )
            if choice not in allowed:
                # First submit from a stale page, or tampering: show the
                # leave-aware numbers and let her choose — never pick silently.
                return render_template(
                    "generate.html",
                    **_generate_context(
                        fac,
                        week,
                        advice=advice,
                        off_map=_off_map(request.form.getlist("off")),
                    ),
                )
            effective = choice
```

then thread the override into the service call (line 403):

```python
            result = service.generate_week(
                conn,
                fac.id,
                week,
                requests,
                leave,
                target_override=None if effective == configured else effective,
            )
```

Add the rehydration helper next to `_parse_off_entries`:

```python
def _off_map(values: list[str]) -> dict[str, tuple[str, str]]:
    """The submitted ``off`` values keyed for template rehydration:
    ``"name|iso" -> (state, leave_type)`` — so a re-rendered form (the guided
    choice's confirm step) repaints exactly what the nurse had marked."""
    off_map: dict[str, tuple[str, str]] = {}
    for value in values:
        parts = value.split("|")
        if len(parts) != 3:
            abort(400, "malformed day-off selection")
        name, iso, kind = parts
        if kind == "requested":
            off_map[f"{name}|{iso}"] = ("requested", "")
        elif kind.startswith("leave:"):
            off_map[f"{name}|{iso}"] = ("leave", kind.split(":", 1)[1])
        else:
            abort(400, "unknown day-off kind")
    return off_map
```

- [ ] **Step 4: Rehydrate the grid cells in the template**

In `web/templates/generate.html`, the `td.io` cell (lines 79–84) gains the preserved state (the page JS's existing `render(cell)` on load paints from these data attributes):

```jinja
                {% for day in days %}
                  {% set preserved = (off_map or {}).get(nurse.name ~ "|" ~ day[2]) %}
                  <td
                    class="cell io"
                    data-nurse="{{ nurse.name }}"
                    data-date="{{ day[2] }}"
                    data-label="{{ day[0] }} {{ day[1] }}"
                    {% if preserved %}data-state="{{ preserved[0] }}" data-leave="{{ preserved[1] }}"{% endif %}
                  >&middot;</td>
                {% endfor %}
```

- [ ] **Step 5: Run the tests**

Run: `./venv/bin/pytest tests/test_web.py -v` (the whole file — the protocol touches every generate POST).
Expected: all PASS, including the updated Tiny test and every pre-existing generate test (Aranos is state OK throughout, so bare POSTs behave exactly as before).

- [ ] **Step 6: Record the §4 protocol refinement in the design doc**

Append to §4 of `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md`:

```markdown
**Protocol refinement (implementation, 2026-07-12):** the POST recomputes the
advice leave-aware and resolves `target_choice` as follows — state OK: the
configured target always wins (a stale lower choice is superseded; it can no
longer cost overtime). Stressed states: a missing or not-offered value never
generates; the form re-renders with the fresh banner and the entered off days
preserved, so the choice is always made against current numbers. A
non-integer value is a clean 400 (tampering, as elsewhere on this form).
```

- [ ] **Step 7: Gate and commit**

```bash
./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/
git add web/views.py web/templates/generate.html tests/test_web.py docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md
git commit -m "feat(web): guided-choice POST protocol — validate, intercept, preserve"
```

---

### Task 5: settings hint, spec amendment, full gate

**Files:**
- Modify: `web/views.py:795-811` (settings GET), `web/templates/settings.html`, `docs/nurse-roster-engine-v1-spec_2.md` (S12 caveat)
- Test: `tests/test_web.py` (append)

**Interfaces:**
- Consumes: `_capacity_advice` (Task 3) — called without off-day pins (team-only estimate).
- Produces: nothing downstream; final task.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_web.py`:

```python
def test_settings_page_shows_the_sustainable_hint(client: FlaskClient) -> None:
    # Aranos: six floor nurses -> "sustains 3 per block".
    page = client.get("/facility/Aranos/settings").get_data(as_text=True)
    assert "sustains 3 per block" in page
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./venv/bin/pytest tests/test_web.py::test_settings_page_shows_the_sustainable_hint -v`
Expected: FAIL — hint text absent.

- [ ] **Step 3: Implement the hint**

In the settings GET branch (`web/views.py:806-811`), add the advice to the context — the settings page has no week or pins, so this is the team-only estimate (`advise_capacity` allows omitting `week_start` exactly for this caller):

```python
        return render_template(
            "settings.html",
            facility=fac,
            target=fac.config.coverage_target,
            floor=fac.config.coverage_floor,
            capacity_hint=(
                i18n.translate("settings.capacity_hint", g.lang).format(
                    n=advice.team_size, s=advice.sustainable
                )
                if (advice := advise_capacity(fac.nurses, fac.config)).team_size
                else None
            ),
        )
```

(If the walrus-in-conditional reads poorly under black, hoist it: compute `advice = advise_capacity(fac.nurses, fac.config)` on its own line and build `capacity_hint = ... if advice.team_size else None`.)

In `web/templates/settings.html`, directly below the floor input's form row, add:

```jinja
  {% if capacity_hint %}
    <p class="muted">{{ capacity_hint }}</p>
  {% endif %}
```

(Read the template first and match its surrounding markup/indentation.)

- [ ] **Step 4: Amend the engine spec's S12 caveat**

In `docs/nurse-roster-engine-v1-spec_2.md`, S12's sizing-caveat sentence "A future setup-time warning should surface this; the deeper fix is a two-week solve horizon (deferred milestone)." becomes:

```markdown
The warning shipped 2026-07-12 as **generate-time sustainable-target guidance** — leave-aware, with an explicit in-charge choice (see `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md`); the deeper fix is a two-week solve horizon (deferred milestone).
```

- [ ] **Step 5: Run tests, then the full gate**

```bash
./venv/bin/pytest tests/test_web.py::test_settings_page_shows_the_sustainable_hint -v
./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/
./venv/bin/pytest -q   # FULL suite: ~12-13 min, needs colima+supabase, run alone
```

Expected: everything green — including the golden Aranos test (state OK, byte-identical output) and `tests/test_two_phase.py` (the override reuses the ordinary config path).

- [ ] **Step 6: Commit**

```bash
git add web/views.py web/templates/settings.html tests/test_web.py docs/nurse-roster-engine-v1-spec_2.md
git commit -m "feat(web): settings capacity hint + spec S12 caveat amendment"
```

---

## Self-review notes

- **Spec coverage:** §3 → Task 1; §4 → Tasks 3–4 (with the recorded protocol refinement); §5 → Task 5; §6 → Task 3; §7's regression matrix → Tasks 1, 2 (healed live find), 3, 4; §9 → Task 5. §8 (out of scope) untouched by design.
- **Existing-test impact:** the web fixture already seeds Aranos at target 3/floor 2 (state OK) and `_make_departmental` at 3/2 — only the Tiny infeasibility test posts on a stressed ward, updated in Task 4.
- **Type consistency:** `advise_capacity` / `CapacityAdvice` / `CapacityState` names identical across Tasks 1, 3, 4, 5; `target_override` identical across Tasks 2 and 4.
