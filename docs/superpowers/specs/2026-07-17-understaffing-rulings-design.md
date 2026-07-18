# Understaffing Rulings — Design (2026-07-17)

**Status:** APPROVED by Primus 2026-07-17 ("Above all else, let's go. I approve."), with one addition folded into D2/§3: every RN-less block's warning must instruct the in-charge to **ensure a registered nurse is in indirect supervision** of that block (on-call RN, hospital matron, senior RN of an adjacent department) — the notification names the condition, not just the gap. Supersedes part of the Monday-trap refusal behaviour shipped in PR #59 (see §6).

**Addendum 2026-07-18 (Stack B build rulings):** (1) never a default — the
mode is a quiet standing setting; (2) the suggestion is targeted by the
team's own arithmetic: a settings nudge only when team_size < 6 or
rn_count < 2 (teams that cannot meet H3/H4 even at full attendance —
min_team = 2 x floor; 2 RNs = 14 RN-presences = the 14 blocks), while
6-nurse teams on heavy-leave weeks are caught by the refusal-time hint
instead; (3) the RN-less warning's indirect-supervision instruction is
re-affirmed as the approval condition and must reach the printed sheet.
F1 was resolved in Stack A (splits above pairs). F2 (absolute floor = 1
staff per block) confirmed at plan approval. F3 (landing copy) remains
open, post-ship.

## 0. The rulings (verbatim intent)

| # | Ruling | Mechanism |
|---|---|---|
| D1 | **Split rest days: allowed when forced.** One rest day = 36 continuous hours (Fri 19:00 → Sun 07:00 = 5+24+7 = 36) — the Labour Act minimum. Rests-together (H8) is a strong preference across facilities, **not law**. | Automatic, structurally minimized, warned per nurse (name + days + why). Never user-configurable; never bent when the week works without it. |
| D2 | **Blocks without an RN: allowed for declared facilities.** Real-world basis: indirect supervision is lawful and routine (on-call RN, hospital matron oversight, senior RN of the adjacent department; Nursing Act 2004 + 2014 scope regs allow "direct **or indirect** supervision"). | Behind a **standing facility-level setting** ("short-staffed mode"), never a per-week button. Every RN-less block is a durable warning, visible on screen and on the printed sheet the matron signs. |
| D3 | **Staffing floor bends for declared facilities.** A 1 RN + 3 EN team (28 block-presences vs 42 needed for 3-per-block) must be able to generate. | Same standing setting as D2. Shortfall below 3 minimized structurally; every short block warned. Absolute floor stays **≥ 1 staff per block** (a ward open 07:00–19:00 can never be scheduled empty) — see open flag F2. |
| — | **Zero-RN facilities: refused, always.** At least 1 RN on the team, declaration or not. | Precheck keeps a hard ≥ 1 RN check. |
| — | **Overtime: parked** ("a story for another month"). The spec's stale "unpaid hours" sentence under H10 is NOT corrected in this work — deliberately deferred with the topic (memory: overtime-is-claimable). | No change. |

**Unchanged, forever (law tier):** H5 (≤60h), H6 (12h day / daily rest), H7 (max 6 consecutive days / 36h weekly rest, seam-checked), H10 (standard 40h week — splitting moves rest days, never changes totals: every nurse keeps exactly 2F+3H+2R).

## 1. The rule-tier model (the ground this stands on)

- **Law** (H5/H6/H7/H10): never bends. No mechanism exists.
- **Safety floor** (H3 RN-per-block, H4 ≥3-per-block): stricter than statute (indirect supervision is legal); bends **only** behind the facility's standing declaration, warned per block.
- **Comfort** (H8 rests-together, H9 fulls-apart): our quality rules; the engine bends them **only when forced**, automatically, minimized, warned. H9's forced-pairs exemption (2026-07-14) is the precedent; D1 extends the same shape to H8.

## 2. Feature A — forced rest splits (H8 exemption)

**Semantics.** H8 today: engine-chosen off days may never form more off-blocks than the nurse's own pins create. Amended: the engine may create **extra off-blocks only when the week is otherwise infeasible**, their count proven minimal. Trigger is general (any forcing input: carry-over seam, pins, coverage interplay) — not carry-over-specific; the seam is simply the common cause at cold start.

**Structural guarantee (decay-proofing, spec §5 pattern).** Phase A's objective becomes a lexicographic combo via exact big-M weights over bounded counts: minimize `splits` first, then `rn_adjacent_pairs` (splits ≤ 7×N, pairs ≤ 7 — weights are exact, no tuning). Phase A's optimum for both is locked as hard bounds before phase B, so a slow host can never hand out an unforced split (same reasoning that hardened H8/H9/H10 and split phase A out originally). *Proposed precedence: splits before pairs — splits touch rest, closer to the law's spirit; they rarely trade against each other in practice (flag F1).*

**Warnings (output contract, spec §7).** Every realized split: nurse, the split rest days, and the why in plain language — e.g. "Ndapewa's rest days are split this week (Sun, then Wed) — forced by her 5-day run from last week. Still legal: she keeps her 36 unbroken hours of rest." EN/AF via the reason_key-style pattern from PR #60.

**Effect on the shipped Monday-trap diagnosis (PR #59).** With splits available, "streak ≥ 5 ⇒ cannot work Monday" is no longer provable — resting Sunday *alone* frees Monday. The per-day scan's day-1 claim is removed (day-0 for streak ≥ 6 stays: that is pure H7 law). Former Onandjokwe-class weeks now **generate** (verified: 3 tired RNs need exactly 1 split) instead of refusing; the regression tests flip from asserting refusal to asserting a legal roster + split warning. The carry-over-entry copy (onboarding check idea) is dropped — no longer needed for staffed teams.

## 3. Feature B — the short-staffed declaration (H3/H4 exemption)

**Data.** Facility-level boolean (working name: `short_staffed`), default off. Supabase + local schema migration, settings-page toggle with explanation copy (EN/AF) stating exactly what changes and that every affected block will be marked.

**Engine.** `RosterInput` gains `allow_short_staffed: bool = False`.
- Off (default): H3/H4 hard as today. Precheck unchanged.
- On: H3 and H4 become phase-A-minimized shortfalls — lexicographic order (proposed): `rn_less_blocks` ≫ `staff_shortfall_units` ≫ `splits` ≫ `rn_pairs` (all bounded; exact big-M weights) — then locked as phase-B bounds. Hard remnants that never bend even declared: **≥ 1 staff per block** (F2), **≥ 1 RN on the team** (precheck), and the whole law tier.
- Precheck for declared facilities relaxes to: team ≥ 1 RN; total supply ≥ 14 (one body per block is arithmetically possible). The refusal copy for **undeclared** facilities that fail today's checks gains a discovery hint: "…If your facility genuinely runs short-staffed, you can turn on short-staffed mode in Settings — the roster will then be generated with every gap clearly marked."

**Warnings.** Per block: "No RN on this block — **ensure a registered nurse is in indirect supervision** (on call, the matron, or a senior RN nearby) before this shift runs" and/or "below the 3-staff minimum ({n} on duty)". The indirect-supervision instruction is Primus's approval condition (2026-07-17): the warning names what the in-charge must arrange, not just the gap. Durable, derivable from the grid, shown on the roster page **and the printed/exported sheet** — the matron must see them (output-contract principle, 2026-07-06). The settings-toggle copy states the same condition before the mode can be enabled.

**S14 note.** RN depth (aim 3, settle for 2) already spreads scarce RNs; with H3 soft in declared mode, S14 remains the shaping rule above the hard remnant, no re-weighting needed at first pass — revisit only with evidence.

## 4. What this deliberately does NOT do

- No per-week "generate anyway" button (alarm-fatigue ruling).
- No zero-RN facilities.
- No overtime anything (parked), no spec correction of the "unpaid" sentence yet.
- No change to totals: H10 untouched; splits are placement-only.
- Landing-page promise ("a registered nurse on every shift") is not edited in this work — flag F3 for Primus as a separate copy decision.

## 5. Build order — two PR stacks, A first

**Stack A (engine-only, ships value alone):** H8 forced-split exemption + phase-A extension + split warnings + Monday-trap scan rollback + test flips + spec_2.md amendment for H8/§5/§7.
**Stack B (full-stack):** migration + settings UI + engine declared mode + precheck relaxation + block warnings + discovery-hint copy + spec amendment for H3/H4/§1/§6/§7.

Stack A fully resolves cold-start weeks for normally-staffed teams (the Onandjokwe class). Stack B opens the tiny-team market.

## 6. Test strategy (headline cases)

- A: Onandjokwe scenario (3 RNs streak-5) → legal roster, exactly 1 split, warning names her; streak-6 all-team → still refused day-0 (law); unforced week → zero splits ever (phase-A bound holds under starved time limits, mirroring test_two_phase).
- B: 1RN+3EN declared → generates; every block warned as short; RN-less block count is phase-A minimal; same team undeclared → refused with the discovery hint; 0-RN declared → refused; tenant isolation on the new setting; golden Aranos week (fully staffed, undeclared) → byte-identical behaviour.

## Open flags for Primus (not blockers to plan-writing)

- **F1** Phase-A precedence proposal: splits minimized before RN pairs. Approve/reorder.
- **F2** Absolute floor in declared mode = 1 staff per block (never 0). Approve.
- **F3** Landing copy "a registered nurse on every shift" — needs a marketing decision once Stack B ships. Separate.
