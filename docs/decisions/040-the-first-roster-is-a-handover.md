# 040 — The first roster is a handover: an inherited run may end late

- **Date:** 2026-12-10
- **Owner:** Primus (the rule and its ranking); Claude (how the engine counts it)

## Context

Primus could not generate his ward's first roster. His supervisor's paper
roster leaves nurses on 6–9-day runs, the last-off answers cap them at 6, and
H7 then forces every one of them to rest the first Sunday. Too few were left to
staff it, so the week was refused. What the app knows (the law) and what is on
the floor (the paper roster) disagree on the first week, and only then.

## Decision

- **Primus:** for a unit's first roster only (no stored week before it), a run
  carried in from before the tool may continue past 6 days, but only as far as
  staffing the week forces. Extending an inherited run is preferred to running
  a block short or without an RN (option "a"), so the safety floors stay hard
  for an undeclared facility. From the second roster on, H7 is absolute.
  Transfer-ins in later weeks are not covered.
- **Claude:** each worked day of a carried-in run beyond the 6th is an
  "inherited-overrun day". It is a phase-A tier, proven minimal and locked
  before phase B, ranked below the declared tiers and above rest splits and RN
  pairs. Windows wholly inside the week stay hard. The flag is
  `WeekHistory.handover`, derived from "no stored week before this one", so
  generation and the view-time warnings read the same fact (decision 019).
  Every overrun day is a warning naming the nurse, the days and her first day
  off.

## Why

**Primus** (2026-12-10): "what the app knows and what is on the floor is
different, so we need a way to take in what is on the floor — once off, and
from the second roster then enforce the app's right of way." A team of 17
is not short-staffed, so short-staffed mode was the wrong tool.

**Claude:** a tier, not a weight, for the same decay-proofing reason as
decision 027: a slow host must never extend a run a healthier search would
not. Keeping in-week windows hard means the tool can only shorten the old
roster's damage, never add its own.

## Rejected alternatives

- Ignore carried-in streaks on week 1: lets the tool hand out 10–14-day runs.
- Short-staffed mode: a standing setting for genuinely thin teams; left on, it
  would let a later, properly refusable week through.
- Keep refusing with a better message: correct, but every new customer
  arrives from a paper roster, and a first-use refusal they can't act on loses
  them.
