# Facility Departments (facility_group label) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a nurse-in-charge who runs several departments group her roster units under their shared facility — one optional `facility_group` label, display metadata only, identity untouched.

**Architecture:** A row in `facility` is a roster unit. One nullable text column names the larger facility it belongs to; the store carries it, the facilities list groups by it, forms collect and edit it, and headers/print show `"Group — Name"` via a single `display_name` property. No change to identity (`unique (owner_id, name)`), URLs, RLS, or the engine.

**Tech Stack:** Python 3.14 / Flask / psycopg 3 / Supabase Postgres (local stack for tests) / Jinja2 / pytest.

**Spec:** `docs/superpowers/specs/2026-07-08-facility-departments-design.md` (approved 2026-07-08).

## Global Constraints

- Branch: `feat/facility-departments`. Never commit to `main`.
- Always use the project venv: `./venv/bin/pytest`, `./venv/bin/black`, `./venv/bin/ruff`, `./venv/bin/mypy`. Never install anything globally.
- Tests need the local Supabase stack: `colima start && supabase start` (conftest exits with a hint if it's down).
- Column: `facility_group text`, nullable, no default. Identity constraint `unique (owner_id, name)` UNCHANGED.
- List order: `ORDER BY facility_group NULLS FIRST, name` — ungrouped units first (today's look), grouped clusters after.
- Display form: `f"{facility_group} — {name}"` (spaced em dash) when grouped, else `name`. One source of truth: `StoredFacility.display_name`.
- Web boundary normalisation: submitted empty/whitespace label → `None`, never `''`.
- Form field name (HTML + POST key): `facility_group`.
- i18n: every new key gets `en` AND `af` (Afrikaans is a first draft for Primus to correct — match the existing catalog's tone).
- mypy runs `strict`; type hints everywhere. black line length 88.
- The engine (`engine/`) must not change. `app/cli.py` and `app/service.py` must not change **behavior** (cli's positional `save_facility` call keeps working because the new parameter is keyword-only with a default). *Amended during Task 3:* cli.py's `list-facilities` handler also unpacks `list_facilities` 2-tuples — the plan missed that caller; the mechanical unpack widening there is authorized (no feature change).

**Deployment note (post-merge, not part of this plan's tasks):** apply the migration to the hosted Supabase project (`supabase db push`) BEFORE deploying the code to Render — the new store SELECTs the column and would 500 against an unmigrated database.

---

### Task 1: Schema migration

**Files:**
- Create: `supabase/migrations/20260708120000_add_facility_group.sql`

**Interfaces:**
- Produces: column `public.facility.facility_group text` (nullable) that every later task reads/writes.

- [ ] **Step 1: Write the migration**

```sql
-- Departments ruling (docs/superpowers/specs/2026-07-08-facility-departments-design.md):
-- a row in facility is a roster unit; facility_group optionally names the larger
-- facility the unit belongs to ("Katutura Health Centre" for its Maternity unit).
-- Display metadata ONLY — identity stays (owner_id, name), so no constraint,
-- index, RLS, or grant change. NULL = a standalone facility (today's default).

alter table public.facility add column facility_group text;
```

- [ ] **Step 2: Apply it to the local stack**

Run: `supabase migration up`
Expected: `Applying migration 20260708120000_add_facility_group.sql...` then success. (If the stack is down: `colima start && supabase start` first. `supabase db reset` also works but wipes local data.)

- [ ] **Step 3: Verify the column exists and is nullable**

Run:
```bash
./venv/bin/python -c "
import psycopg
conn = psycopg.connect('postgresql://postgres:postgres@127.0.0.1:54322/postgres')
print(conn.execute(\"SELECT column_name, is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='facility' AND column_name='facility_group'\").fetchone())
"
```
Expected: `('facility_group', 'YES')`

- [ ] **Step 4: Full suite still green (column is invisible to existing code)**

Run: `./venv/bin/pytest -q`
Expected: all pass (346+ tests).

- [ ] **Step 5: Commit**

```bash
git add supabase/migrations/20260708120000_add_facility_group.sql
git commit -m "feat(db): nullable facility_group on facility — departments as display metadata"
```

---

### Task 2: StoredFacility carries the label + display_name

**Files:**
- Modify: `app/store.py` (StoredFacility dataclass ~line 69; `save_facility` ~line 159; `load_facility` ~line 451; `load_facility_by_name` ~line 463; `_row_to_facility` ~line 683; add `_as_opt_str` beside `_as_str` ~line 761)
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: the `facility_group` column from Task 1.
- Produces: `StoredFacility.facility_group: str | None` (default `None`), `StoredFacility.display_name: str` (property), `save_facility(conn, owner_id, name, config, nurses, *, facility_group: str | None = None) -> int`. Later tasks rely on these exact names.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_store.py`, after `test_list_facilities`)

```python
def test_facility_group_round_trip(conn: store.Connection) -> None:
    """The optional larger-facility label survives save -> load, by id and by name."""
    fid = store.save_facility(
        conn,
        OWNER,
        "Maternity",
        FacilityConfig(),
        _team(),
        facility_group="Katutura Health Centre",
    )
    fac = store.load_facility(conn, fid)
    assert fac.facility_group == "Katutura Health Centre"
    assert fac.display_name == "Katutura Health Centre — Maternity"
    by_name = store.load_facility_by_name(conn, OWNER, "Maternity")
    assert by_name.facility_group == "Katutura Health Centre"


def test_facility_group_defaults_to_none(conn: store.Connection) -> None:
    """A facility saved without a label is standalone: no group, plain display name."""
    fid = store.save_facility(conn, OWNER, "Aranos HC", FacilityConfig(), _team())
    fac = store.load_facility(conn, fid)
    assert fac.facility_group is None
    assert fac.display_name == "Aranos HC"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_store.py::test_facility_group_round_trip tests/test_store.py::test_facility_group_defaults_to_none -v`
Expected: FAIL — `TypeError: save_facility() got an unexpected keyword argument 'facility_group'` and `AttributeError: ... no attribute 'facility_group'`.

- [ ] **Step 3: Implement in `app/store.py`**

Extend the dataclass (new field LAST — frozen dataclass, existing fields have no defaults):

```python
@dataclass(frozen=True)
class StoredFacility:
    """A facility as it lives in the database: its config plus its team.

    ``id`` is the database key; callers pass it back to load or extend the
    facility. ``config`` and ``nurses`` are plain engine types, so a caller can
    build a ``RosterInput`` from a StoredFacility without touching this module.
    ``facility_group`` optionally names the larger facility this roster unit
    belongs to — display metadata only, never identity (departments spec,
    2026-07-08). ``None`` = a standalone facility.
    """

    id: int
    name: str
    config: FacilityConfig
    nurses: list[Nurse]
    facility_group: str | None = None

    @property
    def display_name(self) -> str:
        """Full context for headers and print: "Group — Name", else the name."""
        if self.facility_group:
            return f"{self.facility_group} — {self.name}"
        return self.name
```

`save_facility` — add the keyword-only parameter and column (docstring gains one line: "``facility_group`` optionally names the larger facility this unit belongs to."):

```python
def save_facility(
    conn: Connection,
    owner_id: uuid.UUID,
    name: str,
    config: FacilityConfig,
    nurses: list[Nurse],
    *,
    facility_group: str | None = None,
) -> int:
```

and inside the transaction:

```python
            cursor = conn.execute(
                "INSERT INTO facility (owner_id, name, coverage_target, "
                "coverage_floor, facility_group) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING id",
                (
                    owner_id,
                    name,
                    config.coverage_target,
                    config.coverage_floor,
                    facility_group,
                ),
            )
```

Both loaders select the column — in `load_facility` and `load_facility_by_name` change the SELECT list to:

```python
        "SELECT id, name, coverage_target, coverage_floor, facility_group "
```

`_row_to_facility` reads it:

```python
    return StoredFacility(
        id=facility_id,
        name=_as_str(row[1]),
        config=config,
        nurses=_load_nurses(conn, facility_id),
        facility_group=_as_opt_str(row[4]),
    )
```

New narrowing helper next to `_as_str`:

```python
def _as_opt_str(value: Any) -> str | None:
    """Narrow a nullable text column: None stays None, anything else must be str."""
    return None if value is None else _as_str(value)
```

- [ ] **Step 4: Run the new tests — pass; then the two touched suites**

Run: `./venv/bin/pytest tests/test_store.py tests/test_roster_store.py -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add app/store.py tests/test_store.py
git commit -m "feat(store): StoredFacility carries facility_group + display_name"
```

---

### Task 3: list_facilities returns triples; export carries the label

**Files:**
- Modify: `app/store.py` (`list_facilities` ~line 481; `export_owner_data` loop ~line 606 and dict ~line 614)
- Modify: `web/views.py:82` (home view) and `web/templates/facilities.html:8` (3-tuple unpack — plain, grouping comes in Task 7)
- Modify: `tests/test_store.py` (`test_list_facilities` ~line 126), `tests/test_auth.py` (~lines 247, 276), `tests/test_web.py` (~line 1122)
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: `StoredFacility.facility_group` from Task 2.
- Produces: `list_facilities(conn, owner_id) -> list[tuple[int, str, str | None]]` ordered `(facility_group NULLS FIRST, name)`; export dicts gain key `"facility_group"`. Task 7 relies on exactly this ordering.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_store.py`)

```python
def test_list_facilities_ungrouped_first_then_groups_clustered(
    conn: store.Connection,
) -> None:
    """Ordering contract for the facilities page: standalone units first (A-Z,
    today's look), then grouped units clustered by group (A-Z inside each)."""
    store.save_facility(conn, OWNER, "Bravo", FacilityConfig(), _team())
    store.save_facility(
        conn, OWNER, "Maternity", FacilityConfig(), _team(),
        facility_group="Katutura Health Centre",
    )
    store.save_facility(conn, OWNER, "Alpha", FacilityConfig(), _team())
    store.save_facility(
        conn, OWNER, "Casualty", FacilityConfig(), _team(),
        facility_group="Katutura Health Centre",
    )
    assert [(name, group) for _id, name, group in store.list_facilities(conn, OWNER)] == [
        ("Alpha", None),
        ("Bravo", None),
        ("Casualty", "Katutura Health Centre"),
        ("Maternity", "Katutura Health Centre"),
    ]


def test_export_includes_facility_group(conn: store.Connection) -> None:
    """Data-portability (§6): the export carries the label, None and set alike."""
    store.save_facility(
        conn, OWNER, "Maternity", FacilityConfig(), [],
        facility_group="Katutura Health Centre",
    )
    export = store.export_owner_data(conn, OWNER)
    assert export["facilities"][0]["facility_group"] == "Katutura Health Centre"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_store.py::test_list_facilities_ungrouped_first_then_groups_clustered tests/test_store.py::test_export_includes_facility_group -v`
Expected: FAIL — `ValueError: not enough values to unpack (expected 3, got 2)` and `KeyError: 'facility_group'`.

- [ ] **Step 3: Implement**

`app/store.py` — replace `list_facilities`:

```python
def list_facilities(
    conn: Connection, owner_id: uuid.UUID
) -> list[tuple[int, str, str | None]]:
    """Return ``(id, name, facility_group)`` for every facility ``owner_id`` owns.

    Ordered for the facilities page: standalone units first in name order
    (unchanged from before groups existed), then grouped units clustered by
    group — the template renders this list top-to-bottom with no re-sorting.
    """
    rows = conn.execute(
        "SELECT id, name, facility_group FROM facility "
        "WHERE owner_id = %s ORDER BY facility_group NULLS FIRST, name",
        (owner_id,),
    ).fetchall()
    return [(_as_int(r[0]), _as_str(r[1]), _as_opt_str(r[2])) for r in rows]
```

`export_owner_data` — the loop unpack and the dict:

```python
    for facility_id, _name, _group in list_facilities(conn, owner_id):
```

```python
            {
                "name": facility.name,
                "facility_group": facility.facility_group,
                "coverage_target": facility.config.coverage_target,
```

`web/templates/facilities.html:8` — widen the unpack (grouping itself is Task 7):

```jinja
      {% for id, name, group in facilities %}
```

`tests/test_store.py::test_list_facilities` — update the unpack and docstring:

```python
def test_list_facilities(conn: store.Connection) -> None:
    """Every saved facility is listed as (id, name, group), ordered by name."""
    store.save_facility(conn, OWNER, "Bravo", FacilityConfig(), _team())
    store.save_facility(conn, OWNER, "Alpha", FacilityConfig(), _team())
    assert [name for _id, name, _group in store.list_facilities(conn, OWNER)] == [
        "Alpha",
        "Bravo",
    ]
```

`tests/test_auth.py:247` and `:276` — change `for _i, n in` to `for _i, n, _g in` (line 255's `== []` needs nothing). `tests/test_web.py:1122` — same 3-tuple unpack.

- [ ] **Step 4: Run the touched suites**

Run: `./venv/bin/pytest tests/test_store.py tests/test_auth.py tests/test_web.py -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add app/store.py web/templates/facilities.html tests/test_store.py tests/test_auth.py tests/test_web.py
git commit -m "feat(store): list_facilities returns (id, name, group); export carries the label"
```

---

### Task 4: update_facility_group

**Files:**
- Modify: `app/store.py` (new function directly after `update_facility_config`, ~line 209)
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: the column from Task 1.
- Produces: `update_facility_group(conn: Connection, facility_id: int, group: str | None) -> None`, raising `KeyError` for an unknown facility. Task 6 (settings) calls it.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_store.py`)

```python
def test_update_facility_group_sets_and_clears(conn: store.Connection) -> None:
    """The label is editable after creation — set it, change it, clear it."""
    fid = store.save_facility(conn, OWNER, "Maternity", FacilityConfig(), _team())
    store.update_facility_group(conn, fid, "Katutura Health Centre")
    assert store.load_facility(conn, fid).facility_group == "Katutura Health Centre"
    store.update_facility_group(conn, fid, None)
    assert store.load_facility(conn, fid).facility_group is None


def test_update_facility_group_unknown_facility_raises(conn: store.Connection) -> None:
    with pytest.raises(KeyError):
        store.update_facility_group(conn, 999_999, "Anywhere")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_store.py::test_update_facility_group_sets_and_clears tests/test_store.py::test_update_facility_group_unknown_facility_raises -v`
Expected: FAIL — `AttributeError: module 'app.store' has no attribute 'update_facility_group'`.

- [ ] **Step 3: Implement** (mirrors `update_facility_config`'s shape)

```python
def update_facility_group(
    conn: Connection, facility_id: int, group: str | None
) -> None:
    """Set or clear the larger-facility label (display metadata; departments spec).

    ``update_facility_config`` stays coverage-only on purpose — the label is a
    separate, independently editable fact. Raises ``KeyError`` if the facility
    is unknown — never a silent no-op.
    """
    cursor = conn.execute(
        "UPDATE facility SET facility_group = %s WHERE id = %s",
        (group, facility_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"no facility with id {facility_id}")
```

- [ ] **Step 4: Run the suite for the file**

Run: `./venv/bin/pytest tests/test_store.py -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add app/store.py tests/test_store.py
git commit -m "feat(store): update_facility_group — the label is editable"
```

---

### Task 5: New-facility form collects the label (+ i18n keys)

**Files:**
- Modify: `web/i18n.py` (two new keys in the "new facility form" section, ~line 220)
- Modify: `web/templates/facility_new.html` (new optional field after the datalist block, ~line 35)
- Modify: `web/views.py::facility_new` (~lines 587–630)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `save_facility(..., facility_group=...)` from Task 2.
- Produces: POST key `facility_group` on `/facility/new`; i18n keys `field.facility_group`, `new_facility.group_hint`. Task 6 reuses both keys.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_web.py` after `test_create_facility_blank_name_is_rejected`; `conn` is the conftest fixture and shares the client's database)

```python
def test_create_facility_with_group_stores_it(
    client: FlaskClient, conn: store.Connection
) -> None:
    # Departments spec: the optional label rides along on create.
    resp = client.post(
        "/facility/new",
        data={
            "name": "Maternity",
            "facility_group": "Katutura Health Centre",
            "target": "4",
            "floor": "3",
        },
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "Maternity")
    assert fac.facility_group == "Katutura Health Centre"


def test_create_facility_blank_group_stored_as_none(
    client: FlaskClient, conn: store.Connection
) -> None:
    # One representation for "no group": whitespace normalises to NULL, never ''.
    client.post(
        "/facility/new",
        data={"name": "Outapi", "facility_group": "   ", "target": "4", "floor": "3"},
    )
    assert store.load_facility_by_name(conn, OWNER, "Outapi").facility_group is None


def test_new_facility_group_field_offers_directory(client: FlaskClient) -> None:
    # The group field is where a real MoHSS facility name belongs for a
    # departmental unit, so it shares the same directory datalist as the name.
    body = client.get("/facility/new").get_data(as_text=True)
    assert 'name="facility_group"' in body
    assert body.count('list="facility-directory"') == 2
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py::test_create_facility_with_group_stores_it tests/test_web.py::test_create_facility_blank_group_stored_as_none tests/test_web.py::test_new_facility_group_field_offers_directory -v`
Expected: FAIL — `facility_group is None` mismatch (form key ignored) and the missing-field assertion.

- [ ] **Step 3: Add the i18n keys** (in `web/i18n.py`, after `new_facility.name_hint`; Afrikaans is a first draft for Primus to correct, per the module docstring)

```python
    "field.facility_group": {
        "en": "Part of a larger facility (optional)",
        "af": "Deel van 'n groter fasiliteit (opsioneel)",
    },
    "new_facility.group_hint": {
        "en": (
            "Only for a ward or department that builds its own roster inside a "
            "bigger facility — e.g. Maternity at a district hospital. Leave "
            "blank otherwise."
        ),
        "af": (  # review
            "Slegs vir 'n saal of afdeling wat sy eie rooster binne 'n groter "
            "fasiliteit opstel — bv. Kraamsaal by 'n distrikshospitaal. Laat "
            "andersins leeg."
        ),
    },
```

- [ ] **Step 4: Add the field to `web/templates/facility_new.html`** (immediately after the `{% endif %}` that closes the datalist block, line 35)

```jinja
    <label class="field">
      <span class="field-label">{{ t('field.facility_group') }}</span>
      <input
        type="text"
        name="facility_group"
        value="{{ group or '' }}"
        list="facility-directory"
        autocomplete="off"
      />
      <span class="field-hint">{{ t('new_facility.group_hint') }}</span>
    </label>
```

- [ ] **Step 5: Wire the view** (`web/views.py::facility_new`)

After the existing `name = ...` line add the boundary normalisation (the one place `''` becomes `None`):

```python
    name = request.form.get("name", "").strip()
    group = request.form.get("facility_group", "").strip() or None
```

`reshow` re-renders what was typed — add the kwarg:

```python
        return render_template(
            "facility_new.html",
            error=error,
            name=name,
            group=group,
            target=target,
            floor=floor,
            directory=directory.all_facilities(),
        )
```

And the save call:

```python
        facility_id = store.save_facility(
            get_connection(), _owner(), name, config, [], facility_group=group
        )
```

- [ ] **Step 6: Run the new tests + the i18n completeness suite**

Run: `./venv/bin/pytest tests/test_web.py -q tests/test_i18n.py -q`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add web/i18n.py web/templates/facility_new.html web/views.py tests/test_web.py
git commit -m "feat(web): optional larger-facility label on the new-facility form"
```

---

### Task 6: Settings edit the label

**Files:**
- Modify: `web/templates/settings.html` (new field before the coverage section, ~line 21)
- Modify: `web/views.py::settings` (~lines 633–660)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `update_facility_group` (Task 4); i18n keys `field.facility_group`, `new_facility.group_hint` (Task 5).
- Produces: POST key `facility_group` on `/facility/<name>/settings`.

- [ ] **Step 1: Write the failing tests** (append near the other settings tests in `tests/test_web.py`; the seeded "Aranos" has target 3 / floor 2)

```python
def test_settings_updates_facility_group(
    client: FlaskClient, conn: store.Connection
) -> None:
    # A typo in the label must not be permanent — it's editable in settings.
    resp = client.post(
        "/facility/Aranos/settings",
        data={"target": "3", "floor": "2", "facility_group": "Katutura Health Centre"},
    )
    assert resp.status_code == 302
    fac = store.load_facility_by_name(conn, OWNER, "Aranos")
    assert fac.facility_group == "Katutura Health Centre"


def test_settings_blank_group_clears_it(
    client: FlaskClient, conn: store.Connection
) -> None:
    fid = store.load_facility_by_name(conn, OWNER, "Aranos").id
    store.update_facility_group(conn, fid, "Katutura Health Centre")
    client.post(
        "/facility/Aranos/settings",
        data={"target": "3", "floor": "2", "facility_group": ""},
    )
    assert store.load_facility_by_name(conn, OWNER, "Aranos").facility_group is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py::test_settings_updates_facility_group tests/test_web.py::test_settings_blank_group_clears_it -v`
Expected: FAIL — `facility_group` unchanged (`None` / still set).

- [ ] **Step 3: Add the field to `web/templates/settings.html`** (after the csrf input, before the `section-head` line)

```jinja
    <label class="field">
      <span class="field-label">{{ t('field.facility_group') }}</span>
      <input
        type="text"
        name="facility_group"
        value="{{ group or '' }}"
        autocomplete="off"
      />
      <span class="field-hint">{{ t('new_facility.group_hint') }}</span>
    </label>
```

- [ ] **Step 4: Wire the view** (`web/views.py::settings`)

GET render gains the current value:

```python
        return render_template(
            "settings.html",
            facility=fac,
            group=fac.facility_group,
            target=fac.config.coverage_target,
            floor=fac.config.coverage_floor,
        )
```

POST: read + normalise beside the other fields, keep it on the error re-render, and persist after the config update (same audit event covers the whole settings save):

```python
    target = request.form.get("target", "").strip()
    floor = request.form.get("floor", "").strip()
    group = request.form.get("facility_group", "").strip() or None
    config, error = _parse_coverage(target, floor)
    if config is None:
        return render_template(
            "settings.html",
            facility=fac,
            error=error,
            group=group,
            target=target,
            floor=floor,
        )
    store.update_facility_config(get_connection(), fac.id, config)
    store.update_facility_group(get_connection(), fac.id, group)
    _audit("facility.config_update", fac.id)
```

- [ ] **Step 5: Run the web suite**

Run: `./venv/bin/pytest tests/test_web.py -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add web/templates/settings.html web/views.py tests/test_web.py
git commit -m "feat(web): larger-facility label editable in settings"
```

---

### Task 7: Facilities list groups by label

**Files:**
- Modify: `web/views.py` (`home` ~line 59; new `_group_facilities` helper near the other private helpers at the bottom, ~line 1020; add `from itertools import groupby` to the imports)
- Modify: `web/templates/facilities.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `list_facilities` triples in NULLS-FIRST order (Task 3).
- Produces: template variable `facility_groups: list[tuple[str | None, list[tuple[int, str]]]]`; CSS hook class `facility-group-head` on group headings (the regression test greps for it).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_web.py`)

```python
def test_home_groups_departments_under_facility_heading(
    client: FlaskClient, conn: store.Connection
) -> None:
    # Two departmental units share one heading; the standalone "Aranos" (the
    # fixture) renders before any group, exactly as the store orders them.
    store.save_facility(
        conn, OWNER, "Maternity", FacilityConfig(), [],
        facility_group="Katutura Health Centre",
    )
    store.save_facility(
        conn, OWNER, "Casualty", FacilityConfig(), [],
        facility_group="Katutura Health Centre",
    )
    body = client.get("/").get_data(as_text=True)
    assert body.count("Katutura Health Centre") == 1  # one heading, not per card
    assert "Maternity" in body and "Casualty" in body
    assert body.index("Aranos") < body.index("Katutura Health Centre")


def test_home_without_groups_renders_flat(client: FlaskClient) -> None:
    # Default-unchanged regression: no labels anywhere -> no heading markup at all.
    body = client.get("/").get_data(as_text=True)
    assert "Aranos" in body
    assert "facility-group-head" not in body
```

- [ ] **Step 2: Run them to verify they fail**

Run: `./venv/bin/pytest tests/test_web.py::test_home_groups_departments_under_facility_heading tests/test_web.py::test_home_without_groups_renders_flat -v`
Expected: the grouping test FAILS — nothing renders the group yet, so `body.count("Katutura Health Centre")` is 0, not 1. The flat test PASSES already; that's fine — it's the regression guard for later.

- [ ] **Step 3: Implement the view + helper** (`web/views.py`)

In `home`, replace the signed-in return:

```python
    g.owner_id = owner
    return render_template(
        "facilities.html",
        facility_groups=_group_facilities(
            store.list_facilities(get_connection(), owner)
        ),
    )
```

New helper (with the other module-private helpers):

```python
def _group_facilities(
    rows: list[tuple[int, str, str | None]],
) -> list[tuple[str | None, list[tuple[int, str]]]]:
    """Cluster the facility list for display: [(group_or_None, [(id, name), ...])].

    ``store.list_facilities`` already orders ungrouped-first-then-by-group, so a
    single linear groupby preserves exactly the order the page shows — the None
    cluster (standalone facilities, today's flat list) always comes first.
    """
    return [
        (group, [(fid, name) for fid, name, _ in items])
        for group, items in groupby(rows, key=lambda r: r[2])
    ]
```

- [ ] **Step 4: Rewrite `web/templates/facilities.html`**

```jinja
{% extends "base.html" %}
{% from "_icons.html" import icon %}
{% block title %}{{ t('facilities.title') }}{% endblock %}
{% block content %}
  <h1>{{ t('facilities.title') }}</h1>
  {% if facility_groups %}
    {% for group, items in facility_groups %}
      {% if group %}
        <p class="section-head facility-group-head">{{ group }}</p>
      {% endif %}
      <ul class="cards">
        {% for id, name in items %}
          <li class="card">
            <a href="{{ url_for('pages.facility', name=name) }}">
              {{ icon('hospital', 20) }}
              {{ name }}
              <span class="chev" aria-hidden="true">{{ icon('chevron-right', 18) }}</span>
            </a>
          </li>
        {% endfor %}
      </ul>
    {% endfor %}
  {% else %}
    <section class="empty-state">
      {{ icon('hospital', 36) }}
      <p class="empty-state-title">{{ t('facilities.empty') }}</p>
      <p class="muted">{{ t('facilities.empty_lead') }}</p>
    </section>
  {% endif %}

  <a class="add-link" href="{{ url_for('pages.facility_new') }}">
    {{ icon('plus', 18) }} {{ t('action.add_facility') }}
  </a>
{% endblock %}
```

- [ ] **Step 5: Run the web suite** (covers the new tests plus every existing home-page assertion, e.g. `b"Outapi" in client.get("/").data`)

Run: `./venv/bin/pytest tests/test_web.py -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add web/views.py web/templates/facilities.html tests/test_web.py
git commit -m "feat(web): facilities list groups units under their larger facility"
```

---

### Task 8: Headers and print carry the full context

**Files:**
- Modify: `web/templates/facility.html` (lines 3, 5) and `web/templates/roster.html` (lines 5, 8)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `StoredFacility.display_name` (Task 2), `update_facility_group` (Task 4).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_web.py`; the fixture's "Aranos" already has a saved week at `_SUNDAY`, so no solver run is needed)

```python
def test_facility_and_roster_headers_show_display_name(
    client: FlaskClient, conn: store.Connection
) -> None:
    # The page header and the printed roster carry the full context — the sheet
    # handed to the matron must say which facility's Maternity this is.
    fid = store.load_facility_by_name(conn, OWNER, "Aranos").id
    store.update_facility_group(conn, fid, "Katutura Health Centre")
    hub = client.get("/facility/Aranos").get_data(as_text=True)
    assert "Katutura Health Centre — Aranos" in hub
    week = client.get(f"/facility/Aranos/week/{_SUNDAY}").get_data(as_text=True)
    assert "Katutura Health Centre — Aranos" in week
```

- [ ] **Step 2: Run it to verify it fails**

Run: `./venv/bin/pytest tests/test_web.py::test_facility_and_roster_headers_show_display_name -v`
Expected: FAIL — headers still show plain "Aranos".

- [ ] **Step 3: Switch the two templates to `display_name`**

`web/templates/facility.html` lines 3 and 5:

```jinja
{% block title %}{{ facility.display_name }}{% endblock %}
{% block content %}
  <h1>{{ facility.display_name }}</h1>
```

`web/templates/roster.html` lines 4–5 (title block) and 8:

```jinja
{% block title %}
  {{ facility.display_name }} &mdash; {{ roster.week_start.strftime('%d %b') }}
{% endblock %}
```

```jinja
  <h1>{{ facility.display_name }}</h1>
```

(Every other `facility.name` use — links, typed-name delete confirm, settings subtitle — deliberately stays `name`: those are identity contexts.)

- [ ] **Step 4: Run the web suite**

Run: `./venv/bin/pytest tests/test_web.py -q`
Expected: all PASS (ungrouped facilities render `display_name == name`, so existing header assertions hold).

- [ ] **Step 5: Commit**

```bash
git add web/templates/facility.html web/templates/roster.html tests/test_web.py
git commit -m "feat(web): facility + roster headers show the full display name"
```

---

### Task 9: Full gate, spec status, PR

**Files:**
- Modify: `docs/superpowers/specs/2026-07-08-facility-departments-design.md` (Status line)

- [ ] **Step 1: Format, lint, type-check — must all be clean**

Run:
```bash
./venv/bin/black app web tests
./venv/bin/ruff check app web tests engine
./venv/bin/mypy .
```
Expected: black "unchanged" (or reformats — recommit if so), ruff no findings, mypy `Success: no issues found`.

- [ ] **Step 2: Full test suite**

Run: `./venv/bin/pytest -q`
Expected: all pass (346 existing + 14 new).

- [ ] **Step 3: Mark the spec implemented**

Change the spec's `**Status:**` line to: `approved (Primus, 2026-07-08) — implemented on feat/facility-departments`.

- [ ] **Step 4: Commit + push + PR**

```bash
git add -A
git commit -m "docs: mark departments spec implemented"
git push -u origin feat/facility-departments
gh pr create --title "feat: departments — optional larger-facility label on roster units" --body "$(cat <<'EOF'
One nullable facility_group column: a roster unit can name the larger facility it belongs to. Grouped facilities list, optional field on create + settings, full display name on headers/print. Identity, URLs, RLS, and the engine untouched. Spec: docs/superpowers/specs/2026-07-08-facility-departments-design.md

**After merge, before deploy:** `supabase db push` (the code reads the new column).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```
Expected: PR URL printed. Remind Primus: CI is currently broken (known issue — GitHub Actions startup_failure), so the local full-suite run above is the release gate.
