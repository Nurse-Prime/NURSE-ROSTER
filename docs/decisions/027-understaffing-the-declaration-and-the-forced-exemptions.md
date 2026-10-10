# 027 — Understaffing: the short-staffed declaration and the forced exemptions

- **Date:** 2026-07-17 (rulings D1–D3, flags F1–F2) and 2026-07-18 (the
  indirect-supervision condition); recorded 2026-10-10 under decision 025
- **Owner:** Primus (the rulings); built as two pull-request stacks. Full
  design: `docs/superpowers/specs/2026-07-17-understaffing-rulings-design.md`.

## Context

A real ward of one RN and three ENs supplies 28 block-presences a week
against the 42 that three staff per block require. Under hard H3/H4 it was
refused outright, and a pin-free nurse entering the week on a five-day streak
was refused too (the "Monday trap"): H7 forced her to rest by Monday and H8
glued her two rest days around it, so she could never work Monday. Both were
weeks a competent in-charge staffs by hand, thinly or with a split rest.

## Decision

- **D1, forced rest splits.** H8 (rest days together) is a comfort rule, not
  law: one rest day is 36 continuous hours, the Labour Act minimum. The
  engine may open an extra off-block only when the week is otherwise
  infeasible. Each nurse carries a split variable; phase A minimises total
  splits and locks the minimum before phase B. Every realised split is a
  warning naming the nurse and her off days. This retired the Monday-trap
  refusal: resting Sunday alone resets a streak.
- **D2, blocks without an RN, declared facilities only.** Behind a standing
  facility-level declaration (never a per-week button, never on by default)
  a block may run without an RN present. Each such block is a durable
  warning carrying the indirect-supervision instruction: before the shift
  runs, a registered nurse must be arranged on call, the matron, or a senior
  RN of a nearby department. The Nursing Act 2004 and its 2014 scope
  regulations permit direct or indirect supervision, so this is lawful. The
  instruction on the printed sheet was Primus's condition for shipping it.
- **D3, the staffing floor bends, declared facilities only.** Under the same
  declaration each block's shortfall below the floor is a bounded slack,
  minimised and locked like the other tiers. Every short block is a warning
  naming the headcount.
- **F1, the tier order.** Phase A solves RN-less blocks ≫ staff shortfall ≫
  rest splits ≫ RN adjacent-full pairs, each proven minimal and locked before
  the next. Safety before comfort; within comfort, rest before heavy days,
  because rest is closer to the law's spirit.
- **F2, the remnants that never bend.** At least one staff per block (a ward
  open 07:00–19:00 is never scheduled empty), at least one RN on the team
  (an all-EN ward is refused even when declared), and, in aggregate, at least
  14 block-presences a week. The precheck refuses these before the solver
  runs. The law tier (H5, H6, H7, H10) is untouched by any of this.
- **An undeclared facility is byte-identical to before.** The two safety
  tiers exist only when the declaration is on: no variables, no solve step.

## Why

Every exemption bends a rule the project chose for comfort or as a safety
margin above the statute, never the statute. Making the exemptions structural
(minimised in their own phase and locked as bounds) rather than weighted is
what lets the word "forced" be true: a slow host stopping the search early
cannot hand out a split or an RN-less block that a longer search would have
avoided. The declaration is standing and facility-level so that it is a
decision the in-charge makes once, with the supervision condition in front of
her, not a button pressed on a bad week.

## Rejected alternatives

- **Refusing thin wards** — the week is legally staffable under indirect
  supervision; a refusal was the tool declining work the in-charge does by
  hand.
- **A per-week "allow gaps" button** — invites the bad-week reflex and
  separates the decision from the condition it carries.
- **Weighting the exemptions inside phase B** — decays under the time limit,
  the mechanism that forced H8, H9 and H10 hard in the first place.
