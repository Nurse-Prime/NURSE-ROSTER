# Bulk-delete saved weeks — Design

**Date:** 2026-07-16
**Status:** Approved (Primus, 2026-07-16)
**Scope:** The Saved weeks list page (`/facility/<name>/weeks` and the
`/d/<department>/` variant) gains a selection mode so the in-charge can delete
several saved weeks at once, instead of one confirm round-trip per week.

## Why

Single-week deletion already exists (`/week/<week>/delete`: GET confirm page,
then POST with CSRF + audit + flash). As facilities accumulate stored weeks — the engine
reads up to 26 back for S17 — cleaning up test runs or a bad stretch means
repeating that flow once per week. The list page needs select-one-by-one,
select-all, and one delete for the whole selection.

## Decisions taken (with Primus, 2026-07-16)

1. **Selection UX: a select-mode toggle.** Normal mode stays exactly as today
   (each card is a navigation link). A "Select" control switches the list into
   selection mode where tapping a card toggles a checkbox. Rejected: permanent
   checkboxes beside every card (clutters a browsing page, two fiddly tap
   targets per row on phones) and per-card trash icons only (no bulk delete —
   the round-trips this feature exists to remove).
2. **Flow architecture: fully server-rendered.** Selection mode is a
   server-rendered state, not a JavaScript mode. Rejected: htmx partial-swap
   flow (new machinery on a page that has none; deviates from the app's
   confirm-page pattern) and JS `fetch` + native `confirm()` (cannot carry the
   seam warning; dead without JS).
3. **Zero new JavaScript.** The whole flow works with no script at all, in
   line with the app's no-JS-first principle (cheap phones, weak connections).
   A live "Delete (n)" button count is deliberately skipped — the confirm page
   states the count.

## UX flow

- **Normal mode** (`/weeks`) — unchanged, plus one quiet **"Select"** button
  near the heading, shown only when at least one week exists. It is a plain
  link to `?select=1`.
- **Selection mode** (`?select=1`) — the same page re-renders:
  - Each card becomes a `<label>` wrapping a `<input type="checkbox"
    name="weeks" value="<iso-date>">` — the whole card is the tap target and
    cards stop being navigation links while selecting.
  - Above the list: **"Select all"**, a link to `?select=1&all=1` (server
    renders every box pre-checked; in that state the link flips to **"Clear
    all"** → `?select=1`), and **"Cancel"**, a link back to the plain list.
  - Below the list: a danger **"Delete selected…"** submit button.
  - All of it sits in one form that submits via **GET** to the new bulk-delete
    route, putting the selection in repeated `weeks` query params — the same
    GET-confirm-then-POST shape as the existing single-week delete.
- **Confirm page** (`weeks_delete.html`) — mirrors `week_delete.html`: warning
  banner, an adapted **seam note** (deleting older weeks leaves gaps;
  generating past a gap asks for fresh carry-over — the existing gap guard),
  and the list of exactly the weeks about to be deleted. The real POST form
  carries hidden `weeks` inputs, the CSRF token, a danger **"Delete N weeks"**
  button, and a Cancel link back to the weeks list.
- **After deletion** — flash "Deleted N weeks…", redirect to the weeks list
  (which shows the empty state if nothing is left).

## Routes (`web/views.py`)

- `weeks()` — extended to read the `select` and `all` query params and pass
  `select_mode` / `preselect_all` flags to the template (`all=1` implies
  selection mode). No other change.
- **New** `weeks_delete()` at `/facility/<name>/weeks/delete` (+
  `/facility/<name>/d/<department>/weeks/delete`), methods GET+POST, resolved
  through `_resolve_department_or_404` (per-owner tenant isolation, as
  everywhere).
  - **GET:** parse the repeated `weeks` params as ISO dates — any malformed
    value aborts 404 (same posture as `_parse_week_or_404`). Intersect the
    parsed dates with the department's actual saved weeks
    (`store.list_roster_weeks`). Empty intersection (nothing selected, or
    everything already gone) → flash "no weeks selected" and redirect back to
    `?select=1`. Otherwise render the confirm page for the weeks that exist.
  - **POST:** re-parse the `weeks` hidden fields the same way (CSRF is checked
    app-wide on POST), call `store.delete_rosters`, `_audit("roster.delete",
    facility_id, week)` **once per deleted week** — same verb as the single
    delete, so the audit trail stays uniformly per-week — flash the count the
    store reports, redirect to the weeks list. If the store reports nothing
    deleted (every selected week already gone — a double submit), flash
    `flash.no_weeks_selected` instead of "Deleted 0 weeks" and redirect the
    same way; no error page.

## Store (`app/store.py`)

- **New** `delete_rosters(conn, department_id, week_starts) -> list[datetime.date]`
  — one `conn.transaction()`, one statement:
  `DELETE FROM roster WHERE department_id = %s AND week_start = ANY(%s)
  RETURNING week_start`. Returns the weeks actually deleted, so the view's
  flash count and audit entries reflect what the database did, not what the
  form claimed — a double-submit race yields a smaller count, never an error
  page. Grid and summary rows CASCADE, exactly as today. An empty input list
  returns an empty list without touching the database.
- `delete_roster` (single) becomes a thin wrapper: call `delete_rosters` with
  one week; empty result → raise the existing `KeyError`. Its contract is
  unchanged, and the codebase keeps **one DELETE statement** for rosters (the
  one-source-of-truth rule applied to SQL).

## i18n (`web/i18n.py`)

New EN/AF keys, AF marked `# review` for Primus as with previous batches:

- `saved_weeks.select`, `saved_weeks.select_all`, `saved_weeks.clear_all`,
  `saved_weeks.delete_selected`
- `weeks_delete.title`, `weeks_delete.warning`, `weeks_delete.seam_note`,
  `weeks_delete.confirm_button` (takes `{n}`), `weeks_delete.confirm_button_one`
  (singular copy — no plural machinery in the catalog)
- `flash.weeks_deleted` (takes `{n}`), `flash.weeks_deleted_one` (singular
  copy — no plural machinery in the catalog), `flash.no_weeks_selected`

## Security

Nothing new: tenant isolation via `_resolve_department_or_404`, the app-wide
origin + CSRF guard on POST, strict ISO-date parsing of every `weeks` value
before it reaches SQL (which is parameterized regardless), and no personal
data in audit events (identifiers only, per `_audit`'s contract).

## Tests

- **Store:** `delete_rosters` deletes exactly the given weeks and returns
  them; unknown weeks in the input are ignored (returned list omits them);
  the delete is atomic (one transaction); empty input is a no-op;
  `delete_roster` keeps raising `KeyError` for a missing week.
- **Views:** selection mode renders checkboxes and no card links; `all=1`
  renders every box checked; the confirm page lists exactly the chosen
  existing weeks; POST deletes only those weeks, writes one audit event per
  week, flashes the count; an empty GET selection redirects to `?select=1`
  with the "no weeks selected" flash; a POST whose weeks were all already
  deleted flashes the same and redirects to the weeks list; missing CSRF
  token is rejected; another owner's facility 404s; malformed date strings
  404.

## Out of scope

- Any JavaScript enhancement (live selected-count, select-all checkbox
  behaviour) — can be layered on later without changing the flow.
- Deleting from the roster page itself, undo/trash, or archiving weeks.
- Changes to the seam/gap guard — the existing behaviour already covers
  post-deletion gaps and is only referenced in copy.
