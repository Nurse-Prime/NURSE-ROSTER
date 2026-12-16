# 044 — The app has a frame and a menu

- **Date:** 2026-12-16
- **Owner:** Primus (visible to every user; it reshapes how the app is moved around in)

## Context

The links to a facility's pages were small text links at the bottom of the
register; other pages had only "Back". Nothing named the facility or the page
you were on. Primus could not find Settings himself. Installed as a PWA
(standalone), the app has no browser back button, so the app must carry its
own sense of place.

## Decision

Inside a roster unit, every page gets a unit header (‹ up button + the
facility/ward name) and a bar of four items — Register, Team, Past weeks,
Menu — fixed to the bottom on a phone and shown as tabs on wider screens. The
Menu is its own page holding everything else (Settings first, Month, switching
facility, account, language, sign out). Home stays the start page and says it
is Home. Design: `docs/superpowers/specs/2026-12-16-app-navigation-design.md`.

## Why

Primus: *"users need to clearly see and know that now I am in the home page,
now I am in the Aranos facility, now I am in settings, like a proper app!"* He
wanted "a menu where everything is"; after the PWA and navigation guidance was
laid out (a bottom bar for 3–5 daily destinations, hidden ☰ menus measurably
harder to find), he chose the combination: *"Sure, that sounds much better…
let's do it!"*

## Rejected alternatives

- **☰ menu only** — most screen room, but hides Settings again, which is the
  failure being fixed.
- **Tabs only** — six-plus destinations do not fit a 360px phone.
- **A button row at the top of each page** — scrolls away on a long register.
