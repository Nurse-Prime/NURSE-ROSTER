# Carry-Over Day-Ticker — Design (2026-07-18)

**Status:** APPROVED by Primus 2026-07-18.

## 1. The problem (field report, 2026-07-18)

Users misread the carry-over question. The app asks for a bare number 0–6 under
the title "Last week's duty", and in-charges answer the question they *think* is
being asked — "how many days does this nurse work in a week?" — so they type 5
for everyone, straight from their head, without counting anything. A team
wrongly marked as 5-days-tired forces immediate rests, forced splits (H8
exemption warnings), or refusals in week one. This is the likely cause of the
Onandjokwe carry-over values ("message the user re last week's duty" was already
on the follow-up list).

Root cause: **the shipped UI deviated from spec §10.** The spec's onboarding
design was never a number — it was "for each nurse, tick which of the last 6
days were worked vs rest, and the tool derives the streak." The number input was
a shortcut, and it created a question ambiguous enough to invite the wrong
mental model. Helper text cannot fix it, because users who already "know" what
the field means have no reason to read the help.

## 2. The fix — ask the spec's question

Both capture surfaces stop asking for a number and show, per nurse, **six
tick-chips with real dates — Mon…Sat, the six days ending on the Saturday
before the upcoming Sunday** (computed at page render). Tick = she worked that
day; untouched = off. Concrete past dates make the wrong reading unaskable:
"did she work Monday 14 July?" cannot be confused with "how many days per week
is she supposed to work."

- Page retitle: "Last week's duty" → EN **"Who worked which days last week?"**
  (AF drafted alongside, flagged `# review` per convention).
- Intro copy names the failure mode head-on: "Tick the days each nurse
  actually worked — not the days she is supposed to work. The tool works out
  the rest itself."
- Six days, not seven: H7's carry-over is a 0–6 trailing streak as of Saturday
  (spec §1); a 6-day lookback fully determines the decision (spec H7).

## 3. Derivation — one source of truth, storage untouched

A single web-layer helper `_streak_from_ticks` counts the **trailing** run of
ticked days ending Saturday. Gaps earlier in the window are irrelevant (exactly
H7's lookback semantics): Mon–Wed ticked but Thu–Sat off derives 0. The result
feeds the existing `set_carry_over_streaks` — **only the 0–6 streak is
persisted**. No schema change, no engine change, no migration. The ticks are
richer than the model needs; persisting them would create a second source of
truth, so they are derived at the boundary and discarded.

The review page pre-fills ticks from stored streaks (streak N → the trailing N
days ticked) — a lossless round-trip in the only direction that matters.

## 4. Surfaces and mechanics

- Shared partial `_streak_ticker.html`, used by `carry_over.html` (whole team)
  and `nurse_add.html` (one nurse). The partial takes a field prefix: the
  review page names checkboxes `worked:<nurse>:<i>`; the add-nurse form uses
  `worked:<i>` (the nurse's name is a sibling field, unknown until submit).
  Index `i` runs 0–5, 0 = Monday … 5 = Saturday.
- Parsing replaces `_streaks_from_review_form`'s number reads; the same
  clamping/ownership properties hold (every current nurse returned, foreign
  fields never read).
- Zero-JS baseline: plain checkboxes, derivation on POST, server-rendered
  caption "= N days in a row going into this week" from stored data. Light
  progressive enhancement (sanctioned "htmx / light JS" posture): a few lines
  of vanilla JS updating the caption live as chips are ticked.

## 5. Deliberately unchanged

- Locked-after-first-roster behaviour and copy.
- Stored data shape and the engine's `carry_over` input.
- The gap guard (PR #32) and the staleness edge (ticking weeks before
  generating) — that is the deferred Tier-2 re-entry item and stays deferred.
- The engine spec: **no amendment needed** — §10 already prescribes this
  design; the code is catching up to the spec.

## 6. Tests

- Unit: `_streak_from_ticks` — empty, all six, gap-then-work (trailing run
  wins), work-then-gap (derives 0), single Saturday tick.
- POST round-trips for both forms; streak → ticks → same streak pre-fill.
- Locked page unchanged; EN/AF string presence (AF `# review` flagged).
- Full suite green (pytest + black + ruff + mypy engine web app).

## Open items for Primus

- AF copy review (drafted with `# review` markers, as usual).
- After ship: nudge the Onandjokwe facility — the carry-over page stays
  editable until their first roster exists, so they can re-enter correct days
  and their forced-split warnings may disappear.
