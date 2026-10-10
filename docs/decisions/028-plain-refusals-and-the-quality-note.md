# 028 — Plain refusals and the solve-quality note

- **Date:** 2026-07-16 (two production findings); recorded 2026-10-10 under
  decision 025
- **Owner:** Claude, approved by Primus. Built as the plain-language-refusals
  plan (`docs/superpowers/plans/2026-07-16-plain-refusals.md`) and the
  quality-note change that followed the same day's measurement.

## Context

The first external user read a refusal that said "H3" and did not know what
it meant. The same week, the live host returned rosters that were legal but
visibly unfair (repeated Sunday 7-7s, dropped weekends off) with no sign
anything was wrong: phase B had stopped at FEASIBLE with a proven optimality
gap of 29% or more, and the page said only "legal".

## Decision

- **Refusal prose carries no spec codes.** The sentence speaks the
  in-charge's language and says what to do next; `failing_constraint`
  carries the machine code. Every refusal also carries a `reason_key` from a
  closed vocabulary and its parameters, so the web layer re-renders it in the
  reader's language (English or Afrikaans) while the engine's own `reason`
  stays the English fallback. A key the catalogue does not know fails at
  construction.
- **A solve-quality note, separate from the warnings.** Warnings are durable
  facts derivable from the grid and are stored with the week. The note is
  about one run and is shown once, never persisted. It is set when a
  structural tier's proof was cut short (its count may not be minimal), when
  phase B never accepted its warm start, or when phase B stopped at FEASIBLE
  with a proven gap above 15% of the objective.
- **The threshold is 15%.** Healthy 30-second solves at real ward size
  measure a 4–10% gap, because CP-SAT's bound stays loose long after the
  incumbent is best; a note on every such week would cry wolf. The measured
  bad week sat at 29% and above.
- **`SolveStats` records the run** (phase statuses, objective, bound, wall
  time) and the web layer logs it, so search health in production is
  queryable after the fact.

## Why

A refusal is the product's most important sentence: it is what the in-charge
forwards to the matron. It has to name the day, the people and the next step
in words she would use. The quality note exists because the output contract
(spec §7) says the interface must show what the engine knows; a roster that
is legal but unpolished in a way that costs fairness is something the engine
knows and must say.

## Rejected alternatives

- **Noting every non-OPTIMAL solve** — the previous heuristic; it fired on
  healthy weeks and was ignored.
- **Storing the note with the week** — it describes a run, not the roster;
  regenerating may clear it, and a stored week's facts must be derivable from
  its grid.
- **Translating refusals in the engine** — the engine knows nothing of the
  interface; a key plus parameters keeps one vocabulary both layers check.
