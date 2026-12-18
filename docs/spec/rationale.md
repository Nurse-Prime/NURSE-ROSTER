# Engine spec — rationale and history

Part of the engine spec (`docs/nurse-roster-engine-v1-spec_2.md`), and just as authoritative. Why the rules are as they are, and the rulings that changed them. Nothing here states a rule that is not also in the main spec or another detail file. Moved here word for word from the main file on 2026-12-18 (decision 045).

## S12

Rationale: each week is solved on its own, and with H8/H9 hard, a week that ends with long streaks and Saturday fulls can make the *following* week provably impossible on a small ward (measured: a 6-nurse ward was cornered in up to half of chained weeks without this rule, and never with it).

## S13

Rationale: with S2 fixing each working nurse at ~7 block-presences, a team larger than the coverage target carries a structural surplus, and no rule said where it lands — S1 is expressly indifferent above target, so the solver dumped surplus arbitrarily (observed live 2026-07-05: blocks of 6 on Mon/Tue vs 14 on Fri; >50% of the team off on one day). Note a linear "penalty above target" is mathematically inert here — total presence is fixed by the weekly counts, so its sum is a constant; the rule must penalise **unevenness itself**, measured against the week's own mean so it self-calibrates to any team size and leave load. Calibrated against six consecutive real hand-made Aranos sheets, which run ~8–10 per block, near-even across all seven days.

Presence alone cannot stop `7-7`s clumping onto one day — 8 fulls and 4-fulls-plus-9-halves present identically but put very different numbers of people on the floor — and headcount is what the ">half the team off in one day" complaint is actually about; together the two facets also pin fulls-per-day near-even. H4 (hard for undeclared facilities — see its declared-facility exemption) is the legal floor scarcity can never cross, and H10 (hard) fixes each nurse's total presence — S13 only places the surplus those counts create, never governs their existence.

## S14

Rationale: with only H3, the solver clustered 4 of 5 RNs' rest days onto the same days, leaving 7 of 14 blocks one sick call away from an illegal shift, all carried by the same two RNs.

## S15

Rationale: Sunday day-shift is overtime; a full concentrates 11 OT hours on one nurse, while halves share the premium across more of the team (observed live: the engine put 10 fulls on one Sunday; the hand-made sheet for the same week used 4 — the forced minimum). Evenness alone cannot express this: 8 fulls and 4-fulls-plus-9-halves give identical block presence.

## S16

*(Supersedes the 2026-07-05 counts of full and half Sundays over 4 weeks and its "~1 full + ~3 half Sundays per cycle" mix: total double pay comes out even, while S15 still prefers halves, so one nurse may hold 2 fulls where another holds 4 halves at near-equal pay. Primus, 2026-12-16: "they both have the same weight when it comes to getting paid.")*

## S17

*(Promoted from §9's parked "full-weekend-off rotation" on 2026-07-07, when the in-charge's insight — 2+2 across the seam, not extra rest — removed the need for a two-week solve horizon: week N+1 only needs to read the stored week N, the same plumbing H9 and S16 already use. The Aranos custom of runs longer than 6 days repaid with 4 off remains impossible by design — H7's 6-day ceiling is law, not style.)*

## §5 — Objective

*(Rests-together and fulls-apart left this list on 2026-07-04 — they are hard rules H8/H9 now, not weighted preferences. S13/S14/S15 joined on 2026-07-05 from first-user feedback: guardrails without a guide left the solver free to clump. S1 and S2 left this list on 2026-07-14 — S1 is removed outright and S2 is hard rule H10 now (see §4).)*

**S14 and S13 rank at the top of what remains** — they are the "what a good roster looks like" layer: RN depth first (a safety concern — a single-RN block is one sick call from an illegal shift), then even presence across days (no clumped 6-vs-14 weeks, no >half-the-team-off days). Both only *place* what H10 already fixes; neither can distort a total.

**AM/PM balance (S10 + S11) ranks above the remaining arrangement rules** because morning/afternoon balance is a visible fairness and coverage concern, and it must override the structural morning-bias of S7/S9. It only chooses `Am` vs `Pm` among the half-days H10 already counts — orthogonal to the weekly total, never distorting it.

## Retired and promoted items

**Planned target — retired (2026-07-14).** This entry used to record that each stored week keeps the coverage target it was *planned at*, so view-time warnings could be judged against that historical value rather than the standing config (ruling 2026-07-14, shipped as PR #51). It was retired the same day it shipped, when the standard-week ruling abolished the coverage target it existed to record — see `docs/superpowers/specs/2026-07-14-standard-week-law-design.md`. This document keeps the historical fact rather than erasing that the mechanism existed.

~~**Full-weekend-off rotation**~~ → **left this list on 2026-07-07 — it is rule S17 now.** The blocker dissolved with the in-charge's insight that a weekend off is the standard 2+2 rest days placed across the seam, not extra rest: week N+1 only needs to *read the stored week N* (the H9/S16 plumbing), never to see forward. *(The Sunday full-shift rotation left this list the same way on 2026-07-05 — it is rule S16.)*

## §10 — Onboarding

*(Ruling 2026-07-18, superseding the original tick-the-6-days design: the last day off is the H7 sufficient statistic either way, and one remembered fact beats six reconstructed ticks. The number-input shortcut that actually shipped before this ruling was being answered as "days she works per week" — see `docs/superpowers/specs/2026-07-18-carry-over-last-off-design.md`.)*

**The mid-run joiner (ruling 2026-08-20, amending this section).** "Only for the very first roster" was wrong, and the arithmetic says why: the carry-forward mechanism reads the *previous stored week's* `ending_streak`, so a nurse who joins the ward in week 5 appears in no prior grid, gets no entry, and is read by the engine as an absent name — **streak 0, "walks in fresh."** She may then lawfully be given six more days on top of a run she arrived partway through: with five already worked, **eleven consecutive days**, which is the exact failure in project brief §2 that this product exists to prevent. A transfer-in is precisely the person likely to arrive mid-run, and she is the one case the "the tool remembers it itself" mechanism structurally cannot see.

*(This resolves the open question recorded in `docs/superpowers/specs/2026-08-20-onboarding-sheet-design.md`; see `docs/decisions/008-carry-over-is-per-nurse-not-per-facility.md`.)*

A full digital import of past handwritten rosters is deliberately **not** in v1 — OCR on an annotated, corrected, multi-code form is unreliable, and a confirmation step would cost the user more review time every week than the streak entry costs once.
