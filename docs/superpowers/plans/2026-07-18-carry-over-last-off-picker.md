# Carry-Over "Last Day Off" Picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the misread carry-over number inputs with one-tap "When was she last off?" date chips on both cold-start surfaces, deriving the same 0–6 streak — no schema or engine change.

**Architecture:** A shared Jinja macro renders 8 radio chips (seam Saturday, six prior days, "longer ago"); the radio *value is the streak* (0–6, and 7 which the existing clamp maps to 6), so `_parse_carry_streak` stays the single derivation point. Unanswered = radio group absent from POST = nothing stored (engine already treats absent as 0). Zero-JS baseline with a small vanilla-JS live caption/progress enhancement.

**Tech Stack:** Flask + Jinja2, vanilla JS (progressive enhancement), pytest. No new dependencies.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-07-18-carry-over-last-off-design.md` (approved). Engine spec §10 gets the amendment in Task 6.
- **Storage and engine untouched:** only the 0–6 streak persists via the existing `store.set_carry_over_streaks`; no migration.
- **Minimal-reading directive (hard requirement):** page usable without reading beyond the title; one intro line max with only "last day off" bolded; chips ≥44px tap height; answered vs unanswered distinguishable by fill/colour alone.
- AF strings are drafts flagged `# review` (i18n.py house convention).
- Always use `./venv/bin/python` / `./venv/bin/pytest` from the repo root. Never install anything.
- Gates for every task: the named tests pass; final task runs `black --check .`, `ruff check .`, `mypy engine web app`.
- DB-backed web tests need local Supabase: `colima start && supabase start` first. If the Docker daemon is unavailable, say so in the task report — do not skip silently.
- Commit after each task on branch `feat/carry-over-day-ticker`; end commit messages with the Claude co-author line.

---

### Task 1: Seam-Saturday and chip-descriptor helpers

**Files:**
- Modify: `web/views.py` (add two helpers next to `_upcoming_sunday`, `web/views.py:1257-1259`)
- Test: `tests/test_web.py` (add below `test_parse_carry_streak_clamps_to_the_legal_range`, ~line 1592)

**Interfaces:**
- Consumes: existing `_upcoming_sunday(day: datetime.date) -> datetime.date` (views.py:1257), `i18n.day_names(lang)` (Sun-first 7-tuple), `i18n.translate(key, lang)`.
- Produces: `_seam_saturday(today: datetime.date) -> datetime.date`; `_last_off_chips(seam: datetime.date, selected: int | None, lang: str) -> list[dict[str, object]]` where each dict has keys `value: int` (7 = longer-ago, then 6…0), `day: str`, `date: str` (`"%d %b"`, empty for longer-ago), `selected: bool`. Tasks 3–4 call both; the Task 2 macro consumes the dict shape.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_web.py` (imports at top of file already pull from `web.views` — extend that import line with `_last_off_chips, _seam_saturday`):

```python
def test_seam_saturday_is_the_day_before_the_upcoming_sunday() -> None:
    """The chips' anchor date (design 2026-07-18 §2): the week-one seam."""
    assert _seam_saturday(datetime.date(2026, 7, 15)) == datetime.date(2026, 7, 18)  # Wed
    assert _seam_saturday(datetime.date(2026, 7, 18)) == datetime.date(2026, 7, 18)  # Sat = itself
    assert _seam_saturday(datetime.date(2026, 7, 19)) == datetime.date(2026, 7, 18)  # Sun = yesterday
    assert _seam_saturday(datetime.date(2026, 7, 20)) == datetime.date(2026, 7, 25)  # Mon = this week's Sat


def test_last_off_chips_map_dates_to_streaks() -> None:
    """Chip value IS the derived streak: days between that day and the seam."""
    chips = _last_off_chips(datetime.date(2026, 7, 18), selected=3, lang="en")
    assert [c["value"] for c in chips] == [7, 6, 5, 4, 3, 2, 1, 0]
    assert chips[0]["day"] == "Longer ago" and chips[0]["date"] == ""
    assert chips[1]["day"] == "Sun" and chips[1]["date"] == "12 Jul"
    assert chips[7]["day"] == "Sat" and chips[7]["date"] == "18 Jul"
    assert [c["selected"] for c in chips] == [False] * 4 + [True] + [False] * 3


def test_last_off_chips_unanswered_selects_nothing() -> None:
    chips = _last_off_chips(datetime.date(2026, 7, 18), selected=None, lang="en")
    assert not any(c["selected"] for c in chips)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py -k "seam_saturday or last_off_chips" -v`
Expected: FAIL / ImportError — `_seam_saturday` not defined.

- [ ] **Step 3: Implement the helpers**

In `web/views.py`, directly after `_upcoming_sunday`:

```python
def _seam_saturday(today: datetime.date) -> datetime.date:
    """The Saturday before the upcoming Sunday — the week-one seam (spec §10).

    "When was she last off?" is answered relative to the week the first roster
    joins onto. On a Sunday the seam is yesterday (the generated week starts
    today); any other day it is the Saturday closing the current week.
    """
    return _upcoming_sunday(today) - datetime.timedelta(days=1)


def _last_off_chips(
    seam: datetime.date, selected: int | None, lang: str
) -> list[dict[str, object]]:
    """Chip descriptors for the last-off picker, oldest first (design §2/§4).

    Chronological left → right toward the new week: "longer ago" (value 7 —
    :func:`_parse_carry_streak` clamps it to the legal 6, so no new parse
    logic exists), then Sun … Sat of the seam week. A chip's value IS the
    derived streak: days between that day off and the seam Saturday.
    """
    chips: list[dict[str, object]] = [
        {
            "value": 7,
            "day": i18n.translate("carry.longer_ago", lang),
            "date": "",
            "selected": False,  # stored streaks are 0-6; 7 never round-trips
        }
    ]
    day_names = i18n.day_names(lang)  # Sun-first, matching seam-6 … seam
    for i in range(7):
        chips.append(
            {
                "value": 6 - i,
                "day": day_names[i],
                "date": (seam - datetime.timedelta(days=6 - i)).strftime("%d %b"),
                "selected": selected == 6 - i,
            }
        )
    return chips
```

The `carry.longer_ago` key does not exist yet — add a minimal entry now so the helper is testable (full copy pass is Task 5). In `web/i18n.py`, in the carry-over block after `"carry.title"`:

```python
    "carry.longer_ago": {"en": "Longer ago", "af": "Langer gelede"},  # review
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/bin/pytest tests/test_web.py -k "seam_saturday or last_off_chips" -v`
Expected: 3 PASS.

- [ ] **Step 5: Commit**

```bash
git add web/views.py web/i18n.py tests/test_web.py
git commit -m "feat(web): seam-Saturday and last-off chip helpers — the chip value IS the streak

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 2: The picker partial, its CSS, and the SW cache bump

**Files:**
- Create: `web/templates/_last_off_picker.html`
- Modify: `web/static/style.css` (append a `.lastoff` block at the end)
- Modify: `web/static/sw.js:8` (`CACHE_VERSION = "roster-v5"` → `"roster-v6"` — style.css is cache-first; stale CSS would hide the new chips)
- Test: covered by Task 3/4 page tests (a macro alone has no route; no throwaway harness — YAGNI)

**Interfaces:**
- Consumes: chip dicts from Task 1 (`value`/`day`/`date`/`selected`).
- Produces: macro `last_off_picker(field_name, chips, caption_one, caption_many, unanswered_prompt, answered_n=none)` — `answered_n` is the stored streak (int) or `none` for unanswered. Tasks 3–4 import it via `{% from "_last_off_picker.html" import last_off_picker %}`.

- [ ] **Step 1: Write the partial**

`web/templates/_last_off_picker.html`:

```jinja
{# The last-off picker (design 2026-07-18): one tap answers the carry-over
   question. The radio value IS the derived streak — days before the seam
   Saturday; "longer ago" posts 7 and _parse_carry_streak clamps it to the
   legal 6. Deliberately NO default selection: an untouched group posts
   nothing, which is the "unanswered" state (nothing stored; the engine
   treats an absent name as streak 0). #}
{% macro last_off_picker(field_name, chips, caption_one, caption_many, unanswered_prompt, answered_n=none) %}
  <div
    class="lastoff"
    data-caption-one="{{ caption_one }}"
    data-caption-many="{{ caption_many }}"
  >
    <div class="lastoff-row" role="radiogroup">
      {% for chip in chips %}
        <label class="lastoff-chip">
          <input
            type="radio"
            name="{{ field_name }}"
            value="{{ chip.value }}"
            {% if chip.selected %}checked{% endif %}
          />
          <span>
            {{ chip.day }}
            {% if chip.date %}<small>{{ chip.date }}</small>{% endif %}
          </span>
        </label>
      {% endfor %}
    </div>
    {% if answered_n is not none %}
      <p class="lastoff-caption">
        {{ caption_one if answered_n == 1 else caption_many.format(n=answered_n) }}
      </p>
    {% else %}
      <p class="lastoff-caption lastoff-unanswered">{{ unanswered_prompt }}</p>
    {% endif %}
  </div>
{% endmacro %}
```

- [ ] **Step 2: Write the CSS**

Append to `web/static/style.css` (uses the existing theme variables — `--color-primary` etc. — so all three themes inherit it):

```css
/* --- Last-off picker (carry-over, design 2026-07-18) ---------------------
   Minimal-reading rules: big tap targets (≥44px), state readable from fill
   and colour alone, the confirmation line bold and icon-led. */
.lastoff-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.lastoff-chip input[type="radio"] {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}
.lastoff-chip span {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  min-width: 46px;
  padding: 4px 10px;
  border: 1.5px solid var(--border-strong);
  border-radius: 999px;
  background: var(--color-surface);
  font-size: 0.95rem;
  font-weight: 600;
  line-height: 1.15;
  cursor: pointer;
}
.lastoff-chip small {
  font-size: 0.68rem;
  font-weight: 400;
  color: var(--color-ink-muted);
}
.lastoff-chip input:focus-visible + span {
  outline: 2px solid var(--color-primary);
  outline-offset: 2px;
}
.lastoff-chip input:checked + span {
  background: var(--color-primary);
  border-color: var(--color-primary);
  color: #fff;
}
.lastoff-chip input:checked + span small {
  color: rgb(255 255 255 / 0.75);
}
.lastoff-caption {
  margin: 6px 0 0;
  font-weight: 700;
  color: var(--color-primary);
}
.lastoff-caption.lastoff-unanswered {
  font-weight: 400;
  color: var(--color-ink-faint);
}
.lastoff-block {
  margin-bottom: 20px;
}
.lastoff-name {
  margin: 0 0 6px;
  font-size: 1.05rem;
  font-weight: 700;
}
```

- [ ] **Step 3: Bump the service-worker cache**

In `web/static/sw.js` line 8: `const CACHE_VERSION = "roster-v5";` → `const CACHE_VERSION = "roster-v6";`

- [ ] **Step 4: Sanity-check nothing broke**

Run: `./venv/bin/pytest tests/test_web.py -k "carry" -v`
Expected: all existing carry tests still PASS (the macro is not referenced yet).

- [ ] **Step 5: Commit**

```bash
git add web/templates/_last_off_picker.html web/static/style.css web/static/sw.js
git commit -m "feat(web): last-off chip partial + big-tap CSS; SW cache v6

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 3: Carry-over review page — chips, answered count, partial-save semantics

**Files:**
- Modify: `web/templates/carry_over.html:27-59` (the unlocked-form branch)
- Modify: `web/views.py` — `carry_over` view (views.py:1160-1190) and replace `_streaks_from_review_form` (views.py:1209-1222)
- Test: `tests/test_web.py:1595-1645` (flip the four carry-over page tests, add two)

**Interfaces:**
- Consumes: Task 1 helpers, Task 2 macro, existing `_parse_carry_streak`, `store.load/set_carry_over_streaks`.
- Produces: form fields `last_off:<nurse name>` with values `"0"`–`"7"`; `_streaks_from_last_off_form(facility, form) -> dict[str, int]` containing **only answered nurses**. Task 5's JS relies on the template's `data-progress-template` attribute on the submit button.

- [ ] **Step 1: Flip and extend the tests**

In `tests/test_web.py` replace the bodies of the four page tests and add two (keep `test_parse_carry_streak_clamps_to_the_legal_range` as is — the clamp is unchanged):

```python
def test_carry_over_form_shows_last_off_chips(dsn: str) -> None:
    _seed_teamed_facility(dsn, "Fresh")
    body = _client_for(dsn).get("/facility/Fresh/carry-over").get_data(as_text=True)
    assert 'name="last_off:RN1"' in body  # a radio group per nurse
    assert 'name="last_off:EN1"' in body
    assert 'value="7"' in body  # the "longer ago" chip
    assert 'name="streak:' not in body  # the number inputs are gone


def test_carry_over_post_saves_derived_streaks(dsn: str) -> None:
    fid = _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(
        "/facility/Fresh/carry-over",
        data={"last_off:RN1": "2", "last_off:EN1": "0"},
    )
    assert resp.status_code == 302  # saved, back to the hub
    assert store.load_carry_over_streaks(store.connect(dsn), fid) == {
        "RN1": 2,
        "EN1": 0,
    }


def test_carry_over_longer_ago_clamps_to_the_legal_maximum(dsn: str) -> None:
    """'Longer ago' (value 7) means at/past the H7 limit — stored as 6."""
    fid = _seed_teamed_facility(dsn, "Fresh")
    _client_for(dsn).post(
        "/facility/Fresh/carry-over",
        data={"last_off:RN1": "7", "last_off:EN1": "4"},
    )
    assert store.load_carry_over_streaks(store.connect(dsn), fid) == {
        "RN1": 6,
        "EN1": 4,
    }


def test_carry_over_unanswered_nurse_stores_nothing(dsn: str) -> None:
    """An untouched radio group posts nothing — that nurse stays unanswered
    (absent = streak 0 at solve time), and answering one nurse never
    silently zeroes another."""
    fid = _seed_teamed_facility(dsn, "Fresh")
    _client_for(dsn).post("/facility/Fresh/carry-over", data={"last_off:RN1": "3"})
    assert store.load_carry_over_streaks(store.connect(dsn), fid) == {"RN1": 3}


def test_carry_over_page_prefills_and_counts_answered(dsn: str) -> None:
    _seed_teamed_facility(dsn, "Fresh")
    client = _client_for(dsn)
    client.post("/facility/Fresh/carry-over", data={"last_off:RN1": "3"})
    body = client.get("/facility/Fresh/carry-over").get_data(as_text=True)
    assert 'value="3"\n            checked' in body or 'value="3" checked' in body
    assert "1 of 2" in body  # the Save button's progress count


def test_carry_over_locked_once_a_roster_exists(client: FlaskClient) -> None:
    # The `client` fixture's "Aranos" already has a generated week.
    resp = client.get("/facility/Aranos/carry-over")
    assert resp.status_code == 200
    assert 'name="last_off:' not in resp.get_data(as_text=True)


def test_carry_over_post_ignored_when_locked(client: FlaskClient) -> None:
    resp = client.post("/facility/Aranos/carry-over", data={"last_off:RN1": "5"})
    assert resp.status_code == 200
```

(The prefill assertion tolerates attribute wrapping; if both variants miss, adjust to the actual rendering — the intent is "the day-3 chip is checked".)

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py -k "carry_over" -v`
Expected: the flipped/new tests FAIL (old form still renders `streak:` numbers).

- [ ] **Step 3: Rewrite the view plumbing**

In `web/views.py`, replace `_streaks_from_review_form` with:

```python
def _streaks_from_last_off_form(
    facility: ResolvedUnit, form: Mapping[str, str]
) -> dict[str, int]:
    """Each answered nurse's derived streak from the last-off radios.

    Fields are named ``last_off:<nurse name>``; the radio value IS the streak
    (days before the seam Saturday), clamped by :func:`_parse_carry_streak`
    ("longer ago" posts 7 → the legal 6). Only answered nurses appear: an
    untouched radio group posts nothing, and that absence is meaningful — it
    is the "unanswered" state the review page renders dimmed (solve time
    already treats a missing name as streak 0). Names not on the team have no
    field and are never read — foreign input can't slip in.
    """
    return {
        nurse.name: _parse_carry_streak(form[f"last_off:{nurse.name}"])
        for nurse in facility.nurses
        if f"last_off:{nurse.name}" in form
    }
```

In the `carry_over` view, change the POST call to use the new name, and extend the GET context:

```python
    if request.method == "POST" and not locked:
        store.set_carry_over_streaks(
            conn, fac.id, _streaks_from_last_off_form(fac, request.form)
        )
        flash(i18n.translate("flash.carry_saved", g.lang), "success")
        return redirect(_unit_url("pages.facility", fac))

    stored = store.load_carry_over_streaks(conn, fac.id)
    streaks = {n.name: stored[n.name] for n in fac.nurses if n.name in stored}
    seam = _seam_saturday(datetime.date.today())
    return render_template(
        "carry_over.html",
        facility=fac,
        team_groups=group_by_rank(fac.nurses),
        streaks=streaks,
        chips_for={
            n.name: _last_off_chips(seam, streaks.get(n.name), g.lang)
            for n in fac.nurses
        },
        answered=len(streaks),
        total=len(fac.nurses),
        locked=locked,
    )
```

(`max_streak` is no longer passed — the template stops using it.)

- [ ] **Step 4: Rewrite the form branch of the template**

Replace `web/templates/carry_over.html` lines 27–59 (the `{% else %}` branch) with:

```jinja
  {% else %}
    {% from "_last_off_picker.html" import last_off_picker %}
    <p class="carry-intro">
      {{ t('carry.intro_pre') }} <strong>{{ t('carry.intro_vital') }}</strong>{{ t('carry.intro_post') }}
    </p>

    <form method="post" action="{{ url_for('pages.carry_over', **facility.url_kwargs) }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}" />

      {% for rank_label, members in team_groups %}
        {% if not loop.first %}
          <p class="section-head">{{ rank_label }}</p>
        {% endif %}
        {% for nurse in members %}
          <div class="lastoff-block">
            <p class="lastoff-name">{{ nurse.name }}</p>
            {{ last_off_picker(
                 "last_off:" ~ nurse.name,
                 chips_for[nurse.name],
                 t('carry.caption_one'),
                 t('carry.caption_many'),
                 t('carry.unanswered'),
                 streaks.get(nurse.name)
               ) }}
          </div>
        {% endfor %}
      {% endfor %}

      <div class="action-bar">
        <a class="btn btn-secondary" href="{{ url_for('pages.facility', **facility.url_kwargs) }}">{{ t('action.cancel') }}</a>
        <button
          type="submit"
          class="btn btn-primary"
          data-progress-template="{{ t('carry.save_progress') }}"
        >{{ t('carry.save_progress').format(answered=answered, total=total) }}</button>
      </div>
    </form>
  {% endif %}
```

Task 5 adds the referenced i18n keys — for this task to run green, add them now as minimal EN/AF entries (Task 5 finalises wording):

```python
    "carry.intro_pre": {"en": "Tap each nurse's", "af": "Tik elke verpleegkundige se"},  # review
    "carry.intro_vital": {"en": "last day off", "af": "laaste afdag"},  # review
    "carry.intro_post": {
        "en": " — the tool counts her working streak itself.",
        "af": " — die program tel self haar werkstreep.",  # review
    },
    "carry.caption_one": {
        "en": "✓ 1 day in a row going into the new week",
        "af": "✓ 1 dag agtereen in die nuwe week in",  # review
    },
    "carry.caption_many": {
        "en": "✓ {n} days in a row going into the new week",
        "af": "✓ {n} dae agtereen in die nuwe week in",  # review
    },
    "carry.unanswered": {
        "en": "Tap her last day off…",
        "af": "Tik haar laaste afdag…",  # review
    },
    "carry.save_progress": {
        "en": "Save — {answered} of {total} answered",
        "af": "Stoor — {answered} van {total} beantwoord",  # review
    },
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `./venv/bin/pytest tests/test_web.py -k "carry_over" -v`
Expected: all PASS (including the two locked tests).

- [ ] **Step 6: Commit**

```bash
git add web/views.py web/templates/carry_over.html web/i18n.py tests/test_web.py
git commit -m "feat(web): carry-over review page asks 'when was she last off?' with one-tap chips

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 4: Add-nurse form — same picker, optional answer

**Files:**
- Modify: `web/templates/nurse_add.html:53-69` (the cold-start block)
- Modify: `web/views.py` — `nurse_add` view (the GET context around views.py:1059-1072 and the cold-start persist at views.py:1083-1088)
- Test: `tests/test_web.py:1647-1690` (flip the three add-nurse carry tests, add one)

**Interfaces:**
- Consumes: Task 1 helpers, Task 2 macro, `_parse_carry_streak`.
- Produces: optional form field `last_off` (values `"0"`–`"7"`); absent field ⇒ no streak stored.

- [ ] **Step 1: Flip and extend the tests**

```python
def test_add_nurse_form_shows_last_off_chips_on_cold_start(dsn: str) -> None:
    """Before the first roster, adding a nurse also asks her last day off."""
    _seed_teamed_facility(dsn, "Fresh")
    body = _client_for(dsn).get("/facility/Fresh/team/add").get_data(as_text=True)
    assert 'name="last_off"' in body
    assert 'name="carry_streak"' not in body  # the number input is gone


def test_add_nurse_stores_streak_when_answered(dsn: str) -> None:
    fid = _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(
        "/facility/Fresh/team/add",
        data={"nurse_name": "New RN", "rank": "RN", "last_off": "4"},
    )
    assert resp.status_code == 302
    assert store.load_carry_over_streaks(store.connect(dsn), fid)["New RN"] == 4


def test_add_nurse_left_unanswered_stores_nothing(dsn: str) -> None:
    """No chip tapped → no stored streak: she shows as unanswered on the
    review page instead of silently becoming 'fresh' (streak 0)."""
    fid = _seed_teamed_facility(dsn, "Fresh")
    resp = _client_for(dsn).post(
        "/facility/Fresh/team/add",
        data={"nurse_name": "New RN", "rank": "RN"},
    )
    assert resp.status_code == 302
    assert "New RN" not in store.load_carry_over_streaks(store.connect(dsn), fid)


def test_add_nurse_hides_and_ignores_last_off_after_first_roster(
    client: FlaskClient,
) -> None:
    """Once a roster exists the picker is gone and any posted value is ignored —
    carry-over is automatic from then on, so it is asked exactly once."""
    assert 'name="last_off"' not in client.get(
        "/facility/Aranos/team/add"
    ).get_data(as_text=True)

    resp = client.post(
        "/facility/Aranos/team/add",
        data={"nurse_name": "Late Add", "rank": "EN", "last_off": "5"},
    )
    assert resp.status_code == 302
    conn = store.connect(client.application.config["DATABASE_URL"])
    fid = _department_id(conn, "Aranos")
    assert "Late Add" not in store.load_carry_over_streaks(conn, fid)
```

(Keep the tail of the existing locked test — it already asserts exactly this; just flip the field name.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py -k "add_nurse" -v`
Expected: the flipped tests FAIL (form still renders `carry_streak`).

- [ ] **Step 3: Update view and template**

In the `nurse_add` view: render context gains chips (cold start only), and the persist becomes conditional on the field being present. Where the view currently reads `carry_streak = request.form.get("carry_streak", "")` and later persists, change to:

```python
    last_off = request.form.get("last_off")
```

…and at the cold-start persist site (views.py:1083-1088):

```python
    # Cold start only: persist the streak ONLY when a chip was actually tapped.
    # An untouched picker means "unanswered" — the review page renders it
    # dimmed and the solve treats the absent name as 0 (design 2026-07-18 §3).
    if cold_start and last_off is not None:
        store.set_carry_over_streaks(
            conn, fac.id, {nurse_name: _parse_carry_streak(last_off)}
        )
```

In the GET/re-render context, replace the `carry_streak=carry_streak` kwarg with:

```python
        last_off_chips=(
            _last_off_chips(
                _seam_saturday(datetime.date.today()),
                # An error re-render must keep the tapped chip selected, exactly
                # as the other fields keep their submitted values (GET: None).
                _parse_carry_streak(last_off) if last_off is not None else None,
                g.lang,
            )
            if cold_start
            else []
        ),
```

(On the plain GET, `last_off` is `None` — `request.form` is empty — so nothing
is selected, per the no-default rule. Note the clamp: a "longer ago" tap (7)
re-selects the Sunday chip (6), the same value it will store.)

In `web/templates/nurse_add.html`, replace lines 53–69 (the cold-start block) with:

```jinja
    {% if cold_start %}
      {# Cold start only (spec §10 / H7): one tap captures the week-one seam.
         Optional — untouched means "unanswered", finished on the review page.
         Once the first roster exists it carries forward automatically. #}
      {% from "_last_off_picker.html" import last_off_picker %}
      <div class="lastoff-block">
        <p class="lastoff-name">{{ t('field.last_off') }}</p>
        {{ last_off_picker(
             "last_off",
             last_off_chips,
             t('carry.caption_one'),
             t('carry.caption_many'),
             t('carry.unanswered')
           ) }}
      </div>
    {% endif %}
```

Add the label key to `web/i18n.py` (and delete the now-unused `field.carry_streak` — verify with `grep -rn "field.carry_streak" web/ tests/` that nothing else reads it):

```python
    "field.last_off": {
        "en": "When was she last off?",
        "af": "Wanneer was sy laas af?",  # review
    },
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/bin/pytest tests/test_web.py -k "add_nurse or carry_over" -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add web/views.py web/templates/nurse_add.html web/i18n.py tests/test_web.py
git commit -m "feat(web): add-nurse form uses the last-off picker, answer optional

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 5: Final copy (EN + AF `# review`), removal of dead keys, and the live-caption JS

**Files:**
- Modify: `web/i18n.py` (carry-over block, ~lines 620-678)
- Modify: `web/templates/carry_over.html`, `web/templates/nurse_add.html` (append the script block)
- Test: `tests/test_i18n.py` (the existing every-key-has-both-languages check covers the new keys automatically; add one explicit assertion)

**Interfaces:**
- Consumes: `data-caption-one` / `data-caption-many` (Task 2 macro), `data-progress-template` (Task 3 button).
- Produces: final user-facing strings; no new Python surface.

- [ ] **Step 1: Finalise the carry-over copy block**

In `web/i18n.py`: retitle, delete the old prose keys, keep the minimal keys from Tasks 3–4. The block becomes (replacing `carry.title`, `carry.intro`, `carry.help`, `carry.inline_help` — `carry.save` is superseded by `carry.save_progress`, delete it after `grep -rn "carry.save\b\|carry.intro\b\|carry.help\b\|carry.inline_help" web/` confirms no template still reads them):

```python
    # --- carry-over (cold-start week-one seam; copy per the minimal-reading
    # directive 2026-07-18: one intro line, vital words bolded in-template) ---
    "carry.title": {
        "en": "When was each nurse last off?",
        "af": "Wanneer was elke verpleegkundige laas af?",  # review
    },
```

…followed by the keys already added in Tasks 1/3/4 (`carry.longer_ago`, `carry.intro_pre/vital/post`, `carry.caption_one/many`, `carry.unanswered`, `carry.save_progress`, `field.last_off`), each reviewed for final wording. `carry.locked_note` and `carry.no_team` stay unchanged.

- [ ] **Step 2: Add the explicit i18n test**

In `tests/test_i18n.py`, alongside its existing key checks:

```python
def test_carry_over_picker_copy_exists_in_both_languages() -> None:
    for key in (
        "carry.title",
        "carry.longer_ago",
        "carry.intro_pre",
        "carry.intro_vital",
        "carry.intro_post",
        "carry.caption_one",
        "carry.caption_many",
        "carry.unanswered",
        "carry.save_progress",
        "field.last_off",
    ):
        assert i18n.translate(key, "en") != key
        assert i18n.translate(key, "af") != key
```

Run: `./venv/bin/pytest tests/test_i18n.py -v` — expected: PASS (keys exist from earlier tasks); the value of the test is regression, not discovery. If `tests/test_i18n.py` imports differ, follow its local convention.

- [ ] **Step 3: Add the live-caption script**

Append inside the `{% block content %}` of **both** `carry_over.html` (unlocked branch only) and `nurse_add.html` (cold-start branch only):

```html
    <script>
      // Progressive enhancement (design 2026-07-18 §4b): captions and the
      // Save counter update as chips are tapped. Without JS the same facts
      // render server-side after save — nothing here is load-bearing.
      document.querySelectorAll(".lastoff").forEach((picker) => {
        picker.addEventListener("change", (event) => {
          const streak = Math.min(parseInt(event.target.value, 10), 6);
          const caption = picker.querySelector(".lastoff-caption");
          caption.textContent =
            streak === 1
              ? picker.dataset.captionOne
              : picker.dataset.captionMany.replace("{n}", streak);
          caption.classList.remove("lastoff-unanswered");
          const save = document.querySelector("[data-progress-template]");
          if (save) {
            save.textContent = save.dataset.progressTemplate
              .replace(
                "{answered}",
                document.querySelectorAll(".lastoff input:checked").length
              )
              .replace(
                "{total}",
                document.querySelectorAll(".lastoff").length
              );
          }
        });
      });
    </script>
```

- [ ] **Step 4: Run the page tests**

Run: `./venv/bin/pytest tests/test_web.py -k "carry_over or add_nurse" tests/test_i18n.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add web/i18n.py web/templates/carry_over.html web/templates/nurse_add.html tests/test_i18n.py
git commit -m "feat(web): final last-off copy EN/AF (# review) + live caption and progress JS

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 6: Engine-spec §10 amendment

**Files:**
- Modify: `docs/nurse-roster-engine-v1-spec_2.md` §10 (the onboarding paragraph)

**Interfaces:** none — documentation only, but the spec is the source of truth and MUST match shipped behaviour (CLAUDE.md).

- [ ] **Step 1: Amend §10**

Replace the sentence "Rather than OCR a handwritten form, the in-charge enters it once: for each nurse, tick which of the last 6 days were worked vs rest, and the tool derives the streak." with:

```markdown
Rather than OCR a handwritten form, the in-charge answers it once, one tap
per nurse: **"When was she last off?"** — date chips for the seam Saturday,
the six days before it, and "longer ago than that" (already at/past the H7
limit, so it derives the legal maximum of 6). The tool derives the trailing
streak from that one date. *(Ruling 2026-07-18, superseding the original
tick-the-6-days design: the last day off is the H7 sufficient statistic
either way, and one remembered fact beats six reconstructed ticks. The
number-input shortcut that actually shipped before this ruling was being
answered as "days she works per week" — see
`docs/superpowers/specs/2026-07-18-carry-over-last-off-design.md`.)*
```

- [ ] **Step 2: Verify the spec still reads consistently**

Run: `grep -n "tick" "docs/nurse-roster-engine-v1-spec_2.md"`
Expected: no remaining reference to ticking the last 6 days (§1's carry-over row and §10's second paragraph don't mention the mechanism; if a hit appears, update that sentence to the last-off wording too).

- [ ] **Step 3: Commit**

```bash
git add docs/nurse-roster-engine-v1-spec_2.md
git commit -m "docs(spec): §10 onboarding asks for the last day off (2026-07-18 ruling)

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 7: Gates, full verification, PR

**Files:** none new — verification only.

- [ ] **Step 1: Formatting, lint, types**

```bash
./venv/bin/black . && ./venv/bin/ruff check . && ./venv/bin/mypy engine web app
```
Expected: black "unchanged" (or reformats — commit them), ruff clean, mypy clean. (`mypy .` is NOT the gate — engine, web, app only.)

- [ ] **Step 2: Full test suite with the exit code captured honestly**

Local Supabase must be up (`colima start && supabase start`). Then:

```bash
set -o pipefail
./venv/bin/pytest 2>&1 | tail -20; echo "EXIT: $?"
```
Expected: `EXIT: 0` (~500 tests, ~33 min). A `| tail` without pipefail once masked a real failure — the echoed exit is the gate, not the tail text.

- [ ] **Step 3: See it work (verify skill / run skill)**

Launch the app locally, open a cold-start facility's carry-over page, and confirm with eyes: chips render with real dates, tapping fills a chip and updates the caption and Save counter, saving then reloading pre-fills, and the add-nurse form shows the same picker. Confirm the page works with JS disabled (captions appear after save).

- [ ] **Step 4: Push and open the PR**

```bash
git push -u origin feat/carry-over-day-ticker
gh pr create --title "feat(web): carry-over asks 'When was she last off?' — one-tap date chips replace the misread number" --body "$(cat <<'EOF'
## What
Replaces the carry-over number inputs (misread as "days she works per week" — users typed 5 for everyone) with one-tap date chips per nurse: the seam Saturday, the six days before it, and "longer ago". The chip's value IS the derived 0–6 streak; storage and engine are untouched.

## Why
Field report 2026-07-18: the question format invited the wrong mental model, wrongly marking whole teams as 5-days-tired and forcing bogus rests/splits/refusals in week one. Design doc: docs/superpowers/specs/2026-07-18-carry-over-last-off-design.md (spec §10 amended in this PR).

## Notes for review
- AF strings flagged `# review`.
- Unanswered nurses store nothing (absent = 0 at solve, unchanged engine behaviour); the review page dims them and counts progress on Save.
- SW cache bumped to v6 for the new CSS.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

- [ ] **Step 5: Report** — PR URL, test count, and any AF strings needing Primus's review.
