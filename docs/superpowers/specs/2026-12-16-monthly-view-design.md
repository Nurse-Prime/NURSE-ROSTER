# Monthly view — design

- **Date:** 2026-12-16
- **Status:** approved by Primus 2026-12-16
- **Decision record to write with the build:** 043 (monthly view is a view, not a solve)

## Intent and why

Real users asked (relayed 2026-12-01) for "one roster covering the whole month".
Primus's reason for building it now: a nurse-in-charge and her team want to see,
across the month, **who got a weekend off** and **how the overtime (Sunday and
public-holiday duty) is spread** — and nurses claim that overtime **per calendar
month, 1st to 31st**. Separate weekly sheets hide both: a weekend off (Fri+Sat
of one week + Sun+Mon of the next, spec S17) is split across two sheets, and
nobody adds the month up.

So the monthly view is a **way of seeing** stored weeks, joined into one long
roster with month totals. It is not a new way of planning.

## Goals

- A facility can switch on **monthly view** (a standing setting, off by default).
- With it on, a **Month** page shows every stored week touching a calendar
  month as **one joined roster**, scrolled sideways, with per-nurse month totals.
- The month prints as one landscape A4 sheet.
- An occasional **nudge** on the register tells in-charges the option exists,
  because nobody browses Settings.

## Non-goals

- **Planning the month in one tap** (approach 2 below) — a possible follow-up,
  not this build.
- **Pay.** Totals count hours; no money is calculated (spec §9, CLAUDE.md).
- **Any scheduling rule change.** The engine, every hard and soft rule, and the
  week-by-week planning (decision 013) are untouched.
- **Matron-level staff allocation** across wards (the other reading of
  "monthly", memory 2026-12-01) — a different product layer.

## Anti-goals (would make this a failure even if it works)

- Weekly users notice anything changed (beyond the occasional nudge card).
- The month totals disagree with the weekly sheets they are built from.
- A nudge that nags: more than once a month, or after it has been answered.

## Approaches considered (Primus picked 1)

1. **A month view on top of today's weekly planning** — *picked.* Weeks are
   planned on the register exactly as now; a new page joins the stored weeks.
   No solver, timeout or planning change. Trade: no one-tap month.
2. **Plan the month in one sitting, the browser chaining weeks** — mark the
   whole month, tap once, the page sends week 1…5 as separate requests.
   Trade: marks for future weeks must be held beyond the tab (decision 032),
   a closed phone leaves a half-planned month, bigger build. Can be added on
   top of 1 later.
3. **The server solves the month in the background** — rejected for now: a
   month in one request (up to 5 × 30 s) exceeds gunicorn's 120 s timeout and
   blocks the single Render worker for every user; doing it properly needs the
   background-solve machinery the build plan parks behind a measured trigger
   (fix 7c).

## What Primus decided

- Monthly is **an option each facility switches on**, not a replacement.
- Users must **be told it exists** — an occasional in-app nudge.
- The weeks are **joined into one long roster you scroll**, on the phone too,
  so overtime spread and weekends off are easy to see.
- The month is the **calendar month, 1st to 31st** (how claims are made).
- Approach **1**.
- The Sun/PH column counts **hours actually worked** (no leave credit).

## The design

### 1. The setting

- New column `facility.monthly_view boolean not null default false`, set from
  the facility's Settings page as a new card beside short-staffed mode
  (same turn-on / turn-off form pattern, owner-scoped by RLS like every
  facility column). One migration.
- Facility-level, like `short_staffed`: a departmental facility's wards all
  share it. *(Claude's call — a ward-by-ward switch is a column move later if
  asked for.)*

### 2. The nudge

- A dismissible card on the **register** (`sheet.html`), shown only when the
  facility has monthly view **off**, the facility has **at least two stored
  weeks** (there is something to join), and it is the **last 7 days of a
  calendar month** — when an in-charge is thinking about the month's claims.
- Text (EN; Afrikaans added to the catalog, flagged `# review`):
  *"See the whole month as one roster — each nurse's hours, Sunday and
  holiday duty, and weekends off, added up for the month."*
  Buttons: **Turn on** · **Not now**.
- **Turn on** sets the setting and goes to the Month page. **Not now** hides it
  until the next month's last week. Once on, it never shows again; if turned
  off again later, the nudge returns monthly (she has seen the option, but
  turning it off is not "never").
- Dismissal is stored server-side, `facility.monthly_nudge_dismissed date`
  (the month dismissed, stored as its 1st), so it follows her from phone to
  computer. *(Claude's call — localStorage would re-nag on every new device.)*
- In-app card only: the app has no push-notification channel, and adding one
  is out of scope.

### 3. The Month page

- Route `/d/<department_id>/month/<YYYY-MM>`; with no month given, the month of
  the newest stored week. Previous / next month links; a month with no stored
  week shows a plain empty state ("No weeks planned in <month> yet") with a
  link to the register.
- Reached from: the register's header (when monthly view is on), the saved-weeks
  list, and the nudge's Turn on. With monthly view off the route still works
  (a bookmark never 404s) but no link to it is shown. *(Claude's call.)*
- **Columns:** every day of every stored week that touches the month — whole
  Sun–Sat weeks, so a weekend off crossing the 1st or the month's end stays
  visible. Days outside the 1st–31st are greyed and labelled with their month.
- A week inside the month that is **not stored yet** shows as a greyed
  "not planned yet" band; totals are then labelled **"so far"**.
- **Rows:** the nurses who appear in any of those weeks, in the register's
  order (SRN, RN, EN bands). A nurse not in a given week shows blank cells there.
- **Cells:** the register's own codes (decision 030): 7-7, AM, PM, 4–7, D,
  D(r), Leave. Sundays and public holidays carry the register's existing
  premium-day marking. A completed **weekend-off block** (four off days
  Fri–Mon across a seam, exactly as `_weekend_off_history_from` counts it) is
  shaded across its four cells.
- **Totals per nurse, counting only days 1st–31st:**
  - **Hours** — paid hours worked in the month (11 per 7-7, 6 per AM/PM, the
    SRN's 4-7 at its stored hours).
  - **Sun/PH hours** — hours *worked* on Sundays and public holidays in the
    month: what she claims. This is **not** S16's fairness measure, which also
    credits 6 h for a premium day taken as leave or D(r) (decision 042); that
    credit is about who is owed, not what is paid. *(Primus, 2026-12-16:
    "count hours actually worked on Sundays and holidays".)*
  - **Weekends off** — completed blocks whose **Sunday** falls in the month
    (each block is counted in exactly one month). *(Claude's call.)*
- **Phone (360 px):** the grid scrolls sideways with the name column fixed on
  the left; columns keep decision 030's 34 px minimum; week seams get a
  stronger divider. The totals do **not** ride at the far right on a phone —
  they sit in a **Month totals** table below the strip (name + three numbers),
  visible without scrolling sideways. On wide screens and print the totals are
  the strip's last three columns. *(Claude's call: a fixed right-hand column
  as well as the names would leave ~5 visible days at 360 px.)*
- Read-only. Changing a week is still done on the register (decision 031);
  each week band's header links to that week.

### 4. Print

- "Print or save as PDF" on the Month page prints the whole month on
  **landscape A4**: facility, ward and month in the header, the strip with
  totals columns, a code legend, and the week-by-week warnings that the
  weekly sheet prints (the indirect-supervision instruction must still reach
  the matron, spec H3). A month of 5–6 weeks = up to 42 day columns; cells
  shrink to the codes' width. If it cannot fit legibly at 42 columns, split at
  a week seam onto a second page with names repeated — measured during the
  build, not guessed.

### 5. Where the code goes

- **No engine change.** Month totals are arithmetic over stored grids.
- A small pure module (e.g. `app/month.py`) builds a `MonthView` from the
  stored weeks touching the month: the day columns, per-nurse rows, the
  weekend-off blocks and the totals. Weekend-off detection reuses the S17
  definition in one place (extract it from `_weekend_off_history_from` rather
  than copy it — one source of truth per rule). Premium days reuse
  `premium_days` / the holiday calendar and facility marks.
- `store`: read the stored weeks in a date range for one department (one
  query), and the two new facility columns.
- `web`: the Month route + template + CSS, the Settings card, the nudge card,
  i18n keys (EN + Afrikaans draft).
- The owner data export (`export_owner_data`) carries the new facility setting,
  so an export stays a complete picture of her account. "Today" for the nudge's
  last-7-days test is the app's existing `_today()` (the server's date). The
  server runs on UTC, two hours behind Namibia, so the nudge window opens and
  closes up to two hours late; harmless for a monthly card, and it keeps one
  clock for the whole app. *(Claude's call, made while planning.)*

### 6. Testing

- Unit tests for the month builder: month edges mid-week (totals count only
  1st–31st), a weekend-off block crossing the month's end counted once, a
  public holiday inside the month, a nurse who joins mid-month, an unplanned
  week ("so far"), the leave/D(r) premium day counting 0 claimed hours.
- A consistency test: the month's hours equal the sum of the weekly sheets'
  per-day hours over the same days.
- Web tests: the setting toggles; the nudge's show/hide conditions (last 7
  days, ≥2 weeks, dismissed this month, already on); the page renders an empty
  month, a partial month and a full one; another owner's month is 404 (RLS).
- A 360 px phone walk-through screenshot of the Month page and its print
  preview (phone harness, memory note).

## Settled with Primus (2026-12-16)

- Sun/PH hours column: **hours actually worked** on Sundays and holidays — no
  leave credit. The credit stays on the Team page's fairness numbers.
- Claude's calls listed above were reviewed and accepted ("your choices are
  sound").

## Left to the builder

Template structure, CSS details within the existing design tokens, query
shape, exact i18n wording beyond the nudge line above, the print split rule
once measured.
