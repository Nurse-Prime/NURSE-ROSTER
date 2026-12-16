# App Navigation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every signed-in page says where you are, and every page of a roster unit is one tap from every other through an always-visible bar plus a Menu page.

**Architecture:** Server-rendered Jinja only, no JavaScript. A new `unit_base.html` layout (extends `base.html`) swaps the site top bar for a unit header and adds a four-item nav (`Register · Team · Past weeks · Menu`), fixed to the bottom on phones and shown as tabs on wider screens. Each unit template declares its lit section and its up link through blocks. One new route serves the Menu page.

**Tech Stack:** Flask + Jinja2, plain CSS (`web/static/style.css`), pytest with the seeded Postgres `client` fixture, i18n catalog in `web/i18n.py`.

**Spec:** `docs/superpowers/specs/2026-12-16-app-navigation-design.md` (decision 044).

## Global Constraints

- Always use `./venv`. No new dependencies.
- No JavaScript for any navigation behaviour.
- Bar items: icon **and** visible word; icons `aria-hidden`; tap targets ≥ 44px, bar items ≥ 48px.
- Lit item: `aria-current="page"`, exactly one per page; visible in `forced-colors` (border, not just colour).
- Phone bar: fixed bottom, `--unit-nav-h: 56px` plus `env(safe-area-inset-bottom)`, below `768px`. At `min-width: 768px`: a tab row under the unit header, not fixed.
- Unit header and bar carry `no-print`; nothing new prints.
- Sticky bars (`.sheet-bar`, `.bulk-bar`) sit above the phone bar; the leave sheet (`.sheet-backdrop`, z-index 50) still covers everything. Phone bar z-index: 30.
- The unit header is **not** sticky (the register's dates row owns `top: 0`).
- Every new string has `en` and an `af` first draft marked `# review`.
- Icons: Lucide outlines added to `_icons.html` (no emoji).
- black, ruff, mypy clean; templates match the surrounding comment density.

## Review Focus

1. **Phone, register with "Make the roster" bar and the leave picker open** — nothing covered, last grid row reachable. (Task 5 walk-through at 360px; Task 2 test asserts the offset rule exists.)
2. **Long names at 360px** ("Katutura Intermediate Hospital / Paediatric ICU") — header wraps, never overflows sideways. (Task 2 CSS `overflow-wrap: anywhere`; Task 5 walk-through.)
3. **Afrikaans** — four bar labels still fit at 360px. (Task 5 walk-through in AF.)
4. **Printing the register** — no header or bar on paper. (Task 2 test: both elements carry `no-print`.)
5. **Installed app, no browser back** — every unit page has an up link. (Task 3 parametrized test: `unit-header` with an `href` on every unit page.)

---

### Task 1: Home says Home; Account is a real button

**Files:**
- Modify: `web/templates/base.html` (topbar Account link; add `{% block body_class %}{% endblock %}` on `<body class="…">`)
- Modify: `web/templates/facilities.html` (title block, "Home" label above the heading)
- Modify: `web/templates/_icons.html` (add `home`, `user`)
- Modify: `web/i18n.py` (add `nav.home`: en "Home", af "Tuis")
- Modify: `web/static/style.css` (`.btn-account`, `.page-label`)
- Test: `tests/test_navigation.py` (new)

**Interfaces:**
- Produces: `body_class` block in `base.html`; icons `home`, `user`; key `nav.home`.

- [ ] **Step 1: Write the failing tests** in `tests/test_navigation.py`

```python
def test_home_says_home(client):
    body = client.get("/").get_data(as_text=True)
    assert "<title>Home — Off-On Duty</title>" in body.replace("&mdash;", "—")
    assert 'class="page-label"' in body and ">Home<" in body
    assert "unit-nav" not in body  # no unit chosen yet, no bar

def test_account_is_a_button(client):
    body = client.get("/").get_data(as_text=True)
    assert 'class="btn-account" href="/account"' in body
```

- [ ] **Step 2: Run, expect FAIL**

Run: `./venv/bin/pytest tests/test_navigation.py -v`

- [ ] **Step 3: Implement.** `.btn-account`: bordered pill, `min-height: var(--tap-min)`, `user` icon + `nav.account` text, primary colour, no underline; keep the `title` with the email. `.page-label`: small uppercase muted label, the same look as the sheet's "WEEK ENDING" `dt`. Title block: `{{ t('nav.home') }} &mdash; {{ t('nav.brand') }}`.

- [ ] **Step 4: Run, expect PASS**, plus `./venv/bin/pytest tests/test_i18n.py -q`

- [ ] **Step 5: Commit** — `feat(web): Home says Home; Account is a real button`

---

### Task 2: The unit frame and the Menu page

**Files:**
- Create: `web/templates/unit_base.html`
- Create: `web/templates/_unit_nav.html` (macros `unit_header`, `unit_nav`)
- Create: `web/templates/menu.html`
- Modify: `web/views.py` (new `menu` view; extract `_never_rostered`)
- Modify: `web/templates/sheet.html` (extend `unit_base.html`; delete the `sheet-nav` block at the bottom)
- Modify: `web/templates/_icons.html` (add `clipboard`, `history`, `menu`, `settings`, `globe`, `log-out`, `file-text`)
- Modify: `web/i18n.py`, `web/static/style.css`
- Test: `tests/test_navigation.py`; update `tests/test_sheet.py:821`

**Interfaces:**
- Consumes: `body_class` block, `nav.home`, icons from Task 1.
- Produces:
  - `_unit_nav.html`: `unit_header(up_href: str, up_label: str, name)` where `name` is caller-supplied markup (the `unit_name` crumb or a plain name); `unit_nav(facility: ResolvedUnit, current: str)` with `current` ∈ `"register" | "team" | "weeks" | "menu"`.
  - `unit_base.html` (extends `base.html`) blocks: `nav_section` (child sets one of the four strings), `up_href`, `up_label`. Defaults: departmental → `url_for('pages.facility', facility_id=facility.parent.id)` / `facility.parent.name`; combined → `url_for('pages.home')` / `t('nav.home')`. Overrides `topbar` with `unit_header(...)` followed by `unit_nav(facility, self.nav_section()|trim)`; sets `body_class` to `has-unit-nav`. Child templates read the block values with `self.<block>()`, the same way `base.html` already reads `self.title()`.
  - Route `GET /d/<int:department_id>/menu`, endpoint `pages.menu`, view `menu(department_id: int) -> str`, renders `menu.html` with `facility`, `monthly_view: bool`, `change_answers: bool`.
  - `_never_rostered(conn: store.Connection, fac: ResolvedUnit) -> list[Nurse]` — the unit's nurses not in `store.names_ever_rostered`; `sheet()` uses it in place of its inline version.
  - i18n keys (en / af draft): `nav.label` "This ward's pages" / "Hierdie saal se bladsye"; `nav.register` "Register" / "Register"; `nav.team` "Team" / "Span"; `nav.weeks` "Past weeks" / "Vorige weke"; `nav.menu` "Menu" / "Kieslys"; `menu.title` "Menu" / "Kieslys"; `menu.this_ward` "This ward" / "Hierdie saal"; `menu.this_facility` "This facility" / "Hierdie fasiliteit"; `menu.switch` "Switch" / "Wissel"; `menu.you` "You" / "Jy"; `menu.all_facilities` "All facilities (Home)" / "Alle fasiliteite (Tuis)"; `menu.other_wards` "Other wards in {facility}" / "Ander sale in {facility}"; `menu.language` "Language" / "Taal". Reuse the existing `settings.title`, `month.link`, `sheet.change_answers`, `nav.account`, `footer.privacy`, `footer.terms`, `action.logout`.

- [ ] **Step 1: Write the failing tests**

```python
def _lit(body): # the hrefs carrying aria-current
    return re.findall(r'<a[^>]*href="([^"]+)"[^>]*aria-current="page"', body)

def test_register_has_header_and_bar(client):
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert 'class="unit-header no-print"' in body
    assert 'class="unit-up" href="/"' in body and "Home" in body
    assert "Aranos" in body.split('class="unit-header')[1].split("</header>")[0]
    assert 'class="unit-nav no-print"' in body
    for href in ("/d/1/sheet", "/d/1/team", "/d/1/weeks", "/d/1/menu"):
        assert f'href="{href}"' in body
    assert _lit(body) == ["/d/1/sheet"]
    assert "sheet-nav" not in body

def test_menu_lists_settings_first(client):
    resp = client.get("/d/1/menu"); body = resp.get_data(as_text=True)
    assert resp.status_code == 200 and _lit(body) == ["/d/1/menu"]
    assert body.index('href="/d/1/settings"') < body.index('href="/account"')
    assert 'href="/"' in body and 'action="/logout"' in body
    assert "/language/af" in body and 'href="/privacy"' in body

def test_menu_month_row_follows_the_setting(client):
    assert 'href="/d/1/month"' not in client.get("/d/1/menu").get_data(as_text=True)
    client.post("/d/1/settings/monthly-view", data={"enabled": "1"})
    assert 'href="/d/1/month"' in client.get("/d/1/menu").get_data(as_text=True)

def test_menu_last_off_row_only_for_never_rostered(client, db):
    assert "/d/1/last-off" not in client.get("/d/1/menu").get_data(as_text=True)
    assert conftest._run(db, "add-nurse", "Aranos", "New", "--rank", "EN") == 0
    assert "/d/1/last-off" in client.get("/d/1/menu").get_data(as_text=True)

def test_menu_is_owner_scoped(client):
    _other, dept_id = someone_elses_ward(client)
    assert client.get(f"/d/{dept_id}/menu").status_code == 404

def test_ward_goes_up_to_its_facility(client):
    _make_departmental(client, "KH", "ICU")  # copy the helper from test_web.py
    ward, fac = unit_path(client, "KH", "ICU"), facility_path(client, "KH")
    body = client.get(f"{ward}/sheet").get_data(as_text=True)
    assert f'class="unit-up" href="{fac}"' in body
    menu = client.get(f"{ward}/menu").get_data(as_text=True)
    assert f'href="{fac}"' in menu and "Other wards in KH" in menu
    assert "Other wards" not in client.get("/d/1/menu").get_data(as_text=True)

def test_phone_bar_lifts_the_sticky_bars():
    css = Path("web/static/style.css").read_text()
    assert ".has-unit-nav .sheet-bar" in css and ".has-unit-nav .bulk-bar" in css
```

Change `tests/test_sheet.py:821` to assert the empty register links `…/menu` (Settings is reached through the Menu now; decision 005's "Settings stays reachable for an empty ward" still holds through it).

- [ ] **Step 2: Run, expect FAIL** — `./venv/bin/pytest tests/test_navigation.py tests/test_sheet.py -v`

- [ ] **Step 3: Implement**
  - The `menu` view resolves with `_resolve_department_or_404` (that resolver already 404s another owner's unit).
  - Menu groups and order, as in spec §6: *This ward / This facility* (heading by `facility.is_departmental`): Settings, Month (when `monthly_view`), Last days off (`url_for('pages.last_off', change=1, …)`, when `change_answers`); *Switch*: All facilities → `pages.home`, Other wards → `pages.facility` (departmental only); *You*: Account, Language (the two `pages.set_language` links, current one marked like the top-bar pill), Privacy · Terms, Sign out (the POST form with CSRF exactly as in `account.html`). Rows are ≥ 48px: icon, label, chevron.
  - DOM order: unit header, then `<nav class="unit-nav no-print" aria-label="{{ t('nav.label') }}">`, then `<main>`. That gives a sensible tab order; on phones CSS fixes the nav to the bottom.
  - CSS: `.unit-header` (up link ≥ 44px with `chevron-left`, unit name in the serif at h2 size, `overflow-wrap: anywhere`). `.unit-nav` below 768px: `position: fixed; bottom: 0; inset-inline: 0; z-index: 30; padding-bottom: env(safe-area-inset-bottom)`, four equal columns, icon over word. Lit: primary colour plus a pill behind the icon; `forced-colors`: outline on the lit item. At `min-width: 768px`: static tab row with an underline on the lit tab. `.has-unit-nav` (below 768px): body `padding-bottom: calc(var(--unit-nav-h) + env(safe-area-inset-bottom))`; `.sheet-bar`, `.bulk-bar` get `bottom: calc(var(--unit-nav-h) + env(safe-area-inset-bottom))`, and `.sheet-bar` drops its own safe-area padding there. Add `.unit-header, .unit-nav` to the `@media print` hide list as a belt to `no-print`.

- [ ] **Step 4: Run, expect PASS** — `./venv/bin/pytest tests/test_navigation.py tests/test_sheet.py tests/test_i18n.py -q`

- [ ] **Step 5: Commit** — `feat(web): the unit frame — header, bar, and the Menu page`

---

### Task 3: Every unit page on the frame

**Files:**
- Modify (switch to `{% extends "unit_base.html" %}`, set blocks, delete `.back-link`): `last_off.html`, `team.html`, `team_edit.html`, `team_edit_confirm.html`, `team_delete.html`, `weeks.html`, `weeks_delete.html`, `week_delete.html`, `month.html`, `settings.html`, `department_delete.html`
- Test: `tests/test_navigation.py`; fix any `tests/test_web.py` assertion on the removed links (`tests/test_web.py:1275` accepts `"back-link"` — it should accept `"unit-up"` instead)

**Interfaces:**
- Consumes: `unit_base.html` blocks `nav_section`, `up_href`, `up_label` (Task 2).

Section and up link for each page. Each up link keeps the href its old back-link had; the label names that destination:

| Template | `nav_section` | up → label |
|---|---|---|
| team.html, weeks.html | team / weeks | default (Home / facility) |
| last_off.html | register | sheet → `nav.register` |
| team_edit.html | team | team → `nav.team` |
| team_edit_confirm.html | team | team_edit → `team.edit` |
| team_delete.html | team | team?select=1 → `nav.team` |
| weeks_delete.html | weeks | weeks?select=1 → `nav.weeks` |
| week_delete.html | weeks | sheet?week=… → `nav.register` |
| month.html | weeks | sheet → `nav.register` |
| settings.html | menu | menu → `nav.menu` |
| department_delete.html | menu | settings → `settings.title` |

- [ ] **Step 1: Write the failing test** — parametrized over `("/d/1/team","team","/")`, `("/d/1/team/edit","team","/d/1/team")`, `("/d/1/weeks","weeks","/")`, `("/d/1/settings","menu","/d/1/menu")`, `(f"/d/1/week/{SEED_WEEK.isoformat()}/delete","weeks",f"/d/1/sheet?week={SEED_WEEK.isoformat()}")`, and `/d/1/month` (turn the monthly view on first) → `("weeks","/d/1/sheet")`. Each asserts `_lit(body) == [<that section's href>]`, `f'class="unit-up" href="{up}"'` in the body, and `'class="back-link"' not in body`.

- [ ] **Step 2: Run, expect FAIL**

- [ ] **Step 3: Implement** the table above. Keep every page's own `<h1>`; drop any now-duplicated `unit_name` subtitle line only where the header already shows the same name and the line says nothing else (e.g. keep `team.html`'s "· N staff").

- [ ] **Step 4: Run** `./venv/bin/pytest tests/test_navigation.py tests/test_web.py tests/test_sheet.py -q` — expect PASS. Fix any remaining assertion on removed markup by asserting the new equivalent, never by deleting the test.

- [ ] **Step 5: Commit** — `feat(web): every unit page on the frame; Back links become the up button`

---

### Task 4: The ward-list page names its facility

**Files:**
- Modify: `web/templates/facility_departments.html` (`unit_header(url_for('pages.home'), t('nav.home'), facility.name)` at the top; no bar; delete any back link)
- Test: `tests/test_navigation.py`

- [ ] **Step 1: Failing test** — `test_ward_list_has_header_without_bar`: GET `facility_path(client, "KH")` → `'class="unit-up" href="/"'` in body, `"KH"` in the header, `"unit-nav"` not in body.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Implement.** **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** — `feat(web): the ward list names its facility and goes up to Home`

---

### Task 5: Verify on a phone, audit, and finish

- [ ] **Step 1:** `./venv/bin/black --check . && ./venv/bin/ruff check . && ./venv/bin/mypy .` — all clean.
- [ ] **Step 2:** Full suite in the background (~17 min): `./venv/bin/pytest -q` — expect 0 failures; report the count.
- [ ] **Step 3:** Phone walk-through at 360px with the existing harness (port 5055), in EN and AF: Home; register (team state with "Make the roster", and the leave picker open); team in select mode (bulk bar); Menu; Settings; a ward of a departmental facility with a long name; print preview of the register. Check each against Review Focus 1–4 and save the screenshots to the scratchpad.
- [ ] **Step 4:** Run the `web-design-guidelines` audit on the changed templates and CSS. Fix the findings, re-run Task 2–4 tests, and commit `fix(web): guidelines audit for the navigation frame`.
- [ ] **Step 5:** Mark the spec's Status line "built", and commit.
