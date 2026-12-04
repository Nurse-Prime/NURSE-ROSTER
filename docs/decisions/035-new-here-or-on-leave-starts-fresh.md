# 035 — "New here, or on leave" starts the nurse fresh, and is a real answer

- **Date:** 2026-12-03
- **Owner:** Primus for the rule; Claude for the label, the answered marker and
  the mechanism, each under its own heading below

## Context

Some nurses have no knowable last day off (new hire, back from leave), and the old
"I don't know" skip posted nothing, so she stayed "unanswered", stored as 0.
Part of decision 034 (design `docs/superpowers/specs/2026-12-01-last-off-own-page-design.md`, §4.2–4.3).

## Decision

- **Rule (Primus):** when the in-charge doesn't know, the nurse starts fresh:
  last off on the seam Saturday, a count of 0, her full six days.
- **Label (Claude):** the button says "New here, or on leave".
- **Marker (Claude):** it is stored as an answer (last off = the seam Saturday),
  not as "no answer". The "I don't know" skip is removed.
- **Mechanism (Claude):** the page posts absolute dates, and the server sets the
  Saturday the answer is about. A stale tab or a direct POST can then only
  raise a count (more rest), never lower it into an illegal run.

## Why

**Primus** (design §4.2): if the in-charge doesn't know, *"it's either because the
person never worked or they are off now… the app should just take it as 'this
person is off now.' They can get their full 6 days."*

**Claude, label:** "off right now" is wrong, because the question counts up to
Saturday: a nurse off today but working Wednesday–Saturday is at 4, not fresh.
"New here, or on leave" is true in the cases where it is unknowable, and in the
risky ones (a transfer-in mid-run, the register not at hand) a reader notices it
doesn't fit. Primus accepted it without objection; his reason for it is not
recorded.

**Claude, marker:** "answered" used to mean "the stored count is non-zero", so
Saturday and "not answered" were the same value and a page of cards would loop.
An explicit date removes the ambiguity.

**Claude, mechanism:** relative values ("3 days ago") posted from a tab left open
silently change meaning as the week turns; absolute dates plus a server-chosen
Saturday keep the derived count on the safe side.

## Rejected

- **Keep "I don't know" as a skip** — every nurse now has a one-tap honest answer.
- **"Off right now"** — untrue for a nurse still working up to Saturday.
- **Trust the client's Saturday** — a stale tab could then claim a fresher answer
  than it is.
