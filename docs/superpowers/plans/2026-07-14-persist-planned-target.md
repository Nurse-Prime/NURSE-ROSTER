# Persist the Planned Target Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Save the coverage target each week was *actually planned at* with the roster, so the roster page judges warnings against the in-charge's real choice — plus one honest note when that choice was below her standing setting.

**Architecture:** Primus's ruling (2026-07-14, closing PR #48's follow-up #1): the guided choice can lower the target for one week (`service.generate_week(target_override=…)`), but the roster page recomputes warnings from the *stored department config*, so accepting "Generate at 3" yields 10+ "below target 4" chips. Fix: a `planned_target` column on `roster` (backfilled from each department's standing target), threaded through `StoredRoster` → the roster view, which judges coverage/warnings against it. The department config remains the standing demand and is never mutated (design doc 2026-07-12 unchanged).

**Tech Stack:** Python 3.14 / Flask / psycopg / Supabase Postgres migrations / pytest (local Supabase stack must be running: `colima start && supabase start`).

## Global Constraints

- Engine spec is authoritative; this changes §7 (output/warnings contract) only — no scheduling rule changes.
- One source of truth per rule: the effective target is computed in exactly one place (`service.generate_week`) and stored; the web layer never re-derives it.
- black + ruff + `mypy engine/ app/ web/` must stay clean; type hints everywhere.
- i18n: every user-visible string gets EN + AF catalog entries; AF drafts flagged `# review`.
- Never break the golden Aranos test: a week generated *without* an override must render byte-identical warnings.
- Work on branch `feat/persist-planned-target` off fresh `main`. Small commits.
- **Release ordering:** apply the migration to production *before* merging the code (new `save_roster` INSERTs the column; see Task 3).

---

### Task 1: Migration + store/service threading

**Files:**
- Create: `supabase/migrations/20260714130000_roster_planned_target.sql`
- Modify: `app/store.py` (StoredRoster ~:117, save_roster ~:507, load_roster ~:634, load_latest_roster_before ~:674, load_recent_rosters_before ~:694, _build_stored_roster ~:860, _roster_to_dict ~:786)
- Modify: `app/service.py:107-111` (generate_week save path)
- Test: `tests/test_store.py`, `tests/test_service.py`

**Interfaces:**
- Consumes: existing `RosterOutput`, `StoredRoster`, `save_roster`, `generate_week(target_override=…)`.
- Produces: `StoredRoster.planned_target: int`; `save_roster(conn, department_id, output, planned_target: int) -> int` (new required keyword-able param); `generate_week` persists `planned_target = target_override or config.coverage_target`. Task 2 relies on `StoredRoster.planned_target` exactly by that name.

- [ ] **Step 1: Write the migration**

```sql
-- supabase/migrations/20260714130000_roster_planned_target.sql
-- The coverage target a week was actually planned at (Primus's ruling
-- 2026-07-14, closing the sustainable-target follow-up #1).
-- department.coverage_target is the STANDING demand; the generate page's
-- guided choice may lower it for one week (design doc 2026-07-12). Persisting
-- the effective value lets the roster page judge warnings against what the
-- in-charge actually chose, instead of scolding her for following the
-- recommendation. Backfill: existing weeks are assumed planned at their
-- department's current standing target (the best available approximation).
alter table public.roster add column planned_target integer;

update public.roster r
set planned_target = d.coverage_target
from public.department d
where d.id = r.department_id;

alter table public.roster alter column planned_target set not null;
```

- [ ] **Step 2: Apply it locally**

Run: `supabase migration up`
Expected: `Applying migration 20260714130000_roster_planned_target.sql...` then success. (If the local stack drifted, `supabase db reset` re-applies all migrations — it wipes local data, which is only test data.)

- [ ] **Step 3: Write the failing store test**

Append to `tests/test_store.py`, next to the existing save/load round-trip tests (reuse that test's pattern for building a facility + a `RosterOutput` — copy its fixture usage exactly; only the assertions below are new):

```python
def test_roster_round_trips_its_planned_target(conn: store.Connection) -> None:
    """The target a week was planned at is stored and read back (ruling 2026-07-14)."""
    fid, did = _make_combined(conn, "PT")  # use this file's existing helper for a facility+department
    output = _small_output()               # use this file's existing RosterOutput builder
    store.save_roster(conn, did, output, planned_target=3)
    stored = store.load_roster(conn, did, output.week_start)
    assert stored.planned_target == 3
```

(Adapt the two helper names to what `tests/test_store.py` actually provides — the file has an established way to build a department and a small `RosterOutput`; follow it. The assertion lines are the contract.)

- [ ] **Step 4: Run it to make sure it fails**

Run: `./venv/bin/python -m pytest tests/test_store.py -k planned_target -q`
Expected: FAIL — `TypeError: save_roster() got an unexpected keyword argument 'planned_target'`

- [ ] **Step 5: Thread the field through the store**

In `app/store.py`:

```python
@dataclass(frozen=True)
class StoredRoster:
    """… (keep existing docstring; add:) ``planned_target`` is the coverage
    target this week was actually planned at — the standing department target,
    or the guided choice's lower one-week override (ruling 2026-07-14)."""

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]
    planned_target: int
```

`save_roster` — new parameter and column:

```python
def save_roster(
    conn: Connection, department_id: int, output: RosterOutput, planned_target: int
) -> int:
    ...
            cursor = conn.execute(
                "INSERT INTO roster (department_id, week_start, planned_target) "
                "VALUES (%s, %s, %s) RETURNING id",
                (department_id, output.week_start, planned_target),
            )
```

Readers — select the column and pass it through (`load_roster`, `load_latest_roster_before`, `load_recent_rosters_before` all funnel into `_build_stored_roster`):

```python
# load_roster
row = conn.execute(
    "SELECT id, planned_target FROM roster "
    "WHERE department_id = %s AND week_start = %s",
    (department_id, week_start),
).fetchone()
...
return _build_stored_roster(conn, _as_int(row[0]), week_start, _as_int(row[1]))

# load_latest_roster_before / load_recent_rosters_before: add planned_target to
# their SELECT lists and pass _as_int(row[2]) the same way.

def _build_stored_roster(
    conn: Connection, roster_id: int, week_start: datetime.date, planned_target: int
) -> StoredRoster:
    ...
    return StoredRoster(
        week_start=week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        ending_streak=ending_streak,
        planned_target=planned_target,
    )
```

Export (data portability, checklist §6):

```python
def _roster_to_dict(roster: StoredRoster) -> dict[str, Any]:
    return {
        "week_start": roster.week_start.isoformat(),
        "planned_target": roster.planned_target,
        ...
    }
```

- [ ] **Step 6: Thread it through the service (single source of the value)**

In `app/service.py`, `generate_week` (replace lines 108-111):

```python
    # The one place the week's effective target is decided (ruling 2026-07-14):
    # the standing config, unless the guided choice lowered it for this week.
    effective_target = (
        department.config.coverage_target if target_override is None else target_override
    )
    result = solve_week(roster_input)
    if isinstance(result, RosterOutput):
        store.save_roster(conn, department_id, result, planned_target=effective_target)
    return result
```

- [ ] **Step 7: Fix every other save_roster caller**

Run: `grep -rn "save_roster(" app/ web/ tests/` — update each call site to pass `planned_target=` (in tests, pass the department's configured target unless the test is specifically about overrides).

- [ ] **Step 8: Write the failing service test**

Append to `tests/test_service.py` (reuse its existing seeded-department pattern):

```python
def test_generate_week_persists_the_effective_target(conn, seeded_department) -> None:
    """With an override the stored week records the override; without, the config."""
    result = service.generate_week(conn, seeded_department, WEEK, target_override=3)
    assert isinstance(result, RosterOutput)
    assert store.load_roster(conn, seeded_department, WEEK).planned_target == 3
```

(And a sibling assertion, in the same or an adjacent test, that a no-override generate stores the department's configured target.)

- [ ] **Step 9: Run the two test files**

Run: `./venv/bin/python -m pytest tests/test_store.py tests/test_service.py -q`
Expected: PASS (all, including the two new tests)

- [ ] **Step 10: Lint gate + commit**

Run: `./venv/bin/python -m black app/ tests/ && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy engine/ app/ web/`
Expected: clean.

```bash
git add supabase/migrations/20260714130000_roster_planned_target.sql app/store.py app/service.py tests/test_store.py tests/test_service.py
git commit -m "feat(store): persist the target each week was planned at

The guided choice can lower the coverage demand for one week; until now
that choice was not recorded, so view-time warnings were judged against
the standing config (ruling 2026-07-14 closes this)."
```

---

### Task 2: Roster page judges against the planned target + honest note

**Files:**
- Modify: `web/views.py` (roster handler ~:320-352, `_audit` ~:1306), `web/logging_config.py` (log_audit), `web/i18n.py` (new key near the `roster.*` keys), `web/templates/roster.html` (above the warnings block)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `StoredRoster.planned_target` (Task 1).
- Produces: template context flag `planned_below: bool`; i18n key `roster.planned_below`; `log_audit(..., planned_target: int | None = None)`.

- [ ] **Step 1: Write the failing web tests**

Append to `tests/test_web.py` next to the existing guided-choice tests (reuse `_seed_trap_ward` and the week constant those tests use):

```python
def test_roster_page_judges_warnings_against_the_planned_target(
    db: str, client: FlaskClient
) -> None:
    """Accepting 'Generate at 3' must not yield 'below target 4' chips —
    warnings judge the week against the target it was PLANNED at, plus one
    honest note that it sat below the standing setting (ruling 2026-07-14)."""
    _seed_trap_ward(db)
    resp = client.post(
        "/facility/Trap/generate",
        data={"week": _SUNDAY, "target_choice": "3"},
        follow_redirects=True,
    )
    page = resp.get_data(as_text=True)
    assert "below target 4" not in page
    assert "planned at 3" in page  # the honest note (EN copy)


def test_roster_page_shows_no_note_for_a_standard_week(client: FlaskClient) -> None:
    # Aranos is seeded and generated at its configured target — no note.
    page = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert "planned at" not in page
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `./venv/bin/python -m pytest tests/test_web.py -k planned -q`
Expected: FAIL — first test finds "below target 4" in the page (view still judges against the stored config).

- [ ] **Step 3: Implement the view change**

`web/views.py` — import `replace` (`from dataclasses import dataclass` → `from dataclasses import dataclass, replace`), then in `roster()`:

```python
    # Judge the week against the target it was PLANNED at (ruling 2026-07-14):
    # the guided choice may have lowered the demand for this week, and warning
    # the in-charge for following the recommendation is a silent lie. The
    # floor (and everything else) still comes from the standing config.
    effective_config = replace(fac.config, coverage_target=stored.planned_target)
    coverage = coverage_summary(stored.grid, rn_names, srn_name, effective_config)
    return render_template(
        "roster.html",
        ...
        planned_below=stored.planned_target < fac.config.coverage_target,
        warnings=generate_warnings(
            stored.grid, stored.weekly_hours, coverage, effective_config, srn_name
        ),
    )
```

- [ ] **Step 4: i18n key**

`web/i18n.py`, beside the other `roster.*` keys:

```python
    # The honest note when a week was planned below the standing target — the
    # guided choice's paper trail (ruling 2026-07-14).
    "roster.planned_below": {
        "en": "This week was planned at {s} staff per shift; your usual target is {t}.",
        "af": (  # review
            "Hierdie week is beplan met {s} personeel per skof; "
            "jou gewone teiken is {t}."
        ),
    },
```

- [ ] **Step 5: Template note**

`web/templates/roster.html`, directly above the warnings list ("Worth checking" block — locate with `grep -n warnings web/templates/roster.html`):

```html
  {% if planned_below %}
    <p class="muted">{{ t('roster.planned_below').format(s=roster.planned_target, t=facility.config.coverage_target) }}</p>
  {% endif %}
```

- [ ] **Step 6: Audit field**

`web/logging_config.py` `log_audit`: add parameter `planned_target: int | None = None` and `"planned_target": planned_target` to the `extra` dict. `web/views.py` `_audit`: add the same optional parameter, pass it through; the generate handler's success path becomes `_audit("roster.generate", fac.id, week, planned_target=effective)`.

- [ ] **Step 7: Run the web tests**

Run: `./venv/bin/python -m pytest tests/test_web.py -k "planned or roster_page or generate" -q`
Expected: PASS — the two new tests and every existing roster/generate test (`test_roster_page_shows_engine_warnings` must stay green: it uses a no-override week).

- [ ] **Step 8: Lint gate + commit**

Run: `./venv/bin/python -m black web/ tests/ && ./venv/bin/python -m ruff check . && ./venv/bin/python -m mypy engine/ app/ web/`
Expected: clean.

```bash
git add web/views.py web/logging_config.py web/i18n.py web/templates/roster.html tests/test_web.py
git commit -m "feat(web): roster page judges warnings against the planned target

Plus one honest note when the week sat below the standing setting, and
the planned target on the roster.generate audit event."
```

---

### Task 3: Spec amendment, full gate, release

**Files:**
- Modify: `docs/nurse-roster-engine-v1-spec_2.md` (§7 Output)
- Modify: `docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md` (postscript)

- [ ] **Step 1: Amend spec §7**

In the Output section's warnings paragraph, after the sentence about warnings being derivable from the grid, add:

> **Planned target (ruling 2026-07-14):** each stored week records the coverage target it was *planned at* (the standing department target, or the guided choice's one-week override — see the sustainable-target design doc). View-time warnings are judged against that planned target, never the standing config, plus one note when the week was planned below it. The standing config remains the only editable demand; the stored value is a historical fact about one week.

Append to the 2026-07-12 design doc: a one-paragraph postscript that follow-up #1 was ruled and built (persisting the effective target), dated 2026-07-14.

- [ ] **Step 2: Full suite**

Run: `./venv/bin/python -m pytest -q`
Expected: all pass (≥ 418 — the suite plus the four new tests). The golden Aranos test must be untouched-green.

- [ ] **Step 3: Commit docs + push branch + PR**

```bash
git add docs/nurse-roster-engine-v1-spec_2.md docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md
git commit -m "docs(spec): §7 records the planned-target ruling (2026-07-14)"
git push -u origin feat/persist-planned-target
gh pr create --title "Persist the planned target — roster judged by what was chosen" \
  --body "Primus's ruling 2026-07-14 (sustainable-target follow-up #1): each week stores the coverage target it was planned at; the roster page judges warnings against that choice, with one honest note when it sat below the standing setting. Migration backfills existing weeks from their department's standing target. Release ordering: migration pushed to prod BEFORE merge."
```

- [ ] **Step 4: Release ordering (production)**

1. Apply the migration to production **first**: `supabase db push` (linked project). Verify: `select count(*) from roster where planned_target is null;` → 0.
2. Then merge the PR (Render auto-deploys the code that INSERTs the column).
3. Smoke-check a stored week renders on off-on-duty.com afterwards.
