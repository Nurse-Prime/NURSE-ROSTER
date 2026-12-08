# The last-off question gets its own page — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move "When was she last off?" off the register onto its own compulsory page, store the date she was last off (not a bare count), and work the 0–6 count out when a roster is made.

**Architecture:** A pure `app/last_off.py` owns the one formula (date → count) and the "is this answer current" test. The store gains two nullable columns and reads/writes them; the service turns stored answers into the engine's unchanged 0–6 carry-over for the week being planned. The web layer gets a `GET/POST /d/<id>/last-off` page, and the register redirects to it while any never-rostered nurse lacks a current answer. Both directions share one "who is asked" function, so they cannot loop.

**Tech Stack:** Python 3.14, Flask + Jinja, psycopg 3 on Supabase Postgres, plain JS (progressive enhancement), pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-last-off-own-page-design.md` (approved 2026-12-03). Read it first; this plan cites it as "spec §N".

## Global Constraints

- The engine does not change. It still receives a 0–6 `carry_over` per nurse (spec §2 non-goals).
- The cap is `STATUTORY_LIMITS.max_consecutive_days` (`engine/config.py`). Never write a literal 6.
- "Asked" = never rostered **and** no current answer (spec §6). Exactly one function computes it, used by both redirects (spec §5.1).
- An answer is current when `last_off_as_of == S`, where S is the Saturday before the week being planned (spec §6).
- Derived count = `min(cap, (S − last_off).days)`, or the cap for "Longer ago", or the cap when the answer is about a **later** Saturday than S (`as_of > S`: it says nothing about the run up to S). It is never below 0 (spec §6).
- Stale or forged answers may only ever **raise** a count, never lower it (spec §6 "safe upper bound").
- Nurses who appear in a stored week are never shown and their posts are discarded (decision 008, unchanged).
- Both new columns are nullable; `carry_over_streak` stays and the new code keeps writing the derived count into it (spec §6 deploy-safe).
- Every new user-facing string exists in EN and AF; AF lines are marked `# review` (spec §7).
- Taps ≥ `--tap-min` (44px), ≥ 8px apart; spacing uses `--space-4` and `--space-6` (spec §5.2).
- No new dependencies. Time in tests is controlled by monkeypatching `web.views._today`.
- black, ruff and mypy clean; no dead code (remove what the change makes unused).

## Review Focus

1. **A stale tab across a week boundary** posts chip dates rendered for an older Saturday. Expected: a date inside `[S−6, S]` of the server's current S is stored, giving a count ≥ the truth. A date outside it is ignored, and she is asked again. *(Test in Task 4.)*
2. **A nurse renamed or removed between GET and POST** of the last-off page. Expected: her answer is ignored and nobody else's row changes. The page or register still loads. *(Test in Task 4.)*
3. **Phone Back from the register to the last-off page after everyone is answered.** Expected: the last-off page redirects to the register; no loop, no dead end. *(Test in Task 4.)*
4. **JS off.** Expected: every card is stacked, "Save and continue" is visible, and one POST saves them all. *(Test in Task 4: the button is not rendered `hidden` server-side.)*
5. **A ward planned ahead** (stored weeks reach into the future), so S is after today. Expected: no crash, chips dated from S, answers current against S. *(Test in Task 3.)*

---

### Task 0: Prerequisites (no code)

- [ ] **Step 1:** Make the local Supabase CLI run. The Homebrew 2.105.0 binary was killed at launch on 2026-12-01 (invalid code signature). Use the CI version (decision 033): `npx --yes supabase@2.122.0 --version` (needs Node 20+), or reinstall via Homebrew. Expected: a version line, no "Killed".
- [ ] **Step 2:** Start the stack and run the baseline: `npx --yes supabase@2.122.0 start -x studio,imgproxy,realtime,storage-api,vector,edge-runtime`, then `./venv/bin/pytest -m db tests/test_sheet.py tests/test_store.py -q`. Expected: all pass. Record the count.
- [ ] **Step 3:** Branch `feat/last-off-own-page` already carries the approved spec. If PR #108 (CI pins) has merged, `git merge main` first so this PR's CI can run.

---

### Task 1: The formula, in one place

**Files:**
- Create: `app/last_off.py`
- Test: `tests/test_last_off.py` (pure, no DB)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class LastOff: as_of: datetime.date; day: datetime.date | None` (`as_of` is the seam Saturday the question was about; `day` is None for "Longer ago").
  - `def streak_on(answer: LastOff, seam: datetime.date) -> int`
  - `def is_current(answer: LastOff | None, seam: datetime.date) -> bool`
  - `def seam_before(week_start: datetime.date) -> datetime.date`, the Saturday before a Sunday `week_start`.

- [ ] **Step 1: Write the failing tests**

```python
SAT_5 = date(2026, 12, 5)

def test_a_date_counts_days_up_to_the_seam():
    assert streak_on(LastOff(SAT_5, date(2026, 12, 2)), SAT_5) == 3   # Wed → 3

def test_saturday_and_new_here_are_zero():
    assert streak_on(LastOff(SAT_5, SAT_5), SAT_5) == 0

def test_longer_ago_is_the_legal_cap():
    assert streak_on(LastOff(SAT_5, None), SAT_5) == STATUTORY_LIMITS.max_consecutive_days

def test_a_stale_answer_only_ever_counts_higher():
    # Answered for Sat 5 Dec, read for Sat 12 Dec: Wed 2 Dec is 10 days back → capped.
    assert streak_on(LastOff(SAT_5, date(2026, 12, 2)), date(2026, 12, 12)) == 6

def test_an_answer_about_a_later_saturday_counts_as_the_cap():
    # Planned week moved back (a week deleted): Sat 5 Dec says nothing about Sat 28 Nov.
    assert streak_on(LastOff(SAT_5, SAT_5), date(2026, 11, 28)) == STATUTORY_LIMITS.max_consecutive_days

def test_current_only_for_the_same_seam():
    assert is_current(LastOff(SAT_5, None), SAT_5)
    assert not is_current(LastOff(SAT_5, None), date(2026, 12, 12))
    assert not is_current(None, SAT_5)

def test_seam_before_is_the_saturday_before_the_week():
    assert seam_before(date(2026, 12, 6)) == SAT_5
```

- [ ] **Step 2:** `./venv/bin/pytest tests/test_last_off.py -q`. Expected: FAIL (module not found).
- [ ] **Step 3:** Implement `app/last_off.py`. The module docstring cites spec §6; the cap is imported from `engine.config` / `engine` (whichever `web/views.py` already uses for `STATUTORY_LIMITS`).
- [ ] **Step 4:** Run again. Expected: PASS. Then `./venv/bin/black --check app tests && ./venv/bin/ruff check app tests && ./venv/bin/mypy app`.
- [ ] **Step 5:** `git commit -m "feat(app): the last-off answer and the one count formula (spec §6)"`

---

### Task 2: Store the fact

**Files:**
- Create: `supabase/migrations/20261203120000_nurse_last_off.sql`
- Modify: `app/store.py` (`_SCHEMA` at :77, near `load_carry_over_streaks` at :773, `export_owner_data` near :1185, `EXPORT_FORMAT`)
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: `LastOff`, `streak_on` (Task 1).
- Produces:
  - `def load_last_off(conn: Connection, department_id: int) -> dict[str, LastOff]`: active nurses whose `last_off_as_of` is not null, by name. Raises `KeyError` for an unknown department (same `_require_department` guard).
  - `def set_last_off(conn: Connection, department_id: int, answers: dict[str, LastOff]) -> None`: one transaction. Writes `last_off_as_of`, `last_off` **and** `carry_over_streak = streak_on(answer, answer.as_of)` (rollback safety). Names not on the team are ignored.

- [ ] **Step 1: Migration.** Add two nullable `date` columns to `public.nurse`, `last_off_as_of` and `last_off`, plus a check constraint `nurse_last_off_in_range`: `last_off is null or (last_off_as_of is not null and last_off between last_off_as_of - 6 and last_off_as_of)`. Header comment: the purpose plus "nullable, no default: no row rewrite; old code never reads them (spec §6)". No grant change: grants are table-level (`20260609110900_initial_schema.sql:78`).
- [ ] **Step 2: Write the failing tests** in `tests/test_store.py`:
  - `test_last_off_is_empty_until_answered`: a fresh team, so `load_last_off(...) == {}`.
  - `test_last_off_round_trips_each_answer_kind`: store a date, Saturday and `None` (Longer ago); read back equal `LastOff` values.
  - `test_set_last_off_also_writes_the_derived_streak`: Wed 2 Dec as of Sat 5 Dec, so `load_carry_over_streaks(...)[name] == 3`; Longer ago gives `6`.
  - `test_last_off_unknown_department_raises`: `pytest.raises(KeyError)` for both functions.
  - `test_last_off_out_of_range_is_refused_by_the_database`: a raw `UPDATE` setting `last_off = as_of + 1` raises `psycopg.errors.CheckViolation`.
  - `test_export_carries_last_off_answers`: extend the existing export round-trip. Each nurse entry in the department's export gains `"last_off_as_of"` / `"last_off"` (ISO strings or `None`), and `EXPORT_FORMAT == 3`.
- [ ] **Step 3:** Apply the migration locally with `npx --yes supabase@2.122.0 migration up --local` (never `db reset`: it wipes the local `app_user` password fix the tests log in with), then run the new tests. Expected: FAIL (functions missing).
- [ ] **Step 4:** Implement. Add both columns to `_SCHEMA["nurse"]`. Bump `EXPORT_FORMAT` to 3 and add the two fields where the export builds each nurse dict (keep `carry_over_streaks` as is).
- [ ] **Step 5:** `./venv/bin/pytest -m db tests/test_store.py -q`. Expected: PASS, including the old `test_carry_over_streaks_*`.
- [ ] **Step 6:** `git commit -m "feat(store): save the day she was last off and the Saturday it was asked for"`

---

### Task 3: The service reads the fact

**Files:**
- Modify: `app/service.py` (`generate_week` :117, `week_history_for` :195)
- Test: `tests/test_service.py`

**Interfaces:**
- Consumes: `store.load_last_off`, `store.load_carry_over_streaks`, `last_off.streak_on`, `last_off.seam_before`.
- Produces: `def entered_streaks(conn: store.Connection, department_id: int, week_start: datetime.date) -> dict[str, int]`. For a nurse with a stored answer, `streak_on(answer, seam_before(week_start))`. Otherwise her legacy `carry_over_streak` (old rows: never more permissive than today's behaviour). Both `generate_week` and `week_history_for` pass this to `derive_week_history` as `entered_streaks`, so generation and view-time warnings cannot disagree. `derive_week_history` itself is unchanged.

- [ ] **Step 1: Write the failing tests:**
  - `test_entered_streak_is_derived_for_the_planned_week`: answer Wed 2 Dec as of Sat 5 Dec, so `entered_streaks(conn, d, date(2026,12,6))[name] == 3`.
  - `test_time_moves_on_and_the_count_only_rises` (spec §8): the same answer read for week 13 Dec gives `6`, never less than 3.
  - `test_a_legacy_streak_still_reaches_the_engine`: `store.set_carry_over_streaks(..., {name: 4})` with no last-off answer, so the value is `4`.
  - `test_a_ward_planned_ahead_derives_from_its_own_seam` (Review Focus 5): answer as of a Saturday months ahead, read for the week after it, gives the formula's value with no error.
  - `test_view_time_history_matches_generation`: after `generate_week` on a cold ward with an answer, `week_history_for(conn, dept, week).carry_over` equals the carry-over the fake solver received (reuse the test file's existing fake-solve capture pattern).
- [ ] **Step 2:** `./venv/bin/pytest -m db tests/test_service.py -k "entered or time_moves or legacy or planned_ahead or view_time_history" -q`. Expected: FAIL.
- [ ] **Step 3:** Implement `entered_streaks` and swap it in at both call sites.
- [ ] **Step 4:** `./venv/bin/pytest -m db tests/test_service.py -q`. Expected: all PASS. The existing cold-start and joiner tests seed via `set_carry_over_streaks` and keep passing through the legacy path.
- [ ] **Step 5:** `git commit -m "feat(service): work the carry-over out from the stored last-off date"`

---

### Task 4: The last-off page and the register's redirect

**Files:**
- Create: `web/templates/last_off.html`
- Modify: `web/templates/_carry_cards.html`, `web/templates/sheet.html` (:64–75 cards and change link; the header and team-entry for headings), `web/views.py` (see below)
- Test: `tests/test_sheet.py` (move and rewrite the carry tests), `tests/test_web.py` (:1688–1730 helper tests)

**Interfaces:**
- Consumes: `store.load_last_off`, `store.set_last_off`, `store.names_ever_rostered`, `LastOff`, `is_current`, `seam_before`.
- Produces, in `web/views.py`:
  - `def _today() -> datetime.date`: the only `date.today()` in the module (replace the calls at :751 and :1814; leave the footer's `current_year` alone). Tests monkeypatch it.
  - `def _planned_seam(conn: store.Connection, facility_id: int) -> datetime.date`, which is `seam_before(_default_week(conn, facility_id))`. Replaces `_seam_saturday`.
  - `def _asked_nurses(fac: ResolvedUnit, answers: dict[str, LastOff], rostered: set[str], seam: datetime.date) -> list[Nurse]`: never rostered and not `is_current`. The **only** definition of "asked". Replaces `_nurses_without_history`.
  - `def _last_off_from_form(fac: ResolvedUnit, form: Mapping[str, str], seam: datetime.date) -> dict[str, LastOff]`. Field `last_off:<name>`: value `"longer"` gives `LastOff(seam, None)`. An ISO date `d` with `seam−6 ≤ d ≤ seam` gives `LastOff(seam, d)`. Anything else is dropped. The server's own `seam` is always the `as_of`; nothing posted sets it.
  - `def _last_off_chips(seam: datetime.date, current: LastOff | None, lang: str) -> list[dict[str, object]]`: "Longer ago" (value `"longer"`, selected when `current.day is None`), then Sun…Sat of the seam week (value ISO date, selected when equal to `current.day`).
  - Route `@bp.route("/d/<int:department_id>/last-off", methods=["GET", "POST"])`, endpoint `pages.last_off`.
  - Remove: `_parse_carry_streak`, `_MAX_CARRY_STREAK`, `_streaks_from_last_off_form`, `_seam_saturday`, `_nurses_without_history`, and the register's `show_carry` / `carry_cards_list` context keys.

**Behaviour (spec §5):**
- **Register GET** (`sheet()`): when `state == "team"` and `_asked_nurses(...)` is non-empty, redirect to `pages.last_off`. Stored weeks and the empty state never redirect. The POST paths are unchanged.
- **Last-off GET:** `?change=1` shows every never-rostered nurse (current answers pre-ticked) and hides the step label. Otherwise it shows `_asked_nurses`. If the list is empty, redirect to the register (no loop). The step label "Step 2 of 3 · Last days off" plus "Before your first roster" shows only when the ward has no stored week and it isn't change mode. The header holds the title, the unit name, and "Up to Saturday {date}" for the seam. It does **not** reuse the register's form-fields header (spec §5.2). It carries the register's Team / Edit team / Saved weeks / Settings links.
- **Last-off POST:** store `_last_off_from_form(...)` minus rostered names. Then: change mode (hidden `change=1`) goes to the register. Otherwise, if anyone is still asked, redirect to the last-off page (it now shows only them). If nobody is, flash "Saved. Now mark next week's days off and leave." and go to the register.
- **Old POST `/d/<id>/sheet/carry-over`:** writes nothing and redirects to `pages.last_off` (an open tab from before the deploy lands somewhere useful).
- **Register headings (spec §5.4):** state `team` gets a heading "Next week · {Sun d – Sat d Mon} — tap a day if someone must be off.", preceded by "Step 3 of 3 · Next week" when the ward has no stored week. State `empty` with no stored week gets "Step 1 of 3 · Your team". The "Change the answers" link now points at `pages.last_off` with `change=1`.
- **Warning:** `carry_warning` is `_assumed_fresh_warning(asked)` in state `team` only. It is never shown on a stored week.
- **Cards (`_carry_cards.html`):** the macro takes the form `action`, a `change` flag and the seam. After the date chips comes a full-width radio in the same group, "New here, or on leave", whose value is the seam's ISO date, never pre-checked. Then a quiet `<button type="button" class="quiet-link carry-back" data-back hidden>‹ Back</button>`. The skip button goes. After the cards: `<button type="submit" class="btn btn-primary carry-save">Save and continue</button>`, **not** rendered `hidden` (JS hides it, Task 5).

- [ ] **Step 1: Write the failing tests** in `tests/test_sheet.py`. Rewrite the existing carry tests (:128, :140, :164, :210, :742, :790, :875, :915, :1075, :1097) against the new route and date values. Add:
  - `test_register_sends_her_to_the_last_off_page_while_someone_is_asked`: GET `/sheet` gives 302 to `/last-off`.
  - `test_a_stored_week_never_redirects`: seeded `db` fixture plus a new nurse; GET the stored week's `?week=`, expect 200 and no redirect.
  - `test_the_last_off_page_sends_her_back_when_nobody_is_asked` (Review Focus 3): 302 to `/sheet`.
  - `test_saturday_and_new_here_each_count_as_answered`: post the seam ISO date, so no redirect back and no "Not answered yet" line.
  - `test_longer_ago_is_stored_and_pre_ticked_in_change_mode`.
  - `test_a_partial_post_keeps_what_was_answered_and_asks_the_rest`.
  - `test_a_mid_run_joiner_is_asked_alone_without_a_step_label`.
  - `test_time_moves_on_and_she_is_asked_again` (spec §8): monkeypatch `_today` to Tue 1 Dec 2026, answer, then to Mon 7 Dec; GET `/sheet` gives 302 to `/last-off`, which lists her.
  - `test_a_stale_tab_date_outside_the_week_is_ignored` (Review Focus 1): post a date 8 days before the seam, so nothing is stored and she is still asked.
  - `test_an_answer_for_a_renamed_nurse_writes_nothing` (Review Focus 2).
  - `test_save_and_continue_is_visible_without_js` (Review Focus 4): the button is in the HTML without a `hidden` attribute.
  - `test_the_old_carry_over_post_redirects_and_writes_nothing`.
  - `test_last_off_header_names_only_the_saturday` (spec §5.2): the body contains "Up to Saturday" and not "Week ending".
  - In `tests/test_web.py`, replace the `_parse_carry_streak` / `_seam_saturday` / chip tests with `_last_off_chips` and `_last_off_from_form` unit tests (date values, "longer", out-of-range dropped).
- [ ] **Step 2:** `./venv/bin/pytest -m db tests/test_sheet.py tests/test_web.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement views, templates and the i18n keys these templates need (the full key list is in Task 5; add them here so templates render).
- [ ] **Step 4:** Same command. Expected: all PASS. Then `./venv/bin/pytest -m db -q` (app suite, minutes) for anything else that rendered the old cards.
- [ ] **Step 5:** `git commit -m "feat(web): the last-off question gets its own compulsory page (spec §5)"`

---

### Task 5: Copy, spacing and the card-stack script

**Files:**
- Modify: `web/i18n.py`, `web/static/sheet.css` (:293–330 card rules), `web/static/sheet.js` (:9–53, the card stack moves out)
- Create: `web/static/last_off.js`
- Test: `tests/test_i18n.py` (:202), `tests/test_assets.py` if it enumerates static files

**i18n keys** (EN shown; AF `# review`): `carry.new_or_leave` "New here, or on leave"; `carry.back_link` "‹ Back"; `carry.save` "Save and continue"; `step.team` "Step 1 of 3 · Your team"; `step.last_off` "Step 2 of 3 · Last days off"; `step.next_week` "Step 3 of 3 · Next week"; `last_off.title` "Last days off"; `last_off.before_first` "Before your first roster"; `last_off.up_to` "Up to Saturday {date}"; `sheet.planning_heading` "Next week · {range} — tap a day if someone must be off."; `flash.last_off_saved` "Saved. Now mark next week's days off and leave." Delete `carry.skip_her` and `carry.back`. Delete `action.done` only if nothing else uses it (`grep -rn "action.done" web`).

- [ ] **Step 1:** Update `test_carry_over_picker_copy_exists_in_both_languages` to the new key list and assert the two removed keys are gone. Run it; expected FAIL until the catalog matches.
- [ ] **Step 2:** Finish the catalog. Move the card-stack block from `sheet.js` into `last_off.js`, loaded only by `last_off.html`. Changes in the move:
  - no skip handler;
  - Back steps to the previous card;
  - `.carry-save` is hidden on load and shown and focused once every card's radio group has a checked input, which applies to one card too and to change mode with everything pre-ticked;
  - the `cards.length < 2` early return now only skips the stepping, not the Save logic.
- [ ] **Step 3:** CSS in `sheet.css`: `.lastoff-new` full width with `margin-top: var(--space-4)`; `.carry-back` `margin-top: var(--space-4)`, `min-height: var(--tap-min)`; `.carry-save` `margin-top: var(--space-6)`, full width. Remove the now-unused `.carry-skip` / `.carry-actions` rules.
- [ ] **Step 4:** `./venv/bin/pytest tests/test_i18n.py tests/test_assets.py -q` and the lint trio. Expected: PASS.
- [ ] **Step 5:** `git commit -m "feat(web): last-off page copy, spacing and one-nurse-at-a-time script"`

---

### Task 6: Records and docs

**Files:** `docs/decisions/034-the-last-off-question-has-its-own-page.md`, `docs/decisions/035-new-here-or-on-leave-starts-fresh.md`, `docs/nurse-roster-engine-v1-spec_2.md` §10, `DEVELOPER.md` (route table near :296).

- [ ] **Step 1:** Decision 034. Owner Primus; amends 005 and reverses its #7. His why is quoted from spec §1 and §4.5. Rejected: approaches B and C (spec §3).
- [ ] **Step 2:** Decision 035. Owner Primus for the rule ("I don't know" means start fresh, his words in spec §4.2). Owner Claude for the label and for storing it as an answer, each under its owner. Also record Claude's own mechanism choice: posted values are absolute dates and the server sets `as_of`, so a stale tab can only raise a count.
- [ ] **Step 3:** Engine spec §10: replace "An unanswered nurse is still named… She stores 0" with the stored-date model and the compulsory page. Point to 034/035.
- [ ] **Step 4:** `DEVELOPER.md`: add `GET/POST /d/<id>/last-off`; mark `/sheet/carry-over` as redirect-only; remove `?answers=1`.
- [ ] **Step 5:** `git commit -m "docs: decisions 034-035, spec §10 and routes for the last-off page"`

---

### Task 7: Verify and ship

- [ ] **Step 1:** Full suite in the background (slow; see memory note): `./venv/bin/pytest -q > /tmp/full.txt 2>&1`. Expected: green. Report the actual pass and fail counts.
- [ ] **Step 2:** Phone walk-through at 360px with the existing harness (port 5055): first-setup page 1, page 2, change mode, a mid-run joiner. Show the screenshots to Primus.
- [ ] **Step 3:** Run the `web-design-guidelines` audit over `last_off.html`, `_carry_cards.html`, `sheet.html` and `sheet.css`; fix findings or list them.
- [ ] **Step 4:** Push the branch, open the PR, wait for green CI (decisions 015/017).
- [ ] **Step 5:** **Stop and ask Primus** before this step: deploy per `docs/runbook.md` §Deploy, `supabase db push` the migration to production from the branch **before** merging. Then Primus merges, Render deploys, and the live check confirms the last-off page on the live site.
