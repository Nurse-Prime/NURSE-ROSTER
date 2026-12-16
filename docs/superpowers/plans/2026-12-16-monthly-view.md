# Monthly View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A facility can switch on a Month page that joins its stored weeks into one sideways-scrolling roster with per-nurse calendar-month totals, prints on landscape A4, and is advertised by a monthly nudge on the register.

**Architecture:** Pure read-side feature. Two facility columns (setting + nudge dismissal), one store range loader, a pure `app/month.py` that turns stored weeks into a `MonthView`, and Flask routes/templates on top. The engine is untouched except for one extracted pure helper (the S17 weekend-off test, today copied three times in `app/service.py`).

**Tech Stack:** Python 3, Flask + Jinja, psycopg, Supabase Postgres (migrations in `supabase/migrations/`), pytest (`-m db` for database tests), black, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-16-monthly-view-design.md` (approved 2026-12-16). Read it with this plan.

## Global Constraints

- No engine rule, solver, or planning change (design "Non-goals"); `engine/` gains only `engine/weekend_off.py`.
- Month = calendar month, 1st to 31st; totals count only those days.
- **Hours** = sum of `ShiftState.paid_hours` (7-7 = 11, Am/Pm = 6). The SRN's 4-7 is 0 paid hours in the engine and the weekly sheet labels her `office`; the Month page does the same (`hours.office`), never a number.
- **Sun/PH hours** = hours **actually worked** on a Sunday or an effective public holiday (calendar + facility marks). Leave / D(r) on a premium day count **0** here (unlike `premium_credit_hours`).
- **Weekends off** = completed S17 blocks (Fri+Sat off in week k, Sun+Mon off in week k+1, consecutive stored weeks, off for any reason), counted in the month containing the block's **Sunday**.
- Cells use the register's codes (decision 030) via `web.display.cell_style`.
- Phone: name column sticky, day columns ≥ 34 px, totals in a separate table below the strip; wide screens and print put totals as the last three columns.
- Monthly view setting default **off**; nudge only when: setting off, department has ≥ 2 stored weeks, today is in the month's last 7 days, and not dismissed for this month.
- Every user-facing string goes through `web/i18n.py` with `en` and an `af` draft marked `# review`.
- UI work follows the global CLAUDE.md design rules: run `python3 ~/.claude/skills/ui-ux-pro-max/scripts/search.py "healthcare staff roster" --stack html-tailwind` before markup (say so if it returns no match), keep the existing tokens in `web/static/sheet.css`/`style.css`, and audit with the `web-design-guidelines` skill before calling the UI done.
- Formatting/lint/type gates: `venv/bin/black --check .`, `venv/bin/ruff check .`, `venv/bin/mypy engine/ app/ web/`.
- Database tests need the local stack (`supabase start`); run them with `venv/bin/pytest -m db …`.

## Review Focus

1. **A month whose 1st is a Sunday** — the weekend-off block ending on that Sunday+Monday starts in the previous month's last week, which is not a displayed week; it must still be counted in this month. → Task 3 `test_block_whose_sunday_is_the_first_is_counted`.
2. **A gap in the stored weeks** (week missing in mid-month, or the month only partly planned) — no block may span the gap; the missing week shows as "not planned yet"; totals say "so far". → Task 3 `test_gap_breaks_weekend_off_and_marks_incomplete`, Task 5 `test_month_page_partial_month_says_so_far`.
3. **A nurse who joins or leaves mid-month** — her row shows blanks in the weeks she is absent from, and totals count only her stored days. → Task 3 `test_nurse_absent_from_a_week_has_blank_cells`.
4. **A malformed or absurd month in the URL** (`2026-13`, `abc`, `0001-01`, `9999-12`) — a clean 404, never a 500 (the holiday-POST lesson from PR #124). → Task 5 `test_month_page_rejects_bad_month`.
5. **Another owner's department** — the Month page and both POST routes 404. → Task 5 `test_month_page_is_owner_scoped`, Task 6 `test_nudge_dismiss_is_owner_scoped`.

---

### Task 1: Store — facility columns, range loader, export

**Files:**
- Create: `supabase/migrations/20261217120000_facility_monthly_view.sql`
- Modify: `app/store.py` (`_SCHEMA` ~L78, `StoredFacility` ~L190, `load_facility`/`load_facility_by_name`/`_row_to_facility` ~L1129–1167, new setters next to `set_short_staffed` ~L908, new loader next to `load_recent_rosters_before` ~L1299, `EXPORT_FORMAT` L106 and `export_owner_data`)
- Test: `tests/test_store.py`

**Interfaces:**
- Produces:
  - `StoredFacility.monthly_view: bool = False`, `StoredFacility.monthly_nudge_dismissed: datetime.date | None = None`
  - `set_monthly_view(conn: Connection, facility_id: int, enabled: bool) -> None` — `KeyError` on unknown id (same pattern as `set_short_staffed`)
  - `set_monthly_nudge_dismissed(conn: Connection, facility_id: int, month: datetime.date) -> None` — stores `month.replace(day=1)`; `KeyError` on unknown id
  - `load_rosters_between(conn: Connection, department_id: int, first: datetime.date, last: datetime.date) -> list[StoredRoster]` — every stored week with `first <= week_start <= last`, **oldest first**, via `_build_stored_rosters`
  - `EXPORT_FORMAT = 6`; each exported facility gains `"monthly_view": bool`

- [ ] **Step 1: Write the migration**

```sql
-- Monthly view (design 2026-12-16, decision 043): a standing facility
-- setting, off by default, plus the month the register's nudge was last
-- dismissed (stored as that month's 1st). Facility RLS already covers both.
alter table public.facility
    add column monthly_view boolean not null default false,
    add column monthly_nudge_dismissed date;
```

Apply locally: `supabase db reset` (or `supabase migration up`).

- [ ] **Step 2: Write the failing tests** in `tests/test_store.py`

  - `test_monthly_view_defaults_off_and_toggles`: new facility → `load_facility(...).monthly_view is False`; `set_monthly_view(conn, id, True)` → `True`; `False` → `False`.
  - `test_set_monthly_view_unknown_facility_raises`: `pytest.raises(KeyError)` for id 999999.
  - `test_nudge_dismissal_is_stored_as_first_of_month`: `set_monthly_nudge_dismissed(conn, id, date(2026, 12, 27))` → `load_facility(...).monthly_nudge_dismissed == date(2026, 12, 1)`.
  - `test_load_rosters_between_is_inclusive_and_oldest_first`: save weeks 2026-05-31, 06-07, 06-14, 06-21; `load_rosters_between(conn, dept, date(2026,6,7), date(2026,6,14))` → `[w.week_start for w in result] == [date(2026,6,7), date(2026,6,14)]`.
  - `test_export_carries_monthly_view`: after `set_monthly_view(..., True)`, `export_owner_data(...)["format"] == 6` and the facility dict has `"monthly_view": True`.

- [ ] **Step 3: Run them to see them fail**

Run: `venv/bin/pytest -m db tests/test_store.py -k "monthly or nudge or rosters_between or export_carries" -v`
Expected: FAIL (`AttributeError` / missing functions).

- [ ] **Step 4: Implement** the columns in `_SCHEMA["facility"]`, the two dataclass fields, the extended `SELECT … short_staffed, monthly_view, monthly_nudge_dismissed` in both facility loaders and `_row_to_facility` (nullable date → `None`), the two setters, `load_rosters_between`, and the export field. Update `export_owner_data`'s docstring line: "6 adds each facility's `monthly_view` (decision 043)."

- [ ] **Step 5: Run the tests to see them pass**

Run: `venv/bin/pytest -m db tests/test_store.py tests/test_rls.py -v`
Expected: PASS (RLS suite still green — no new policy needed).

- [ ] **Step 6: Commit**

```bash
git add supabase/migrations/20261217120000_facility_monthly_view.sql app/store.py tests/test_store.py
git commit -m "feat(db): facility monthly-view setting and nudge dismissal (decision 043)"
```

---

### Task 2: One source for the S17 weekend-off test

**Files:**
- Create: `engine/weekend_off.py`
- Modify: `app/service.py` (the three inline Fri/Sat/Sun/Mon checks at ~L415, ~L477, ~L510; L348 is the tee-up half — leave it unless it reads as the same rule)
- Test: `tests/test_weekend_off.py`

**Interfaces:**
- Produces: `completes_weekend_off(earlier: Sequence[ShiftState], later: Sequence[ShiftState]) -> bool` — True iff `earlier[5]`, `earlier[6]`, `later[0]`, `later[1]` are all not `is_working`. The caller is responsible for checking the two weeks are consecutive (seven days apart). Docstring cites spec S17.

- [ ] **Step 1: Write the failing tests** in `tests/test_weekend_off.py`

  - `test_completes_weekend_off_true_for_any_off_reason`: earlier `[FULL]*5 + [REST, LEAVE]`, later `[REST_REQUESTED, REST] + [AM]*5` → `True`.
  - `test_completes_weekend_off_false_when_monday_worked`: earlier ends `[REST, REST]`, later `[REST, AM, …]` → `False`.

- [ ] **Step 2: Run to see them fail**

Run: `venv/bin/pytest tests/test_weekend_off.py -k completes_weekend_off -v`
Expected: FAIL (`ModuleNotFoundError: engine.weekend_off`).

- [ ] **Step 3: Implement** `engine/weekend_off.py` and replace the three inline checks in `app/service.py` with calls to it. No behaviour change.

- [ ] **Step 4: Run the S17 and service suites**

Run: `venv/bin/pytest tests/test_weekend_off.py tests/test_service.py -v` (the `db`-marked ones need the stack up)
Expected: PASS, no existing test changed.

- [ ] **Step 5: Commit**

```bash
git add engine/weekend_off.py app/service.py tests/test_weekend_off.py
git commit -m "refactor: one weekend-off test (S17) shared by history and the month view"
```

---

### Task 3: The month builder (`app/month.py`)

**Files:**
- Create: `app/month.py`
- Test: `tests/test_month.py` (no database — builds `StoredRoster` values directly)

**Interfaces:**
- Consumes: `store.StoredRoster`, `engine.weekend_off.completes_weekend_off`, `engine.ShiftState`, `engine.LeaveType`.
- Produces:

```python
@dataclass(frozen=True)
class MonthDay:
    day: datetime.date
    in_month: bool        # 1st..last of the month
    premium: bool         # Sunday or effective public holiday
    planned: bool         # its week is stored

@dataclass(frozen=True)
class MonthTotals:
    hours: int
    premium_hours: int    # worked only
    weekends_off: int
    office: bool          # SRN 4-7-only: show "office", not numbers

@dataclass(frozen=True)
class MonthRow:
    name: str
    states: list[ShiftState | None]       # one per MonthDay; None = not in that week / week unplanned
    kinds: list[LeaveType | None]         # leave kind per day, from StoredRoster.leave_kinds
    weekend_off: list[bool]               # day sits inside a completed Fri–Mon block
    totals: MonthTotals

@dataclass(frozen=True)
class MonthView:
    month: datetime.date                  # the 1st
    days: list[MonthDay]                  # whole Sun–Sat weeks touching the month
    week_starts: list[datetime.date]      # the Sundays, in order
    rows: list[MonthRow]
    complete: bool                        # every week_start is stored

def month_week_starts(month: datetime.date) -> list[datetime.date]: ...
def parse_month(text: str) -> datetime.date | None: ...   # "YYYY-MM" → 1st; None if malformed or year outside 2000..2100
def build_month_view(
    month: datetime.date,
    weeks: Sequence[store.StoredRoster],      # stored weeks from month_week_starts(month)[0] - 7 days to the last week_start, any order
    holidays: frozenset[datetime.date],       # effective holidays covering the displayed days
    names: Sequence[str],                     # row order: current team by rank band; names found only in the weeks are appended in first-seen order
) -> MonthView: ...
```

`month_week_starts`: the Sunday on or before the 1st, then every 7 days while ≤ the month's last day. The week *before* the first displayed week is passed in `weeks` only so a block ending on a displayed Sun+Mon can be detected; it is never displayed. Weekend-off blocks need both weeks stored and exactly 7 days apart.

- [ ] **Step 1: Write the failing tests** in `tests/test_month.py` (helper `_week(start, {name: [states…]})` builds a `StoredRoster` with empty hours/streaks/ids)

  - `test_month_week_starts_covers_whole_weeks`: `month_week_starts(date(2027,1,1)) == [date(2026,12,27), date(2027,1,3), date(2027,1,10), date(2027,1,17), date(2027,1,24), date(2027,1,31)]`.
  - `test_parse_month`: `"2027-01"` → `date(2027,1,1)`; `"2026-13"`, `"abc"`, `"0001-01"`, `"9999-12"`, `""` → `None`.
  - `test_totals_count_only_days_in_the_month`: January 2027, one nurse working `FULL` every day of week 2026-12-27 → her `hours` counts only Fri 1 + Sat 2 = 22; Dec days are `in_month=False`.
  - `test_premium_hours_are_worked_only`: Sunday `AM` (6) + a holiday weekday `FULL` (11) + a Sunday on `LEAVE` + a Sunday on `REST_REQUESTED` → `premium_hours == 17`.
  - `test_block_whose_sunday_is_the_first_is_counted`: August 2027 (1 Aug is a Sunday); previous week 2027-07-25 ends Fri+Sat off, week 2027-08-01 starts Sun+Mon off → `weekends_off == 1`, and the Sun/Mon cells have `weekend_off` True. The July week is not in `view.days`.
  - `test_block_is_counted_in_the_month_of_its_sunday`: block Fri 29 + Sat 30 Jan 2027 → Sun 31 Jan + Mon 1 Feb: January `weekends_off == 1`, February `weekends_off == 0` (but February still shades Mon 1 — check `weekend_off` on that day).
  - `test_gap_breaks_weekend_off_and_marks_incomplete`: weeks 1 and 3 of a month stored, week 2 missing → `complete is False`, week-2 days have `planned=False` and all `states` `None`, and no block is counted across the gap.
  - `test_nurse_absent_from_a_week_has_blank_cells`: nurse only in week 2 → her week-1 states are `None`; totals count only week 2.
  - `test_office_srn_shows_office`: SRN with `FOUR_SEVEN` Mon–Fri, `REST` weekends → `totals.office is True`.
  - `test_month_hours_match_the_weekly_sheet`: for a month made only of whole weeks inside it (Feb 2026: 1 Feb is a Sunday, 28 Feb a Saturday), each nurse's `hours` equals the sum of `sum(s.paid_hours for s in week.grid[name])` over the four weeks.

- [ ] **Step 2: Run to see them fail**

Run: `venv/bin/pytest tests/test_month.py -v`
Expected: FAIL (`ModuleNotFoundError: app.month`).

- [ ] **Step 3: Implement `app/month.py`** with the signatures above. Pure functions, no I/O.

- [ ] **Step 4: Run to see them pass**

Run: `venv/bin/pytest tests/test_month.py -v && venv/bin/mypy app/month.py`
Expected: PASS, mypy clean.

- [ ] **Step 5: Commit**

```bash
git add app/month.py tests/test_month.py
git commit -m "feat: build a calendar month from stored weeks with month totals"
```

---

### Task 4: The Settings card and toggle route

**Files:**
- Modify: `web/views.py` (`settings` ~L1822 passes `monthly_view=fac.parent.monthly_view`; new route beside `settings_short_staffed`), `web/templates/settings.html` (new card after the short-staffed card, same form pattern), `web/i18n.py`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `store.set_monthly_view` (Task 1).
- Produces: route `POST /d/<int:department_id>/settings/monthly-view`, endpoint `pages.settings_monthly_view`; form field `enabled` (`"1"`/`"0"`); redirects to `pages.settings`. (Task 5 adds the optional `next=month` redirect once the Month page exists.) Audit events `facility.monthly_view_on` / `facility.monthly_view_off`. i18n keys `monthly_view.title`, `monthly_view.explain`, `monthly_view.state_on`, `monthly_view.turn_on`, `monthly_view.turn_off`, `flash.monthly_view_on`, `flash.monthly_view_off`.

Copy (EN): title "Monthly view"; explain "See the whole month as one roster — each nurse's hours, Sunday and holiday duty, and weekends off, added up for the month. Weeks are still planned one at a time."; state_on "Monthly view is on."

- [ ] **Step 1: Write the failing tests**

  - `test_settings_shows_monthly_view_card`: GET settings contains the EN title and a form posting to `/settings/monthly-view`.
  - `test_monthly_view_toggle_on_and_off`: POST `enabled=1` → 302 to settings and `load_facility(...).monthly_view is True`; POST `enabled=0` → `False`.
  - `test_monthly_view_toggle_is_owner_scoped`: POST to `someone_elses_ward(...)` → 404.

- [ ] **Step 2: Run to see them fail**

Run: `venv/bin/pytest -m db tests/test_web.py -k monthly_view -v`
Expected: FAIL (404 / missing text).

- [ ] **Step 3: Implement** the route, template card, and i18n keys (EN + `af` draft `# review`).

- [ ] **Step 4: Run to see them pass**

Run: `venv/bin/pytest -m db tests/test_web.py -k monthly_view -v && venv/bin/pytest tests/test_i18n.py -v`
Expected: PASS (i18n test proves every key has `en` and `af`).

- [ ] **Step 5: Commit**

```bash
git add web/views.py web/templates/settings.html web/i18n.py tests/test_web.py
git commit -m "feat(web): monthly view setting on the facility's Settings page"
```

---

### Task 5: The Month page and its print

**Files:**
- Create: `web/templates/month.html`, `web/static/month.css` (content-versioned like the other assets, decision 011)
- Modify: `web/views.py` (new routes; link context), `web/templates/_unit_header.html` or the register's header block in `sheet.html` (a "Month" link when `fac.parent.monthly_view`), `web/templates/weeks.html` (same link), `web/i18n.py`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `store.load_rosters_between`, `store.load_holiday_marks`, `app.holidays.effective_holidays`, `app.month.{parse_month, month_week_starts, build_month_view}`, `web.display.cell_style`, `group_by_rank` (as `_sheet_bands` uses it for current-team order).
- Produces: `GET /d/<int:department_id>/month` and `GET /d/<int:department_id>/month/<month>` → endpoint `pages.month` (with/without `month`). No `month` → the month of the newest stored week; no stored weeks → the empty state for the month of `_today()`. i18n keys `month.title` ("{month} {year}"), `month.empty` ("No weeks planned in {month} yet."), `month.not_planned` ("not planned yet"), `month.so_far` ("so far"), `month.col.hours` ("Hrs"), `month.col.premium` ("Sun/PH"), `month.col.weekends` ("W/E off"), `month.totals` ("Month totals"), `month.prev`, `month.next`, `month.link` ("Month").

Behaviour:
- Load weeks `load_rosters_between(conn, dept, starts[0] - 7 days, starts[-1])`; holidays `effective_holidays(starts[0] - 7 days, starts[-1] + 6 days, marks)`; names = current team in rank-band order.
- Strip: name column sticky; a band header per week linking to that week on the register (`pages.sheet` with `week=`); out-of-month days greyed with a month label; premium days use the register's PH/Sunday marking; weekend-off cells shaded; unplanned weeks one greyed band with `month.not_planned`.
- Totals: wide screens and print → last three columns; ≤ 600 px → hidden there and shown as the `month.totals` table below. Header totals label adds `month.so_far` when `not view.complete`. SRN shows `hours.office`.
- Print (`@media print`, `@page { size: A4 landscape }`): header with facility, ward, month; the strip with totals columns; a code legend; each stored week's durable warnings as the weekly print shows them (re-derived the same way the register does for a stored week — reuse the existing `_week_warnings` path, do not re-implement). Measure 6 weeks (42 columns) in print preview; if not legible, break before the 4th week band with names repeated.
- Reachable with the setting off (no link shown); always owner-scoped through `_resolve_department_or_404`.
- `settings_monthly_view` (Task 4) gains an optional form field `next`: `"month"` → redirect to `pages.month`; anything else → `pages.settings` as before. The nudge's Turn on (Task 6) uses it.

- [ ] **Step 1: Run the design search** — `python3 ~/.claude/skills/ui-ux-pro-max/scripts/search.py "healthcare staff roster schedule grid" --stack html-tailwind`; note the matched guidance (or that nothing matched) in the task report.

- [ ] **Step 2: Write the failing tests**

  - `test_month_page_joins_weeks`: store weeks 2026-05-31, 06-07, 06-14, 06-21, 06-28 (via `_save_extra_week`); GET `/month/2026-06` → 200, contains each week band's link, contains "Jun"/"June" title, no `month.so_far` text.
  - `test_month_page_partial_month_says_so_far`: only 2026-05-31 and 06-07 stored → contains the EN "so far" and "not planned yet".
  - `test_month_page_default_is_newest_weeks_month`: GET `/month` with newest week 2026-06-14 → shows June.
  - `test_month_page_empty_month`: GET `/month/2027-03` → 200 with "No weeks planned in" text.
  - `test_month_page_rejects_bad_month`: `/month/2026-13`, `/month/abc`, `/month/0001-01`, `/month/9999-12` → 404 each.
  - `test_month_page_is_owner_scoped`: `someone_elses_ward` month → 404.
  - `test_month_link_shown_only_when_on`: register page lacks the Month link with the setting off; has it after `set_monthly_view(..., True)`.
  - `test_turn_on_with_next_month_lands_on_month_page`: POST `enabled=1&next=month` to `/settings/monthly-view` → `Location` ends with the department's `/month` path; `next=elsewhere` → settings.
  - `test_month_page_totals_worked_hours`: grid where RN1 works `FULL` on Sun 2026-06-07 and `LEAVE` on Sun 2026-06-14 → RN1's Sun/PH cell reads `11`.

- [ ] **Step 3: Run to see them fail**

Run: `venv/bin/pytest -m db tests/test_web.py -k month_ -v`
Expected: FAIL (404).

- [ ] **Step 4: Implement** routes, template, CSS, links, i18n.

- [ ] **Step 5: Run to see them pass**

Run: `venv/bin/pytest -m db tests/test_web.py -k "month_ or monthly_view" -v && venv/bin/pytest tests/test_i18n.py tests/test_assets.py -v`
Expected: PASS.

- [ ] **Step 6: Phone and print check** — with the dev server on port 5055 and a seeded month, take 360 px screenshots of the Month page (strip scrolled to start and to end, the totals table) and the print preview, using the phone walk-through harness. Fix any clipped names, columns under 34 px, or an unreadable print before committing.

- [ ] **Step 7: Commit**

```bash
git add web/views.py web/templates/month.html web/static/month.css web/templates/sheet.html web/templates/weeks.html web/templates/_unit_header.html web/i18n.py tests/test_web.py
git commit -m "feat(web): the Month page — one joined roster with month totals and A4 print"
```

---

### Task 6: The nudge on the register

**Files:**
- Modify: `web/views.py` (`_sheet_context` gains `show_monthly_nudge: bool`; new dismiss route), `web/templates/sheet.html` (the card), `web/i18n.py`
- Test: `tests/test_sheet.py`

**Interfaces:**
- Consumes: `store.set_monthly_nudge_dismissed`, `store.set_monthly_view` (via Task 4's route with `next=month`), `views._today`.
- Produces: `_show_monthly_nudge(facility: store.StoredFacility, stored_weeks: int, today: datetime.date) -> bool` — True iff `not facility.monthly_view` and `stored_weeks >= 2` and `(today + 7 days).month != today.month` and (`facility.monthly_nudge_dismissed is None` or `< today.replace(day=1)`). Route `POST /d/<int:department_id>/monthly-nudge/dismiss` → endpoint `pages.monthly_nudge_dismiss`, stores `_today()`'s month, redirects to the register. i18n keys `monthly.nudge` (EN: "See the whole month as one roster — each nurse's hours, Sunday and holiday duty, and weekends off, added up for the month."), `monthly.turn_on` ("Turn on"), `monthly.not_now` ("Not now").

The card's **Turn on** posts `enabled=1&next=month` to `pages.settings_monthly_view`; **Not now** posts to the dismiss route. Both carry the CSRF token. "Today" is `_today()` (server date); see the design-doc note.

- [ ] **Step 1: Write the failing tests** (pin `views._today` as the file already does)

  - `test_show_monthly_nudge_rules` (pure, parametrised): Dec 25 2026 with 2 weeks, off, never dismissed → True; Dec 24 → False (8 days left); 1 stored week → False; setting on → False; dismissed `date(2026,12,1)` on Dec 27 → False; dismissed `date(2026,11,1)` on Dec 27 → True.
  - `test_register_shows_nudge_in_last_week`: two stored weeks, today pinned to 2026-06-25 → the register contains the nudge text and both buttons.
  - `test_not_now_hides_until_next_month`: POST dismiss → 302; GET register on 2026-06-26 → no nudge; with today 2026-07-25 → nudge back.
  - `test_nudge_dismiss_is_owner_scoped`: dismiss on `someone_elses_ward` → 404.

- [ ] **Step 2: Run to see them fail**

Run: `venv/bin/pytest -m db tests/test_sheet.py -k nudge -v`
Expected: FAIL.

- [ ] **Step 3: Implement** the helper, context flag, card, route, i18n.

- [ ] **Step 4: Run to see them pass**

Run: `venv/bin/pytest -m db tests/test_sheet.py -k nudge -v && venv/bin/pytest tests/test_i18n.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/views.py web/templates/sheet.html web/i18n.py tests/test_sheet.py
git commit -m "feat(web): a monthly nudge on the register, once a month until answered"
```

---

### Task 7: Records, audit, full verification

**Files:**
- Create: `docs/decisions/043-the-monthly-view-is-a-view-not-a-solve.md`
- Modify: `docs/build-plan.md` (nothing to add if done; note the deferred "plan the month in one tap" follow-up under "Waiting on a ruling"), `docs/superpowers/specs/2026-12-16-monthly-view-design.md` (only if the build changed a call)

- [ ] **Step 1: Write decision 043** in the project format (Date · Owner: Primus for monthly-as-option, nudge, joined strip, calendar month, worked-only Sun/PH, approach 1; Claude for facility-level switch, server-side dismissal, Sunday-month counting, totals-below on phone · Context · Decision · Why in Primus's words: users want to see "when they have weekend offs and how much they are claiming that month" · Rejected: one-tap month in the browser; background month solve; monthly mode replacing weekly).

- [ ] **Step 2: Web-design audit** — run the `web-design-guidelines` skill on `web/templates/month.html`, `web/static/month.css`, the settings card and the nudge card; fix what it flags.

- [ ] **Step 3: Gates**

Run: `venv/bin/black --check . && venv/bin/ruff check . && venv/bin/mypy engine/ app/ web/`
Expected: all clean.

- [ ] **Step 4: Full suite** (slow — run in the background, one run)

Run: `venv/bin/pytest -q`
Expected: all pass; report the counts.

- [ ] **Step 5: Commit, then open the PR** (Primus merges; the production migration is pushed from this branch **before** merge, per the runbook's Deploy step 2)

```bash
git add docs/
git commit -m "docs: decision 043 — the monthly view is a view, not a solve"
```
