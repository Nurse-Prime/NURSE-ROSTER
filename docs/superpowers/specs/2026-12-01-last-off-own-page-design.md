# The last-off question gets its own page

- **Date:** 2026-12-01
- **Status:** approved by Primus 2026-12-03
- **Amends:** decision 005 (the register is the only screen) and engine spec §10
  (what an unanswered nurse means). The engine itself does not change.

## 1. Why

Primus set up a ward on his phone and mistook the register grid for the
"When was she last off?" question. He tapped a day in the grid, got the
"Why is she off?" menu (D(r) and leave types), and concluded the app had no way
to say "she was just on her normal rest day". The app was right — the last-off
cards never ask *what kind* of off, and the grid is next week, not last week —
but the screen put both jobs on one page and he could not tell them apart.

In his words: *"on mobile, it seems like it's one page and one thing… They don't
read deeply. Most of them are running on autopilot, and people are tired… I just
oversaw the thing, so I know I'm not the only one who's going to oversee this and
make this mistake."*

Two more problems surfaced while tracing it:

- **"I don't know" quietly means "she has just been off".** It posts nothing, the
  nurse stays "unanswered" (stored 0), and the engine reads 0 as a fresh start —
  so she can be given 6 more days on top of a run she may already be in (spec §10's
  own 11-day example). The only signal is a warning under the sheet.
- **"Last off on Saturday" is indistinguishable from "not answered".** Both store
  0. Today the card for a nurse answered "Saturday" keeps coming back and she is
  named in the "assumed to start fresh" warning. On a page of its own this would
  become a loop: tap Saturday, Done, land back on the same page.

The card buttons are also badly spaced on a 360px phone: no gap between the date
chips and the two grey buttons, "Back to the last nurse" wraps inside half a
screen width, and Done sits flush under the card so it reads as part of it.

### How these got in (root cause)

- **A derived number was stored instead of the fact.** The 2026-07-18 design
  switched the question to dates but kept storing only the 0–6 streak: *"No schema
  change… The chip is a richer question format, not richer data: it derives at the
  boundary and is discarded."* The streak is relative to a Saturday that was never
  stored, so nothing can tell when an answer has gone stale.
- **A real answer doubled as "no answer".** `carry_over_streak not null default 0`
  (2026-06-13) plus the "answered is truthiness" convention in `web/views.py`. Fine
  while 0 was never a deliberate answer; wrong from the moment the Saturday chip
  posted 0. The 07-18 design called the round-trip "lossless"; it was not.
- **Time was never tested.** `_seam_saturday` is tested on fixed dates, but no test
  answers on one day and generates a week later.
- **The screen was checked for layout, not for a tired reader.** Decision 005's
  one-screen register was a sound friction call; the cost — two weeks' worth of
  day-chips on one phone screen — only shows with a person on autopilot.

The engine did exactly what it was told; every gap is in the layer that turns a
person's answer into engine input, which was tested far more lightly than the engine.

## 2. Goals, non-goals, anti-goals

**Goals**
- The last-off question and the register grid are never on screen together.
- A tired in-charge on a phone can tell, without reading, which week each page is
  about and what one thing it wants from her.
- Every nurse's last-off has a one-tap honest answer, including the genuinely
  unknowable cases (new hire, on leave).
- An answer of "Saturday" or "New here, or on leave" is recorded as answered.
- The card stack is properly spaced at 360px.

**Non-goals**
- No change to the engine or to anything the engine is told: every answer still
  becomes the same 0–6 streak it does today.
- No "normal rest day" option in the grid's "Why is she off?" menu. Next week's
  rest days are the engine's job (H8, H10); the menu lists only what the engine
  must plan around. A D(r) already fixes a rest day and counts as one of her two.
- No change to the question's wording beyond the button label in §4.3 (the
  "dates include days that haven't happened yet" issue is a separate follow-up).
- No change to the weekly routine of a ward with no new nurses: page 1 never
  appears for it.

**Anti-goals** (would make this a failure even if it works)
- Page 1 looping, or trapping her with no way forward.
- A page that shows the cards and the grid at the same time.
- An extra screen in the weekly routine.
- Old code crashing on the new database column during the deploy gap.

## 3. Approaches (Primus chose A)

- **A. Page 1 gets its own address — chosen.** Whenever a nurse still needs an
  answer and she is about to plan a week, the register sends her to the last-off
  page first; Done saves and returns her to the register. One job per page, the
  phone's Back button behaves, and an interrupted in-charge lands on the right page
  because where she goes is decided from saved data, which keeps what decision
  005 was protecting.
- **B. One address that takes turns** (cards only, then grid only). Less new code,
  but one address showing two screens is harder to test and Back behaves oddly.
- **C. Same page, better separated** (headings, spacing, a "Next" button). Smallest
  change, but it keeps the "one page, two jobs" layout that caused the mistake.

## 4. What Primus decided

1. **Separate pages** (approach A), in his order: last-off first, then the register
   where days off and leave are marked.
2. **"I don't know" stays, and means "start her fresh".** His reasoning: if the
   in-charge doesn't know, *"it's either because the person never worked or they
   are off now… the app should just take it as 'this person is off now.' They can
   get their full 6 days."*
3. **The button says what it does: "New here, or on leave"** (Claude's proposal,
   accepted without objection). True in the genuinely unknowable cases; in the
   risky ones — a transfer-in mid-run, or the register not at hand — a reader
   notices it doesn't fit. Deliberately not "off right now": the question counts up
   to Saturday, so a nurse off today but working Wednesday–Saturday is at 4, not
   fresh.
4. **Fix the root cause in the data, not the symptoms** — *"lets fix the root
   cause of the problem"* (2026-12-01). Save the date she was last off and work the
   count out when a roster is made, instead of saving only the count (§6).
5. **Page 1 is compulsory** — *"yes, make page 1 compulsory"* (2026-12-01, on
   Claude's recommendation). Every asked nurse needs an answer before the register
   opens for planning. This reverses decision 005 #7 ("skipping stays allowed") and
   adopts the alternative 005 rejected as "a hard wall". What changed since August:
   "New here, or on leave" makes every answer one tap, and a skip used to start a
   nurse fresh with nothing but an unread warning to say so.

## 5. The flow

```
First setup (no stored weeks yet)

 Register: "Who works on your ward?"   →   Last-off page            →   Register
 Step 1 of 3 · Your team                   Step 2 of 3 · Last days off   Step 3 of 3 · Next week
 type names, Add staff                     one nurse at a time           mark requested days off
                                           Save and continue             and leave, then Generate

A nurse joins later (week 5+): only the next unplanned week sends her to the
last-off page, with only the new nurse(s), no step label. Weeks with no new
nurse go straight to the register.
```

### 5.1 When the register sends her to page 1

The register (`…/sheet`, GET) redirects to the last-off page when **both** hold:

- the selected week is the one being planned (state `team` — not `empty`, not a
  stored `roster`); and
- at least one nurse is *asked*: never rostered (decision 008) and not answered.

There is no way past page 1 without an answer for every asked nurse (§4.5); its
links to Team, Edit team, Saved weeks and Settings stay available.

Viewing a stored week never redirects: a nurse added later was not part of it.
The POST paths (team save, generate) are unchanged; the team save already
redirects to the register, which then redirects on.

The last-off page redirects back to the register when nobody is asked (and it was
not opened to change answers, §5.3). Both directions use **one** function to
decide who is asked, so they can never disagree and loop.

### 5.2 The last-off page (`GET/POST …/last-off`)

Own template, no grid. *(Claude's calls, from the builder check:)*

- **Header names only the week the chips cover.** Title "Last days off", the unit
  name, and *"Up to Saturday 5 Dec"*. It does **not** reuse the register's header
  block, whose "Week ending" field would put next week's date on this page — the
  two-weeks-on-one-screen confusion this design removes.
- **It carries the register's links** (Team, Edit team, Saved weeks, Settings), so
  a nurse added by mistake can be removed without first being given an answer.

```
┌──────────────────────────────────┐
│ Step 2 of 3 · Last days off      │  ← only before the first roster
│ Before your first roster         │
│                                  │
│ ┌──────────────────────────────┐ │
│ │ R/N Huhu             2 of 8  │ │
│ │ When was she last off?       │ │
│ │ (Longer ago)(Sun 29)(Mon 30) │ │
│ │ (Tue 1)(Wed 2)(Thu 3)(Fri 4) │ │
│ │ (Sat 5)                      │ │
│ │                              │ │  ← --space-4 gap
│ │ ( New here, or on leave    ) │ │  ← full-width chip, same radio group
│ │                              │ │
│ │ ‹ Back                       │ │  ← quiet link, hidden on nurse 1
│ └──────────────────────────────┘ │
│                                  │  ← --space-6 gap
│ [     Save and continue      ]   │  ← primary, full width; see below
└──────────────────────────────────┘
```

- **One nurse at a time** (unchanged): tapping a chip answers and moves on.
- **"New here, or on leave" is an answer, not a skip.** It is a radio in the
  same group as the dates, posting streak 0 — so it works with JS off and is
  stored as answered. Saturday also posts 0; they mean the same to the rule.
- **"I don't know" as a skip is removed.** Every nurse now has an honest one-tap
  answer, so nothing needs a skip.
- **Back** becomes a short quiet link ("‹ Back"), not a half-width button, so it
  never competes with the answers and never wraps.
- **Save and continue** (replaces "Done"): with JS it stays hidden until every
  card has an answer, then appears and takes focus; without JS every card is
  stacked and the button is always visible at the end (today's fallback).
- **Spacing** uses the existing tokens: chips→answer chip `--space-4`,
  answer chip→Back `--space-4`, card→Save `--space-6`; all targets ≥
  `--tap-min` (44px) with ≥ 8px between them.
- **After saving**: redirect to the register with a flash, *"Saved. Now mark next
  week's days off and leave."*
- **Partly answered** (JS off, or a nurse left blank): the saved ones are stored;
  the page comes back with only the unanswered nurse(s). Not a loop — each visit
  has fewer cards, and every card has an answer she can give.

### 5.3 Changing answers

The register's existing "Change the 'When was she last off?' answers" link
(today `?answers=1`) now opens the last-off page in *change* mode: every
never-rostered nurse, current answers pre-ticked, step label hidden. A stored 0
pre-ticks Saturday (it and "New here, or on leave" are the same answer). Save
returns to the register. Nurses who appear in a stored week are never shown and
their posts are still discarded (decision 008, unchanged).

### 5.4 The register's heading (page 2)

A heading above the grid whenever the week is being planned (state `team`):

- **Before the first roster:** "Step 3 of 3 · Next week" + the week's dates.
- **Afterwards:** just "Next week" + dates, e.g. *"Next week · Sun 6 – Sat 12 Dec
  — tap a day if someone must be off."*

The sticky bar keeps its existing sentence. The team-entry state gets the
"Step 1 of 3 · Your team" label before the first roster.

## 6. Data: save the fact, derive the count (Primus: fix the root cause)

Store what she actually told us, with the week it was about; work the 0–6 count
out each time a roster is made. *(Claude's mechanism.)*

- **Two new columns on `nurse`:** `last_off_as_of date null` — the Saturday the
  question was about (the seam before the week being planned); and
  `last_off date null` — the day she tapped.
  - Not answered: `last_off_as_of` is NULL. No real answer looks like that.
  - A date chip: `last_off` = that date.
  - "New here, or on leave": `last_off` = the as-of Saturday (off through it).
  - "Longer ago": `last_off` NULL with `last_off_as_of` set (count 6).
- **The count, in one place** (the app layer that already hands carry-over to the
  engine): for the Saturday `S` before the week being planned,
  `min(6, (S − last_off).days)`, or 6 for "Longer ago". The engine still receives
  the same 0–6 number; it does not change.
- **Current vs out of date:** an answer is current when `last_off_as_of == S`.
  Out of date → she is asked again (page 1 shows that nurse). If an out-of-date
  answer is ever used anyway (a stale tab, a direct POST), the same formula is a
  safe upper bound: her true last day off can only be the same or later, so the
  derived count can only be too high — more rest, never an illegal run.
- **The chips are dated from `S`** (the planned week's Saturday), not from today, so
  the question and the roster always refer to the same seam.
- **Old answers are not converted.** They never recorded their Saturday, so nurses
  not yet on any made roster are asked once more. Nobody already rostered is
  affected (decision 008: derived history wins).
- **Deploy-safe:** both columns are new and nullable; old code never reads them, and
  `store._as_int` never sees a NULL. `carry_over_streak` stays, and the new code
  keeps writing the derived count into it, so a rollback still works; dropping it
  is a later clean-up migration.
- "Asked" becomes: never rostered **and** no current answer (replacing the
  "streak is truthy" convention in `_nurses_without_history`).
- The "assumed to start fresh" warning names only nurses still not answered,
  so it stays a true statement. Under the redirect it is a **safety net** (a stale
  tab, a direct POST), shown on the week being planned only. *(Claude's call:)*
  it is dropped from stored weeks, where it named nurses who are not on that sheet.

The migration only adds columns (no row rewrite), so the runbook's normal *Deploy*
order applies: push from the branch, then merge.

## 7. Wording (EN + AF)

New or changed strings, Afrikaans marked `# review` per the existing convention:
"New here, or on leave"; "‹ Back"; "Save and continue"; the three step labels;
"Before your first roster"; the register heading; the after-save flash. The old
`carry.skip_her` ("I don't know") and `carry.back` keys go.

## 8. Tests (written first)

- Register in state `team` with an asked nurse → redirects to the last-off page;
  in state `roster` or `empty` → never redirects.
- Last-off page with nobody asked → redirects to the register (no loop); in change
  mode it shows never-rostered nurses with answers pre-ticked.
- Answering Saturday, and answering "New here, or on leave", each store streak 0
  **as answered**: no redirect back, no "assumed" warning.
- A partial POST stores what was answered and shows only the rest.
- A mid-run joiner (a stored week exists, nurse added) is asked on the next
  unplanned week, alone, without a step label.
- Existing guards still hold: a late post cannot overwrite derived history; a
  cross-tenant post writes nothing.
- **Time moves on** (the missing test class): answer on Tue 1 Dec, generate on
  Mon 7 Dec → that nurse is asked again; if the old answer is forced through, the
  derived count is never lower than the truth.
- Each answer kind (date, Saturday, "New here, or on leave", "Longer ago")
  round-trips and derives the right count; schema check (`store._SCHEMA`) includes
  the new columns.
- i18n parity for the new keys; the engine suites are untouched and must stay green.
- Tests that assert the cards appear on the register move to the last-off page.

## 9. Records and docs

- Decision **034** — the last-off question gets its own page, and it is
  compulsory (owner: Primus; amends 005 and reverses its #7; his why, quoted from
  §1 and §4.5).
- Decision **035** — "New here, or on leave" means start fresh, and is a real
  answer (owner: Primus for the rule, Claude for the label and the answered
  marker, each recorded under its owner).
- Engine spec §10 — the unanswered paragraph updated to match §4/§6.
- `DEVELOPER.md` route reference — the new route; `?answers=1` replaced.

## 10. Done means

- Tests above pass; full suite green (run in the background — it is slow).
- Phone walk-through at 360px (the existing screenshot harness): page 1, page 2,
  change mode, a mid-run joiner — screenshots shown to Primus.
- The `web-design-guidelines` audit run over the changed templates/CSS.
- Migration pushed per runbook, merged, Render deploy green, checked live.

## 11. Left to the builder

Route and template names; exact JS structure for the card stack; how the step
label is rendered (a small macro is fine); the exact flash and heading copy within
the meaning above.
