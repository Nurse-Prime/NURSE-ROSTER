# UI/UX Design Brief — Nurse Roster Interface

**Status:** draft for validation (2026-06-04). This is the design spec for the **interface**
(build-plan W1–W4). It is the source the Figma mockups are generated from, and the spec the
real screens are built to. It defines *what* the experience is and *why*; the engine rules stay
in [engine-spec](nurse-roster-engine-v1-spec_2.md) — this never changes a scheduling rule.

---

## 1. Who we are designing for

One real person: a **nurse-in-charge at a Namibian MoHSS health facility**, on her **phone**,
who today draws the weekly off-duty register by hand on paper. Hard facts that drive every
decision below:

- **Device = phone.** Facility computers are dead. Small screen, touch, often one-handed.
- **Reads little English.** Meaning must travel through **colour, icon, and layout**, with text
  as a backup — never the only channel.
- **Not a software user.** No jargon, no settings mazes, no concepts she doesn't already have.
- **Replacing paper she trusts.** The grid she knows (nurses down, days across) is the anchor —
  we mirror it, we don't reinvent it.
- **Possibly poor connectivity.** Keep pages light; don't depend on a fast network.

The product's whole promise — *a legal, fair roster she'd hand her matron* — is already true in
the engine. The interface's only job is to let **her** reach that promise without a developer.

---

## 2. Design principles

1. **Show, don't spell.** Colour + icon first; the W1 shift palette is the visual vocabulary
   (morning / afternoon / full / office / rest / leave), used everywhere consistently.
2. **One screen, one job, one main button.** The primary action is always the biggest, most
   obvious thing. Secondary actions recede.
3. **Mirror the paper register.** The roster grid is the familiar heart of the app.
4. **Make the right thing automatic.** The week seam (carry-over) happens silently; she never
   thinks about consecutive-day streaks. Defaults are pre-filled (next week, full team).
5. **Forgiving & legal by construction.** She literally cannot produce an illegal roster — the
   engine guarantees it. Confirm anything destructive (remove a nurse, overwrite a week).
6. **Honest when stuck.** An impossible week is explained in plain words ("not enough RNs on
   Tuesday"), not shown as an error — and points at what to change.
7. **Fast & light.** Few taps to a roster; pages load on a weak signal.

---

## 3. The jobs she needs to do (→ screens)

| Job | Screen | Build step |
|---|---|---|
| See the current roster at a glance | Roster view (grid) | **W1 ✅** |
| Find her facility / team | Home + Facility hub | W1 ✅ (basic) |
| **Generate next week's roster** | Generate flow | **W2** |
| Tell it who's off / on leave first | Generate flow · step 2 | W2 |
| Understand why a week won't work | Infeasible screen | W2 |
| Keep her team correct | Team management | W3 |
| Reach it from her phone; post it | Access + print/share | W4 |

---

## 4. Screen-by-screen spec (this *is* the mockup spec)

### 4.1 Home / facility picker
- **Purpose:** get her into her facility in one tap.
- **Shows:** big tappable cards, one per facility. If she has only one facility, **skip this
  screen** and open it directly.
- **Primary action:** tap a facility.

### 4.2 Facility hub *(the home base — most-visited screen)*
- **Purpose:** see where things stand and start the week.
- **Shows, top to bottom:**
  - Facility name.
  - **The latest week's roster** as a compact preview (or an empty state: "No roster yet").
  - **One big primary button: “Generate next week”** — labelled with the actual week, e.g.
    *“Generate week of Sun 7 Jun”*.
  - Quiet secondary links: **Team**, **Past weeks**.
- **Primary action:** Generate next week.

### 4.3 Generate flow *(the crux of W2 — the hardest screen for a low-literacy user)*
A short, skippable wizard. Defaults make the happy path **two taps** (open → generate).

- **Step 1 — Which week.** Pre-selected to the next un-generated Sunday. She usually just
  confirms. Changing it is a simple "earlier / later" stepper, not a typed date.
- **Step 2 — Who's off? (optional, skippable).** The risky part for typed input, so make it
  **tap-based**: show the team as rows; tap a nurse, tap the day(s) she's off; mark leave the
  same way with a different colour. No dates typed. A clear **“Skip — nobody off”** path.
- **Step 3 — Generate.** One big button → brief spinner → result. Carry-over is automatic and
  invisible.

> Open question for validation: is step 2 better as **tap-a-cell-in-a-blank-grid** (most like the
> paper register) or a **pick-nurse-then-pick-days** wizard? We mock both and let her choose.

### 4.4 Roster result
- **Purpose:** show the generated week and let her accept/post it.
- **Shows:** the **visual grid** (W1), a **coverage-at-a-glance** strip (each day ✓ if safely
  staffed, flagged if at the floor / no RN), any **warnings** in plain language, and the
  weekly-hours column (office-SRN shows “office”, per the W1 fix).
- **Primary action:** **Print / share** (she still posts it). Saving already happened.

### 4.5 Infeasible week
- **Purpose:** turn "no legal roster" into a next step, not a dead end.
- **Shows:** a calm, plain-language reason from the engine ("This week can't be staffed — only 2
  RNs available but every shift needs one, and two are on leave Tuesday"), the failing day, and
  **what to change** ("add an RN, or move a leave day").
- **Primary action:** go back and adjust.

### 4.6 Team management *(W3)*
- **Purpose:** keep the roster's inputs correct.
- **Shows:** the team list (rank + name + midwife mark); add / remove / fix-rank.
- **Add-nurse form:** name field; rank as **three big buttons (SRN / RN / EN)**, not a dropdown;
  a midwife on/off toggle. Removing a nurse **confirms first** and never rewrites past rosters.

---

## 5. Visual system (extends what W1 already set)

- **Shift colours (the core vocabulary, already in `web/static/style.css`):** morning = warm
  yellow, afternoon = cool blue, full = green, office (4-7) = violet, rest = grey, leave = peach.
  Each shift also carries an **icon** and a short label — three redundant signals.
- **Type:** system font; large base size (≥17px); generous line height; minimal copy.
- **Touch:** tap targets ≥ 44px; one-thumb reachable primary buttons; ample spacing.
- **Layout:** single column; the roster grid is the one element allowed to scroll sideways, with
  a sticky nurse-name column.
- **Tone:** calm and confident. Success states feel finished ("Saved — week of 7 Jun ✓").

---

## 6. Out of scope (unchanged v1 guardrails)

Accounts / login, payments / subscription, night duty, maternity-specific rules, OCR import of
paper registers, pay calculation, multi-language labels (English first; local-language labels are
a deliberate *future*, noted because low literacy makes it valuable later).

---

## 7. Open questions to validate with the nurse-in-charge

1. Generate flow step 2: **blank-grid tap** vs **nurse-then-days wizard** — which feels natural?
2. Does she want to **edit** a generated week by hand (swap two nurses), or only accept/reject?
   (Hand-edits would need re-checking against the hard rules — a real design + engine question.)
3. What does she do with the finished roster — **print, WhatsApp image, or just show the phone**?
   This sets the share/print priority for W4.
4. Is one screen per facility enough, or does she cover **multiple wards/units** at once?
