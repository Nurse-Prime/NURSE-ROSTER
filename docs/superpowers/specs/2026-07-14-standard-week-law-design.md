# Standard-Week Law — Design

**Date:** 2026-07-14
**Status:** Approved by Primus (same day) after the target-semantics discussion.
**Supersedes:** the coverage-target machinery — the sustainable-target guidance
banner (PR #48, `2026-07-12-sustainable-target-guidance-design.md`) and the
planned-target choice flow (PR #51) are retired by this design.

---

## 1. The ruling

Day-shift v1 schedules **exactly the standard legal week for every nurse — 2
full shifts + 3 half shifts + 2 consecutive rest days = 40 paid hours — or it
refuses and says why.** The engine never assigns a week above 40 hours, never
converts a rest day into a shift, and never trades anyone's standard count
against coverage.

Rationale, in the in-charge's own words:

- Extra hours at an MoHSS facility are **unpaid**. A roster that "meets the
  target" by handing nurses 45–51-hour weeks is the software spending the
  staff's unpaid time. That is abuse, not scheduling.
- The configured coverage *target* existed only to authorize that trade
  (objective tier S1 outranking S2). With the trade banned, the target has no
  function: when everyone works a fixed standard week, per-block staffing is
  determined by team size (≈ N/2, spread by S13) and cannot be configured.
- **Understaffing is an HR problem.** The tool's job is to prove it and say it
  plainly, not to absorb it into people's rest days.
- One problem, one solution: save the in-charge the drafting time and the
  mental arithmetic of a legal, fair week. Overtime planning, configurable
  weekly hours, and pay arithmetic are a future paid tier (§9), not v1.

## 2. New hard rule — H10, the standard week

Promoted from soft S2, following the H8/H9 precedent (2026-07-04): quality
rules that must hold regardless of solver time limits are hard, not weighted.

Each nurse's weekly shift counts are **fixed by her workable days** (7 minus
pinned `D(r)` days and leave days). The engine chooses *placement only*:

| Workable days | Counts (hard equality) | Paid hours |
|---|---|---|
| 5, 6, or 7 | 2 full + 3 half | 40 |
| 4 | 2 full + 2 half | 34 |
| 3 | 2 full + 1 half | 28 |
| 2 | 1 full + 1 half | 17 |
| 1 | 1 full | 11 |
| 0 | — | 0 |

This is `engine/capacity.py`'s best-achievable table (derived from 11f + 6h ≤
40, f + h ≤ w, H9) promoted from advice to law. Notes:

- With 5+ workable days the nurse works 5 and rests the remainder; H8 already
  forces engine-chosen rest to form one consecutive block (or extend a pinned
  off-block). "Two consecutive rest days" is therefore H8 + H10 together.
- Pins reduce hours owed only when they cut workable days below 5 — a nurse
  who requests one day off still works her full 40 in the remaining six.
- Every row is H9-satisfiable in isolation (fulls separable by a half or a
  gap); interplay with coverage can still make a week infeasible, which is
  reported, never patched (§6).
- The SRN is untouched: fixed `4-7` Mon–Fri, outside coverage, as ever.

## 3. H9 amendment — forced paired fulls (RN floor only)

A strict standard week makes a 2-RN ward mathematically impossible: whenever
one RN takes her two consecutive rest days, the other alone must cover both
blocks of both days — two adjacent `7-7`s, which H9 bans. Today's engine
escapes by giving both RNs ~51-hour weeks; H10 closes that door.

Adjacent fulls are **legal under the Labour Act** (12h rest between 19:00 and
07:00 holds); H9 is a comfort rule of ours, not law. Ruling (Primus,
2026-07-14, choosing among refuse / allow-when-forced / defer): **allow
adjacent full pairs only when the RN floor forces them, scoped to RNs only.**
For ENs, H9 stays absolute: a week that could only be staffed by giving an EN
adjacent fulls is infeasible and refused, never bent.

"Only when forced" is structural, not weighted (decay-proof on a slow host,
same reasoning as the 2026-07-06 lexicographic S1+S2 phase):

1. **Phase A** minimizes the count of **RN** adjacent-full pairs (in-week and
   across the seam: a stored previous-Saturday `7-7` followed by a Sunday
   `7-7` counts as a pair; EN pairs are not in the count because they remain
   hard-banned). On any ward whose RN supply gives slack — 3+ RNs — the
   minimum is provably 0 and H9 behaves exactly as today.
2. That minimum is locked as a hard bound; **phase B** optimizes the full soft
   objective under it, warm-started from phase A's roster.
3. Every realized pair emits a durable warning naming the nurse and days
   ("only legal arrangement with 2 RNs this week").

## 4. Objective after the change

S1 and S2 leave the objective (one deleted, one hard). Remaining tiers keep
their relative order:

> RN depth (S14) ≫ even daily presence (S13) ≫ AM/PM balance (S10+S11) +
> kind week-ending (S12) > Sunday halves/rotation + weekend-off rotation
> (S15+S16+S17) ≫ Am-after-rest/Pm-before-rest/Am-separator (S7–S9) > fairness (S3)

- **S13 becomes the primary shaper of coverage**: with total presence fixed at
  ~7 per nurse by H10, evenness is what decides where the supply lands.
- **S12 is retained.** Chained-week cornering was measured under the target
  regime, but week-endings still interact with H7/H8/H9 seams; the rule is
  cheap and kind. Its sizing caveat (about unsustainable *targets*) is deleted
  along with targets.
- The old phase A (S1+S2 lexicographic) is replaced by §3's pair-minimizing
  phase A; the two-phase plumbing from PR #41 is reused, not removed.

## 5. Removals

- **S1 and the configured coverage target/floor.** The engine's demand
  numbers cease to be configuration. The staffing floor is **fixed spec law:
  3 per block** (H4) — this also settles the open floor-minimum ruling: the
  app no longer accepts any floor value; there is nothing to accept.
- **Creation forms:** the STAFF PER SHIFT section is deleted from facility and
  department creation. A department is created with a name, nothing else.
- **Settings:** target/floor inputs deleted; replaced by a read-only card
  stating the fixed legal limits and the team fact ("Your team of 8 staffs
  ~4 per shift; minimum team 6, at least 2 RNs").
- **Generate-time guidance banner** (three-state, PR #48) and its POST
  choice protocol, `target_override`, and i18n keys: deleted. The quiet state
  becomes the only state; refusals (§6) replace the guided choice.
- **Planned-target flow** (PR #51): the choice is gone, so new weeks record
  `planned_target = 3` (the fixed floor) and the view-time "planned below the
  standing target" note is removed. The column and stored history remain —
  old weeks keep their honest record and warning basis. No migration needed.
- **DB columns** for target/floor on departments: no longer read or written;
  physically dropped in a later housekeeping migration once the new law has
  run in production, not in this change.

## 6. Refusals are the front door

`engine/capacity.py` is repurposed from advisory arithmetic to **pre-solve
refusal checks** with plain-language, escalation-ready messages, evaluated
before CP-SAT runs:

- Team (floor nurses, SRN excluded) < 6 → "A ward legally needs at least 3
  staff on every shift; that takes a team of at least 6. This unit has N."
- RNs < 2 (after leave for the week) → "Every shift legally needs a Registered
  Nurse; covering all shifts takes at least 2 RNs. This week has N."
- Weekly presence supply (Σ per-nurse H10 counts) < 42 → "Too much leave this
  week: the team can staff X of the 42 required shift-slots," naming the
  shortfall.

These checks are advisory pre-empts for the common cases; the solver's own
infeasibility reporting (which day, which rule) remains the authoritative
backstop for everything the arithmetic can't see. The core guarantee is
unchanged: a provably legal roster, or a refusal with reasons — never a
wrong-but-plausible grid.

## 7. Warnings contract after the change

Durable, derivable-from-the-grid facts only:

- Blocks at the legal minimum (exactly 3 present).
- Forced paired fulls (§3), naming nurse and days.
- Per-nurse Sunday/public-holiday tallies (S3 accounting, unchanged).
- Leave-shortened weeks (informational: "Nurse X: 28h — 3 days leave").

Deleted: every "below target" warning. The solve-quality note (transient,
about the run) is unchanged. The web layer keeps showing all warnings —
the 2026-07-06 output-contract rule stands.

## 8. Documents to update (spec is law; code follows)

- `nurse-roster-engine-v1-spec_2.md`: add H10; amend H9 with the forced-pairs
  exemption; delete S1 and S2 (with promotion notes, same style as S5/S6);
  update §5 objective and the phase description; update §1 inputs (facility
  config loses target/floor) and §7 output (warnings contract, planned-target
  note); §9 parked list gains "configurable weekly hours / overtime counting
  and pay — future paid tier".
- `nurse-roster-project-brief.md` §6: "4 staff is the target" paragraph
  rewritten — staffing above the floor of 3 follows team size and evenness.
- The sustainable-target design doc gets a superseded-by header pointing here.

## 9. Explicitly not building (parked, future paid tier)

- Configurable weekly hours (40/45/…): the H10 table generalized to a chosen
  hour budget.
- Overtime as a first-class planned quantity, with counting and pay.
- Any workaround for wards that want longer weeks than the law's standard —
  "that's a story for another tool."

## 10. Testing

- **H10 unit tests:** for each workable-days row, a roster with the exact
  counts is accepted and every deviating mix (over- and under-count, wrong
  full/half split) is rejected.
- **Forced-pairs tests:** a 3-RN ward must solve with zero adjacent pairs
  (the minimum really is 0); a 2-RN ward must generate, at exactly 40h per
  RN, with pair warnings present; a 1-RN week must refuse.
- **Refusal tests:** 5-nurse team, 1-RN week, and a leave-crushed week each
  produce their §6 message; no roster is emitted.
- **Golden regression:** the Aranos week re-solved under the new law produces
  a new golden that **Primus approves by eye before it is blessed** — the bar
  remains "a roster I'd hand to my matron."
- Full suite green; deleted-feature tests (banner protocol, target override,
  planned-target choice) removed with their features.
