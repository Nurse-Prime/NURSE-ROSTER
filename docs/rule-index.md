# Rule Index — where each scheduling rule lives in the code

Every rule in `nurse-roster-engine-v1-spec_2.md` implemented in exactly one
place, with the file and function that does it. Use this to answer "where is
the Registered-Nurse rule?" without reading the whole engine.

**The spec is authoritative, not this file.** This is a map to the code; when
the two disagree, the spec wins and the map is wrong. If you change where a
rule lives, update the row.

---

## How to read the engine in one pass

The engine is a constraint solver, not step-by-step scheduling logic. Nothing
"decides" a nurse's shift — instead:

1. `engine/solver.py` creates a boolean variable for every
   **(nurse, day, shift-state)** combination. `x_n3_d5_Am = 1` means "nurse 3
   works the morning of day 5."
2. Each **hard constraint** (H-rules) becomes arithmetic those booleans must
   satisfy. `sum(RN booleans on this block) >= 1` *is* the Registered-Nurse rule.
3. Each **soft constraint** (S-rules) becomes a penalty term added to a score.
4. CP-SAT searches for an assignment that satisfies every hard constraint while
   making the penalty score as small as it can.

So a hard rule is something the returned roster **cannot** break — it is not
checked afterwards, it is impossible by construction. A soft rule is a
preference the solver pays a price to violate.

**Days are indices, not dates.** A week is `Sun=0 … Sat=6` (`NUM_DAYS = 7`),
which is why you see `schedule[0]` for Sunday and `schedule[6]` for Saturday
throughout.

**A "block" is a half-day.** The ward is open 07:00–19:00 = a morning block and
an afternoon block, so 7 days = **14 blocks**. Coverage is always counted per
block. A `7-7` nurse is present in both.

---

## The vocabulary

| Term in the code | What it means on the ward |
|---|---|
| `Rank.SRN` | Senior Registered Nurse. Fixed 4-7 office schedule Mon–Fri; **excluded** from every coverage count. Not a solver variable at all. |
| `Rank.RN` | Registered Nurse. The only rank that satisfies the H3 floor — only an RN may administer certain drugs (e.g. diazepam). |
| `Rank.EN` | Enrolled Nurse. Counts as staff, but cannot run a shift alone. |
| `ShiftState.AM` / `PM` | Half-day, 6 paid hours. Morning 07:00–13:00, afternoon 13:00–19:00. |
| `ShiftState.FULL` (`7-7`) | Full day, 11 paid hours (12 less an unpaid lunch hour). Present in **both** blocks. |
| `ShiftState.REST` | Rest day the **engine** chose. |
| `ShiftState.REST_REQUESTED` (`D(r)`) | Rest day the **nurse** asked for in the request book. Hard pin. |
| `ShiftState.LEAVE` | Formal leave (annual/vacation/sick/compassionate/workshop). Hard pin. |
| "presence" | One body in one block. A `7-7` supplies 2; a half supplies 1. The unit coverage is measured in. |
| "the seam" | The join between last week's Saturday and this week's Sunday. Where hand-made rosters go wrong. |
| "pin" | A (nurse, day) cell the engine may not put work on — a `D(r)` or a leave day. |

---

## Hard constraints — the roster can never break these

All in **`engine/constraints.py`**, one function each, applied in order by
`engine/solver.py:solve_week`.

| Rule | In plain English | Function | Notes |
|---|---|---|---|
| **H1** | A nurse is in exactly one state each day — she can't be on `Am` and `Pm` and rest at once. | `add_h1` | The bookkeeping rule that makes the rest meaningful. |
| **H2** | No work on a requested day off or a leave day. The nurse's own request wins. | `add_h2` | Cell mapping is done once in `engine/pins.py:pinned_cells` and reused by the constraint, the diagnosis, and output extraction. |
| **H3** | **At least 1 Registered Nurse in every block, every day.** | `add_h3` | The rule that makes the tool trustworthy. Bends *only* behind a facility's standing short-staffed declaration — see below. |
| **H4** | **At least 3 staff in every block, every day.** | `add_h4` | Fixed law (`LegalLimits.coverage_floor`), not a facility setting. Same declaration exemption as H3; the absolute remnant of ≥1 staff per block never bends. |
| **H5** | No more than 60 paid hours a week. | `add_h5` | Labour Act 11 of 2007, emergency-healthcare ceiling. Non-binding in practice since H10 fixed every week at 40h. |
| **H6** | At least 12 hours' rest between shifts. | `add_h6` | **Deliberately empty.** Day-shift only: latest end 19:00, earliest start 07:00 = exactly 12h. Starts to bite in v2 (nights). |
| **H7** | **No more than 6 days in a row — checked across the week seam.** | `add_h7` | The bug this product exists to fix. A nurse hit 9 straight days because each paper week was drawn in isolation. Uses each nurse's carry-over streak. Handover exemption (decision 040): on a unit's first roster an inherited run may continue, minimised in its own tier and warned per nurse. |
| **H8** | A nurse's days off form one unbroken block — no lone day off between worked days. | `add_h8` | Comfort rule, not law. May split **only** when the week is otherwise impossible, and every split is warned. |
| **H9** | No two `7-7` days back-to-back, including across the seam. | `add_h9` | Comfort rule (19:00→07:00 *is* the legal 12h rest). Absolute for ENs; for RNs allowed only when the RN floor forces it, and warned. |
| **H10** | **Every nurse works exactly 2 full + 3 half + 2 rest = 40h**, pro-rated when pins or leave shorten her week, or when they and her carried-in run leave fewer days she can legally work (decision 041). | `add_h10`, `workable_days` | Hard because extra hours at MoHSS are unpaid — a roster that "meets coverage" by giving someone 51h is spending her unpaid time. The pro-rating table is `H10_COUNTS_BY_WORKABLE_DAYS`. |

### Before the solver runs

| Check | In plain English | Where |
|---|---|---|
| Input validation | Malformed input (duplicate names, a week not starting on Sunday, a leave range ending before it starts) → one message listing *every* problem. | `engine/validation.py:validate_input` |
| Capacity precheck | Arithmetic that proves a week impossible before spending a solve on it — too few nurses, too few RNs, too much leave. Every message is escalation-ready for the matron. | `engine/capacity.py:precheck_week` |

The precheck can only ever say **"definitely impossible."** A week that passes
it still goes to the solver, which remains the only source of "definitely
possible."

---

## Soft constraints — preferences, ranked

All in **`engine/objective.py`**, assembled by `arrangement_terms`. Higher
weight = stronger preference. None of them can change a nurse's weekly hours or
rest-day count: H10 fixes those before any of this is considered. These rules
only decide **where** the already-fixed shifts land.

| Rule | In plain English | Function | Weight |
|---|---|---|---|
| **S14** | Aim for 3 RNs per block, settle for 2. | `_s14_rn_depth` | 150 below 2, 25 below 3 |
| **S13** | Spread staff evenly across the week — no day with 14 on and another with 6, no day with half the team off. | `_s13_even_presence` | 120 |
| **S10** | Balance morning vs afternoon each day; a day may lean morning-heavy but never afternoon-heavy (mornings are busier). | `_s10_block_balance` | 100 gap, +50 afternoon-heavy |
| **S11** | Split each nurse's half-days between mornings and afternoons, not all on one side. | `_s11_nurse_am_pm_spread` | 100 |
| **S12** | End the week kindly, so *next* week can still be staffed: avoid long trailing runs and Saturday `7-7`s. | `_s12_kind_week_ending` | 100 at 5 days, +100 at 6, 60 per Saturday full |
| **S15** | **Prefer halves over `7-7`s on Sunday** — Sunday is overtime, and a full stacks 11 OT hours on one nurse while halves share the premium. | `_s15_sunday_halves` | 40 per Sunday full |
| **S16** | **Rotate who gets the Sunday premium**, using the last 4 stored weeks — so it isn't the same people every Sunday. | `_s16_sunday_rotation` | 30 × recent fulls, 8 × recent halves |
| **S17** | Rotate **weekends off**: Fri+Sat off one week continued by Sun+Mon off the next = 4 days off across the seam. Grants no extra rest — it only *places* rest already owed. | `_s17_weekend_off` | 60 completion, 25 tee-up |
| **S7** | Prefer an `Am` on the first day back after rest. | `_s7_am_after_rest` | 10 |
| **S8** | Prefer a `Pm` on the last day before rest. | `_s8_pm_before_rest` | 10 |
| **S9** | When a half-day sits between two full days, prefer it be the `Am`. | `_s9_separator_is_am` | 10 |
| **S3** | Keep total working days close across the team. | `_s3_fairness_spread` | 2 |

**S1, S2, S4, S5, S6 are gone or moved** — they are listed in the spec as
history, not as live rules:

| Was | Now |
|---|---|
| S1 (coverage target) | **Deleted** 2026-07-14. With H10 banning any trade of hours against coverage, a target above the fixed floor had no job left. |
| S2 (standard week) | **Promoted to hard H10** 2026-07-14. |
| S4 (soft preferences) | No-op in v1 — every request is a hard `D(r)` pin under H2. |
| S5 (rests together) | **Promoted to hard H8** 2026-07-04. |
| S6 (fulls apart) | **Promoted to hard H9** 2026-07-04. |

S5 and S6 were promoted because a *soft* rule silently degrades when the solver
runs out of time on a slow host — which is exactly what happened in production
on 2026-07-04 (scattered rest days and double `7-7`s on a week that solved
cleanly on a fast machine). A hard constraint holds no matter when the search
stops.

---

## The two-phase solve, and why it exists

In `engine/solver.py:solve_week`. The same "slow host" problem applies one
layer down: the exemptions to H8 and H9 are supposed to fire **only when a week
truly forces them**, and "truly forces" has to be *proven*, not merely made
expensive. A weighted penalty would let a rushed search hand out a split or a
back-to-back pair that a healthier search would have avoided.

So the solve runs in tiers, each proving its own minimum and locking it before
the next begins:

| Order | Tier | Applies to |
|---|---|---|
| 1 | RN-less blocks (H3) | declared short-staffed facilities only |
| 2 | Staff shortfall (H4) | declared short-staffed facilities only |
| 3 | Inherited-overrun days (H7) | a unit's first roster only (decision 040) |
| 4 | Rest splits (H8) | everyone |
| 5 | RN back-to-back pairs (H9) | everyone |
| 6 | **Phase B** — everything above locked, now minimise the full soft objective | everyone |

Safety outranks comfort (a block missing its only qualified nurse is worse than
a thin block, which is worse than either comfort bend), and rest outranks heavy
days (rest is closer to the law's spirit). Whenever the search is stopped, tiers
1–5 are already provably as good as they can be; only the polish in phase B
decays. For an **undeclared** facility — the default — tiers 1 and 2 do not
exist at all: no variables, no solve step, byte-identical behaviour. Tier 3
exists only on a unit's first roster; every later week is byte-identical too.

The tiers are data (`_tiers_for`) run by one loop (`_lock_tiers`) against one
time ledger (`_Budget`; decision 021), so the whole solve stays inside its
time limit whichever tiers a facility carries.

---

## Short-staffed mode

A standing, facility-level declaration (default **off**, set once in Settings,
never a per-week choice). It relaxes H3 and H4 into *minimised, warned, locked*
shortfalls so a ward too thin to staff legally still gets a roster with every
gap marked, instead of a refusal.

| Piece | Where |
|---|---|
| The flag on the input | `engine/model.py:RosterInput.allow_short_staffed` |
| Stored on the facility | `app/store.py:set_short_staffed` |
| Relaxes the RN floor | `engine/constraints.py:add_h3(allow_short=True)` |
| Relaxes the staffing floor | `engine/constraints.py:add_h4(allow_short=True)` |
| What is still refused | `engine/capacity.py:precheck_week(allow_short_staffed=True)` — zero RNs on the team, or supply under 14 block-presences |
| The warning + supervision instruction | `engine/warnings.py:_warn_rn_less_blocks` |
| The UI toggle | `web/views.py:settings_short_staffed` |

Two things never bend, declared or not: **at least one RN on the team** (an
all-EN ward is refused at precheck) and **at least one staff per block** (a ward
open 07:00–19:00 is never scheduled empty).

Every RN-less block carries the **indirect-supervision instruction** onto the
printed sheet the matron signs: before the shift runs, a registered nurse must
be arranged in indirect supervision — on call, the matron, or a senior RN
nearby. The Nursing Act 2004 and its 2014 scope-of-practice regulations permit
direct *or* indirect supervision, so this is lawful, not a workaround.

---

## Where everything else lives

| Concern | File |
|---|---|
| The legal envelope (60h, 6 days, floor of 3) | `engine/config.py` |
| Data types — `Nurse`, `ShiftState`, `RosterInput`, `WeekHistory`, `RosterOutput` | `engine/model.py` |
| Requests + leave → pinned cells | `engine/pins.py` |
| Why a week was refused, in the in-charge's language | `engine/solver.py:_diagnose_infeasibility` |
| Warnings on a finished roster | `engine/warnings.py` |
| Coverage counts per block | `engine/warnings.py:coverage_summary` |
| Plain-text roster output | `engine/render.py` |
| Persistence (facilities, teams, stored weeks) | `app/store.py` |
| **Closing the week seam** between stored weeks | `app/service.py:derive_week_history` (loaded by `week_history_for`) |
| Command line | `app/cli.py` |
| Web pages and endpoints | `web/views.py` |
| Shift → colour/label in the grid | `web/display.py` |
| Sign-in (Supabase Auth) | `web/auth.py` |
| English/Afrikaans text | `web/i18n.py` |
| Structured logs, audit trail, Sentry | `web/logging_config.py`, `web/observability.py` |

---

## Which test protects which rule

| Rule | Test file |
|---|---|
| H1–H7 | `tests/test_hard_constraints.py` |
| H8, H9 | `tests/test_h8_h9.py` |
| H9 forced-pairs exemption | `tests/test_forced_pairs.py` |
| H7 handover exemption | `tests/test_handover.py` |
| H10 | `tests/test_h10.py` |
| H3/H4 declared exemptions | `tests/test_short_staffed.py` |
| Precheck arithmetic | `tests/test_capacity.py` |
| Refusals (never a broken roster) | `tests/test_infeasibility.py` |
| The real Aranos week | `tests/test_golden_aranos.py` |
| S13 evenness, S14 RN depth | `tests/test_spread.py` |
| S10/S11 AM-PM balance | `tests/test_balance.py` |
| S15/S16 Sunday | `tests/test_sunday_rotation.py` |
| S17 weekends off | `tests/test_weekend_off.py` |
| Quality holds under a starved solver | `tests/test_two_phase.py` |
| Warnings on the output | `tests/test_output.py` |
| The week seam across stored weeks | `tests/test_service.py` |
| Comments cite decisions, never dates (decision 025) | `tests/test_code_hygiene.py` |
