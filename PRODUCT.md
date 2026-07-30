# Product

## Register

product

*(The public landing page at `/` is the one brand-register surface; everything behind login is product register. This file carries the product default — landing work should load the brand reference too: the "Organic" system from the claude.ai/design project "Off-On Duty Landing Redesign" — warm paper ground, Caprasimo display voice, terracotta + sage accents, hand-drawn marginalia. Its tokens are ported into `web/static/landing.css`.)*

## Users

Nurses-in-charge at Namibian MoHSS health facilities — experienced clinical professionals (SRN/RN) who personally draw the ward's weekly off-duty roster. They use the app:

- On **cheap-to-mid Android phones**, often on weak facility Wi-Fi or mobile data (the app is an installable PWA for exactly this reason).
- **In stolen moments** during or between shifts — one thumb, poor light, frequent interruptions.
- In **English or Afrikaans** (full i18n, user-switchable).
- With low tolerance for developer-speak: error messages and labels must read like a colleague, not a stack trace.

The job to be done: replace hours of error-prone paper rostering with "mark who's off, press generate, share the finished week with the matron."

## Product Purpose

Off-On Duty generates fair, legally-compliant weekly nurse rosters (Namibian Labour Act 11 of 2007) from a one-time team setup plus each week's absences. The engine (OR-Tools CP-SAT) mathematically guarantees every hard rule — or declares the week infeasible with a reason. Subscription product (~N$50/month), sold direct to the individual nurse-in-charge; live at off-on-duty.com.

Success = a nurse-in-charge trusts the output enough to hand it to her matron, and the app feels good enough that she pays for it herself.

## Brand Personality

**Dependable · warm · precise.** The tone of a calm, senior colleague: confident about the law, respectful of the nurse's judgment ("it supports your judgment, it never replaces it"). Premium through craft and restraint — the WhatsApp bar: an everyday utility that simply feels good in the hand, never showy. Made in Namibia, for Namibian nurses — the warmth comes from copy, imagery and human touches, not from decoration.

## Anti-references

- **Generic AI-SaaS landing pages** — gradient text, identical icon-card grids, interchangeable sections that could sell anything. (The landing's own warm-paper ground and kickers are the deliberate Organic brand register — the anti-reference is the templated look, not any one color.)
- **Enterprise health software** (hospital ERP look) — dense gray chrome, tiny type, bureaucratic coldness.
- **Toy/consumer gloss** — playful illustrations, bouncy motion, anything that undermines "this output is a legal document."
- The pre-2026-07 hero's failure mode (retired by the Organic redesign): an oversized cut-out photo awkwardly placed/cropped on mobile, colors clashing with the subject's clothing. The credibility section now carries a drawn emblem, not a photo.

## Design Principles

1. **Trust is visual.** The roster is a quasi-legal document; the UI must look as reliable as the math that produced it. Alignment, contrast and consistency are trust signals, not polish.
2. **The roster grid is the hero.** Color's first job is encoding shifts (Am/Pm/7-7/leave/rest); brand color never competes with the grid's vocabulary.
3. **One thumb, bad light, in a hurry.** 44px+ targets, ≥4.5:1 contrast everywhere, works on a cheap Android over weak data. Print/share output slots into the existing paper approval workflow.
4. **Premium through restraint.** Few colors used with total commitment, one editorial voice, quiet motion that conveys state — never decoration for its own sake.
5. **Plain language, nurse's vocabulary.** Shift codes (Am, Pm, 7-7, D, D(r)) are the ward's own language; the UI adopts it rather than inventing new terms.

## Accessibility & Inclusion

- WCAG 2.1 AA as the floor: body text ≥4.5:1, large text ≥3:1, visible focus rings, `prefers-reduced-motion` alternatives everywhere.
- Must stay legible and tappable on small, low-brightness Android screens.
- Never encode meaning by color alone — shift cells always carry a text label.
- Both languages (EN/AF) must fit: Afrikaans copy runs ~20% longer; layouts can't depend on short English strings.
