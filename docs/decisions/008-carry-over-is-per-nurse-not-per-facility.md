# 008 — The carry-over question is asked per nurse, not per facility

- **Date:** 2026-08-20
- **Owner:** Primus (project-shaping: it amends engine spec §10, a scheduling
  input, and changes what the engine is told about a real nurse's hours)

## Context

The sheet design spec left an open question: a nurse added after the first
roster gets no carry-over question, because `cold_start` was
`not store.list_roster_weeks(...)` — a property of the *ward*, not of the nurse.
It was recorded as "harmless for a new hire, wrong for someone transferring in
mid-run."

Investigating it before building showed the spec's proposed fix — show her the
card, store her answer — **would not have worked**, and would have been worse
than leaving it alone.

`app/service.py::_seam_inputs_for` has two branches. At cold start it reads
`store.load_carry_over_streaks`. For every later week it builds `carry_over`
**entirely** from the previous stored week's `ending_streak`, and never reads
the carry-over table at all. A nurse who joined after that week is absent from
the prior grid, so she gets no entry, and the engine reads an absent name as 0.

Demonstrated against the real code path before asking for the ruling:

```
stored in the carry_over table : {'Veteran': 0, 'Transfer': 5}
handed to the engine           : {'Veteran': 0}
HAZARD — her answer is discarded.
```

So the UI-only fix would have collected a number into a table nothing reads,
**and** stopped naming her in the "assumed to start fresh" warning — trading a
visible hazard for an invisible one.

## Decision

The carry-over question belongs to the **nurse**, not the facility. Any nurse
with no stored streak *and* no appearance in any stored week is asked it —
the whole team at cold start, one transfer-in in week 5.

Two guarantees hold in both directions:

1. **Derived history always wins.** A nurse who appears in a stored week takes
   her streak from that grid. Her entered answer is not read at solve time, and
   a late answer for her is discarded rather than stored.
2. **An unanswered nurse is still named.** She stores 0, so she appears in the
   sheet's "assumed to start fresh" warning until answered — on warm wards too,
   which previously showed that warning only at cold start.

Implemented in three places, one rule each:

- `store.names_ever_rostered` — the single "has derived history" query.
- `service._seam_inputs_for` — falls back to her entered streak only for names
  the prior week does not cover. **This is the half that closes the hazard.**
- `views._nurses_without_history` — drives the card, the warning, and the POST
  filter from that same definition.

## Why (Primus)

Asked whether §10 should extend to any nurse with no stored history: *"thats
exactly what I mean. gO AHEAD."*

The supporting arithmetic is the project's own founding failure. A nurse
arriving five days into a run, read as 0, can be given six more: **eleven
consecutive days** — the same class of error as the nurse who reached nine
because each week was drawn in isolation (project brief §2). "Only for the very
first roster" was never a rule about the law; it was an assumption that the tool
would always have seen a nurse before it had to schedule her, and a transfer-in
is exactly the case where it has not.

## Rejected alternatives

- **Build the spec's UI-only version** — the answer never reaches the engine;
  looks fixed, is not, and removes the warning that was the only visible trace.
- **Leave the hazard open and record it as accepted risk** — defensible while it
  was believed to be a new-hire edge case; not once it was clear a transfer-in
  is both the likeliest joiner and the likeliest to arrive mid-run.
- **Ask every nurse every week** — closes it too, and destroys the one-tap
  promise that made the carry-over question acceptable in the first place.
- **Let a hand answer override derived history** — simpler code path; rejected
  because a stored answer has no expiry, so an onboarding tap from a year ago
  could silently re-enter the seam and undo the very protection it was for.
