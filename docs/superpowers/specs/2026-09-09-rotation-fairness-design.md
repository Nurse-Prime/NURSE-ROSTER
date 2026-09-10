# Rotation Fairness — Self-Calibrating Sunday & Weekend-Off Rotation — Design

**Date:** 2026-09-09
**Status:** Approved design, awaiting implementation plan
**Origin:** Primus relayed live feedback from Aranos nurses — "who got a 7," "who
got a weekend off" — and a long-standing informal norm: one full Sunday and two
half Sundays a month, plus an occasional weekend off, feels fair, and its absence
is the recurring complaint. Reading the actual S16/S17 code (this conversation,
2026-09-09) surfaced two real gaps behind that complaint, and a false start on
the fix that's worth recording so it isn't repeated.

---

## 1. Problem

**Gap A — the lookback windows are fixed constants, not derived from the team.**
`_SUNDAY_HISTORY_WEEKS = 4` and `_WEEKEND_OFF_WEEKS = 26`
([app/service.py:31-36](../../../app/service.py#L31-L36)) are hand-picked numbers
tuned by feel for Aranos scale. S13 and S14 don't do this — they compute their
targets from the team's own numbers (mean block-presence, RN count) so they
self-calibrate to any team size. S16/S17 don't yet have that property.

**Gap B — S17's tee-up facet is structurally capped at one nurse, regardless of
team size.** `_s17_weekend_off`
([engine/objective.py:297-349](../../../engine/objective.py#L297-L349)) builds an
`ends` list across every "due" nurse and only penalises the week when **none** of
them land Fri+Sat rest (`tee_miss >= 1 - sum(ends)`) — an OR, satisfied by any
one. A 5-person ward and a 25-person ward both get exactly one nurse rotated
onto a weekend-off per week. The code comment names this outright: *"at one
weekend-off per week a full cycle takes ~team-size weeks"* — for a 20-person
team that's a ~20-week (~4-5 month) full rotation, which is almost certainly why
it doesn't feel like it's happening at all.

**Gap C — nothing is ever surfaced when a nurse falls behind.** The ranking
mechanism (whoever's most overdue is cheapest for the solver to pick) already
re-prioritises a nurse who was skipped this cycle — that part needs no fix. But
the in-charge has no visibility into it: no warning today says "she was due and
didn't get it."

**A false start, recorded so it isn't retried.** The first version of this design
proposed deriving the weekend-off concurrency target from the *historical
average* of completed weekend-offs per week (the same technique planned for
Sunday). That's circular for weekend-off specifically: the observed history was
produced *by the very rule (Gap B) being fixed*. A target computed from it would
converge back to "one," permanently. Sunday doesn't have this problem —
`_s16_sunday_rotation`'s full-Sunday count is set by S15's coverage arithmetic,
which is demand-driven and not artificially capped by anything we're changing —
so a historical-average cadence is a legitimate, non-circular basis there. It is
not for weekend-off; §4 below uses a different, forward-looking fix instead.

## 2. Decision

**Self-calibrating soft targets, S13/S14-style — computed from the team's own
numbers, optimised hard, allowed to flex when a week genuinely has no room. No
facility-level dial.**

Rejected alternatives:

- **Hard, refuse-if-missed guarantee** (the H8/H9/H10 promotion pattern) —
  rejected. A true cross-week hard guarantee needs either multi-week batch
  solving or a new hard-eligibility rule with a forced-exemption escape hatch.
  The underlying history-based ranking already re-prioritises a skipped nurse
  for free; a hard rule buys nothing over a warning here, at real implementation
  cost.
- **User-configurable rotation cycle length or weekend-off percentage** —
  rejected. This project has deliberately removed exactly this kind of dial
  everywhere else (the coverage target, the staffing floor) — see the
  2026-07-14 standard-week ruling. A manually-set value could also fight S13/H4
  with no safety rail, since neither S13 nor H4 know a facility "wants" a
  particular concentration.
- **Historical-average-derived weekend-off concurrency target** — rejected per
  §1's false start; see §4 for the actual fix.

## 3. Sunday rotation — no mechanism change, add an overdue warning

S15/S16 stay exactly as they are: S15 already decides *how many* Sunday fulls a
week needs (coverage-driven, never artificially capped), S16 already decides
*who* gets them (cost-weighted by recent history, cheapest = least recent).
Nothing here is broken; what's missing is visibility.

**Derived facts** (computed in `app/service.py`, same layer that already builds
`sunday_history` — the engine never touches the store):

- `avg_full_sundays_per_week`: mean full-Sunday count across the last
  `min(available, 26)` stored weeks (a bound on the read, not a target).
- `expected_cycle_weeks = ceil(floor_nurse_count / avg_full_sundays_per_week)`,
  per facility. Cold start (no stored weeks, or zero observed fulls) suppresses
  the warning entirely — there's no basis to judge "overdue" yet, same spirit as
  every other cold-start default in this spec.
- Per nurse: `weeks_since_last_full_sunday`, found by scanning stored weeks
  back from the most recent. A nurse who has **never appeared in any stored
  week** (genuinely new, per the onboarding-sheet precedent) is not flagged —
  she hasn't had time to be overdue.

**Warning.** When `weeks_since_last_full_sunday` exceeds
`expected_cycle_weeks × margin` (margin proposed at 1.5, to be validated against
real Aranos history during implementation rather than asserted here), emit a
durable warning naming the nurse: *"Nurse X hasn't had a full Sunday in N
weeks (expected roughly every {expected_cycle_weeks})."*

Half-Sunday-specific overdue tracking is deliberately **out of scope** for this
pass (§7) — the full Sunday is the one nurses actually complained about missing.

## 4. Weekend-off concurrency — fix the cap, not a computed percentage

**The insight that replaces the rejected historical-average approach:** a
weekend-off grants no extra rest (spec S17) — it only moves *where* a nurse's
already-fixed two standard rest days land. So the true limiting factor was never
"how many people are allowed to be off," it's "how much rest can cluster onto
Fri/Sat/Sun/Mon specifically" — and S13 (even daily presence,
[engine/objective.py:182-249](../../../engine/objective.py#L182-L249)) already
measures exactly that, for every day of the week, self-calibrated to this
team's own mean. No new capacity-math subsystem is needed, and no percentage is
ever computed or stored.

**The fix (Gap B).** Change `_s17_weekend_off`'s tee-up facet (i) from an OR
(the single `tee_miss` flag, satisfied by any one due nurse) into a **per-nurse
sum**, exactly mirroring how its completion facet (ii) already works — that
facet already loops every due nurse independently and has never been capped at
one:

```python
# today (i): one shared miss flag, credit for ANY ONE due nurse
tee_miss = model.new_bool_var(...)
model.add(tee_miss >= 1 - sum(ends))
terms.append(_W_S17_TEE * tee_miss)

# proposed (i): one miss term PER due nurse, same shape as facet (ii)
for i in sorted(due):
    end = model.new_bool_var(f"s17_tee_end_n{i}")
    model.add(end <= shift_vars[i][fri][ShiftState.REST])
    model.add(end <= shift_vars[i][sat][ShiftState.REST])
    miss = model.new_bool_var(f"s17_tee_miss_n{i}")
    model.add(miss >= 1 - end)
    terms.append(_W_S17_TEE * miss)
```

Removing the artificial "exactly one" ceiling lets the solver tee up as many due
nurses as the week can actually afford — bounded purely by S13's existing
counterweight, the same tension every other soft-rule pair in `objective.py`
already resolves by weight (S7/S9 vs. S11 is the existing precedent for two
rules pulling in different directions with no explicit target number).

**Expected weight tuning.** `_W_S17_TEE` was calibrated when it only ever needed
to move one flag; applied per-nurse it may pull harder than intended on a large
team where many nurses tie for "most due." This is expected empirical tuning
work, not a design gap — the same kind of live-dogfood calibration this project
has done before (see the 2026-07-12 sustainable-target design's overtime
constant, derived from a real observed week). Flag in the implementation plan:
validate against real Aranos-scale data and a synthetic larger-team fixture
before calling the weight final.

**Overdue warning.** Once Gap B is fixed, completions-per-week is no longer
artificially throttled, so the same historical-average cadence approach used
for Sunday (§3) becomes valid here too: `expected_cycle_weeks` from observed
completions/week, per-nurse `weeks_since_last_completed_weekend_off`, warn past
the margin. Same cold-start and never-appeared suppression rules as §3.

## 5. Where this lives (architecture)

Unchanged layering: `web` → `app` → `engine`, engine never touches the store.

- New derived facts (`avg_full_sundays_per_week`, `expected_cycle_weeks` for
  both Sunday and weekend-off, per-nurse `weeks_since_last_*`) are computed in
  `app/service.py` alongside the existing `_sunday_history_from` /
  `_weekend_off_history_from`, from the same stored-week read.
- They're threaded into `RosterInput` the same way `sunday_history` and
  `weekend_off_history` already are today — the engine only ever receives
  precomputed numbers.
- The new overdue warnings are computed wherever the existing per-nurse
  warnings already live (`engine/warnings.py`), reading these same derived
  facts — no new warning subsystem, just two new named facts feeding the
  existing output contract (spec §7).
- The S17 objective change (§4) is confined to `_s17_weekend_off` in
  `engine/objective.py` — no change to its function signature or the data it
  already receives.

## 6. Tests

- **Unit (derived facts):** `expected_cycle_weeks` arithmetic across a few
  team-size/throughput combinations; cold start (no stored weeks, or zero
  observed rate) suppresses the warning; a nurse who has never appeared in any
  stored week is not flagged; a genuinely overdue nurse is flagged past the
  margin.
- **Objective (S17 change):** a regression test replacing the old
  single-flag assumption with the per-nurse sum; a synthetic ~20-nurse fixture
  shows more than one concurrent weekend-off where today's code caps at one,
  while S13's presence band and H4's floor stay respected.
- **Golden Aranos regression:** must stay byte-identical, or the diff is
  reviewed and justified explicitly — Aranos's small team may not have enough
  simultaneously-due nurses for the S17 change to visibly move anything, which
  would itself confirm the fix is scale-triggered as intended.

## 7. Out of scope

- Public holidays — no handling exists anywhere in the engine today (confirmed
  by grep during this conversation); explicitly deferred by Primus to a
  separate, later design.
- Half-Sunday-specific overdue warnings (§3) — only full-Sunday cadence in this
  pass.
- Any user-configurable cycle length or concurrency percentage (rejected, §2).
- Hard/refuse-if-missed guarantees, multi-week batch solving (rejected, §2).
- The earlier "customisable short-staffed mode" discussion from this same
  conversation (per-facility toggles for exceeding the standard week / fewer
  rest days / working alone) — a separate, unresolved thread; not part of this
  design.

## 8. Spec amendment

`docs/nurse-roster-engine-v1-spec_2.md` S16 and S17 get updated to describe the
self-calibrated cadence and the corrected S17 tee-up mechanism; §7's output
contract gains the two new overdue-warning types.
