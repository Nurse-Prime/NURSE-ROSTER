# Nurse Roster Engine — v1 Specification

**Scope:** Day-shift rostering, single facility/department unit, weekly (Sun–Sat).
**Reference facility:** Aranos Health Centre (OPD + IPD + Maternity, combined into one roster because the facility is small).
**Status:** Rule-set locked. Ready to translate into solver code when the build starts.

---

## 0. Coverage model (confirmed)

"A block" is a half-day. The ward is open 07:00–19:00 = two blocks:

- **Morning block** (07:00–13:00): covered by `Am` nurses + `7-7` nurses
- **Afternoon block** (13:00–19:00): covered by `Pm` nurses + `7-7` nurses

A `7-7` nurse is present for the **whole day**, so counts toward **both** blocks — including the RN requirement for both. All coverage rules below are evaluated **per block**.

---

## 1. Inputs

| Input | Detail |
|---|---|
| Nurse pool | Each nurse: name, rank (`SRN` / `RN` / `EN`), midwife flag (default true) |
| SRN | Fixed schedule, not a decision: `4-7` (07:00–16:00) Mon–Fri, off weekends. Sits **outside** the clinical floor count. |
| Requests (`D(r)`) | List of (nurse, date) hard **unavailability** pins. Collected in advance (currently the physical request book). Engine cannot place any shift there. |
| Leave | List of (nurse, date-range, type: annual / vacation / sick / compassionate / workshop). Formal, separate accounting from `D(r)`. |
| Carry-over streak | Each nurse's **trailing consecutive-work streak** as of the previous Saturday (0–6 days). Needed only to protect the week seam (see H7). **Cold-start only:** entered once at onboarding; after the first generated week the tool carries it forward automatically. |
| Previous-Saturday full flag | Per nurse: **was the previous Saturday a `7-7`?** Protects the H9 seam (no Sunday `7-7` after a Saturday `7-7`). **Never entered by hand:** derived automatically from the stored prior week from week 2 onward; unknown (treated as "no") at cold start. |
| Sunday history | Per nurse: **counts of full and half Sundays** across the recent stored weeks (the service reads the last 4 — roughly one rotation cycle at Aranos scale). Feeds S16 so the Sunday premium rotates instead of landing on the same nurses. **Never entered by hand:** derived from stored weeks; an absent nurse = zero history (cold start rotates freely). |
| Weekend-off seam | Per nurse, two derived facts feeding S17: **did the previous stored week end with Fri+Sat off** (the teed-up half of a weekend-off block), and **how many completed weekend-offs** (four consecutive off days across a seam) she has in the lookback window (up to 26 stored weeks). **Never entered by hand:** derived from stored weeks; unknown/absent = not teed, zero history (cold start rotates freely). |
| Facility config | Nothing coverage-related is configurable since the 2026-07-14 standard-week ruling: the floor is statutory (H4) and the coverage target is abolished (S1 removed). |

---

## 2. Decision variable

For each **(nurse, day)**, the engine assigns exactly one state:

| State | Hours (paid) | Morning presence | Afternoon presence |
|---|---|---|---|
| `Am` | 6 | ✓ | — |
| `Pm` | 6 | — | ✓ |
| `7-7` | 11 | ✓ | ✓ |
| `D` (rest) | 0 | — | — |
| `Leave` | 0 | — | — |

(The SRN's `4-7` is pre-set, not chosen, and not counted in coverage.)

---

## 3. Hard constraints — engine NEVER outputs a roster that breaks these

- **H1 — One state per nurse per day.**
- **H2 — Pins are fixed.** No shift on any `D(r)` (requested off) or leave date.
- **H3 — RN floor (legal, never bends).** Every block, every day: **≥ 1 RN present.** ENs cannot run a shift alone — only an RN can administer certain drugs (e.g. diazepam). This is the line that makes the tool trustworthy.
- **H4 — Staffing floor.** Every block, every day: **≥ 3 staff present.** This is the number that can never be crossed. **Fixed law since the 2026-07-14 standard-week ruling:** the floor is the statutory envelope (`LegalLimits.coverage_floor = 3`), not facility configuration — this settles the old open floor-minimum ruling; there is no floor value left to accept, only the one number.
- **H5 — Weekly hours cap.** ≤ 60 paid hours per nurse per week (Labour Act, emergency-healthcare ceiling).
- **H6 — Daily rest ≥ 12h between consecutive working days.** *Note: in day-shift-only, this is automatically satisfied — the latest a shift ends is 19:00 and the earliest the next starts is 07:00 = exactly 12h. It is non-binding in v1 and only starts to bite in v2 (nights). Listed for completeness.*
- **H7 — Weekly rest ≥ 36h continuous per rolling 7-day window.** In day-shift-only this reduces to **"at least one rest day every 7 days → no more than 6 consecutive working days."** **Must be checked across the seam** using each nurse's carry-over streak — this is the exact bug found in the existing hand-made rosters (one nurse hit 9 straight days because each week was built in isolation). Because the legal maximum is 6 consecutive days, a 6-day lookback fully determines the decision, and only worked-vs-rest is needed — not the shift detail.
- **H8 — Rest days are consecutive** *(promoted from soft S5, 2026-07-04; amended 2026-07-17)*. A nurse's off days within the week — engine-chosen rest (`D`), requested rest (`D(r)`), and leave all count as "off" — must form **one consecutive block**: an isolated single day off between worked days does not feel like rest and is banned. Precisely: the engine may never create **more** off-blocks than the nurse's own pins (`D(r)` + leave) already form; with no pins that means exactly one block, and any rest the engine adds must extend an existing off-block, never open a new one. If the nurse *herself* requests split days in the request book, her request stands (H2 pins win) — H8 binds the engine's choices, not hers. Evaluated within the week in v1: a block must be whole inside the week (no pairing of single edge days across the seam). **Forced-split exemption (ruling 2026-07-17, understaffing design doc):** the engine may open an extra off-block **only when the week is otherwise infeasible** — the common case being a carry-over streak whose only legal resolution is a lone Sunday rest (resting Sunday alone resets a 5-day streak and satisfies H7's 36 continuous hours: Sat 19:00 → Mon 07:00). Structural, not weighted, exactly like H9's exemption: **phase A** minimises the total split count lexicographically **above** the RN adjacent-full pair count (splits are the worse bend — rest is closer to the law's spirit), and both minima are locked as hard bounds before phase B, so a split can never appear on a week solvable without one no matter when a slow host stops the search. Every realized split is a durable warning naming the nurse and her off days, with the reassurance that a single rest day still delivers the legal 36 continuous hours. Splitting is **placement-only**: H10's weekly counts are untouched, so no split ever changes anyone's hours or number of rest days. Rest-splitting is **legal under the Labour Act** — H8 is our comfort rule, not law, so the exemption only ever bends comfort, never H5/H6/H7. *(This exemption retired the 2026-07-16 "Monday trap" refusal diagnosis after one day in production: a pin-free nurse on a 5-day streak was provably unable to work Monday only while splits were banned; those weeks now generate.)*
- **H9 — No back-to-back full days** *(promoted from soft S6, 2026-07-04; amended 2026-07-14)*. Two `7-7` (11h) shifts must never fall on adjacent days — **including across the week seam**: when the previous Saturday was a `7-7` (known from the stored prior week from week 2 onward), Sunday may not be a `7-7`. At cold start the previous Saturday's shift type is unknown and a Sunday `7-7` is permitted (limitation of the very first generated week only). **Forced-pairs exemption, RN floor only (ruling 2026-07-14):** for ENs the ban stays absolute — a week only staffable by giving an EN adjacent fulls is infeasible and refused, never bent. For RNs, an adjacent pair is allowed **only when the RN floor forces it**: under hard H10 a 2-RN ward has no legal week otherwise — whichever RN takes her two consecutive rest days leaves the other alone to cover both blocks of both days, which is two adjacent `7-7`s. Structural, not weighted, for the same decay-proofing reason H8/H9 are hard at all: **phase A** minimises the count of RN adjacent-full pairs (in-week and across the seam — a stored previous-Saturday `7-7` followed by a Sunday `7-7` counts as a pair; EN pairs are never in the count, since they stay hard-banned) to its provable minimum, which is 0 whenever RN supply has slack (3+ RNs); that minimum is then locked as a hard bound before **phase B** optimises everything else. Every realized pair is a durable warning naming the nurse and the days. Adjacent fulls are **legal under the Labour Act** (the 19:00→07:00 gap is exactly the 12h H6 rest) — H9 is our comfort rule, not law, so the exemption only ever bends the comfort rule, never H5/H6/H7.
- **H10 — Standard week** *(promoted from soft S2, 2026-07-14)*. Each nurse's weekly shift counts are a **hard equality**, fixed by her workable days (7 minus pinned `D(r)` days and leave days) — the engine chooses placement only, never the total:

  | Workable days | Fulls | Halves | Paid hours |
  |---|---|---|---|
  | 5, 6, or 7 | 2 | 3 | 40 |
  | 4 | 2 | 2 | 34 |
  | 3 | 2 | 1 | 28 |
  | 2 | 1 | 1 | 17 |
  | 1 | 1 | 0 | 11 |
  | 0 | 0 | 0 | 0 |

*Why H8/H9 are hard rather than heavily-weighted soft rules: soft quality silently degrades when the solver hits its time limit on a slow host (observed in production 2026-07-04 — scattered rests and double `7-7`s on a week that solves cleanly on a fast machine). A hard constraint holds no matter when the search stops.*

*Why H10 is hard: extra hours at an MoHSS facility are unpaid — a roster that "meets coverage" by handing a nurse a 45–51-hour week is the software spending her unpaid time, not scheduling it. The engine never trades a nurse's standard count against coverage; a week that cannot be legally staffed at the standard count is refused and reported (see §5's infeasibility guarantee), never patched by quietly absorbing the shortfall into someone's hours or rest days.*

---

## 4. Soft constraints — optimise toward these, allowed to bend

- **S1 — *removed 2026-07-14*.** The coverage target is gone — with H10 banning any trade of a nurse's standard count against coverage, a configured target above the fixed floor (H4) has no function left to serve. Per-block staffing is now simply whatever the team's H10-fixed hours produce, spread by S13.
- **S2 — *promoted to hard H10* (2026-07-14).** The standard weekly count is no longer a preference; see H10.
- **S3 — Fairness.** Spread weekend work, Sunday/public-holiday work, and total hours evenly across nurses. Count Sunday/PH work per nurse so overtime can be balanced (the engine *counts* OT hours; it does not calculate pay).
- **S4 — Preferences.** Honour soft preferences beyond the hard `D(r)` pins where possible.
- **S5 — *promoted to hard H8* (2026-07-04).** Rest-days-together is no longer a preference; see H8.
- **S6 — *promoted to hard H9* (2026-07-04).** Fulls-separated is no longer a preference; see H9.
- **S7 — Am after rest.** Prefer an **Am** shift on the first worked day after a rest day.
- **S8 — Pm before rest.** Prefer a **Pm** shift on the last worked day before a rest day.
- **S9 — Am separator.** When a half shift separates two full shifts, prefer it be an **Am**.
- **S10 — Morning/afternoon balance (per day).** The two blocks should carry **similar** staff counts: minimise the gap between morning and afternoon presence each day. When they cannot be equal, the **morning may carry the larger share but the afternoon must not** — afternoon-heavy days are penalised hardest (mornings are typically busier). Soft. This only chooses `Am` vs `Pm` for half-days already fixed by the weekly count (H10), so it never alters a nurse's 2F/3H/2R total.
- **S11 — Per-nurse morning/afternoon spread.** A nurse's **half-day** shifts should be split between morning and afternoon, **not all on one side** — with the standard three half-days, a 2:1 split either way is ideal. Soft. This deliberately counters the morning-bias that S7 (Am-after-rest) and S9 (Am-separator) would otherwise create.
- **S12 — Kind week-ending (added 2026-07-05).** Prefer endings that leave the **next** week room to be staffed: penalise a trailing in-week work run of ≥ 5 days (heavier at 6) and a Saturday `7-7`. Rationale: each week is solved on its own, and with H8/H9 hard, a week that ends with long streaks and Saturday fulls can make the *following* week provably impossible on a small ward (measured: a 6-nurse ward was cornered in up to half of chained weeks without this rule, and never with it). H10 already guarantees no soft rule can distort a nurse's weekly count, so S12 only ever chooses placement; invisible on comfortably-staffed facilities.
- **S13 — Even daily presence (added 2026-07-05, first-user feedback).** Per-block staff presence should be **as even as possible across the week's 14 blocks**: penalise each block's deviation outside the band `[⌊mean⌋, ⌊mean⌋+1]`, where mean = the week's total block-presences ÷ 14. Rationale: with S2 fixing each working nurse at ~7 block-presences, a team larger than the coverage target carries a structural surplus, and no rule said where it lands — S1 is expressly indifferent above target, so the solver dumped surplus arbitrarily (observed live 2026-07-05: blocks of 6 on Mon/Tue vs 14 on Fri; >50% of the team off on one day). Note a linear "penalty above target" is mathematically inert here — total presence is fixed by the weekly counts, so its sum is a constant; the rule must penalise **unevenness itself**, measured against the week's own mean so it self-calibrates to any team size and leave load. Calibrated against six consecutive real hand-made Aranos sheets, which run ~8–10 per block, near-even across all seven days. **Two facets, one rule:** (i) per-block **presence** and (ii) per-day **on-duty headcount** are each held to their own band (headcount band = total worked days ÷ 7). Presence alone cannot stop `7-7`s clumping onto one day — 8 fulls and 4-fulls-plus-9-halves present identically but put very different numbers of people on the floor — and headcount is what the ">half the team off in one day" complaint is actually about; together the two facets also pin fulls-per-day near-even. H4 (hard) is the legal floor scarcity can never cross, and H10 (hard) fixes each nurse's total presence — S13 only places the surplus those counts create, never governs their existence. Sits below S14 and below H10 (presence totals are H10's consequence; S13 only places them, never distorts a count).
- **S14 — RN depth (added 2026-07-05, first-user feedback).** Every block: **aim for 3 RNs, settle for 2** — a block with fewer than 2 RNs is penalised heavily, fewer than 3 lightly; extra RNs are never penalised. H3 (≥ 1 RN, hard) remains the untouchable legal floor. Rationale: with only H3, the solver clustered 4 of 5 RNs' rest days onto the same days, leaving 7 of 14 blocks one sick call away from an illegal shift, all carried by the same two RNs. Targets are capped by supply (a 1-RN pool is not punished for the unreachable): the rule spreads the RN roster; it can never make a thin week infeasible. Above S13 (RN depth beats cosmetic evenness), below H10 (never distort a weekly count to add depth — H3 already guarantees legality).
- **S15 — Sunday halves (added 2026-07-05, first-user feedback).** Prefer **half shifts over `7-7`s on Sunday**: penalise each Sunday full lightly, so the engine schedules only as many Sunday fulls as coverage arithmetic forces (presence needed minus bodies available) and staffs the rest with halves. Rationale: Sunday day-shift is overtime; a full concentrates 11 OT hours on one nurse, while halves share the premium across more of the team (observed live: the engine put 10 fulls on one Sunday; the hand-made sheet for the same week used 4 — the forced minimum). Evenness alone cannot express this: 8 fulls and 4-fulls-plus-9-halves give identical block presence. This is the *within-week* half of the Sunday-fairness ruling; **who** gets the rotating full Sundays across weeks is S16. Below S12 (never worth cornering next week), above S7–S9.
- **S16 — Sunday rotation (added 2026-07-05, Phase B of the Sunday-fairness ruling).** Rotate the Sunday premium across the team using the stored weeks: assigning a Sunday `7-7` to a nurse costs proportionally to her **recent full-Sunday count**, and a Sunday half proportionally to her **recent half-Sunday count** (window: the service reads the last 4 stored weeks). Zero history costs nothing, so the solver naturally picks this week's fulls from whoever hasn't had one and shares halves the same way; over a cycle every nurse lands ~1 full + ~3 half Sundays, never everyone at once (the in-charge's ruling verbatim). Cold start: no stored weeks → no history → the first week rotates freely; the rule sharpens as weeks accumulate. Same tier as S15, above S7–S9 (rotation beats cosmetic arrangement), below S12/S13 (never worth cornering next week or unbalancing the days — swapping *who* works Sunday costs the balance rules nothing, so conflicts are rare by construction).
- **S17 — Weekend-off rotation (added 2026-07-07, the in-charge's ruling).** A **"weekend off" is four consecutive days off spanning the week seam**: the nurse's standard two rest days falling **Fri+Sat of week N**, continued by her standard two falling **Sun+Mon of week N+1**. Crucially this grants **no extra rest and bends no rule** — both weeks keep the standard 2F/3H/2R count (S2 untouched); the rule only *places* rest days that were already owed, so it is arrangement, not compensation. Two soft facets: **(i) tee-up** — each week, prefer that at least one nurse *whose turn it is* ends the week resting Fri+Sat; **(ii) completion** — when the stored prior week shows a due nurse ended it resting Fri+Sat, prefer her Sun+Mon off this week, closing the 4-day block. Completion outweighs tee-up (breaking a teed-up block wastes the previous week's steering). **Whose turn:** derived from stored weeks like S16 — nurses with the fewest *completed* weekend-offs in the lookback window (the service reads up to 26 stored weeks ≈ one rotation cycle at ward scale) are "due"; any four consecutive off days across the seam (engine rest, requested rest, or leave alike) count as a received weekend off. **Volume:** ~1 per week by construction — the tee-up asks for *someone due*, not everyone, and weights below S13 stop a second block from unbalancing the days. **Graceful collapse:** if week N+1 cannot afford the Sun+Mon (coverage, pins, leave), the soft rule bends, the nurse simply has a normal week, and — because only completed blocks are counted — her turn stands for the next opportunity. Cold start: no stored weeks → no completion facet and a free tee-up rotation; the rule sharpens as weeks accumulate, exactly like S16. Same tier as S15/S16, above S7–S9, below S12/S13 (never worth cornering next week or unbalancing the days). *(Promoted from §9's parked "full-weekend-off rotation" on 2026-07-07, when the in-charge's insight — 2+2 across the seam, not extra rest — removed the need for a two-week solve horizon: week N+1 only needs to read the stored week N, the same plumbing H9 and S16 already use. The Aranos custom of runs longer than 6 days repaid with 4 off remains impossible by design — H7's 6-day ceiling is law, not style.)*

---

## 5. Objective

Minimise the weighted sum of soft-constraint penalties. Priority (strongest first; weights tunable):

> RN depth (S14) ≫ even daily presence (S13) ≫ AM/PM balance (S10 + S11) + kind week-ending (S12) > Sunday halves (S15) + Sunday rotation (S16) + weekend-off rotation (S17) ≫ Am-after-rest (S7) + Pm-before-rest (S8) + Am-separator (S9) > fairness (S3)

*(Rests-together and fulls-apart left this list on 2026-07-04 — they are hard rules H8/H9 now, not weighted preferences. S13/S14/S15 joined on 2026-07-05 from first-user feedback: guardrails without a guide left the solver free to clump. S1 and S2 left this list on 2026-07-14 — S1 is removed outright and S2 is hard rule H10 now (see §4).)*

**No soft rule can ever distort a nurse's weekly count.** Under the old S1 ≫ S2 ranking, a genuine coverage shortfall could still bend a nurse's count (e.g. 1 full + 4 half); H10's promotion to hard (2026-07-14) closes that door structurally — the weekly-count equality is satisfied before the solver optimises anything below it, not merely favoured by weight. The arrangement rules (S7–S11, S13–S15) only ever *place* the shifts H10 already fixed; they can never touch the total.

**S14 and S13 rank at the top of what remains** — they are the "what a good roster looks like" layer: RN depth first (a safety concern — a single-RN block is one sick call from an illegal shift), then even presence across days (no clumped 6-vs-14 weeks, no >half-the-team-off days). Both only *place* what H10 already fixes; neither can distort a total.

**AM/PM balance (S10 + S11) ranks above the remaining arrangement rules** because morning/afternoon balance is a visible fairness and coverage concern, and it must override the structural morning-bias of S7/S9. It only chooses `Am` vs `Pm` among the half-days H10 already counts — orthogonal to the weekly total, never distorting it.

**The forced-exemptions tier is solved lexicographically, not just weighted (amended 2026-07-14; extended 2026-07-17 — was the S1+S2 tier since 2026-07-06).** A weighted sum only honours a priority ordering if the search runs long enough to optimise every tier — and on a slow production host it doesn't, the same decay mechanism that forced H8/H9/H10 hard, one layer down. The exemptions (§3) allow a rest split (H8) or an RN adjacent-full pair (H9) only when the week truly forces it, and "truly forces" must be *proven* minimal, not merely favoured by weight — a slow solve could otherwise hand out a split or a pair a healthier search would have avoided. The fix reuses the structural two-phase plumbing that used to guard S1+S2: **phase A** minimises the exemption counts alone — rest splits lexicographically **above** RN adjacent-full pairs (2026-07-17 ruling: rest is closer to the law's spirit, so no pair saving may buy a split), pairs counted in-week and across the seam — a small objective the solver optimises quickly even on one core; both minima are then **locked in as hard bounds** while **phase B** minimises the full soft objective (warm-started from phase A's roster). Whenever the search is stopped, the split and pair counts are already as good as they can be — they no longer depend on the time limit. The lower tiers (S13, S14, arrangement) remain a weighted sum inside phase B; their decay is cosmetic by comparison and bounded by the warm start.

If no roster can satisfy all hard constraints (too few RNs, too many requests/leave colliding, supply too thin), the engine **declares the week infeasible and reports which constraint fails on which day(s)** — so the in-charge can escalate (borrow staff, refer patients). It **never silently emits an illegal roster.** That refusal is a feature, not a failure.

---

## 7. Output

A 7-day grid (nurse × day → state), plus:

- Per-nurse weekly hours
- Per-day, per-block coverage summary (count + RN present yes/no)
- Warnings (amended 2026-07-14 and 2026-07-17, durable facts derivable from the grid): blocks sitting at the legal minimum (exactly 3 present, H4), forced rest splits naming the nurse and her off days (H8's forced-split exemption — with the reassurance that a single rest day still gives the legal 36 continuous hours), forced RN adjacent-full pairs naming the nurse and the days (H9's forced-pairs exemption), per-nurse Sunday/public-holiday tallies (S3 fairness accounting), and leave-shortened weeks flagged informationally (e.g. "Nurse X: 28h — 3 days leave"). There is no "below target" warning anymore — H10 makes every deviation from the standard count *forced*, by pins or leave, never a coverage trade or solver laziness.
- A transient **solve-quality note**, separate from the warnings, set only when the solver was cut short in a way that matters (counts not proven optimal, or the arrangement never polished). Warnings are durable facts about the roster and are derivable from the grid; the note is about the solve run itself and is shown once at generation time.

**The warnings are part of the output contract (2026-07-06).** The interface must actually show them — the first live decay went unnoticed because the engine attached its warnings and the web page silently dropped them. A roster page that says only "legal" while the engine flagged 51-hour weeks is a silent failure (production checklist §7).

**Planned target — retired (2026-07-14).** This entry used to record that each stored week keeps the coverage target it was *planned at*, so view-time warnings could be judged against that historical value rather than the standing config (ruling 2026-07-14, shipped as PR #51). It was retired the same day it shipped, when the standard-week ruling abolished the coverage target it existed to record — see `docs/superpowers/specs/2026-07-14-standard-week-law-design.md`. This document keeps the historical fact rather than erasing that the mechanism existed.

---

## 8. Implementation approach

Model as a **constraint-satisfaction problem solved with Google OR-Tools CP-SAT** (free, open-source, purpose-built for this). Each (nurse, day, state) becomes a boolean; hard constraints become arithmetic over those booleans; soft constraints become penalty terms in the objective. CP-SAT returns a roster that provably satisfies every hard rule, or reports infeasibility.

---

## 9. Parked — explicitly out of v1 scope

- **Night roster** (block rotation, `N` / `O` / `N(r)`) → v2
- **Maternity-specific midwife floor** → only relevant once maternity is large enough to be its own roster
- **Request-collection software** (digital replacement for the request book) → separate product idea
- **Pay calculation** → engine counts OT hours only
- ~~**Full-weekend-off rotation**~~ → **left this list on 2026-07-07 — it is rule S17 now.** The blocker dissolved with the in-charge's insight that a weekend off is the standard 2+2 rest days placed across the seam, not extra rest: week N+1 only needs to *read the stored week N* (the H9/S16 plumbing), never to see forward. *(The Sunday full-shift rotation left this list the same way on 2026-07-05 — it is rule S16.)*
- **Configurable weekly hours & overtime counting/pay** → future paid tier (ruling 2026-07-14): the H10 table generalized to a chosen hour budget; v1 is the 40h standard week only.

---

## 10. Onboarding (cold start)

The carry-over streak is the **only** thing the tool needs from before it existed — and only for the very first roster. Rather than OCR a handwritten form, the in-charge answers it once, one tap per nurse: **"When was she last off?"** — date chips for the seam Saturday, the six days before it, and "longer ago than that" (already at/past the H7 limit, so it derives the legal maximum of 6). The tool derives the trailing streak from that one date. *(Ruling 2026-07-18, superseding the original tick-the-6-days design: the last day off is the H7 sufficient statistic either way, and one remembered fact beats six reconstructed ticks. The number-input shortcut that actually shipped before this ruling was being answered as "days she works per week" — see `docs/superpowers/specs/2026-07-18-carry-over-last-off-design.md`.)*

From the second week onward the tool already owns the roster it generated, so nothing is uploaded again.

A full digital import of past handwritten rosters is deliberately **not** in v1 — OCR on an annotated, corrected, multi-code form is unreliable, and a confirmation step would cost the user more review time every week than the streak entry costs once.
