# The Sheet — Onboarding Rebuild Design

**Date:** 2026-08-20
**Status:** Approved in conversation by Primus (2026-08-20); spec pending his review
**Scope:** Web only. The engine gains one new read-only capability (grid verification);
no scheduling rule changes.

---

## Why

The WhatsApp launch funnel recorded on 2026-07-25 showed **32 signups, ~5 active,
9 stalled after entering a full team** — roughly a third of the funnel abandoned at
the point of maximum effort and zero payoff.

Two fixes aimed at exactly this had **already shipped before that count was taken**:

- Save & add another (PR #53, 2026-07-15) — the add-nurse form re-offers itself
  instead of returning to the team page.
- "When was she last off?" (PR #64, 2026-07-18) — the carry-over question in plain
  language, one tap.

The drop-off survived both. So this is not a copy problem or a missing-shortcut
problem, and another round of the same kind of fix is not warranted.

**The diagnosis:** the app is a *form-shaped* product for a *grid-shaped* job. The
nurse-in-charge thinks in the off-duty register — names down the left, seven days
across. We give her a facility form, then the same nurse form N times, then a
different grid with an undiscoverable gesture, and show her the register only at the
very end, as output. The one artifact she reads fluently is the last thing she sees.

**The thesis:** stop treating onboarding as configuration and treat it as the first
run of her weekly ritual. Paper has no onboarding — she opens the register and starts
writing. Every screen we place before her first roster is a cost paper never charged
her, paid before she has any evidence we work.

---

## Decisions

| # | Decision | Owner |
|---|---|---|
| 1 | Rebuild onboarding end-to-end rather than patch friction or instrument first | Primus |
| 2 | The register is the interface, from the first screen — one screen, four states | Primus |
| 3 | Team entry is one form: all names, one submit. No per-nurse page cycle | Primus |
| 4 | The app reproduces **MoHSS form 9-1/0037** exactly, on screen *and* in the PDF | Primus |
| 5 | The **NIGHT DUTY** section is omitted from our output entirely | Primus |
| 6 | Carry-over is a per-nurse card stack shown once, after the team is saved | Primus |
| 7 | Skipping a nurse's carry-over is allowed, and named in the warnings on the sheet | Primus |
| 8 | Hand edits are drag-to-swap: illegal drops are refused, then repair is offered | Primus |
| 9 | Legality of an edited grid is checked by re-pinning it into CP-SAT, not by a second rule implementation | Claude |
| 10 | Drag swaps are same-day only; cross-day changes go through mark-and-regenerate | Claude |

---

## 1. The reference document

`media/4779BB56-D40B-4416-90E8-2F646B0BFA32.jpeg` is a photographed **Ministry of
Health and Social Services "OFF DUTY REGISTER", form 9-1/0037** (Solitaire Press),
completed for Aranos Health Centre, week ending 06 June 2026. It is the layout
authority for this rebuild.

Its structure, which our sheet adopts:

- **Header fields:** INSTITUTION · BRANCH · WEEKLY OFF DUTIES · WEEK ENDING · 20__
- **Column head:** `Name and Rank` | `Date` | Sunday … Saturday, with a day-number row
- **Rank and name in one cell**, rank as written prefix: `SRN A.M. Uukongo`,
  `R/N A.F. Eiman`, `E/N C.C. Saul`
- **Rank bands separated by blank rows** — SRN, then R/N, then E/N
- **Signature footer:** DATE · Officer in Charge · Controlling Officer · Rank
- **Printed notice:** *"No off duty changes may be made without permission of officer
  in charge."*

The notice matters beyond layout: the paper is an instrument of authority, and a
printout that reproduces it inherits that authority. A generic app export does not.

**Omitted by decision 5:** the NIGHT DUTY block and its `N`/`O` rank bands. Night
duty is v2; printing an empty official section would imply a capability we do not
have.

**Header data sources:** Institution = facility name; Branch = department name;
Week ending = the week's Saturday; "Weekly off duties" = a fixed `Nursing Services`.
No new user input is required.

---

## 2. One screen, four states

`facility_new` → `nurse_add` ×N → `carry_over` → `generate` → `roster` collapses into
a single sheet that changes state in place. Four route round-trips and their page
loads disappear.

### State 1 — blank register

Form 9-1/0037 with its header already filled from her facility. The left column is a
list of empty name lines: three large rank buttons (`SRN` / `R/N` / `E/N` — as
[ui-design-brief.md](../../ui-design-brief.md) §4.6 specified and the build never
delivered) and a name field. Filling one line reveals the next; no submit, no
navigation, no page load between nurses.

The seven day columns are **visible but greyed**, so she can see what is coming and
"generate" needs no explanation later.

Vertical scrolling only. The day columns carry no interaction yet, so nothing
competes with typing.

One action: **Add staff**.

### State 2 — her ward on the register

Names re-render in rank bands with blank separator rows, exactly like the paper. The
day columns unlock, empty.

She may now mark requested days off and leave directly into the cells — or skip
entirely. **This ordering is deliberate and matches the ritual:** on paper she writes
in the requested days from the request book first, then fills the rest around them.

The carry-over card stack (§3) runs once, on first arrival at this state.

### State 3 — filling

The cells fill **in place, on the same sheet**. The loading state lives in the grid
itself (skeleton cells), not in a spinner on a button, and keeps the existing
"this can take up to a minute — keep this page open" copy.

### State 4 — the finished register

Her marks remain where she put them; every other cell is now legal. Below the sheet:
the engine's warnings in plain language — **non-negotiable**, since the last live
quality decay went unnoticed precisely because the page dropped the warnings the
engine had attached (engine spec §7, checklist §7).

Drag-to-swap becomes live. Export prints the register with its signature footer.

**From week 2 onward she starts at State 2** — her ward is already down the left
column, and the job is: mark who's off, generate, share.

---

## 3. Carry-over: the card stack

Shown **after** "Add staff" so name entry is never interrupted, and **only at cold
start** — once a roster exists the tool carries the streak forward itself and this
never appears again. That one-time nature is what makes a tap-per-nurse acceptable.

One nurse at a time, auto-advancing on tap:

```
┌──────────────────────────────────┐
│  R/N  A.F. Eiman         3 of 12 │
│  When was she last off?          │
│ ┌──────┬───┬───┬───┬───┬───┬───┐ │
│ │Longer│Sun│Mon│Tue│Wed│Thu│Fri│ │
│ │  ago │ 24│ 25│ 26│ 27│ 28│ 29│ │
│ └──────┴───┴───┴───┴───┴───┴───┘ │
│  Skip her                        │
└──────────────────────────────────┘
```

### Background handling — unchanged

This is a **presentation change only**. The existing derivation already does exactly
what the card needs, and no engine or schema change is required:

- The seam is the Saturday before the coming Sunday (`_seam_saturday`).
- Chips run "Longer ago", then Sun…Sat of the seam week (`_last_off_chips`).
- **The chip's value *is* the stored streak** — days between that day off and the
  seam Saturday. Saturday → `0`; Wednesday → `3`; Sunday → `6`; "Longer ago" posts
  `7`, clamped to the legal `6`.
- Persisted through `store.set_carry_over_streaks`.

| She taps | Meaning | Stored |
|---|---|---|
| Saturday | off yesterday, starts fresh | `0` |
| Wednesday | worked Thu, Fri, Sat | `3` |
| Sunday | worked six straight | `6` |
| Longer ago | already at the legal limit | `6` |

### The skip hazard, and the mitigation

**An unanswered nurse is stored as `0`, and `0` means "starts fresh"** — the most
permissive assumption available. If a nurse actually worked the last five days and
was skipped, the engine will lawfully hand her up to six more: **eleven consecutive
days on the real ward.** That is the exact failure the product exists to prevent
(project brief §2 — the nurse who reached nine straight days because each week was
drawn in isolation).

Per decision 7: skipping stays allowed, but is **never silent**. Every skipped nurse
is named in the warnings under the finished register — *"A. Martin and 2 others
assumed to start fresh — check before you sign"* — and stays flagged until answered.
The assumption surfaces at the moment she is about to sign, which is when it can
still be caught.

---

## 4. Cell interaction

### Marking (State 2 and State 4)

Tapping a cell opens a small inline row of the **paper's own codes**: `D(r)` ·
`Leave` · `Clear`. This replaces today's undiscoverable gesture (*"tap once for a
requested day off, twice for leave"* — a double-tap with no visual affordance, on a
device where double-tap means zoom). The vocabulary is the form's own key, so nothing
new has to be taught.

Tapping a **name** still marks her whole week, which pays for itself on any leave
entry.

### Drag to swap (State 4)

A drag swaps two nurses' cells **within one day column** — the edit a nurse-in-charge
actually makes ("let Eiman take Tuesday instead"). Cross-day moves are re-rostering,
not editing, and are served by marking and regenerating (decision 10).

On drop:

1. The edited grid is verified (§5).
2. **Legal** → the swap lands, weekly hours recount.
3. **Illegal** → it snaps back with the reason in plain language: *"That would leave
   Tuesday morning with no RN."*
4. Alongside the refusal: **"Fix the rest of the week around this"** — pins both
   edited cells and re-runs the engine, which legally rearranges everyone else.

She keeps her judgment; the law keeps its floor; and she is never simply told no.

---

## 5. Verifying an edited grid

Hand edits create a grid the solver never approved, and nothing today can check one:
[engine/validation.py](../../../engine/validation.py) validates **input only**.

Writing a second implementation of each hard rule as a predicate would violate the
standing requirement of **one source of truth per rule** (CLAUDE.md) and invite
exactly the drift that rule exists to prevent.

**Instead: pin the whole grid and ask CP-SAT.** Every cell of her edited grid becomes
a fixed assignment in the existing model; the same constraint code that built the
roster then decides feasibility.

- **Zero duplication.** No rule is written twice anywhere; the checker *is* the
  constraint set.
- **Fast.** A fully-pinned model has no free variables — this is propagation, not
  search. No minute-long wait on a drag.
- **No new dependency.**

### Naming the broken rule

CP-SAT reports infeasibility without saying *why*. The engine's existing plain-language
reasons come from precheck arithmetic (`engine/capacity.py`) and per-nurse relaxation
probes (`_solo_collision`), with a generic fallback of `failing_constraint="unknown"`.
A pinned-grid rejection would land in that fallback, so the drag would say "this
doesn't work" instead of naming the problem — which is not good enough for §4.

**Blame is therefore assigned by relaxation, reusing the house pattern.** `_solo_feasible`
already re-checks a model with one rule dropped (`drop=rule`). The verifier does the
same over the pinned grid: drop one hard-rule family for one day, re-check, and the
combination that flips the grid to feasible **is** the rule and day that failed.

- The **verdict** comes from CP-SAT — the single source of truth, untouched.
- The **blame** comes from re-running that same source with one rule suppressed. No
  rule is restated in a second form anywhere, for either purpose.
- Cost stays trivial: each probe is propagation on a fully pinned model, and the
  search space is roughly six rule families × seven days.

The new engine surface is one read-only function taking a grid and returning legal, or
the failing constraint and day.

---

## 6. Knowing what to do next

No tutorial, no coach marks. One rule instead:

**The sheet has exactly one live control at a time, in a fixed place, and it speaks a
sentence about her ward rather than a verb.**

| State | The bar reads |
|---|---|
| Empty sheet | *Type each name and tap her rank* |
| Names typed | *Add these 4* |
| Team too thin | *2 more needed — every shift needs 3 on the floor* |
| Ready | *Generate — week ending Sat 30 Aug* |
| Solving | *Building your roster… keep this page open* |
| Done | *Share with the matron* |

She never needs to know which stage she is in, because the bar never stops telling
her — and it survives interruption, which [PRODUCT.md](../../../PRODUCT.md) states is
the normal case (one thumb, poor light, stolen moments between shifts).

---

## 7. Degradation without JavaScript

The app is a server-rendered PWA for cheap Androids on weak data; the sheet must not
regress that.

| Surface | Without JS |
|---|---|
| Name entry (State 1) | Plain HTML form — unaffected |
| Carry-over cards | Falls back to the existing full-page picker |
| Cell marking | Falls back to today's server-rendered marking |
| Generate / fill | Full page POST-redirect-GET, as today |
| Drag to swap | Lost; replaced by a "swap these two" select form |

Nothing becomes unreachable. She loses convenience, never capability.

---

## 8. Plumbing

- **No data migration.** The sheet reads the existing tables; every facility, team and
  stored week carries over untouched.
- **Routes.** The sheet becomes the facility hub and the entry point for every link
  that used to point at `team`, `carry_over` or `generate`. Those three routes are not
  deleted: they survive as the no-JS fallback surfaces named in §7, reachable from the
  sheet when JavaScript is unavailable rather than linked to in the normal path.
  *(Amended 2026-10-07, architecture fix 2a: the sheet's own plain-form path covers
  the no-JS case, so the fallback pages — the hub, `generate`, the roster page,
  `carry_over`, and the per-nurse add/edit forms — were retired. `/facility/<name>`
  and `/week/<date>` remain only as redirects onto the sheet.)*
- **Print.** A print stylesheet targeting A4 portrait, built against form 9-1/0037.
  PDF is the device's native print-to-PDF — no new dependency.
- **i18n.** Every new string lands in both EN and AF; Afrikaans drafts flagged for
  Primus's review, per standing convention.

---

## 9. Error handling

- A too-thin team is stated in the bar as a fact about her ward, not an error banner.
- Infeasible weeks keep the existing honest refusal path, rendered on the sheet.
- Solver timeouts keep the existing message and `log_solve_timeout` line.
- An illegal drag is refused inline, never with a dialog or a page change.
- No stack trace ever reaches the nurse (checklist §7).

---

## 10. Testing

- **Grid verifier:** a legal grid passes; each hard-rule violation (H3, H4, H7, H8,
  H9, H10) is caught with the correct failing constraint. The Aranos golden roster
  must verify as legal — the solver and the verifier are the same code path, so
  disagreement is a defect by construction.
- **Swap flow:** a legal swap persists and recounts hours; an illegal swap is
  rejected with a reason and leaves the stored grid untouched; "fix the rest of the
  week" pins both cells and returns a legal week.
- **Carry-over:** each chip stores the documented streak; skipping stores nothing;
  every skipped nurse appears in the warnings on the finished sheet.
- **States:** the day columns are inert in State 1; team entry saves in one POST;
  week 2 opens directly at State 2.
- **Degradation:** every state reachable and completable with JavaScript disabled.
- **Isolation:** cross-tenant POSTs rejected on every new endpoint, matching the
  existing ownership tests.
- **Print:** the rendered register carries all header fields, rank bands, the
  signature footer and the notice line — and no night-duty section.

Full-suite runs are ~40 minutes and must be backgrounded, not blocked on. CI has
never successfully run on this repo, so a green push proves nothing; verification is
local.

---

## Out of scope

- Night-duty rostering (v2) and any night section on the output (decision 5).
- Payments, subscriptions, maternity rules, pay calculation — unchanged v1 guardrails.
- Any change to a scheduling rule. The engine's rules are untouched; it gains only
  the read-only verifier of §5.
- **Funnel instrumentation.** See the risk below.

---

## Known risk: we will not be able to measure this

Primus chose the end-to-end rebuild over building the funnel first. The consequence
should be recorded rather than discovered later: **everything we log sits downstream
of the stall.** `log_solve`, `log_infeasible` and `log_solve_timeout` all fire only
once generate is pressed; `_audit` emits the right verbs but is log-only and ages out
of the host's retention.

So if the next cohort still stalls, we will know no more than we know today. The
approved-but-unbuilt [in-app feedback design](2026-07-25-in-app-feedback-design.md)
does not close this either — its widget fires on the roster and refusal pages, both
*past* the point where the 9 were lost.

Recommendation, for a later decision: make `_audit` durable so the team → generate
step is countable.

---

## Open question — resolved 2026-08-20

> **Resolved:** Primus ruled that engine spec §10 extends to any nurse with no
> stored history, not only to a cold-start ward. Built the same day; the
> reasoning and the arithmetic that made it more urgent than this section
> assumed are in `docs/decisions/008-carry-over-is-per-nurse-not-per-facility.md`.
> The original question is kept below as written.

**A nurse added after the first roster gets no carry-over question.** `cold_start` is
`not store.list_roster_weeks(...)`, so a nurse added in week 5 silently defaults to
streak `0`. Harmless for a new hire, wrong for someone transferring in mid-run — the
same hazard as §3 through a different door. Proposed: show the card for any nurse
with no stored streak who appears in no stored week, regardless of cold start.
Needs Primus's ruling, as it touches engine spec §10.
