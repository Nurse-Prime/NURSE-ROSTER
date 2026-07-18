# Carry-Over "Last Day Off" Picker — Design (2026-07-18)

**Status:** APPROVED by Primus 2026-07-18. The last-off simplification is his
own proposal (2026-07-18), superseding the day-ticker draft of the same date —
and, with it, spec §10's tick mechanism (one-line amendment, §7 below).

## 1. The problem (field report, 2026-07-18)

Users misread the carry-over question. The app asks for a bare number 0–6 under
the title "Last week's duty", and in-charges answer the question they *think* is
being asked — "how many days does this nurse work in a week?" — so they type 5
for everyone, straight from their head, without counting anything. A team
wrongly marked as 5-days-tired forces immediate rests, forced splits (H8
exemption warnings), or refusals in week one. This is the likely cause of the
Onandjokwe carry-over values ("message the user re last week's duty" was already
on the follow-up list).

Root cause: the question format. A bare count invites the wrong mental model,
and helper text cannot fix it — users who already "know" what the field means
have no reason to read the help. The reliable cure is a question the wrong
model cannot attach to.

## 2. The fix — ask for her most recent day off

Both capture surfaces stop asking for a number. Per nurse, **eight radio chips
with real dates**: the seam Saturday (the Saturday before the upcoming Sunday,
computed at page render), the six days before it, and "longer ago than that".
The question: **"When was she last off?"**

This is the spec-H7 sufficient statistic in date form — the engine only ever
needs the trailing run of worked days, and the most recent day off pins it
exactly. It is also answerable correctly *from memory*, which is where the
users already are: "When was Selma last off?" → "Wednesday." No count to
invent, no paper roster required, one tap per nurse, and single-select radios
cannot produce a half-answered row.

Streak derivation (seam Saturday = day 0, counting back):

| Last off (example week, seam Sat 18) | Streak |
|---|---|
| Sat 18 — chip labelled "or wasn't working last week" | 0 |
| Fri 17 | 1 |
| Thu 16 | 2 |
| Wed 15 | 3 |
| Tue 14 | 4 |
| Mon 13 | 5 |
| Sun 12 | 6 |
| Longer ago than that | 6 (clamped: already at/past the H7 limit — the engine forces immediate rest, which is the correct handling) |

Split off-days resolve correctly by construction (off Thu *and* Sat → last off
Sat → streak 0 — identical to what day-ticks would derive).

- Page retitle: "Last week's duty" → EN **"When was each nurse last off?"**
  (AF drafted alongside, flagged `# review` per convention).
- Intro copy names the failure mode: "Pick each nurse's most recent day off —
  not the days she is supposed to work. The tool counts her working streak
  itself."

## 3. Derivation — one source of truth, storage untouched

A single web-layer helper maps chip index → streak (`streak = index`, with
"longer ago" → 6). The result feeds the existing `set_carry_over_streaks` —
**only the 0–6 streak is persisted**. No schema change, no engine change, no
migration. The chip is a richer question format, not richer data: it derives at
the boundary and is discarded.

The review page pre-fills each nurse's chip from her stored streak (streak N →
the day-N chip; stored 0 → the Saturday chip), a lossless round-trip.

**No default selection anywhere** (settled by the approved Option A mockup,
whose "unanswered" dim state must be representable): an untouched radio group
posts nothing, nothing is stored, and the review page renders that nurse as
unanswered — dimmed prompt, counted in "Save — {answered} of {total}
answered". Solve time already treats an absent name as streak 0 (the engine's
documented default), so an unanswered nurse generates exactly as today.

## 4. Presentation (mockup-approved 2026-07-18, Option A)

One scrollable page, a chip row per nurse — chosen over a one-nurse-per-screen
wizard in the visual companion session. The row reads chronologically left →
right toward the new week: `Longer ago · Sun 12 · Mon 13 · … · Sat 18`, each
chip carrying the weekday and real date. Tap fills the chip dark and a bold
confirmation line appears: "✓ 3 days in a row going into the new week."
Unanswered rows show a visibly dimmed prompt; the Save button counts progress
("Save — 4 of 6 answered").

**Readability requirements (Primus's directive: users don't read prose):**

- The page must be usable without reading anything beyond the title. One
  short intro line maximum, with only the vital words emphasised (bold
  "**last day off**"); all other explanatory prose is cut or moved behind the
  existing help pattern.
- Big text: nurse names bold and large; chips are real touch targets
  (≥ 44 px tap height on phones); the confirmation line is bold, coloured,
  and icon-led (✓) so the feedback is visible without reading.
- State must be scannable at a glance: answered rows (filled chip + green
  line) vs unanswered rows (dimmed prompt) distinguishable without reading.

## 4b. Surfaces and mechanics

- Shared partial `_last_off_picker.html`, used by `carry_over.html` (whole
  team) and `nurse_add.html` (one nurse). The partial takes a field prefix:
  the review page names radios `last_off:<nurse>`; the add-nurse form uses
  `last_off` (the nurse's name is a sibling field, unknown until submit).
  Radio values 0–6 (days before the seam Saturday) and `7+` (longer ago).
- Parsing replaces `_streaks_from_review_form`'s number reads; the same
  ownership properties hold (every current nurse returned, foreign fields
  never read, out-of-range values clamp safely).
- Zero-JS baseline: plain radios, derivation on POST, server-rendered caption
  "= N days in a row going into the new week" from stored data. Light
  progressive enhancement (sanctioned "htmx / light JS" posture): a few lines
  of vanilla JS updating the caption live as a chip is picked — the user
  watches the app do the math they used to guess, which is itself the trust
  repair.

## 5. Deliberately unchanged

- Locked-after-first-roster behaviour and copy.
- Stored data shape and the engine's `carry_over` input.
- The gap guard (PR #32) and the staleness edge (answering weeks before
  generating) — that is the deferred Tier-2 re-entry item and stays deferred.

## 6. Tests

- Unit: chip-value → streak mapping — each of 0–6, the `7+` clamp, blank and
  garbage values (→ 0, matching today's `_parse_carry_streak` posture).
- POST round-trips for both forms; streak → chip → same streak pre-fill.
- Locked page unchanged; EN/AF string presence (AF `# review` flagged).
- Full suite green (pytest + black + ruff + mypy engine web app).

## 7. Spec amendment (§10)

Spec §10 currently prescribes ticking each of the last 6 days worked-vs-rest.
Amend to record the 2026-07-18 ruling: onboarding asks instead for each
nurse's **most recent day off** (date chips: seam Saturday, six prior days,
"longer ago"), from which the tool derives the same 0–6 trailing streak. The
rationale — a single memorable fact beats six reconstructed ticks, and it is
the H7 sufficient statistic either way — goes in the amendment sentence.

## Open items for Primus

- AF copy review (drafted with `# review` markers, as usual).
- After ship: nudge the Onandjokwe facility — the carry-over page stays
  editable until their first roster exists, so they can re-answer correctly
  and their forced-split warnings may disappear.
