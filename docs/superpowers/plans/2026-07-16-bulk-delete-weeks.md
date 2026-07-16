# Bulk-Delete Saved Weeks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Saved weeks list page gains a server-rendered selection mode (select one-by-one, select all) and a one-confirm bulk delete, per the approved spec `docs/superpowers/specs/2026-07-16-bulk-delete-weeks-design.md`.

**Architecture:** Selection mode is a query-param state (`?select=1`, `&all=1`) rendered by the existing `weeks` view — zero JavaScript. The selection form submits via GET to a new `weeks_delete` route whose GET renders a confirm page (mirroring the single-week delete) and whose POST deletes through one new transactional store call, audits per week, flashes the count, and redirects back. The existing single `delete_roster` becomes a wrapper over the new bulk function so exactly one DELETE statement exists.

**Tech Stack:** Flask + Jinja2 (server-rendered), psycopg3 against local Supabase Postgres, pytest.

## Global Constraints

- Always use the existing venv: `./venv/bin/python -m pytest …`, `./venv/bin/black`, `./venv/bin/ruff`, `./venv/bin/mypy`. Never install anything.
- Tests need the local Supabase stack running (`colima start && supabase start` if `pytest` exits with "test database is not reachable").
- Working branch: `feat/bulk-delete-weeks` (already created; spec committed on it). Never commit to `main`.
- All user-facing copy has `en` and `af` entries in `web/i18n.py`'s catalog; new `af` strings get a trailing `# review` comment (Primus reviews Afrikaans copy).
- Code must stay clean under `black` (88 cols), `ruff` (E, F, I), and `mypy --strict`. Type hints everywhere.
- No JavaScript anywhere in this feature (spec decision 3).
- Comment the *why* on non-obvious domain rules, referencing the spec/checklist as the codebase does.
- Working directory for all commands: the repo root `/Users/primus.hq/Tech Projects/nurse-roster` (quote the path — it contains a space).

---

### Task 1: Store — `delete_rosters` (bulk) with `delete_roster` as a wrapper

**Files:**
- Modify: `app/store.py:637-658` (replace `delete_roster`, add `delete_rosters` beside it)
- Test: `tests/test_roster_store.py` (append after `test_delete_roster_leaves_cold_start_streaks`, line 188)

**Interfaces:**
- Consumes: existing `store.save_roster`, `store.list_roster_weeks`, module-private `_as_date`, test helpers `_output`/`_SUN`/`_WORK_WEEK` already in the test file.
- Produces: `delete_rosters(conn: Connection, department_id: int, week_starts: list[datetime.date]) -> list[datetime.date]` — returns the weeks actually deleted, ascending; empty input → `[]` without touching the database. `delete_roster(conn, department_id, week_start) -> None` keeps its exact current contract (`KeyError` when the week was never saved). Task 3's view calls `delete_rosters`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_roster_store.py` (the file's existing `conn` fixture seeds facility/department id 1; ids restart per test):

```python
# --- deleting several weeks at once (bulk delete, spec 2026-07-16) ----------


def test_delete_rosters_removes_exactly_the_given_weeks(
    conn: store.Connection,
) -> None:
    """Only the listed weeks go; the rest — and their grid rows — survive."""
    week2 = _SUN + datetime.timedelta(days=7)
    week3 = _SUN + datetime.timedelta(days=14)
    for week in (_SUN, week2, week3):
        store.save_roster(conn, 1, _output(week, streak=0))

    deleted = store.delete_rosters(conn, 1, [week3, _SUN])

    assert deleted == [_SUN, week3]  # ascending, regardless of input order
    assert store.list_roster_weeks(conn, 1) == [week2]
    # The two weeks' grid rows cascaded away; one week x 7 days remains.
    cells = conn.execute("SELECT count(*) FROM roster_cell").fetchone()
    assert cells is not None and int(cells[0]) == 7


def test_delete_rosters_ignores_unknown_weeks(conn: store.Connection) -> None:
    """A week already gone (double submit) shrinks the result, never errors."""
    store.save_roster(conn, 1, _output(_SUN, streak=0))

    deleted = store.delete_rosters(
        conn, 1, [_SUN, _SUN + datetime.timedelta(days=7)]
    )

    assert deleted == [_SUN]
    assert store.list_roster_weeks(conn, 1) == []


def test_delete_rosters_empty_input_is_a_noop(conn: store.Connection) -> None:
    store.save_roster(conn, 1, _output(_SUN, streak=0))
    assert store.delete_rosters(conn, 1, []) == []
    assert store.list_roster_weeks(conn, 1) == [_SUN]


def test_delete_rosters_is_department_scoped(conn: store.Connection) -> None:
    """The same week in another department is untouched (tenant safety)."""
    store.save_combined_facility(
        conn, OWNER, "Other HC", [Nurse("B. Naris", Rank.RN)]
    )  # facility/department id 2
    store.save_roster(conn, 1, _output(_SUN, streak=0))
    store.save_roster(conn, 2, _output(_SUN, streak=0))

    assert store.delete_rosters(conn, 1, [_SUN]) == [_SUN]

    assert store.list_roster_weeks(conn, 1) == []
    assert store.list_roster_weeks(conn, 2) == [_SUN]
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `./venv/bin/python -m pytest tests/test_roster_store.py -k delete_rosters -v`
Expected: 4 FAILED with `AttributeError: module 'app.store' has no attribute 'delete_rosters'`

- [ ] **Step 3: Implement — add `delete_rosters`, rewrite `delete_roster` as a wrapper**

In `app/store.py`, replace the whole existing `delete_roster` function (lines 637–658) with:

```python
def delete_roster(
    conn: Connection, department_id: int, week_start: datetime.date
) -> None:
    """Delete one saved week so the in-charge can generate it again.

    A thin wrapper over :func:`delete_rosters` — one DELETE statement in the
    codebase (the one-source-of-truth rule applied to SQL). The nurse rows'
    cold-start ``carry_over_streak`` values are untouched: if the deleted week
    was the department's only one, the next generate falls back to the streaks
    entered at team setup, exactly as before the first generate (see
    :func:`app.service._seam_inputs_for`). Raises ``KeyError`` if that week was
    never saved — never a silent no-op.
    """
    if not delete_rosters(conn, department_id, [week_start]):
        raise KeyError(
            f"no roster for department {department_id} "
            f"for the week of {week_start.isoformat()}"
        )


def delete_rosters(
    conn: Connection, department_id: int, week_starts: list[datetime.date]
) -> list[datetime.date]:
    """Delete several saved weeks at once; return the weeks actually deleted.

    One transaction, one statement — the per-nurse summary and grid rows
    CASCADE with each roster row (the migration's ``on delete cascade`` FKs).
    ``RETURNING`` makes the operation self-reporting: the caller's flash count
    and audit trail reflect what the database did, not what a form claimed, so
    a double submit yields a smaller list, never an error (spec 2026-07-16).
    Weeks never saved are simply absent from the result; an empty input
    returns ``[]`` without touching the database.
    """
    if not week_starts:
        return []
    with conn.transaction():
        rows = conn.execute(
            "DELETE FROM roster "
            "WHERE department_id = %s AND week_start = ANY(%s) "
            "RETURNING week_start",
            (department_id, week_starts),
        ).fetchall()
    return sorted(_as_date(row[0]) for row in rows)
```

- [ ] **Step 4: Run the whole store test module to verify new and old behaviour**

Run: `./venv/bin/python -m pytest tests/test_roster_store.py -v`
Expected: ALL PASS — including the three pre-existing `delete_roster` tests (KeyError contract, cascade, cold-start streaks), which prove the wrapper preserved the single-delete contract.

- [ ] **Step 5: Commit**

```bash
git add app/store.py tests/test_roster_store.py
git commit -m "feat(store): bulk delete_rosters; single delete becomes a wrapper"
```

---

### Task 2: Bulk-delete route (GET confirm page) + template + copy

**Files:**
- Modify: `web/views.py` (new route directly after `roster_delete`, which ends at line 410)
- Create: `web/templates/weeks_delete.html`
- Modify: `web/i18n.py` (new keys after `"flash.week_deleted"`, whose dict entry ends at line 1014)
- Modify: `web/static/style.css` (one block after `.card a .icon` at line 531)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `store.delete_rosters` from Task 1 (not called yet — this task is GET-only); existing helpers `_resolve_department_or_404`, `_parse_week_or_404`, `_unit_url`, `get_connection`, `i18n.translate`, the `t()`/`csrf_token()` template globals, `icon`/`unit_name` macros, `flash`.
- Produces: endpoint `pages.weeks_delete` at `/facility/<name>/weeks/delete` (+ `/d/<department>/` variant), GET only for now; template `weeks_delete.html` taking `facility`, `week_starts: list[datetime.date]`, `confirm_label: str`; view helper `_bulk_confirm_label(n: int) -> str`; i18n keys `weeks_delete.*`, `flash.weeks_deleted*`, `flash.no_weeks_selected`; CSS classes `.card-select` / `.card-static`; test helper `_save_extra_week(db, week)` and constants `_SUNDAY2`/`_SUNDAY3` that Tasks 3–4 reuse. Task 3 adds POST to this same route; Task 4's form targets `pages.weeks_delete`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_web.py`, add module-level constants right after `_SUNDAY` (line 40) and a helper after the `client` fixture (after line 89):

```python
_SUNDAY2 = "2026-06-07"  # the Sundays after _SUNDAY, for multi-week tests
_SUNDAY3 = "2026-06-14"
```

```python
def _save_extra_week(db: str, week: str) -> None:
    """Store another week directly — no solve, so multi-week tests stay fast.

    Roster rows are snapshots with no FK to the team (see
    test_removing_a_nurse_leaves_past_rosters_intact in test_roster_store), so
    a minimal one-nurse grid is enough for list/delete flows.
    """
    conn = store.connect(db)
    store.save_roster(
        conn,
        1,  # the seeded facility's department id (TRUNCATE ... RESTART IDENTITY)
        RosterOutput(
            week_start=datetime.date.fromisoformat(week),
            grid={"RN1": [ShiftState.FULL] * 5 + [ShiftState.REST] * 2},
            weekly_hours={"RN1": 55},
            ending_streak={"RN1": 0},
            coverage=[],
            warnings=[],
        ),
    )
    conn.close()
```

Then add the tests at the end of the file's week-delete section (after `test_roster_page_links_to_week_delete`, line 1902):

```python
# --- bulk-deleting saved weeks (selection mode, spec 2026-07-16) ------------


def test_weeks_delete_confirm_lists_only_existing_selected_weeks(
    client: FlaskClient, db: str
) -> None:
    """The confirm page shows exactly the selected weeks that exist; a week
    never saved is dropped, not an error (it may have raced away)."""
    _save_extra_week(db, _SUNDAY2)
    resp = client.get(
        "/facility/Aranos/weeks/delete"
        f"?weeks={_SUNDAY}&weeks={_SUNDAY2}&weeks=2030-01-05"
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Sun 31 May 2026" in body
    assert "Sun 07 Jun 2026" in body
    assert "2030" not in body
    # The POST form re-carries exactly the confirmed set as hidden inputs.
    assert body.count('name="weeks"') == 2
    assert "Delete 2 weeks" in body
    # The warning and the seam consequence are on the page.
    assert "cannot be undone" in body
    assert "carry-over" in body


def test_weeks_delete_confirm_single_week_uses_singular_copy(
    client: FlaskClient,
) -> None:
    body = client.get(
        f"/facility/Aranos/weeks/delete?weeks={_SUNDAY}"
    ).get_data(as_text=True)
    assert "Delete 1 week" in body
    assert "Delete 1 weeks" not in body


def test_weeks_delete_confirm_malformed_date_is_404(client: FlaskClient) -> None:
    resp = client.get("/facility/Aranos/weeks/delete?weeks=not-a-date")
    assert resp.status_code == 404


def test_weeks_delete_confirm_empty_selection_bounces_back(
    client: FlaskClient,
) -> None:
    """Nothing selected (or everything already gone) returns to selection
    mode with a flash — never an error page or an empty confirm."""
    resp = client.get("/facility/Aranos/weeks/delete")
    assert resp.status_code == 302
    assert "/facility/Aranos/weeks?select=1" in resp.headers["Location"]


def test_weeks_delete_unknown_facility_is_404(client: FlaskClient) -> None:
    resp = client.get(f"/facility/Nope/weeks/delete?weeks={_SUNDAY}")
    assert resp.status_code == 404
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `./venv/bin/python -m pytest tests/test_web.py -k weeks_delete -v`
Expected: 5 FAILED — 404s where 200/302 expected (`pages.weeks_delete` does not exist yet; note Flask returns 404, so the two `_is_404` tests may pass vacuously — confirm the other three fail before proceeding).

- [ ] **Step 3: Add the i18n keys**

In `web/i18n.py`, insert directly after the `"flash.week_deleted"` entry (its closing `},` is line 1014):

```python
    # --- bulk-delete saved weeks (selection mode on the weeks list) ---
    "weeks_delete.title": {
        "en": "Delete selected weeks",
        "af": "Skrap gekose weke",  # review
    },
    "weeks_delete.warning": {
        "en": (
            "This removes the saved rosters for the weeks below so you can "
            "generate them again. This cannot be undone."
        ),
        "af": (
            "Dit verwyder die gestoorde roosters vir die weke hieronder sodat "
            "jy hulle weer kan skep. Dit kan nie ontdoen word nie."
        ),  # review
    },
    "weeks_delete.seam_note": {
        "en": (
            "When you regenerate, each week uses the week before it for "
            "carry-over. Deleting older weeks leaves gaps, and generating past "
            "a gap will ask you to enter carry-over afresh."
        ),
        "af": (
            "Wanneer jy weer skep, gebruik elke week die week daarvoor vir "
            "oordrag. Om ouer weke te skrap laat gapings, en om verby 'n "
            "gaping te skep sal vra dat jy oordrag opnuut invoer."
        ),  # review
    },
    "weeks_delete.confirm_button_one": {
        "en": "Delete 1 week",
        "af": "Skrap 1 week",  # review
    },
    "weeks_delete.confirm_button": {
        "en": "Delete {n} weeks",
        "af": "Skrap {n} weke",  # review
    },
    "flash.weeks_deleted_one": {
        "en": "1 week deleted. You can generate it again whenever you're ready.",
        "af": "1 week geskrap. Jy kan dit weer skep wanneer jy gereed is.",  # review
    },
    "flash.weeks_deleted": {
        "en": (
            "{n} weeks deleted. You can generate them again whenever "
            "you're ready."
        ),
        "af": (
            "{n} weke geskrap. Jy kan hulle weer skep wanneer jy gereed is."
        ),  # review
    },
    "flash.no_weeks_selected": {
        "en": "No weeks selected.",
        "af": "Geen weke gekies nie.",  # review
    },
```

(The existing `test_every_catalog_entry_has_all_supported_languages` in `tests/test_i18n.py` covers en/af completeness automatically.)

- [ ] **Step 4: Add the route (GET only in this task) and its label helper**

In `web/views.py`, insert directly after `roster_delete` (after line 410):

```python
@bp.route("/facility/<name>/weeks/delete")
@bp.route("/facility/<name>/d/<department>/weeks/delete")
def weeks_delete(name: str, department: str | None = None) -> ResponseReturnValue:
    """Confirm deleting several saved weeks at once (spec 2026-07-16).

    The selection form on the weeks page submits via GET, so the selection
    arrives as repeated ``weeks`` query params — the same GET-confirm shape as
    the single-week delete. Malformed dates 404 (the `_parse_week_or_404`
    posture); weeks that don't exist are dropped rather than erroring (they
    may have been deleted in another tab); an empty surviving selection
    bounces back to selection mode with a flash, never an empty confirm page.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    selected = sorted({_parse_week_or_404(v) for v in request.args.getlist("weeks")})
    saved = set(store.list_roster_weeks(conn, fac.id))
    existing = [w for w in selected if w in saved]
    if not existing:
        flash(i18n.translate("flash.no_weeks_selected", g.lang), "warning")
        return redirect(_unit_url("pages.weeks", fac, select="1"))
    return render_template(
        "weeks_delete.html",
        facility=fac,
        week_starts=existing,
        confirm_label=_bulk_confirm_label(len(existing)),
    )


def _bulk_confirm_label(n: int) -> str:
    """The confirm button copy — the catalog has no plural machinery, so the
    singular is its own key (a "(s)" suffix fails the plain-language bar)."""
    if n == 1:
        return i18n.translate("weeks_delete.confirm_button_one", g.lang)
    return i18n.translate("weeks_delete.confirm_button", g.lang).format(n=n)
```

- [ ] **Step 5: Create the confirm template**

Create `web/templates/weeks_delete.html` (mirrors `week_delete.html`):

```jinja
{% extends "base.html" %}
{% from "_icons.html" import icon %}
{% from "_unit_header.html" import unit_name %}
{% block title %}{{ t('weeks_delete.title') }}{% endblock %}
{% block robots %}noindex, follow{% endblock %}
{% block content %}
  <a
    class="back-link"
    href="{{ url_for('pages.weeks', select=1, **facility.url_kwargs) }}"
  >
    {{ icon('chevron-right', 18) }} {{ t('action.back') }}
  </a>

  <h1>{{ t('weeks_delete.title') }}</h1>
  <p class="muted">{{ unit_name(facility) }}</p>

  <div class="banner-warn">
    <span class="ico">{{ icon("alert", 22) }}</span>
    <span>{{ t('weeks_delete.warning') }}</span>
  </div>

  <p class="muted">{{ t('weeks_delete.seam_note') }}</p>

  <ul class="cards">
    {% for week_start in week_starts %}
      <li class="card">
        <span class="card-static">
          {{ icon('calendar', 18) }}
          {{ t('week.of') }} {{ week_start.strftime('%a %d %b %Y') }}
        </span>
      </li>
    {% endfor %}
  </ul>

  {# A week is regenerable in one tap, so a confirm page + CSRF is enough —
     the same reasoning as the single-week delete. #}
  <form
    class="form"
    method="post"
    action="{{ url_for('pages.weeks_delete', **facility.url_kwargs) }}"
  >
    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}" />
    {% for week_start in week_starts %}
      <input type="hidden" name="weeks" value="{{ week_start.isoformat() }}" />
    {% endfor %}
    <div class="action-bar">
      <button type="submit" class="btn danger">{{ confirm_label }}</button>
      <a
        class="btn btn-secondary"
        href="{{ url_for('pages.weeks', **facility.url_kwargs) }}"
      >
        {{ t('action.cancel') }}
      </a>
    </div>
  </form>
{% endblock %}
```

- [ ] **Step 6: Add the card CSS (both selection-mode classes, used here and in Task 4)**

In `web/static/style.css`, insert directly after `.card a .icon { color: var(--color-primary); }` (line 531):

```css
/* Selection mode / confirm list (bulk delete): the same tappable row shape,
   as a checkbox label (.card-select) or a non-interactive row (.card-static). */
.card .card-select,
.card .card-static {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  min-height: var(--tap-min);
  padding: var(--space-4);
  background: var(--color-surface);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-1);
  color: var(--color-ink);
  font-weight: 600;
}
.card .card-select { cursor: pointer; }
.card .card-select:active { background: var(--surface-hover); }
.card .card-select input[type="checkbox"] {
  width: 1.4rem;
  height: 1.4rem;
  accent-color: var(--color-primary);
}
.card .card-select .icon,
.card .card-static .icon { color: var(--color-primary); }
```

- [ ] **Step 7: Run the new tests to verify they pass**

Run: `./venv/bin/python -m pytest tests/test_web.py -k weeks_delete -v`
Expected: 5 PASS. Note: the POST in Task 3 doesn't exist yet, so only GET paths are exercised here.

Also run: `./venv/bin/python -m pytest tests/test_i18n.py -v`
Expected: PASS (new keys complete in both languages).

- [ ] **Step 8: Commit**

```bash
git add web/views.py web/templates/weeks_delete.html web/i18n.py web/static/style.css tests/test_web.py
git commit -m "feat(web): bulk-delete confirm page for saved weeks (GET)"
```

---

### Task 3: Bulk-delete POST — transactional delete, per-week audit, honest flash

**Files:**
- Modify: `web/views.py` (the `weeks_delete` route from Task 2)
- Modify: `tests/test_auth.py:182-201` (one assertion added to the existing isolation test)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `store.delete_rosters` (Task 1), `_audit` (existing, `views.py:1258`), the `weeks_delete` route and `_save_extra_week`/`_SUNDAY2`/`_SUNDAY3` from Task 2, `logging_config.logger` (already imported in `tests/test_web.py` line 35).
- Produces: the completed POST flow of `pages.weeks_delete` — Task 4's UI relies on the full round trip. No new names.

- [ ] **Step 1: Write the failing tests**

Append to the bulk-delete section of `tests/test_web.py`:

```python
def test_weeks_bulk_delete_post_deletes_selected_and_flashes_count(
    client: FlaskClient, db: str
) -> None:
    """The full bulk round trip: two of three weeks go, the third survives."""
    _save_extra_week(db, _SUNDAY2)
    _save_extra_week(db, _SUNDAY3)

    resp = client.post(
        "/facility/Aranos/weeks/delete",
        data={"weeks": [_SUNDAY, _SUNDAY3]},
        follow_redirects=True,
    )

    assert resp.status_code == 200
    assert "2 weeks deleted" in resp.get_data(as_text=True)
    assert client.get(f"/facility/Aranos/week/{_SUNDAY}").status_code == 404
    assert client.get(f"/facility/Aranos/week/{_SUNDAY3}").status_code == 404
    assert client.get(f"/facility/Aranos/week/{_SUNDAY2}").status_code == 200


def test_weeks_bulk_delete_post_single_week_uses_singular_flash(
    client: FlaskClient,
) -> None:
    resp = client.post(
        "/facility/Aranos/weeks/delete",
        data={"weeks": [_SUNDAY]},
        follow_redirects=True,
    )
    assert "1 week deleted" in resp.get_data(as_text=True)


def test_weeks_bulk_delete_post_stale_selection_is_graceful(
    client: FlaskClient,
) -> None:
    """A double submit (weeks already gone) flashes, never errors (spec)."""
    first = client.post(
        "/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]}
    )
    assert first.status_code == 302

    resp = client.post(
        "/facility/Aranos/weeks/delete",
        data={"weeks": [_SUNDAY]},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "No weeks selected" in resp.get_data(as_text=True)


def test_weeks_bulk_delete_audits_each_deleted_week(client: FlaskClient) -> None:
    """One audit event per deleted week — same verb as the single delete, so
    the trail stays uniformly per-week (checklist §8)."""
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Capture()
    logging_config.logger.addHandler(handler)
    try:
        resp = client.post(
            "/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]}
        )
    finally:
        logging_config.logger.removeHandler(handler)

    assert resp.status_code == 302
    audits = [r for r in records if getattr(r, "action", None) == "roster.delete"]
    assert [getattr(r, "week", None) for r in audits] == [_SUNDAY]


def test_weeks_bulk_delete_requires_a_csrf_token(db: str) -> None:
    """The app-wide CSRF guard covers the new POST (it is not exempt)."""
    app = create_app(db)
    app.config["LOGIN_DISABLED"] = True  # wall off; CSRF stays ON
    resp = app.test_client().post(
        "/facility/Aranos/weeks/delete", data={"weeks": [_SUNDAY]}
    )
    assert resp.status_code == 403
```

And in `tests/test_auth.py`, extend `test_one_owner_cannot_see_anothers_facility` (line 182) — add as the last line of the test, after the existing `assert client_b.get("/facility/Aranos%20HC").status_code == 404`:

```python
    # The bulk-delete route resolves through the same owner scoping.
    assert (
        client_b.get(
            "/facility/Aranos%20HC/weeks/delete?weeks=2026-05-31"
        ).status_code
        == 404
    )
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `./venv/bin/python -m pytest tests/test_web.py -k weeks_bulk_delete -v`
Expected: 5 FAILED with 405 METHOD NOT ALLOWED responses (the route only accepts GET so far).

- [ ] **Step 3: Add POST to the route**

In `web/views.py`, replace the two route decorators and the body of `weeks_delete` from Task 2 with:

```python
@bp.route("/facility/<name>/weeks/delete", methods=["GET", "POST"])
@bp.route(
    "/facility/<name>/d/<department>/weeks/delete", methods=["GET", "POST"]
)
def weeks_delete(name: str, department: str | None = None) -> ResponseReturnValue:
    """Delete several saved weeks at once, after one confirm page (spec
    2026-07-16).

    The selection form on the weeks page submits via GET, so the selection
    arrives as repeated ``weeks`` query params — the same GET-confirm shape as
    the single-week delete; the confirm page re-carries the set as hidden
    fields for the POST. Malformed dates 404 (the `_parse_week_or_404`
    posture); weeks that don't exist are dropped rather than erroring (they
    may have been deleted in another tab); an empty surviving selection
    bounces back with a flash, never an empty confirm or an error page. The
    POST deletes in one transaction and audits/flash-counts what the database
    reports deleted, not what the form claimed.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    raw = (
        request.form.getlist("weeks")
        if request.method == "POST"
        else request.args.getlist("weeks")
    )
    selected = sorted({_parse_week_or_404(v) for v in raw})
    saved = set(store.list_roster_weeks(conn, fac.id))
    existing = [w for w in selected if w in saved]

    if request.method != "POST":
        if not existing:
            flash(i18n.translate("flash.no_weeks_selected", g.lang), "warning")
            return redirect(_unit_url("pages.weeks", fac, select="1"))
        return render_template(
            "weeks_delete.html",
            facility=fac,
            week_starts=existing,
            confirm_label=_bulk_confirm_label(len(existing)),
        )

    deleted = store.delete_rosters(conn, fac.id, existing)
    if not deleted:
        flash(i18n.translate("flash.no_weeks_selected", g.lang), "warning")
        return redirect(_unit_url("pages.weeks", fac))
    for week_start in deleted:
        _audit("roster.delete", fac.id, week_start)
    key = "flash.weeks_deleted_one" if len(deleted) == 1 else "flash.weeks_deleted"
    flash(i18n.translate(key, g.lang).format(n=len(deleted)), "success")
    return redirect(_unit_url("pages.weeks", fac))
```

(`_bulk_confirm_label` from Task 2 is unchanged.)

- [ ] **Step 4: Run the tests to verify they pass**

Run: `./venv/bin/python -m pytest tests/test_web.py -k "weeks_delete or weeks_bulk_delete" -v`
Expected: all 10 PASS.

Run: `./venv/bin/python -m pytest tests/test_auth.py::test_one_owner_cannot_see_anothers_facility -v`
Expected: PASS (needs the local Supabase auth stack, same as the rest of that file).

- [ ] **Step 5: Commit**

```bash
git add web/views.py tests/test_web.py tests/test_auth.py
git commit -m "feat(web): bulk-delete POST — one transaction, per-week audit, honest count"
```

---

### Task 4: Selection mode on the Saved weeks page

**Files:**
- Modify: `web/views.py:308-316` (the `weeks` view)
- Modify: `web/templates/weeks.html` (full rewrite below)
- Modify: `web/i18n.py` (four keys after `"saved_weeks.empty"`'s entry, which starts at line 331)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: endpoint `pages.weeks_delete` (Tasks 2–3), CSS `.card-select` (Task 2), `_save_extra_week`/`_SUNDAY2` (Task 2), existing `section-row`/`quiet-link`/`cards` CSS, `t()` global, `icon`/`unit_name` macros.
- Produces: `weeks.html` selection mode driven by template vars `select_mode: bool` and `preselect_all: bool`; i18n keys `saved_weeks.select`, `saved_weeks.select_all`, `saved_weeks.clear_all`, `saved_weeks.delete_selected`. Nothing later depends on this task.

- [ ] **Step 1: Write the failing tests**

Append to the bulk-delete section of `tests/test_web.py`:

```python
def test_weeks_page_offers_select_and_keeps_links_in_normal_mode(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/weeks").get_data(as_text=True)
    assert "weeks?select=1" in body  # the Select toggle
    assert f'href="/facility/Aranos/week/{_SUNDAY}"' in body  # cards still links
    assert 'type="checkbox"' not in body


def test_weeks_selection_mode_swaps_links_for_checkboxes(
    client: FlaskClient,
) -> None:
    body = client.get("/facility/Aranos/weeks?select=1").get_data(as_text=True)
    assert f'value="{_SUNDAY}"' in body
    assert 'type="checkbox"' in body
    assert "checked" not in body  # nothing preselected without &all=1
    assert f'href="/facility/Aranos/week/{_SUNDAY}"' not in body  # not links now
    assert "/facility/Aranos/weeks/delete" in body  # the form target
    assert "Select all" in body
    assert "Cancel" in body


def test_weeks_select_all_prechecks_every_box_and_offers_clear(
    client: FlaskClient, db: str
) -> None:
    _save_extra_week(db, _SUNDAY2)
    body = client.get(
        "/facility/Aranos/weeks?select=1&all=1"
    ).get_data(as_text=True)
    assert body.count("checked") == 2
    assert "Clear all" in body
    assert "Select all" not in body


def test_weeks_page_without_weeks_offers_no_select(client: FlaskClient) -> None:
    """An empty list has nothing to select — the toggle would be noise."""
    assert cli.main(["--db", client.application.config["DATABASE_URL"],
                     "add-facility", "Empty"]) == 0
    body = client.get("/facility/Empty/weeks").get_data(as_text=True)
    assert "select=1" not in body
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `./venv/bin/python -m pytest tests/test_web.py -k "weeks_page or weeks_select" -v`
Expected: the three selection-mode tests FAIL (no checkboxes/toggle yet); if `test_weeks_page_offers_select_and_keeps_links_in_normal_mode` fails only on the missing toggle, that's the expected shape.

- [ ] **Step 3: Add the i18n keys**

In `web/i18n.py`, insert directly after the `"saved_weeks.empty"` entry (its closing `},` — the entry starting at line 331):

```python
    "saved_weeks.select": {"en": "Select", "af": "Kies"},  # review
    "saved_weeks.select_all": {"en": "Select all", "af": "Kies almal"},  # review
    "saved_weeks.clear_all": {"en": "Clear all", "af": "Ontkies almal"},  # review
    "saved_weeks.delete_selected": {
        "en": "Delete selected…",
        "af": "Skrap gekose…",  # review
    },
```

- [ ] **Step 4: Extend the `weeks` view**

In `web/views.py`, replace the `weeks` view (lines 308–316) with:

```python
@bp.route("/facility/<name>/weeks")
@bp.route("/facility/<name>/d/<department>/weeks")
def weeks(name: str, department: str | None = None) -> str:
    """Every saved week for a facility, on its own page (lifted off the hub).

    ``?select=1`` re-renders the same list in selection mode — checkboxes in a
    form targeting the bulk delete — and ``&all=1`` renders every box
    pre-checked. Selection is server-rendered state, not JavaScript, so the
    flow works on any phone (checklist §11; spec 2026-07-16).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    preselect_all = request.args.get("all") == "1"
    return render_template(
        "weeks.html",
        facility=fac,
        weeks=store.list_roster_weeks(conn, fac.id),
        select_mode=request.args.get("select") == "1" or preselect_all,
        preselect_all=preselect_all,
    )
```

- [ ] **Step 5: Rewrite the template**

Replace the whole of `web/templates/weeks.html` with:

```jinja
{% extends "base.html" %}
{% from "_icons.html" import icon %}
{% from "_unit_header.html" import unit_name %}
{% block title %}{{ t('saved_weeks.heading') }} &mdash; {{ facility.full_name }}{% endblock %}
{% block content %}
  <a class="back-link" href="{{ url_for('pages.facility', **facility.url_kwargs) }}">
    {{ icon('chevron-right', 18) }} {{ t('action.back') }}
  </a>

  <h1>{{ t('saved_weeks.heading') }}</h1>
  <p class="muted">{{ unit_name(facility) }}</p>

  {% if select_mode and weeks %}
    {# Selection is server-rendered state (?select=1 / &all=1), not JavaScript,
       so bulk delete works on any phone (checklist §11; spec 2026-07-16). #}
    <div class="section-row">
      {% if preselect_all %}
        <a
          class="quiet-link"
          href="{{ url_for('pages.weeks', select=1, **facility.url_kwargs) }}"
        >
          {{ t('saved_weeks.clear_all') }}
        </a>
      {% else %}
        <a
          class="quiet-link"
          href="{{ url_for('pages.weeks', select=1, all=1, **facility.url_kwargs) }}"
        >
          {{ t('saved_weeks.select_all') }}
        </a>
      {% endif %}
      <a
        class="quiet-link"
        href="{{ url_for('pages.weeks', **facility.url_kwargs) }}"
      >
        {{ t('action.cancel') }}
      </a>
    </div>

    <form method="get" action="{{ url_for('pages.weeks_delete', **facility.url_kwargs) }}">
      <ul class="cards">
        {% for week in weeks %}
          <li class="card">
            <label class="card-select">
              <input
                type="checkbox"
                name="weeks"
                value="{{ week.isoformat() }}"
                {% if preselect_all %}checked{% endif %}
              />
              {{ icon('calendar', 18) }}
              {{ t('week.of') }} {{ week.strftime('%a %d %b %Y') }}
            </label>
          </li>
        {% endfor %}
      </ul>
      <div class="action-bar">
        <button type="submit" class="btn danger">
          {{ t('saved_weeks.delete_selected') }}
        </button>
      </div>
    </form>
  {% elif weeks %}
    <div class="section-row">
      <span></span>
      <a
        class="quiet-link"
        href="{{ url_for('pages.weeks', select=1, **facility.url_kwargs) }}"
      >
        {{ t('saved_weeks.select') }}
      </a>
    </div>
    <ul class="cards">
      {% for week in weeks %}
        <li class="card">
          <a href="{{ url_for('pages.roster', week=week.isoformat(), **facility.url_kwargs) }}">
            {{ icon('calendar', 18) }}
            {{ t('week.of') }} {{ week.strftime('%a %d %b %Y') }}
            <span class="chev" aria-hidden="true">{{ icon('chevron-right', 18) }}</span>
          </a>
        </li>
      {% endfor %}
    </ul>
  {% else %}
    <div class="empty-state empty-state-small">
      {{ icon('calendar', 28) }}
      <p class="muted">{{ t('saved_weeks.empty') }}</p>
    </div>
  {% endif %}
{% endblock %}
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `./venv/bin/python -m pytest tests/test_web.py -k "weeks_page or weeks_select or weeks_delete or weeks_bulk_delete" -v`
Expected: all PASS (the whole feature's web surface).

Run: `./venv/bin/python -m pytest tests/test_i18n.py -v`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add web/views.py web/templates/weeks.html web/i18n.py tests/test_web.py
git commit -m "feat(web): selection mode on the saved-weeks list (select / select all)"
```

---

### Task 5: Full-suite gates and live verification

**Files:**
- No new files; fixes only if a gate fails.

**Interfaces:**
- Consumes: everything above.
- Produces: a branch ready for PR.

- [ ] **Step 1: Formatter, linter, types**

```bash
./venv/bin/black app web tests
./venv/bin/ruff check app web tests
./venv/bin/mypy app web tests
```
Expected: black "unchanged" (or reformats to commit), ruff clean, mypy clean. Fix anything flagged before proceeding.

- [ ] **Step 2: Full test suite**

Run: `./venv/bin/python -m pytest`
Expected: ALL PASS (436+ tests). The solver-backed tests make this take several minutes — that is normal.

- [ ] **Step 3: Verify in the real app (use the `verify` skill / project run pattern)**

Start the app against the local dev database and click through: weeks list → Select → tick two weeks → Select all → Clear all → Delete selected → confirm page copy (count, warning, seam note) → delete → flash + list updated → repeat with one week (singular copy) → back button after delete (no error). Also switch language to Afrikaans and re-check the new copy renders.

- [ ] **Step 4: Commit any verification fixes, push, open the PR**

```bash
git push -u origin feat/bulk-delete-weeks
gh pr create --title "Bulk-delete saved weeks (selection mode)" --body "..."
```
PR body: summarize the spec decisions (server-rendered selection mode, GET-confirm → POST, `delete_rosters` with RETURNING, per-week audit), link `docs/superpowers/specs/2026-07-16-bulk-delete-weeks-design.md`, list the new tests, and flag the `# review` Afrikaans strings for Primus. End with the standard generated-with footer.
