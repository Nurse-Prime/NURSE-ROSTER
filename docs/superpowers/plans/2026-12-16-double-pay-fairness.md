# Double-pay fairness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Share Sunday and public-holiday (double-pay) shifts evenly by hours across a 12-month window, with a built-in Namibian holiday calendar the in-charge can correct.

**Architecture:** A pure calendar (`app/holidays.py`) plus facility marks (new `facility_holiday` table) give each week its holiday day-indexes, passed to the engine on `RosterInput`. The engine treats Sunday + holidays as "premium days": S15 prefers halves on all of them, and S16 is rewritten to steer premium shifts by each nurse's double-pay surplus (`engine/double_pay.py`, the one source of the measure, read by objective, warnings and the Team page).

**Tech Stack:** Python 3, OR-Tools CP-SAT, Flask + Jinja, Supabase Postgres (psycopg). Stdlib only — no `holidays` package.

**Spec:** `docs/superpowers/specs/2026-12-16-double-pay-fairness-design.md`

## Global Constraints

- Run everything through `./venv/bin/…`; never install globally.
- `black --check .`, `ruff check .`, `mypy engine/ app/ web/` clean before each commit.
- No hours change: H10 counts, coverage, the SRN's `4-7` are untouched.
- Premium hours: 11 per `7-7`, 6 per `Am`/`Pm` on a premium day; leave, `D`, `D(r)` earn 0.
- Window: last **52** stored weeks. SRN excluded from every double-pay fact.
- Engine stays ignorant of the DB and the calendar: it receives `holidays: frozenset[int]` (day indexes 0–6).
- Rule comments cite the spec (`# see engine-spec S16`); `// see docs/decisions/042-*.md` where the decision is invisible in code.
- Commit on `feat/double-pay-fairness`, small commits; never push or merge without Primus asking.
- Full suite is slow (~17 min): run focused tests per task, the full suite once in Task 9, in the background.

## Review Focus

1. **A week spanning New Year** (e.g. Sun 27 Dec 2026 – Sat 2 Jan 2027): holidays of both years must appear → test in Task 2.
2. **A holiday that is also a Sunday** (Christmas 2022): counted once, never 22h for one `7-7`; the Act's Monday is a holiday too → tests in Tasks 2 and 4.
3. **A nurse on leave on a holiday** earns no premium hours → test in Task 7.
4. **Unmarking a built-in holiday after weeks are stored** changes history on the next solve, never rewrites a stored grid → test in Task 7.
5. **SRN on a weekday holiday** keeps `4-7` and never appears in double-pay history, warnings or the Team page → tests in Tasks 3 and 7.

---

### Task 1: Spec amendment and decision 042

**Files:**
- Modify: `docs/nurse-roster-engine-v1-spec_2.md` (§1 inputs table, S3, S15, S16, §5 priority note, §7 warnings)
- Create: `docs/decisions/042-double-pay-hours-are-shared-not-sundays.md`

- [ ] **Step 1:** §1 — add a **Public holidays** row (built-in Namibian calendar per Public Holidays Act 26 of 1990, incl. Sunday→Monday; facility marks add/remove a day; engine receives the week's day-indexes). Replace the **Sunday history** row with **Double-pay history** (per nurse: premium hours and weeks on team over the last 52 stored weeks; derived, never entered).
- [ ] **Step 2:** S3 — strike "never built" style wording: PH work is now counted (via S16). S15 — "on every premium day (Sunday or public holiday)". S16 — rewrite to the surplus measure exactly as design §4–§5, dated 2026-12-16, noting it supersedes the "~1 full + ~3 half Sundays per cycle" mix (Primus's ruling). §7 — "Sunday duty" → "Sunday / PH duty"; overdue full-Sunday flag → "behind on double-pay hours" (surplus ≤ −11h).
- [ ] **Step 3:** Decision 042, Owner: **Primus**, format per global CLAUDE.md. Why, his words: "they both have the same weight when it comes to getting paid"; holidays "are worked normal as other days … no hours are disturbed." Rejected: separate holiday rotation; holiday-as-extra-Sunday in the 4-week count; count-only; built-in-calendar-only.
- [ ] **Step 4: Commit** — `git add docs/ && git commit -m "docs: double-pay fairness — spec S15/S16 amendment + decision 042"` (includes the design doc).

### Task 2: Namibian holiday calendar

**Files:**
- Create: `app/holidays.py`, `tests/test_holidays.py`

**Interfaces — Produces:**
- `namibian_public_holidays(year: int) -> frozenset[datetime.date]`
- `effective_holidays(start: date, end: date, marks: Mapping[date, bool]) -> frozenset[date]` — calendar ∩ [start, end] ∪ {d: True} − {d: False}, spanning year boundaries.
- `week_holiday_indexes(week_start: date, holidays: frozenset[date]) -> frozenset[int]`

- [ ] **Step 1: Failing tests**

```python
def test_easter_based_days_2027():
    h = namibian_public_holidays(2027)
    assert {date(2027, 3, 26), date(2027, 3, 29), date(2027, 5, 6)} <= h  # Good Fri, Easter Mon, Ascension

def test_fixed_days_include_genocide_remembrance_from_2025():
    assert date(2027, 5, 28) in namibian_public_holidays(2027)
    assert date(2024, 5, 28) not in namibian_public_holidays(2024)

def test_sunday_holiday_adds_monday():
    h = namibian_public_holidays(2027)  # 21 Mar and 26 Dec 2027 are Sundays
    assert {date(2027, 3, 21), date(2027, 3, 22), date(2027, 12, 26), date(2027, 12, 27)} <= h

def test_week_across_new_year():
    hs = effective_holidays(date(2026, 12, 27), date(2027, 1, 2), {})
    assert week_holiday_indexes(date(2026, 12, 27), hs) == frozenset({5})  # Fri 1 Jan

def test_marks_add_and_remove():
    hs = effective_holidays(date(2027, 5, 23), date(2027, 5, 29),
                            {date(2027, 5, 24): True, date(2027, 5, 25): False})
    assert date(2027, 5, 24) in hs and date(2027, 5, 25) not in hs
```

Also assert the full 2026 list against the fixed+Easter set (Easter 2026 = 5 Apr).

- [ ] **Step 2:** `./venv/bin/pytest tests/test_holidays.py -v` → FAIL (module missing).
- [ ] **Step 3:** Implement. Easter by the anonymous Gregorian (Meeus/Butcher) algorithm in `_easter_sunday(year) -> date`. Fixed list as a module constant with Genocide Remembrance gated `year >= 2025`. Sunday→Monday applied after collecting (Christmas on Sunday → 26 Dec already a holiday; the Monday rule still adds 26th only once — a set).
- [ ] **Step 4:** Tests PASS; black/ruff/mypy clean.
- [ ] **Step 5: Commit** — `feat: Namibian public-holiday calendar (decision 042)`

### Task 3: Engine — holidays as input, premium days, S15 on every premium day

**Files:**
- Create: `engine/double_pay.py`
- Modify: `engine/model.py` (`RosterInput`), `engine/validation.py`, `engine/objective.py` (`_s15_sunday_halves` → `_s15_premium_halves`, `arrangement_terms` gains `holidays`), `engine/solver.py:191` call site, `tests/conftest.py` (`make_input(..., holidays=frozenset())`)
- Test: `tests/test_double_pay.py`

**Interfaces — Produces:**
- `RosterInput.holidays: frozenset[int] = frozenset()` — day indexes 0–6.
- `engine.double_pay.premium_days(holidays: frozenset[int]) -> frozenset[int]` → `{0} | holidays`
- `engine.double_pay.PREMIUM_SHIFT_HOURS: dict[ShiftState, int]` → `{FULL: 11, AM: 6, PM: 6}` (read hours from the existing shift-hours source if one exists — one source of truth).

- [ ] **Step 1: Failing tests** in `tests/test_double_pay.py`:
  - `test_holiday_week_keeps_every_standard_count` — 8-nurse pool, `holidays={3}`; every floor nurse's fulls/halves equal the no-holiday solve's counts (H10 untouched).
  - `test_weekday_holiday_prefers_halves` — same pool and seed solved twice: day-3 `7-7` count with `holidays={3}` ≤ the count without, and ≤ the same solve's Sunday `7-7` count + 1 (S15 never adds fulls to a premium day).
  - `test_srn_keeps_office_shift_on_weekday_holiday` — SRN's day-3 state is `4-7`.
  - `test_holiday_index_out_of_range_is_invalid` — `holidays={7}` → `InvalidRosterInput` matching `"holidays"`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Add the field, validation (each index in 0–6), `premium_days`, and `_s15_premium_halves(shift_vars, num_nurses, holidays)` = `_W_S15` per `7-7` on each premium day. Update the module docstring priority line.
- [ ] **Step 4:** `./venv/bin/pytest tests/test_double_pay.py tests/test_sunday_rotation.py tests/test_golden_aranos.py -v` → PASS (golden unchanged: no holidays).
- [ ] **Step 5: Commit** — `feat(engine): public holidays are premium days; S15 prefers halves on them`

### Task 4: Engine — double-pay history and the S16 rewrite

**Files:**
- Modify: `engine/model.py` (remove `SundayHistory`; add `DoublePayHistory`; `WeekHistory.double_pay_history` replaces `sunday_history`), `engine/__init__.py` exports, `engine/validation.py:133`, `engine/double_pay.py`, `engine/objective.py` (`_s16_double_pay_rotation`), `engine/solver.py:191`, `tests/conftest.py`
- Delete/rewrite: `tests/test_sunday_rotation.py` → `tests/test_double_pay_rotation.py` (keep its 8-nurse pool and S15 tests that still apply)

**Interfaces — Produces:**
- `@dataclass(frozen=True) class DoublePayHistory: hours: int; weeks: int` (validation: `hours >= 0`, `weeks >= 1`).
- `WeekHistory.double_pay_history: dict[str, DoublePayHistory]` (absent name = no stored week = surplus 0).
- `engine.double_pay.surplus_hours(history: Mapping[str, DoublePayHistory], names: Iterable[str]) -> dict[str, float]` — team rate = Σhours/Σweeks over `names` with a record; surplus = hours − rate × weeks; names without a record → 0.0; empty/zero-week team → all 0.0.
- `_W_S16 = 30` with coefficient `round(gap × shift_hours × _W_S16 / 121)` where `gap = surplus − min(surplus)` over floor nurses.

- [ ] **Step 1: Failing tests**
  - `test_surplus_measures_hours_against_fair_share` — A: 44h/4wk, B: 0h/4wk, C: 22h/2wk → rate 66/10=6.6; A +17.6, B −26.4, C +8.8.
  - `test_transfer_in_sits_at_average` — absent name → 0.0.
  - `test_premium_full_goes_to_the_nurse_behind` — pool where RN_1, EN_1, EN_2 are +11h ahead, the rest behind: none of the three draws a Sunday `7-7` (port of `test_s16_sunday_fulls_avoid_nurses_who_just_had_one`).
  - `test_holiday_full_goes_to_the_nurse_behind` — same history, `holidays={3}`: the ahead nurses draw no day-3 `7-7`.
  - `test_sunday_that_is_a_holiday_counts_once` — `premium_days(frozenset({0})) == frozenset({0})`; S16 and S15 iterate `premium_days`, never Sunday plus holidays separately.
  - `test_bad_double_pay_history_is_invalid` — `weeks=0` / `hours=-1` / unknown name → `InvalidRosterInput`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; delete `SundayHistory` everywhere. In `app/service.py` delete `_sunday_history_from` and build `double_pay_history={}` (Task 7 fills it); delete the `sunday_history` tests in `tests/test_service.py` (:585–:671, replaced in Task 7). After this step `grep -rn "SundayHistory\|sunday_history" engine app web tests` is empty.
- [ ] **Step 4:** `./venv/bin/pytest tests/test_double_pay_rotation.py tests/test_double_pay.py tests/test_two_phase.py tests/test_golden_aranos.py -v` → PASS; mypy clean.
- [ ] **Step 5: Commit** — `feat(engine): S16 shares double-pay hours, Sundays and holidays together (decision 042)`

### Task 5: Engine warnings — Sunday/PH duty and behind-on-double-pay

**Files:**
- Modify: `engine/warnings.py` (`_warn_sunday_duty` → `_warn_premium_duty`; `_warn_overdue_sunday` → `_warn_behind_double_pay`; `generate_warnings(..., holidays: frozenset[int] = frozenset())`), `engine/model.py` (remove `sunday_cycle_weeks`, `weeks_since_full_sunday`), `engine/validation.py:159-176`, `engine/solver.py:1088`, `web/views.py:1048` (pass the stored week's holidays — Task 7 supplies them; until then `frozenset()`), `tests/conftest.py`
- Test: `tests/test_double_pay_rotation.py`, `tests/test_output.py` (wherever "Sunday duty" is asserted)

**Interfaces — Produces:** warning strings, exact:
- `"Sunday duty: A, B"` unchanged for day 0; for each weekday holiday index `d`, in day order: `"Public holiday duty (Thursday): A, B"` — weekday name only (`generate_warnings` has no dates). A Sunday holiday keeps the plain `"Sunday duty"` line.
- `"<name>: <h>h behind on double-pay hours (Sundays and public holidays)"` when surplus ≤ −11 and she works no premium shift this week; `h` rounded to whole hours.

- [ ] **Step 1: Failing tests** — duty line per holiday; behind warning fires at −11, not at −10; suppressed when she works a premium half this week; SRN never named.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; remove the full-Sunday cadence fields and their validation, plus their producers in `app/service.py` (`_avg_full_sundays_per_week`, `_weeks_since_last_full_sunday`, the Sunday half of `CadenceFacts`) and their tests (`tests/test_service.py:674-804`, `tests/test_web.py:465-481`). The Team page's Sunday-overdue fields stay until Task 7 swaps them; set them to `None` meanwhile.
- [ ] **Step 4:** Focused tests PASS; `grep -rn "weeks_since_full_sunday\|sunday_cycle_weeks" engine` empty.
- [ ] **Step 5: Commit** — `feat(engine): warn Sunday/PH duty and nurses behind on double-pay hours`

### Task 6: Database — facility holiday marks

**Files:**
- Create: `supabase/migrations/20261216120000_facility_holiday.sql`
- Modify: `app/store.py` (`_SCHEMA`, new functions)
- Test: `tests/test_store.py`, `tests/test_rls.py`

**Interfaces — Produces:**
- Table `public.facility_holiday(facility_id bigint references facility(id) on delete cascade, day date, is_holiday boolean not null, primary key (facility_id, day))`; `grant select, insert, update, delete … to authenticated`; RLS policy `owner_all_facility_holiday` scoped through `facility.owner_id = auth.uid()` (pattern: `20260709120000_facilities_departments_hierarchy.sql` §5).
- `store.load_holiday_marks(conn, facility_id: int) -> dict[date, bool]`
- `store.set_holiday_mark(conn, facility_id: int, day: date, is_holiday: bool) -> None` (upsert)
- `store.clear_holiday_mark(conn, facility_id: int, day: date) -> None`

- [ ] **Step 1: Failing tests** — round-trip set/load/clear; deleting the facility deletes its marks; another owner cannot read or write them (copy `test_another_owners_rows_are_unreachable_by_id`).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Migration + store functions + `_SCHEMA["facility_holiday"]`. Apply locally (`supabase db reset` or the repo's documented local-apply command — see README).
- [ ] **Step 4:** PASS.
- [ ] **Step 5: Commit** — `feat(db): facility holiday marks with owner RLS`. **Production push (`supabase db push --remote`) is Primus's call, from the PR branch *before* merging (docs/runbook.md, Deploy step 2), then merge and confirm the Render deploy.**

### Task 7: Service — holidays and double-pay history into every solve and view

**Files:**
- Modify: `app/service.py` (`_DOUBLE_PAY_WEEKS = 52`; `_recent_weeks_before` loads `max(_WEEKEND_OFF_WEEKS, _DOUBLE_PAY_WEEKS)`; `_double_pay_history_from` replaces `_sunday_history_from`; `derive_week_history` takes the holiday set; RosterInput gets `holidays`; `_cadence_facts` loses its Sunday half; `NurseRotationSummary` swaps `sunday_*` fields for `double_pay_hours: int`, `double_pay_surplus: int`, `double_pay_window_weeks: int`, keeping `sunday_self_requested_misses`)
- Test: `tests/test_service.py` (replace the four `sunday_history` tests at :585–:727), `tests/test_web.py:465-658`

**Interfaces:**
- Consumes: Task 2 `effective_holidays`, `week_holiday_indexes`; Task 4 `DoublePayHistory`, `surplus_hours`; Task 6 `load_holiday_marks`.
- Produces: `_double_pay_history_from(recent: list[StoredRoster], current: set[str], floor: set[str], holidays: frozenset[date]) -> dict[str, DoublePayHistory]`

- [ ] **Step 1: Failing tests**
  - `test_double_pay_history_counts_sundays_and_holidays` — two stored weeks, one with a Thursday holiday: A full Sun + half Thu → 17h/2wk.
  - `test_leave_on_a_holiday_earns_nothing`.
  - `test_unmarking_a_holiday_rederives_history_not_grids` — store weeks, add a `False` mark on a built-in holiday, solve next week: A's hours drop by that day's hours; the stored grid is byte-identical.
  - `test_history_window_is_52_weeks` — a week 53 back is ignored.
  - `test_srn_has_no_double_pay_history`.
  - `test_solve_receives_week_holiday_indexes` — week of 27 Dec 2026 → `{5}`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement; wire `web/views.py:1048` to pass the viewed week's `holidays`.
- [ ] **Step 4:** `./venv/bin/pytest tests/test_service.py tests/test_web.py -v` → PASS.
- [ ] **Step 5: Commit** — `feat: derive holidays and 12-month double-pay history for every week`

### Task 8: Web — PH on the register, the printed sheet and the Team page

Before markup: run `ui-ux-pro-max` (`--stack html-tailwind` or the closest the repo's plain CSS matches), `frontend-design` for the PH marker, and audit with `web-design-guidelines` before calling it done (global CLAUDE.md).

**Files:**
- Modify: `web/views.py` (`_sheet_context` adds `holiday_days: frozenset[str]` of ISO dates; new route `POST /d/<id>/sheet/holiday` with form `day=<iso>` toggling: built-in → mark False, unmarked → mark True, marked → clear), `web/templates/sheet.html` (header cell gets a `PH` badge and a toggle button per day, ≥44px target), `web/templates/_sheet_rows.html` / print CSS (`PH` visible on print), `web/templates/team.html`, `web/i18n.py` (EN + AF, AF flagged `# review`), `web/static/sheet.css`
- Test: `tests/test_web.py`, `tests/test_i18n.py`, `tests/test_sheet.py`

- [ ] **Step 1: Failing tests** — register for the week of 27 Dec 2026 shows `PH` on Fri 1 Jan; POST toggle on a plain day then the page shows PH; toggling a built-in day removes it; another owner's POST is refused (404, as other unit routes); CSRF required; Team page shows "Double-pay hours (52 weeks): 33h — 11h behind" style line from i18n keys `team.rotation.double_pay_line` / `team.rotation.double_pay_behind`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. Toggle is a small form per header cell (works without JS; htmx optional, matching the page's existing approach).
- [ ] **Step 4:** Tests PASS; phone check at 360px via the walk-through harness (port 5055) — screenshot register header and Team page.
- [ ] **Step 5: Commit** — `feat(web): mark public holidays on the register; double-pay hours on the Team page`

### Task 9: Verify the whole branch

- [ ] **Step 1:** `./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy engine/ app/ web/` → clean.
- [ ] **Step 2:** Full suite in the background: `./venv/bin/pytest -q` → all pass (report counts and any failure verbatim).
- [ ] **Step 3:** `grep -rn "SundayHistory\|sunday_history\|weeks_since_full_sunday" engine app web tests` → empty.
- [ ] **Step 4:** Update `docs/build-plan.md`: remove "Public-holiday input" from "Waiting on a ruling".
- [ ] **Step 5:** Commit; then ask Primus before pushing / opening the PR.
