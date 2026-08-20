# 001 — Porting the Organic landing redesign into the Flask app

- **Date:** 2026-07-30
- **Owner:** Claude (implementation decisions inside the approved design direction; the redesign itself — Organic system, copy, layout — is Primus's, approved in the claude.ai/design project "Off-On Duty Landing Redesign")

## Context

The approved design is a static prototype (`index.html` + design-system
`styles.css`, client-side EN/AF toggle, Google-Fonts links). The app is a
server-rendered Flask site with catalog i18n, self-hosted fonts, and a shared
`base.html`/`style.css`.

## Decisions

1. **Server-side i18n, not the prototype's `data-af` toggle.** All copy runs
   through `web/i18n.py`; the language pill is styled links to the existing
   `set_language` endpoint. Why: one translation mechanism with one source of
   truth, the catalog completeness test keeps covering the landing, and the
   chosen language persists into the app instead of living in `localStorage`.
   The headline became two keys (`landing.hero.title.line1/.line2`) because
   the display line break falls differently in each language.
2. **Self-hosted latin woff2 fonts** (Caprasimo, Figtree, Caveat — ~115 KB
   total) instead of the prototype's Google-Fonts links. Why: repo convention
   (Source Serif is already self-hosted) and no third-party round trip for
   users on weak facility connections.
3. **Organic tokens deliberately shadow `style.css` token names** at `:root`
   in `landing.css`, which loads only on the landing page. Why: shared chrome
   that still renders there (flash messages, the `--focus-ring` keyboard ring)
   picks up the Organic values with zero extra rules; the page is scoped by
   stylesheet inclusion, exactly as the previous landing was.
4. **The design's inline SVGs kept verbatim** (Lucide paths at stroke-width
   2.75) rather than reusing the `_icons.html` macro (stroke-width 2). Why:
   visual fidelity to the approved design; the duplication is confined to the
   one marketing page.
5. **`landing.css` is assembled as tokens + design-system excerpt + the
   design's page CSS ported verbatim**, with two adaptations folded in
   (server-side lang pill selectors; inline styles moved into rules). Why:
   staying byte-close to the design file keeps future design-project syncs
   diffable.

## Post-approval accessibility fixes (2026-07-30, authorized by Primus)

Three measured deviations from the approved design, fixed at Primus's OK
after the port flagged them:

- **Primary/ghost buttons sit one ramp step deeper** (`--color-accent-700`
  ground for primary, same as text color for ghost; hover/active follow at
  800/900). Cream on the raw accent measured ≈3.0:1 and even on accent-600
  only 3.8:1 — below the WCAG AA 4.5:1 floor for the 14px label; on
  accent-700 it is 5.7:1. This also matches the page's own link color, so the
  system stays coherent.
- **44px targets:** all landing buttons carry `min-height: 44px`; language-
  pill entries grew to 38px (≈44px with the pill's padding); the masthead
  text links gained an invisible 44px hit area (padding + negative margin,
  no visual change). The pill's muted text also moved from a 62% to a 70%
  ink mix to clear AA.
- **`img/nurse-cutout.png` deleted** — the emblem replaced the photo, and
  nothing referenced it anymore.

## Rejected alternatives

- Porting the client-side language toggle — two i18n mechanisms to keep true.
- Google Fonts `<link>`s — external dependency on the page most likely to be
  opened on bad data.
- Prefix-scoping every Organic rule under `.landing` — a large, noisy diff
  against the design file for no practical isolation gain.
- Swapping the design's icons for the app's icon macro — visibly lighter
  strokes than the approved art.
