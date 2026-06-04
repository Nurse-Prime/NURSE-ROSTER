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
| Facility config | Coverage target/floor, default weekly pattern, request cap. |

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
- **H4 — Staffing floor.** Every block, every day: **≥ 3 staff present.** This is the number that can never be crossed.
- **H5 — Weekly hours cap.** ≤ 60 paid hours per nurse per week (Labour Act, emergency-healthcare ceiling).
- **H6 — Daily rest ≥ 12h between consecutive working days.** *Note: in day-shift-only, this is automatically satisfied — the latest a shift ends is 19:00 and the earliest the next starts is 07:00 = exactly 12h. It is non-binding in v1 and only starts to bite in v2 (nights). Listed for completeness.*
- **H7 — Weekly rest ≥ 36h continuous per rolling 7-day window.** In day-shift-only this reduces to **"at least one rest day every 7 days → no more than 6 consecutive working days."** **Must be checked across the seam** using each nurse's carry-over streak — this is the exact bug found in the existing hand-made rosters (one nurse hit 9 straight days because each week was built in isolation). Because the legal maximum is 6 consecutive days, a 6-day lookback fully determines the decision, and only worked-vs-rest is needed — not the shift detail.

---

## 4. Soft constraints — optimise toward these, allowed to bend

- **S1 — Staffing target.** Aim for **4 staff per block** — the *ideal minimum*, not a cap. Penalise each block below 4 (down to the floor of 3). Staffing **above** 4 is neither penalised nor rewarded: extra nurses on the floor are beneficial (patient safety, lighter individual load) but not chased, since surplus staff are rare in practice.
- **S2 — Weekly count.** Prefer **2 full + 3 half + 2 rest = 40h** per nurse per week. This is the weekly **total**, not an order — the shifts may fall in any arrangement. Deviating the mix (e.g. 1 full + 4 half) is unfair and strongly avoided; only a genuine coverage shortfall (S1) may force it.
- **S3 — Fairness.** Spread weekend work, Sunday/public-holiday work, and total hours evenly across nurses. Count Sunday/PH work per nurse so overtime can be balanced (the engine *counts* OT hours; it does not calculate pay).
- **S4 — Preferences.** Honour soft preferences beyond the hard `D(r)` pins where possible.
- **S5 — Rest days together.** A nurse's rest days should be **consecutive**, not scattered across the week. Very strong, but ranked below S2 (never worth distorting the weekly count).
- **S6 — Full shifts separated.** Two **full (7-7)** shifts should **not** fall on adjacent days — back-to-back 11h days are exhausting; separate them with a half shift (a rest day between also counts). Very strong, below S2.
- **S7 — Am after rest.** Prefer an **Am** shift on the first worked day after a rest day.
- **S8 — Pm before rest.** Prefer a **Pm** shift on the last worked day before a rest day.
- **S9 — Am separator.** When a half shift separates two full shifts, prefer it be an **Am**.
- **S10 — Morning/afternoon balance (per day).** The two blocks should carry **similar** staff counts: minimise the gap between morning and afternoon presence each day. When they cannot be equal, the **morning may carry the larger share but the afternoon must not** — afternoon-heavy days are penalised hardest (mornings are typically busier). Soft. This only chooses `Am` vs `Pm` for half-days already fixed by the weekly count (S2), so it never alters a nurse's 2F/3H/2R total.
- **S11 — Per-nurse morning/afternoon spread.** A nurse's **half-day** shifts should be split between morning and afternoon, **not all on one side** — with the standard three half-days, a 2:1 split either way is ideal. Soft. This deliberately counters the morning-bias that S7 (Am-after-rest) and S9 (Am-separator) would otherwise create.

---

## 5. Objective

Minimise the weighted sum of soft-constraint penalties. Priority (strongest first; weights tunable):

> coverage (S1) ≫ weekly count 2F/3H/2R (S2) ≫ AM/PM balance (S10 + S11) ≫ rests-together (S5) + fulls-apart (S6) ≫ Am-after-rest (S7) + Pm-before-rest (S8) + Am-separator (S9) > fairness (S3)

**S2 ranks above the arrangement rules (S5–S11) on purpose:** the engine must never improve an arrangement by distorting a nurse's weekly count (e.g. dropping a full to avoid two fulls being adjacent → 1 full + 4 half), which is unfair. Count and arrangement almost never truly conflict, so the engine satisfies both; only a real coverage shortfall (S1) may bend a count.

**AM/PM balance (S10 + S11) ranks above the other arrangement rules** because morning/afternoon balance is a visible fairness and coverage concern, and it must override the structural morning-bias of S7/S9. It stays **below S2**: balance only chooses `Am` vs `Pm` among the half-days the count already fixes — it is orthogonal to the 2F/3H/2R total and never distorts it.

---

## 6. Infeasibility handling

If no roster can satisfy all hard constraints (too few RNs, too many requests/leave colliding, supply too thin), the engine **declares the week infeasible and reports which constraint fails on which day(s)** — so the in-charge can escalate (borrow staff, refer patients). It **never silently emits an illegal roster.** That refusal is a feature, not a failure.

---

## 7. Output

A 7-day grid (nurse × day → state), plus:

- Per-nurse weekly hours
- Per-day, per-block coverage summary (count + RN present yes/no)
- Warnings: any block sitting at the floor (3) rather than target (4), fairness flags, per-nurse OT/Sunday tallies

---

## 8. Implementation approach

Model as a **constraint-satisfaction problem solved with Google OR-Tools CP-SAT** (free, open-source, purpose-built for this). Each (nurse, day, state) becomes a boolean; hard constraints become arithmetic over those booleans; soft constraints become penalty terms in the objective. CP-SAT returns a roster that provably satisfies every hard rule, or reports infeasibility.

---

## 9. Parked — explicitly out of v1 scope

- **Night roster** (block rotation, `N` / `O` / `N(r)`) → v2
- **Maternity-specific midwife floor** → only relevant once maternity is large enough to be its own roster
- **Request-collection software** (digital replacement for the request book) → separate product idea
- **Pay calculation** → engine counts OT hours only

---

## 10. Onboarding (cold start)

The carry-over streak is the **only** thing the tool needs from before it existed — and only for the very first roster. Rather than OCR a handwritten form, the in-charge enters it once: for each nurse, tick which of the last 6 days were worked vs. rest, and the tool derives the streak. From the second week onward the tool already owns the roster it generated, so nothing is uploaded again.

A full digital import of past handwritten rosters is deliberately **not** in v1 — OCR on an annotated, corrected, multi-code form is unreliable, and a confirmation step would cost the user more review time every week than the streak entry costs once.
