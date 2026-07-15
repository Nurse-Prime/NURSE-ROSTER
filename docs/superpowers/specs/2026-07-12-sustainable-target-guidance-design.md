> **Superseded 2026-07-14** by [2026-07-14-standard-week-law-design.md](2026-07-14-standard-week-law-design.md) — the coverage target was removed entirely; the guidance banner and per-week choice shipped here were retired.

# Sustainable-Target Guidance — Design

**Date:** 2026-07-12
**Status:** Approved design, awaiting implementation plan
**Origin:** Live dogfood find (2026-07-12). A 6-nurse test department (Mariental
District Hospital / Paediatric Ward) generated at the form-default target of 4:
every nurse came back at 51–56h with one rest day. Every hard rule held and every
warning fired — the engine was correct; the *input* was a trap. This design
promotes the engine spec's S12 sizing caveat ("a future setup-time warning should
surface this") into defined product behaviour.

---

## 1. Problem

Nothing in the product relates the coverage target to the team that must carry it.

- `department_new.html` pre-fills target 4 / floor 3 for every new unit.
- `_parse_coverage` (web/views.py) validates only "whole numbers, floor ≥ 1,
  floor ≤ target".
- Coverage (S1) outranks the standard week (S2) **by design** — so an
  unsustainable target makes the solver buy presence with the team's rest,
  legally, up to the 60h/6-day ceilings.

The arithmetic: a standard week (2 full + 3 half) contributes **7 block-presences**
per nurse against 14 blocks, so a team of N sustains **N ÷ 2 per block** on
standard 40h weeks. Target 4 × 14 blocks = 56 presences vs 6 nurses × 7 = 42.
The solver delivered 55 (everyone 51–56h) and still logged one at-floor block.

Departments of 5–10 nurses are common in larger MoHSS hospitals, so this trap
sits directly on the product's target market.

## 2. Decision

**Guided choice at generate time** (chosen 2026-07-12 over two alternatives):

- *Fully automatic target* — rejected: coverage is ward **demand**, not a
  staffing ratio (long-standing project decision); auto-lowering hides true
  understaffing, and a deliberate overtime week (real crises) becomes impossible.
- *Warn only* — rejected: the trap stays one ignored banner away and the bad
  default still greets every new small department.

The engine is untouched: target remains an ordinary input; no constraint or
objective change. The in-charge keeps the final call — consistent with her
legal responsibility for the approved roster.

## 3. The rule — one source of truth

New pure module **`engine/capacity.py`**:

```
sustainable_target(nurses_off_days: list[int], floor: int) -> CapacityAdvice
```

where `nurses_off_days` holds, per floor nurse (SRN excluded, as everywhere in
coverage), the count of that week's pinned off days (leave days + `D(r)`
requests), and `CapacityAdvice` carries at least: `supply` (total achievable
standard-week presences), `sustainable` (= supply // 14), and the deficit math
the UI needs.

**Per-nurse presences on a ≤40h, rule-respecting week with `w` workable days**
(derived from 11f + 6h ≤ 40, f + h ≤ w, no adjacent fulls — H9):

| w (7 − off days) | best mix | presences |
|---|---|---|
| 0 | — | 0 |
| 1 | 1F | 2 |
| 2 | 1F + 1H | 3 |
| 3 | 2F + 1H | 5 |
| 4 | 2F + 2H | 6 |
| ≥ 5 | 2F + 3H (the standard week) | 7 |

The table converges to the standard week at w = 5 — it *is* S2, generalised to
leave-shortened weeks. Implemented as a lookup, documented with this derivation.

- `supply = Σ presences(w_n)`; `sustainable = supply // 14`.
- **Overtime estimate** for the banner: `deficit = target × 14 − supply`;
  estimated extra hours ≈ `deficit × 5` (an extra presence is roughly a
  half→full upgrade, +5h). Validated against the live find: predicted 70h,
  observed 71h above standard.
- **Minimum team for standard weeks:** `2 × floor` nurses (7N ≥ 14 × floor).
- This is *advisory* arithmetic — a deliberately simple upper bound that ignores
  RN mix and day alignment. Feasibility remains the solver's job; the advice can
  never make a week infeasible or legal by itself.

## 4. Generate-page flow — three states

Computed fresh in `_generate_context` from **this week's** team and pins/leave
(leave-awareness is the point: an 8-nurse team sustains 4, but with two nurses
on leave that week it sustains 3 — only generate time knows).

1. **target ≤ sustainable** — page unchanged. Comfortably staffed facilities
   (Aranos: 16 floor nurses → sustainable 8, target 6) never see the feature.
2. **floor ≤ sustainable < target** — an advisory banner:
   *"Your team of {n} can staff {s} per block on standard 40-hour weeks. Aiming
   for your target of {t} will cost about {deficit × 5} hours of overtime spread
   across the team."*
   Two submit buttons: **"Generate at {s} (recommended)"** (primary) and
   **"Generate at {t} anyway"** (secondary).
3. **sustainable < floor** — a stronger notice:
   *"A team of {n} cannot staff the legal minimum of {floor} per block without
   permanent overtime. This ward needs at least {2 × floor} nurses for standard
   weeks."*
   One submit button: **"Generate anyway — overtime is unavoidable."** The floor
   is law (H4): the engine does its legal best or declares the week infeasible
   as today. This message is the in-charge's escalation evidence.

**POST handling:** the chosen effective target travels with the submit (button
value). The server **recomputes** the allowed values and accepts only
`{sustainable, configured target}` (state 2) or `{configured target}` (state 3)
— never trusted from the client (checklist §5). The effective target is passed
to the engine for **this run only**; the department's configured target is never
mutated. Engine warnings therefore stay self-consistent ("below target 3" when
generated at 3).

**Protocol refinement (implementation, 2026-07-12):** the POST recomputes the
advice leave-aware and resolves `target_choice` as follows — state OK: the
configured target always wins (a stale lower choice is superseded; it can no
longer cost overtime). Stressed states: a missing or not-offered value never
generates; the form re-renders with the fresh banner and the entered off days
preserved, so the choice is always made against current numbers. A
non-integer value is a clean 400 (tampering, as elsewhere on this form).

## 5. Settings hint

One static line on the coverage-settings screen when the unit has nurses:
*"Your current team of {n} sustains {s} per block on standard weeks."*
No behaviour change; the creation-form defaults (4/3) stay — at creation the
team does not exist yet, so generate time is the honest checkpoint.

## 6. i18n

New EN keys with AF first drafts (flagged `# review`, joining the pending AF
corrections table): banner texts for states 2 and 3, both button labels, the
settings hint. Roughly 6–8 keys.

## 7. Tests

- **Unit (`engine/capacity.py`):** the presences table (w = 0…6); supply and
  sustainable for: 6 nurses no leave → 3; 16 nurses → 8; 8 nurses with two on
  full-week leave → 3; 5 nurses → 2 (below floor 3 → state 3); floor edge
  sustainable == floor → state 2 arithmetic.
- **Web:** each state renders the right banner and buttons; state-2 POST at the
  recommended value passes it to the engine; "anyway" passes the configured
  target; a forged target value is rejected; state 1 shows nothing.
- **Regression (the live find, healed):** 6 nurses, target 4 → banner appears;
  generating at the recommended 3 yields a week where every nurse has 40h,
  2 full + 3 half + 2 consecutive rest days.
- **Golden Aranos untouched** — state 1, byte-identical output.

## 8. Out of scope

- **Floor-minimum validation** (`floor ≥ 1` today vs H4's "3 can never be
  crossed"): whether a small clinic may legitimately run below 3-per-block is an
  MoHSS domain ruling Primus still owes; until then the guidance uses the
  configured floor as-is. Separate small change once ruled.
- Auto-mutating the stored config; changing creation-form defaults.
- The two-week solve horizon (S12's deeper fix) — remains its own deferred
  milestone.
- Any engine constraint/objective change.

## 9. Spec amendment

`docs/nurse-roster-engine-v1-spec_2.md` S12 sizing caveat gets one line: the
"future setup-time warning" shipped as generate-time sustainable-target guidance
(this document), leave-aware by construction.

## 10. Postscript — 2026-07-14

Follow-up #1 from this design was ruled and built: each stored week now persists
the coverage target it was planned at (`roster.planned_target`), rather than
being judged forever against whatever the standing department config happens to
say later. The roster page judges its warnings against that stored planned
target, with one honest note surfacing when the week was planned below the
standing setting at the time. The in-charge's choice at generate time — standing
target or the guided one-week override — rides along on the existing
`roster.generate` audit event, so the decision is traceable without a new log
path. See `docs/nurse-roster-engine-v1-spec_2.md` §7 for the spec-level record
of this ruling.
