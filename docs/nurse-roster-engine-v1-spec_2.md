# Nurse Roster Engine — v1 Specification

**Scope:** Day-shift rostering, single facility/department unit, weekly (Sun–Sat).
**Reference facility:** Aranos Health Centre (OPD + IPD + Maternity, combined into one roster because the facility is small).
**Status:** Rule-set locked. Ready to translate into solver code when the build starts.
**Layout (2026-12-18, decision 045):** this file states every rule as it applies. The exemption mechanics, the rulings history and the reasoning moved, word for word, into `docs/spec/exemptions.md`, `docs/spec/inputs.md` and `docs/spec/rationale.md`. Those files are part of this spec and just as authoritative. A `→` names where the rest of a rule lives: read it before changing or relying on that rule.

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
| Carry-over streak | Each nurse's **trailing consecutive-work streak** as of the previous Saturday (0–6 days). Needed only to protect the week seam (see H7). → How it is asked and stored: `docs/spec/inputs.md` § Carry-over streak. |
| Previous-Saturday full flag | Per nurse: **was the previous Saturday a `7-7`?** Protects the H9 seam (no Sunday `7-7` after a Saturday `7-7`). **Never entered by hand:** derived automatically from the stored prior week from week 2 onward; unknown (treated as "no") at cold start. |
| Public holidays | The week's public-holiday dates (ruling 2026-12-16, decision 042). → How the dates are found: `docs/spec/inputs.md` § Public holidays. A holiday is staffed like any other day — no rule, count or hour changes — it is simply paid double, so it joins Sunday as a **premium day** for S15/S16. |
| Double-pay history | Feeds S16. → Defined in `docs/spec/inputs.md` § Double-pay history. |
| Weekend-off seam | Feeds S17. → Defined in `docs/spec/inputs.md` § Weekend-off seam. |
| Facility config | Nothing coverage-related is configurable since the 2026-07-14 standard-week ruling: the floor is statutory (H4) and the coverage target is abolished (S1 removed) — aside from the short-staffed declaration below, which toggles *enforcement* of H3/H4, never the floor's value. |
| Short-staffed declaration | Facility-level, **standing** boolean, default **off**, entered once in Settings — never a per-week choice. Relaxes H3/H4 into phase-A-minimized, locked shortfalls (rulings 2026-07-17/18) — see H3/H4's declared-facility exemption. Every gap it permits is a durable warning; the RN-less one carries the indirect-supervision instruction. |

The carry-over streak, the previous-Saturday flag, the Sunday history and the weekend-off seam — every input the stored weeks contribute — travel together as the week's **history** (`WeekHistory`): one object the application derives from the stored weeks and the engine reads, so the solve and the later re-derivation of a stored week's warnings can never disagree (architecture fix 3, 2026-10-07). No rule changes.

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
- **H3 — RN floor (legal, never bends).** Every block, every day: **≥ 1 RN present.** ENs cannot run a shift alone — only an RN can administer certain drugs (e.g. diazepam). This is the line that makes the tool trustworthy. **Declared-facility exemption** → `docs/spec/exemptions.md` § H3. Two hard remnants never bend, declared or not: **at least one RN on the team** (checked at precheck, before the solver ever runs — an all-EN ward is refused regardless of the declaration) and **at least 1 staff per block** (F2, H4's own floor).
- **H4 — Staffing floor.** Every block, every day: **≥ 3 staff present.** This is the number that can never be crossed. **Fixed law since the 2026-07-14 standard-week ruling:** the floor is the statutory envelope (`LegalLimits.coverage_floor = 3`), not facility configuration — this settles the old open floor-minimum ruling; there is no floor value left to accept, only the one number. **Declared-facility exemption** → `docs/spec/exemptions.md` § H4. The hard remnant that never bends, declared or not: **at least 1 staff per block** (F2) — a ward open 07:00–19:00 is never scheduled empty — alongside H3's own remnant, at least one RN on the team (checked at precheck).
- **H5 — Weekly hours cap.** ≤ 60 paid hours per nurse per week (Labour Act, emergency-healthcare ceiling).
- **H6 — Daily rest ≥ 12h between consecutive working days.** *Note: in day-shift-only, this is automatically satisfied — the latest a shift ends is 19:00 and the earliest the next starts is 07:00 = exactly 12h. It is non-binding in v1 and only starts to bite in v2 (nights). Listed for completeness.*
- **H7 — Weekly rest ≥ 36h continuous per rolling 7-day window.** In day-shift-only this reduces to **"at least one rest day every 7 days → no more than 6 consecutive working days."** **Must be checked across the seam** using each nurse's carry-over streak — this is the exact bug found in the existing hand-made rosters (one nurse hit 9 straight days because each week was built in isolation). Because the legal maximum is 6 consecutive days, a 6-day lookback fully determines the decision, and only worked-vs-rest is needed — not the shift detail. **Handover exemption** (a unit's first roster only) → `docs/spec/exemptions.md` § H7.
- **H8 — Rest days are consecutive** *(promoted from soft S5, 2026-07-04; amended 2026-07-17)*. A nurse's off days within the week — engine-chosen rest (`D`), requested rest (`D(r)`), and leave all count as "off" — must form **one consecutive block**: an isolated single day off between worked days does not feel like rest and is banned. Precisely: the engine may never create **more** off-blocks than the nurse's own pins (`D(r)` + leave) already form; with no pins that means exactly one block, and any rest the engine adds must extend an existing off-block, never open a new one. If the nurse *herself* requests split days in the request book, her request stands (H2 pins win) — H8 binds the engine's choices, not hers. Evaluated within the week in v1: a block must be whole inside the week (no pairing of single edge days across the seam). **Forced-split exemption** (only when the week is otherwise infeasible) → `docs/spec/exemptions.md` § H8.
- **H9 — No back-to-back full days** *(promoted from soft S6, 2026-07-04; amended 2026-07-14)*. Two `7-7` (11h) shifts must never fall on adjacent days — **including across the week seam**: when the previous Saturday was a `7-7` (known from the stored prior week from week 2 onward), Sunday may not be a `7-7`. At cold start the previous Saturday's shift type is unknown and a Sunday `7-7` is permitted (limitation of the very first generated week only). **Forced-pairs exemption, RN floor only (ruling 2026-07-14):** for ENs the ban stays absolute — a week only staffable by giving an EN adjacent fulls is infeasible and refused, never bent. For RNs → `docs/spec/exemptions.md` § H9.
- **H10 — Standard week** *(promoted from soft S2, 2026-07-14)*. Each nurse's weekly shift counts are a **hard equality**, fixed by her workable days (7 minus pinned `D(r)` days and leave days) — the engine chooses placement only, never the total:

 | Workable days | Fulls | Halves | Paid hours |
 |---|---|---|---|
 | 5, 6, or 7 | 2 | 3 | 40 |
 | 4 | 2 | 2 | 34 |
 | 3 | 2 | 1 | 28 |
 | 2 | 1 | 1 | 17 |
 | 1 | 1 | 0 | 11 |
 | 0 | 0 | 0 | 0 |

 **The 6-day limit can shorten a week too (ruling 2026-12-14, Primus).** "Workable days" is the smaller of (7 minus her pins) and **the most days she can legally work this week** given those pins and the run she carried in (H7, read strictly at the seam even on a handover week). The common case: a nurse 2+ days into a run who requested Fri+Sat off has 5 workable days, but working all five would take her past 6 in a row, so she can legally work only 4 — her week is the 4-day row (2F + 2H, 34h), she takes one extra rest day, and the engine places it. Personal and deterministic, like a pin: it depends only on her own pins and carried-in run, never on her teammates, so it is never a trade against coverage. Before this ruling such a week was refused outright (or, on a first roster, bent H7 for her). Every shortened week is a durable warning naming the cause.

*Why H10 is hard: extra hours at an MoHSS facility are unpaid — a roster that "meets coverage" by handing a nurse a 45–51-hour week is the software spending her unpaid time, not scheduling it. The engine never trades a nurse's standard count against coverage; a week that cannot be legally staffed at the standard count is refused and reported (see §5's infeasibility guarantee), never patched by quietly absorbing the shortfall into someone's hours or rest days.*

---

## 4. Soft constraints — optimise toward these, allowed to bend

- **S1 — *removed 2026-07-14*.** The coverage target is gone — with H10 banning any trade of a nurse's standard count against coverage, a configured target above the fixed floor (H4) has no function left to serve. Per-block staffing is now simply whatever the team's H10-fixed hours produce, spread by S13.
- **S2 — *promoted to hard H10* (2026-07-14).** The standard weekly count is no longer a preference; see H10.
- **S3 — Fairness.** Spread weekend work, Sunday/public-holiday work, and total hours evenly across nurses. Count Sunday/PH work per nurse so overtime can be balanced (the engine *counts* OT hours; it does not calculate pay). Since 2026-12-16 the Sunday/PH count is built and steering: it is S16's double-pay hours.
- **S4 — Preferences.** Honour soft preferences beyond the hard `D(r)` pins where possible.
- **S5 — *promoted to hard H8* (2026-07-04).** Rest-days-together is no longer a preference; see H8.
- **S6 — *promoted to hard H9* (2026-07-04).** Fulls-separated is no longer a preference; see H9.
- **S7 — Am after rest.** Prefer an **Am** shift on the first worked day after a rest day.
- **S8 — Pm before rest.** Prefer a **Pm** shift on the last worked day before a rest day.
- **S9 — Am separator.** When a half shift separates two full shifts, prefer it be an **Am**.
- **S10 — Morning/afternoon balance (per day).** The two blocks should carry **similar** staff counts: minimise the gap between morning and afternoon presence each day. When they cannot be equal, the **morning may carry the larger share but the afternoon must not** — afternoon-heavy days are penalised hardest (mornings are typically busier). Soft. This only chooses `Am` vs `Pm` for half-days already fixed by the weekly count (H10), so it never alters a nurse's 2F/3H/2R total.
- **S11 — Per-nurse morning/afternoon spread.** A nurse's **half-day** shifts should be split between morning and afternoon, **not all on one side** — with the standard three half-days, a 2:1 split either way is ideal. Soft. This deliberately counters the morning-bias that S7 (Am-after-rest) and S9 (Am-separator) would otherwise create.
- **S12 — Kind week-ending (added 2026-07-05).** Prefer endings that leave the **next** week room to be staffed: penalise a trailing in-week work run of ≥ 5 days (heavier at 6) and a Saturday `7-7`. (Rationale → `docs/spec/rationale.md` § S12.) H10 already guarantees no soft rule can distort a nurse's weekly count, so S12 only ever chooses placement; invisible on comfortably-staffed facilities.
- **S13 — Even daily presence (added 2026-07-05, first-user feedback).** Per-block staff presence should be **as even as possible across the week's 14 blocks**: penalise each block's deviation outside the band `[⌊mean⌋, ⌊mean⌋+1]`, where mean = the week's total block-presences ÷ 14. (Rationale → `docs/spec/rationale.md` § S13.) **Two facets, one rule:** (i) per-block **presence** and (ii) per-day **on-duty headcount** are each held to their own band (headcount band = total worked days ÷ 7). Sits below S14 and below H10 (presence totals are H10's consequence; S13 only places them, never distorts a count).
- **S14 — RN depth (added 2026-07-05, first-user feedback).** Every block: **aim for 3 RNs, settle for 2** — a block with fewer than 2 RNs is penalised heavily, fewer than 3 lightly; extra RNs are never penalised. H3 (≥ 1 RN, hard for undeclared facilities — see its declared-facility exemption) remains the untouchable legal floor absent a declaration. (Rationale → `docs/spec/rationale.md` § S14.) Targets are capped by supply (a 1-RN pool is not punished for the unreachable): the rule spreads the RN roster; it can never make a thin week infeasible. Above S13 (RN depth beats cosmetic evenness), below H10 (never distort a weekly count to add depth — H3 already guarantees legality).
- **S15 — Sunday halves (added 2026-07-05, first-user feedback; extended 2026-12-16 to every premium day — Sunday or public holiday, decision 042).** Prefer **half shifts over `7-7`s on Sunday** (and on every public holiday, which is paid the same): penalise each Sunday full lightly, so the engine schedules only as many Sunday fulls as coverage arithmetic forces (presence needed minus bodies available) and staffs the rest with halves. (Rationale → `docs/spec/rationale.md` § S15.) This is the *within-week* half of the Sunday-fairness ruling; **who** gets the rotating full Sundays across weeks is S16. Below S12 (never worth cornering next week), above S7–S9.
- **S16 — Double-pay rotation (added 2026-07-05 as Sunday rotation; rewritten 2026-12-16, Primus's ruling, decision 042).** Sunday and public-holiday work are both paid double, so they share **one measure: each nurse's double-pay hours** (11 per `7-7`, 6 per half on a premium day, and 6 for a premium day she took off by leave or request — never for the tool's routine rest day, §1) across the last 52 stored weeks. Her **fair share** is the team's rate (total premium hours ÷ total weeks on the team, over current floor nurses) times her own weeks on the team; her **surplus** is her hours minus that share. Assigning a premium-day shift costs in proportion to how far her surplus sits above the most-behind nurse's, scaled by the shift's hours — so the most-behind nurse costs nothing and the premium flows to whoever is short of their share, Sunday or holiday alike. Measured in hours, not a rate, so one full shift always weighs 11h however long the window. A transfer-in starts at the team average. (History → `docs/spec/rationale.md` § S16.) Cold start: no stored weeks → no history → the first week rotates freely. Same tier as S15, above S7–S9, below S12/S13. A companion warning flags a nurse at least one full shift (11h) behind her fair share who neither works nor takes off (leave or request) a premium day this week.
- **S17 — Weekend-off rotation (added 2026-07-07, the in-charge's ruling).** A **"weekend off" is four consecutive days off spanning the week seam**: the nurse's standard two rest days falling **Fri+Sat of week N**, continued by her standard two falling **Sun+Mon of week N+1**. Crucially this grants **no extra rest and bends no rule** — both weeks keep the standard 2F/3H/2R count (S2 untouched); the rule only *places* rest days that were already owed, so it is arrangement, not compensation. Two soft facets: **(i) tee-up** — each week, prefer that at least one nurse *whose turn it is* ends the week resting Fri+Sat; **(ii) completion** — when the stored prior week shows a due nurse ended it resting Fri+Sat, prefer her Sun+Mon off this week, closing the 4-day block. Completion outweighs tee-up (breaking a teed-up block wastes the previous week's steering). **Whose turn:** derived from stored weeks like S16 — nurses with the fewest *completed* weekend-offs in the lookback window (the service reads up to 26 stored weeks ≈ one rotation cycle at ward scale) are "due"; any four consecutive off days across the seam (engine rest, requested rest, or leave alike) count as a received weekend off. **Volume:** scales with team size (amended 2026-09-09, design 2026-09-09-rotation-fairness-design.md) — the tee-up costs each due nurse who doesn't land Fri+Sat independently (a per-nurse sum, not a single "someone due" flag), so a bigger team can rotate more concurrently, bounded only by S13's even-presence penalty. A companion overdue warning fires when a nurse falls meaningfully behind this team's own observed completed-weekend-off rate. **Graceful collapse:** if week N+1 cannot afford the Sun+Mon (coverage, pins, leave), the soft rule bends, the nurse simply has a normal week, and — because only completed blocks are counted — her turn stands for the next opportunity. Cold start: no stored weeks → no completion facet and a free tee-up rotation; the rule sharpens as weeks accumulate, exactly like S16. Same tier as S15/S16, above S7–S9, below S12/S13 (never worth cornering next week or unbalancing the days). (History → `docs/spec/rationale.md` § S17.)

---

## 5. Objective

Minimise the weighted sum of soft-constraint penalties. Priority (strongest first; weights tunable):

> RN depth (S14) ≫ even daily presence (S13) ≫ AM/PM balance (S10 + S11) + kind week-ending (S12) > premium-day halves (S15) + double-pay rotation (S16) + weekend-off rotation (S17) ≫ Am-after-rest (S7) + Pm-before-rest (S8) + Am-separator (S9) > fairness (S3)

**No soft rule can ever distort a nurse's weekly count.** Under the old S1 ≫ S2 ranking, a genuine coverage shortfall could still bend a nurse's count (e.g. 1 full + 4 half); H10's promotion to hard (2026-07-14) closes that door structurally — the weekly-count equality is satisfied before the solver optimises anything below it, not merely favoured by weight. The arrangement rules (S7–S11, S13–S15) only ever *place* the shifts H10 already fixed; they can never touch the total.

→ Why the soft tiers rank in this order: `docs/spec/rationale.md` § §5 — Objective.

**The forced-exemptions tier is solved lexicographically, not just weighted** → `docs/spec/exemptions.md` § Solve order. So the full order is RN-less ≫ shortfall ≫ inherited overrun ≫ rest splits ≫ RN pairs, each tier present only where it applies.

If no roster can satisfy all hard constraints (too few RNs, too many requests/leave colliding, supply too thin), the engine **declares the week infeasible and reports which constraint fails on which day(s)** — so the in-charge can escalate (borrow staff, refer patients). It **never silently emits an illegal roster.** That refusal is a feature, not a failure.

---

## 7. Output

A 7-day grid (nurse × day → state), plus:

- Per-nurse weekly hours
- Per-day, per-block coverage summary (count + RN present yes/no)
- Warnings (amended 2026-07-14, 2026-07-17, and 2026-07-18, durable facts derivable from the grid, in the order they're raised): on a unit's first roster, **inherited runs continued past 6 days**, naming the nurse, the days and her first day off (H7's handover exemption, 2026-12-10); blocks with **no RN present** — declared facilities only — carrying the indirect-supervision instruction (H3's declared-facility exemption), blocks **below the legal staffing minimum** — declared facilities only — naming the headcount (H4's declared-facility exemption), blocks sitting at the legal minimum (exactly 3 present, H4), forced rest splits naming the nurse and her off days (H8's forced-split exemption — with the reassurance that a single rest day still gives the legal 36 continuous hours), forced RN adjacent-full pairs naming the nurse and the days (H9's forced-pairs exemption), per-day Sunday and public-holiday duty lists (S3 fairness accounting), a flag for a nurse at least one full shift (11h) behind her fair share of double-pay hours (S16, 2026-12-16), overdue-rotation flags for a nurse meaningfully behind her team's own observed weekend-off cadence (design 2026-09-09-rotation-fairness-design.md — like the H9 seam-pair warning, these are re-derived from the stored weeks around the grid, not from the grid alone), and leave-shortened weeks flagged informationally (e.g. "Nurse X: 28h — 3 days leave"). There is no "below target" warning anymore — H10 makes every deviation from the standard count *forced*, by pins or leave, never a coverage trade or solver laziness.
- A transient **solve-quality note**, separate from the warnings, set only when the solver was cut short in a way that matters (counts not proven optimal, or the arrangement never polished). Warnings are durable facts about the roster and are derivable from the grid; the note is about the solve run itself and is shown once at generation time.

**The warnings are part of the output contract (2026-07-06).** The interface must actually show them — the first live decay went unnoticed because the engine attached its warnings and the web page silently dropped them. A roster page that says only "legal" while the engine flagged 51-hour weeks is a silent failure (production checklist §7).

---

## 8. Implementation approach

Model as a **constraint-satisfaction problem solved with Google OR-Tools CP-SAT** (free, open-source, purpose-built for this). Each (nurse, day, state) becomes a boolean; hard constraints become arithmetic over those booleans; soft constraints become penalty terms in the objective. CP-SAT returns a roster that provably satisfies every hard rule, or reports infeasibility.

---

## 9. Parked — explicitly out of v1 scope

- **Night roster** (block rotation, `N` / `O` / `N(r)`) → v2
- **Maternity-specific midwife floor** → only relevant once maternity is large enough to be its own roster
- **Request-collection software** (digital replacement for the request book) → separate product idea
- **Pay calculation** → engine counts OT hours only

- **Configurable weekly hours & overtime counting/pay** → future paid tier (ruling 2026-07-14): the H10 table generalized to a chosen hour budget; v1 is the 40h standard week only.

---

## 10. Onboarding (cold start, and the mid-run joiner)

The carry-over streak is the **only** thing the tool needs from before it existed. Rather than OCR a handwritten form, the in-charge answers it once, one tap per nurse: **"When was <name> last off?"** — the nurse's own name, because some nurses are men (wording ruling 2026-12-08) — date chips for the seam Saturday, the six days before it, and "longer ago than that" (already at/past the H7 limit, so it derives the legal maximum of 6). The tool derives the trailing streak from that one date.

From the second week onward the tool already owns the roster it generated, so nothing is uploaded again — **for the nurses that roster covers.**

**The first week is a handover (ruling 2026-12-10).** The answers describe the paper roster, and the paper roster may already have nurses past 6 days in a row. The first week therefore accepts that, and lets an inherited run continue only as far as staffing the week forces (H7's handover exemption) — answer the question truthfully, never with a later date to make a week generate.

→ Why it is asked per nurse (the mid-run joiner, ruling 2026-08-20): `docs/spec/rationale.md` § §10 — Onboarding.

So the question is asked **per nurse, not per facility**: any nurse with no stored streak *and* no appearance in any stored week is asked "When was <name> last off?", whether that is the whole team at cold start or one transfer-in in week 5. Two properties hold in both directions:

- **Derived history always wins.** A nurse who appears in a stored week takes her streak from that grid. Her entered answer is not read, and a late answer for her is discarded rather than stored — otherwise a stale onboarding tap could silently re-enter the seam years later.
- **The answer is a stored date, and the question is compulsory (ruling 2026-12-03).** The tool stores the day she was last off and the Saturday the question was about, and works the 0–6 count out each time a roster is made: `min(6, days from that day to the seam Saturday)`, or 6 for "longer ago". An answer is current only when it was about that Saturday; once the week moves on she is asked again, and an out-of-date answer that is ever used anyway can only over-count, never under-count. The question has its own page and the register will not open for planning while any asked nurse is unanswered, so no nurse is silently read as "starts fresh". "New here, or on leave" is a real answer meaning exactly that (last off on the seam Saturday, count 0); there is no skip. An "assumed to start fresh" warning remains only as a safety net for a stale tab or direct post. See `docs/decisions/034-the-last-off-question-has-its-own-page.md` and `docs/decisions/035-new-here-or-on-leave-starts-fresh.md`.

**Weeks are planned strictly forward (ruling 2026-09-30).** The seam is only ever read backwards — each stored week was planned against the ending of the one before it — so only the week after the newest stored week can be generated, and deleting a week deletes every week after it. Otherwise a regenerated older week would leave the later stored week planned against a past that no longer exists, and a nurse could run past 6 days across that seam (H7) with nothing to catch it. See `docs/decisions/013-only-the-latest-week-can-change.md`.

