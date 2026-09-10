# 009 — S17's completion facet rides phase A's tie-break, not a bigger weight

- **Date:** 2026-09-09
- **Owner:** Claude (implementation decision; it changes no scheduling rule and
  moves no tier — every penalty weight in `engine/objective.py` is untouched,
  and S17 still sits below S12/S13 exactly where spec §4 puts it)

## Context

S17's tee-up facet (i) became a per-nurse penalty sum on 2026-09-09, so a
bigger team can rotate more than one weekend-off per week (design
`2026-09-09-rotation-fairness-design.md` §4). That was right, and it stands.

It also broke `test_completion_gives_sun_mon_off_after_a_teed_up_week`: facet
(ii), completion, stopped happening. The obvious reading — many due nurses now
out-weigh one nurse's 60-point completion term — turned out to be wrong.
Measured on the failing fixture, the completing roster *is* the better one
(objective 2345 vs 2620); the solver simply never finds it. Phase B closes
nowhere near its optimality gap on a real ward (incumbent ~2400 against a bound
of ~1815, single-worker, 10s), and a 60-point term is far below that noise
floor. Whether completion happened was decided by search luck, not by weight —
and the per-nurse tee-up change reshuffled the luck.

The pre-regression code was no better, only luckier: across seven fixtures
(10–30 nurses, three runs each) it completed 9 of 21 times. It happened to
score 3/3 on the one fixture the test used.

## Decision

Phase A's tie is broken toward closed weekend-off blocks. It still minimises
the RN adjacent-full pair count first — scaled so one pair outweighs every
completion miss combined — and among the many pair-minimal rosters it now
prefers those that close the teed-up blocks. Phase B is warm-started from that
roster, with its objective and weights exactly as before.

The same `s17_completion_misses` indicators serve both phases, so the rule
still has one definition and one set of variables. On a week where no due nurse
is teed up — most weeks — the list is empty, the tie-break is skipped
entirely, and the model, objective and trajectory are unchanged.

## Why

A soft rule that is a coin flip is not a rule. But the honest fix could not be
a bigger number: to clear phase B's noise floor, completion would have to be
worth several hundred points, which puts it above S13's 120-per-unit and buys
weekend-offs with the day-balance that spec §4 explicitly ranks higher.

Steering the warm start costs nothing on that ledger. Phase B keeps the full
weighted objective, so S13 and S14 still outrank S17 and the rule still
collapses gracefully when the week cannot afford the Sun+Mon — the collapse
test passes unchanged. And it is the mechanism this codebase already reaches
for when quality must not depend on when the search stops: the same phase
structure that hardened H8/H9 and locked the exemption minima, one tier down
and one degree softer — a preference among equals, not a locked bound.

It is also size-independent, which the weight ratio never was. The guarantee
does not rest on `_W_S17_COMPLETE` out-running some number of due nurses, so a
20- or 30-nurse ward cannot overrun it; that is what the new
`test_completion_survives_aggregate_tee_up_pressure` pins down.

## Rejected alternatives

- **Raise `_W_S17_COMPLETE` until it wins** — measured: 200+ is needed, which
  ranks completion above one unit of S13. That is a tier change, and tiers
  belong to Primus and the spec, not to a test that needs to go green.
- **Give completion its own locked lexicographic tier**, the way splits and
  pairs get one — genuinely robust, and rejected for the same reason: a locked
  bound would let a closed weekend-off outrank *any* amount of day-imbalance,
  inverting spec §4's "below S12/S13". Worth bringing to Primus as a ruling if
  the tie-break alone ever proves too weak.
- **Re-shape the penalty as a per-day gradient** (`1 - rest_sun`,
  `1 - rest_mon` instead of one reified miss) — promising in isolation (6/7
  fixtures vs the baseline's 2/7), but combined with the tie-break it measured
  *worse* (12/21 vs 15/21). The difference was trajectory noise, not signal, so
  the extra shape earned nothing.
- **Drop the completing nurse from facet (i)'s candidates** — defensible on the
  merits (she cannot both tee up a fresh block and close the one she is in, and
  the spec ranks completion first), but it measured neutral-to-worse (9/21) and
  it is a rule refinement nobody asked for. Left out.
