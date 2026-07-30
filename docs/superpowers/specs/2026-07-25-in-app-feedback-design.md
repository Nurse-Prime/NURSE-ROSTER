# In-App Feedback — Design

**Date:** 2026-07-25
**Status:** Approved by Primus (design conversation, 2026-07-25)
**Scope:** Web + store only. The engine is untouched.

## Why

The WhatsApp launch funnel showed a hard activation leak (32 signups, ~5 active,
9 stalled after entering a full team). We have no channel inside the product to
learn *why*. This feature adds the two lightest-possible feedback channels,
built for users who skip prose (see UI principle: minimal reading):

1. A one-tap verdict prompt at the moment of value (a generated roster) and at
   the moment of risk (a refusal).
2. A WhatsApp deep link in the footer — in Namibia, WhatsApp *is* the feedback
   form; voice notes included.

Explicitly rejected: quizzes, star ratings, NPS, long forms — they get no
answers from this user base and the numbers would be uninterpretable at n≈30.

## Decisions (from the design conversation)

| Question | Decision |
|---|---|
| Prompt timing | Shows on every visit to an unanswered roster week; dismissible (✕) forever per week. Dismissal is itself recorded. |
| WhatsApp placement | Footer of every page (`base.html`), including the refusal page. |
| Refusal-page feedback | Yes, adapted wording ("Was this explanation clear?"), same table, `context` field distinguishes. |
| How Primus reads it | Supabase table + one structured log line per submission. No admin UI in v1. |
| Widget mechanics | Approach A — two-step POST. Verdict is its own atomic POST; the optional comment is a second POST. Chosen because the verdict survives abandonment, which matters more than saving a round trip on patchy connections. |

## 1. Data model

One new table, one Supabase migration
(`supabase/migrations/20260725120000_add_feedback.sql`):

```sql
create table public.feedback (
    id          bigint generated always as identity primary key,
    facility_id bigint not null references public.facility (id) on delete cascade,
    week_start  date   not null,
    context     text   not null check (context in ('roster', 'refusal')),
    verdict     text   not null check (verdict in ('up', 'down', 'dismissed')),
    comment     text,
    created_at  timestamptz not null default now(),
    unique (facility_id, week_start, context)
);
```

- **RLS:** identical pattern to every existing table — grants to `authenticated`
  only, policies scope rows through facility ownership (`facility.owner_id =
  auth.uid()`). Tenant isolation holds with zero application-side checks.
- **`facility_id`** is the roster-unit id (the same id `store.load_roster` keys
  on — the department-level unit after the 2026-07-09 hierarchy migration).
- **No FK to `roster(id)`, deliberately:** refusal feedback has no roster row
  (refused weeks are never saved). `(facility_id, week_start, context)` is the
  one identity covering both contexts.
- **Unique constraint = one verdict per week per context.** Repeat POSTs
  (double-taps on laggy connections, a second refusal of the same week)
  **upsert** — latest verdict wins, never an error, never a duplicate.
- **Deletion & export:** `on delete cascade` folds feedback into account
  deletion automatically; the account export (`/account/export`) adds feedback
  rows so checklist §6 ("users can export their data") stays true.
- **SQLite parity:** `app/store.py` keeps its dual-backend behaviour — the
  table is added to the SQLite schema too (dev/tests), with the upsert done
  portably (`insert ... on conflict ... do update`).

## 2. Roster page widget (two-step)

Rendered in `roster.html` **below the grid, above the warnings section**, only
when no feedback row exists for `(unit, week, 'roster')`:

> **Would you hand this roster to your matron?**  [ 👍 Yes ]  [ 👎 Not yet ]  ✕

- One form, three submit buttons (`verdict=up|down|dismissed`), zero
  JavaScript. POST → save → redirect back to the roster page (the same
  POST-redirect-GET pattern `generate` uses).
- **👍 or ✕:** widget never renders again for that week; 👍 also flashes a
  short thanks.
- **👎:** the verdict is already saved; the re-rendered page shows the
  follow-up in the widget's place:
  *"What would you change?"* + one text box + Send + a plain "skip" link.
  Send updates `comment` on the existing row (second POST, same endpoint);
  skip (or simply leaving) keeps the 👎 with no comment.
  The follow-up renders whenever the stored row is `('roster', 'down')` with
  `comment is null` — so it survives tab-closes and reappears until answered,
  skipped… or forever ignored, which is fine.
  "Skip" records an empty-string comment (distinct from `null`) so the
  follow-up stops rendering; analytics treat `''` as "declined to say".
- **Tap targets ≥ 44px, one line of text** — minimal-reading principle.

## 3. Refusal page widget (single-shot)

The infeasible page is rendered directly from the generate POST — it has no
GET URL to return to — so it gets the one-form variant:

> **Was this explanation clear?**  [ 👍 Yes ] [ 👎 No ]
> plus one optional text box and a single Send.

- One POST carrying `context=refusal`, `verdict`, optional `comment`, and the
  week as a hidden field. Then redirect to the **generate page** (the natural
  place to adjust marks and retry) with a thanks flash.
- No dismissal state: the page is ephemeral, walking away is the dismissal.
- A refusal week later generated successfully can also collect roster
  feedback — different `context`, no conflict.

## 4. WhatsApp footer link

- `base.html` footer, next to Privacy/Terms: `💬 WhatsApp` →
  `https://wa.me/<number>?text=<greeting>`, `target="_blank"`,
  `rel="noopener"`.
- Greeting is localized (EN/AF) and URL-encoded, e.g. "Hi! I'm using
  Off-On Duty and I have a question."
- Number read from a **`WHATSAPP_NUMBER`** env var (digits only,
  international format, no `+`). Set once in Render's secret store, never in
  the repo. **Unset → the link does not render** — dev, tests, and CI need no
  configuration.

## 5. Plumbing

- **Store (`app/store.py`):** `save_feedback(conn, facility_id, week_start,
  context, verdict, comment=None)` (upsert) and `load_feedback(conn,
  facility_id, week_start)` returning the rows for both contexts (the roster
  view needs `roster`-context existence + the down-without-comment state).
- **Routes (`web/views.py`):** one new POST route, both URL variants:
  `/facility/<name>/week/<week>/feedback` and
  `/facility/<name>/d/<department>/week/<week>/feedback`.
  Ownership via the existing `_resolve_department_or_404`. Input validated
  server-side: `context`, `verdict` from closed sets, `comment` length-capped
  (2000 chars), week parsed by `_parse_week_or_404`. Invalid → 400, never a
  stack trace.
- **Observability (`web/observability.py`):** `log_feedback(facility_id,
  week, context, verdict, has_comment)` — one structured line, same shape as
  `log_solve` / `log_infeasible`, visible in Render logs. **The comment text
  is never logged** (it may name nurses — no personal data in logs,
  checklist §8).
- **Audit:** `_audit("feedback.save", ...)` alongside the existing audit calls.
- **i18n (`web/i18n.py`):** ~10 new `_CATALOG` keys, EN + AF. AF strings are
  drafts flagged for Primus review (standing convention).

## 6. Testing

- **Store:** round-trip; upsert on repeat (verdict overwrite, comment update);
  both backends.
- **Routes:** each verdict persists; 👎 → follow-up appears → Send stores the
  comment / skip stores `''`; prompt hidden once any row exists; dismissed
  hides forever; refusal single-shot flow redirects to generate;
  **cross-tenant POST is rejected** (isolation test, same pattern as the
  existing ownership tests); invalid verdict/context/overlong comment → 400.
- **Templates:** widget renders only when unanswered; follow-up only in the
  down-no-comment state; WhatsApp link renders only when `WHATSAPP_NUMBER` is
  set; every new i18n key exists in both languages (the existing catalog
  completeness test covers this).

## Out of scope (v1)

- Admin/feedback-reading UI — Primus reads the Supabase table + logs.
- Email/push notification per submission.
- Feedback on any page other than roster + refusal.
- Editing/withdrawing a submitted verdict from the UI.
