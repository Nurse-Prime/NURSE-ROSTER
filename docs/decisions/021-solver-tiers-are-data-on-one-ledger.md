# 021 — Phase A's tiers are data, spent against one ledger

- **Date:** 2026-10-07
- **Owner:** Claude (implementation decision inside fix 5 of the approved
  architecture-fixes plan; no scheduling rule changes — spec §5's order and
  the rule index's tier table describe the same solve before and after)

## Context

`solve_week` ran up to five sequential CP-SAT solves by hand: two declared
tiers in a loop, then the split tier, then the pair tier, then phase B, with
four near-identical status ladders (INFEASIBLE → diagnose, UNKNOWN →
timeout, anything else → bug). Each tier took a fixed fraction of the time
limit. For a declared facility those fractions summed to 1.25 of the limit
*before* phase B's one-second floor, so the 30-second contract could run to
about 38. The infeasibility diagnosis bounded each one-nurse probe but not
the total, so a large ward could spend three probes per nurse.

## Decision

- A tier is a value: `_Tier(name, expr, fraction, tie_break)`. `_tiers_for`
  returns the table for a facility — `[rn_less, shortfall]` for a declared
  one, then `[splits, pairs]` for everyone, the pairs tier carrying the
  S17(ii) completion tie-break exactly as before.
- `_lock_tiers` is the one loop: minimise the tier's objective, charge the
  ledger, lock `expr <= value(expr)`, record the status. INFEASIBLE on the
  first tier returns to the caller for diagnosis; on any later tier it is a
  model bug (an incumbent already satisfies every bound) and raises. UNKNOWN
  anywhere raises `SolverTimedOut`. The quality note reads the statuses
  folded: OPTIMAL only when every tier proved its minimum.
- `_Budget` is a ledger over one deadline. A tier gets
  `min(fraction × total, remaining − reserve)`, floored at zero; phase B gets
  `max(remaining, reserve)`, the reserve being phase B's old one-second
  floor. Spent time is read in the units `_make_solver` limits by, so
  deterministic mode (decision 014) keeps working.
- The diagnosis probes share one ledger of ten seconds; a probe never takes
  more than what is left, and nurses left unprobed are simply not named.
- Hints are still carried only from the last tier into phase B, as before.
  The plan said to carry them tier to tier; that would change the search of
  an undeclared facility, which the same plan says must not change.

## Why

An undeclared facility's two tiers (0.25 + 0.5 of the limit) can never hit
the cap, so its slices are the exact fractions they always were and its
trajectory is unchanged — verified by recording rosters on deterministic
budgets before and after: the golden week, the starved two-RN ward and the
declared tiny ward (starved and default) are byte-identical. (The two-RN
ward on the default budget is not reproducible run to run on either version,
so it says nothing either way.) Only the declared overflow is trimmed: four
tiers now take at most the limit between them, and the whole solve at most
the limit plus the reserve.

## Rejected alternatives

- **Smaller fixed fractions for declared tiers** — keeps the hand-written
  sequence and the four ladders, and still cannot promise a total.
- **One weighted phase-A objective across all tiers** — a weighted sum only
  honours the order if the search runs long enough; the lexicographic tiers
  exist precisely because it does not (spec §5).
- **Carrying hints between tiers** — see above; a change in search for the
  default facility is a change the golden test cannot distinguish from a
  regression.
