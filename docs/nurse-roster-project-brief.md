# Nurse Roster Generator — Project Brief
*(working title; product name TBD)*

This document describes, in full, what I'm building. Anyone who reads it should come away understanding what the product is, who it's for, what it does, how it works, and what is and isn't in the first version.

---

## 1. In one sentence

A subscription app that automatically generates a fair, legally-compliant weekly staff roster for a nurse-in-charge, replacing the hand-drawn paper "off-duty register" they currently fill in by hand every week.

---

## 2. The problem I'm solving

In Namibian public health facilities (Ministry of Health and Social Services — MoHSS), the nurse-in-charge of a ward builds the staff roster **by hand, every week**, on a paper off-duty register. They have to juggle, in their head and on paper:

- Enough staff on the floor in every shift,
- The legal rules of the Namibian Labour Act (rest periods, weekly hour caps),
- At least one Registered Nurse present at all times (a legal must),
- Individual nurses' requested days off and approved leave,
- And rough fairness, so the same people aren't always stuck with weekends.

Doing this by hand is slow, and it goes wrong in predictable ways. The most common failure is **staff being scheduled too many days in a row** — because each week is drawn in isolation, nobody checks the join between the end of one week's roster and the start of the next, so a nurse can quietly end up working 8 or 9 days straight, which is illegal. Coverage gaps, uneven weekend distribution, and arguments over fairness are routine. The roster is then submitted to a senior (Chief Matron / SRN) for approval, and corrections get scribbled in red.

The tool removes the manual juggling and the human error.

---

## 3. Who it's for

The customer is the **individual nurse-in-charge** who personally builds their ward's roster. This is a direct-to-nurse product (B2C), sold to the person doing the work — modelled on how an app like NurseGrid wins individual nurses first, rather than being sold top-down to hospitals as enterprise software.

- **Market:** nurses-in-charge across MoHSS public facilities in Namibia.
- **Pricing:** a subscription of roughly **N$50/month**.
- **Strategy:** nurses adopt it because it makes their own week easier; institutional/wider adoption follows organically once it's already in use on the ground.

---

## 4. What the product does (from the user's side)

The nurse-in-charge:

1. Sets up their facility and their team **once** (who the nurses are, their ranks, who's a midwife).
2. Each week, enters what's changed: who has requested days off, who's on leave.
3. Presses **generate**.
4. Gets back a complete, ready-to-use weekly roster that is guaranteed legal, meets coverage, and spreads the load fairly — plus a short summary flagging anything tight (e.g. a shift running at the bare minimum).

If the week genuinely *can't* be staffed legally (too many people off, not enough Registered Nurses), the tool says so clearly and tells them which day fails — so they can act (borrow staff, refer patients) instead of unknowingly producing an illegal roster.

---

## 5. How it works (the engine)

At its core is a **constraint solver** — specifically Google's OR-Tools CP-SAT. Instead of me writing step-by-step logic that tries to "figure out" a roster, I declare the rules, and the solver searches for an arrangement that satisfies all of them. This is the standard, proven approach for staff rostering and is what makes the output *reliable* rather than clever-but-fragile.

The rules are split into two kinds:

- **Hard constraints** — must never be broken. The roster is invalid if any are. (The law, the Registered-Nurse requirement, minimum staffing, the standard 40-hour week — see §6.)
- **Soft constraints** — preferences to optimise toward but allowed to bend when necessary. (How the standard week is arranged day to day, fairness.)

The key reliability property: if the solver returns a roster, that roster *provably* breaks no hard rule. The part that must be perfect is mathematically guaranteed; the part that's allowed to be imperfect (is it the *nicest* roster?) is where it optimises.

The rules are organised in three layers:

1. **Legal envelope** — the Labour Act limits. Same for everyone, never configurable.
2. **Facility profile** — that facility's own facts (its team, its department structure). Coverage numbers are no longer a facility setting: the floor is fixed law and there is no separate target (see §6).
3. **Nurse profile** — each nurse's rank, qualifications, requests, and leave.

---

## 6. The rules it enforces (the specifics)

**Shift types (what a nurse can be assigned on a day):**

- `7-7` — full day shift, 07:00–19:00 (11 paid hours after an unpaid lunch hour).
- `Am` — morning half, 07:00–13:00 (6 hours).
- `Pm` — afternoon half, 13:00–19:00 (6 hours).
- `4-7` — 07:00–16:00 office hours, **for the senior in-charge (SRN) only**, Monday–Friday, off weekends. Does not count toward floor staffing.
- `D` — rest day (chosen by the tool).
- `D(r)` — rest day **requested by the nurse** in advance (a hard, fixed pin — not leave).
- Leave (annual / vacation / sick / compassionate / workshop) — formal, tracked separately.

**Coverage rule:** the ward operates 07:00–19:00, treated as two half-day blocks (morning and afternoon). A `7-7` nurse covers both blocks at once. In every block, every day:

- **At least 1 Registered Nurse must be present** — a legal/clinical hard rule, because only an RN can perform certain tasks (e.g. administering specific drugs); Enrolled Nurses cannot run a shift alone. For a facility that has declared short-staffed mode, this bends to *indirect* supervision — a marked block may run without an RN physically present, with a registered nurse on call, the matron, or a senior RN nearby (see below); an all-EN team stays refused regardless.
- **At least 3 staff** must be present — the absolute floor that can never be crossed for any facility that has not declared short-staffed mode (see below).
- The floor stays fixed law; a facility that provably cannot meet it may **declare short-staffed mode**, which generates with every gap marked and an indirect-supervision instruction instead of refusing (rulings 2026-07-17/18).
- This floor is fixed law, not a setting. There is no separate "target" above it: every nurse works the standard 40-hour week (below), so how many staff actually land on a given block simply follows from team size, spread evenly across the week. A bigger team means more staff per block, automatically — nobody sets a number.
- These numbers are the same every day — weekends and weekdays alike.

**Standard weekly pattern per nurse:** 2 full shifts + 3 half shifts + 2 rest days = 40 hours. This is not a preference the tool tries to hit — it's the legal week (2026-07-14 ruling): the engine schedules exactly this, pro-rated only when a nurse's requested days off or leave shorten her workable days (or, with the run she carried in, leave fewer days she can legally work within 6 in a row — 2026-12-14 ruling), and never trades it away to cover a shortfall. Extra hours at an MoHSS facility are unpaid, so the tool never manufactures coverage by handing someone a 50-hour week — a week that can't be staffed at the standard pattern is refused, not absorbed.

**Legal limits (Namibian Labour Act 11 of 2007, emergency-healthcare provisions):**

- Max 60 working hours per week.
- Max 12 hours in a day.
- At least 12 hours' rest between shifts.
- At least 36 continuous hours' rest each week — which, for day-shift-only scheduling, means **no nurse may work more than 6 days in a row**. This is checked across the seam between consecutive weeks (the fix for the most common manual error).

**Reference facility:** Aranos Health Centre, where OPD, IPD and Maternity share one combined roster because the facility is small. (In a large hospital each department would roster separately; the tool rosters one unit at a time, whatever that unit is.)

---

## 7. Inputs and outputs

**Inputs:**
- The team: each nurse's name, rank (SRN/RN/EN), and whether they're a midwife.
- This week's requested days off and approved leave.
- A one-time "carry-over" at first setup: for each nurse, which of the last 6 days they worked vs. rested (needed to protect the week seam). After the first generated week, the tool remembers this itself.

**Output:**
- A 7-day roster grid (each nurse's shift for each day).
- Each nurse's weekly hours.
- A coverage summary per day, and warnings (any block at the bare minimum, fairness flags, overtime tallies).
- Or, if impossible: a clear statement of which day/rule can't be met.

*(Note on requests: today nurses write their advance day-off requests in a physical book at the facility. The tool doesn't care how they're collected — it just needs the final list of requested days. Digitising that request process is a possible future product, not part of this one.)*

---

## 8. What's in version 1 — and what's deliberately not

**In v1:**
- Day-shift rostering only.
- One facility/department unit at a time.
- All the rules in Section 6.

**Deliberately deferred (so v1 ships):**
- **Night-duty rostering** → version 2. Night shifts run on a completely different block-rotation pattern and are a separate problem.
- **Maternity-specific staffing rules** → only relevant once maternity is large enough to be its own roster.
- **A digital request system** to replace the paper request book → a separate potential product.
- **Pay/overtime calculation** → the tool *counts* overtime hours for fairness, but does not calculate money.

---

## 9. How I'm building it

**Engine first, interface later.** The valuable, hard, defensible part is the engine: inputs in, a legal roster out. I'm building that first as a clean, standalone module. The user-facing interface (whether it ends up a web app or a desktop app — that decision is intentionally left open for now) is real work but it's well-trodden, solved work, and it sits on top of the same engine regardless of form.

**Tech:** Python, with Google OR-Tools (CP-SAT) as the solver. Built on a MacBook Air.

**Status:** the full rule-set is locked and documented (see the separate engine specification). The engine itself is at the very start of implementation.

---

## 10. Business model and path to market

- **Revenue:** individual subscriptions, ~N$50/month per nurse-in-charge.
- **Go-to-market:** validate demand with real nurses-in-charge using the locked spec and a working engine as proof of deliverability — ideally securing interested or pre-paying users *before* the full product is finished, so demand pulls the build forward.
- **Adoption thesis:** win the individual nurse who does the rostering; let facility- and ministry-level interest grow from real usage rather than a top-down enterprise sale.

---

## 11. Beyond version 1

- **v2:** night-duty rostering.
- **Separate product opportunity:** a digital advance-request system (replacing the paper request book) that feeds requests straight into the roster generator.
- **Longer term:** multi-unit / facility-level features and institutional adoption.

---

## 12. What "done and working" looks like for v1

The proof milestone: feed the engine a **real week from Aranos Health Centre** and have it produce a roster that is legal, meets coverage, and looks like something a competent nurse-in-charge would actually accept. Not "the code runs" — "the output is a roster I'd hand to my matron."
