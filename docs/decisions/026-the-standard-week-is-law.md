# 026 — The standard week is law

- **Date:** 2026-07-14 (ruling); recorded 2026-10-10 under decision 025
- **Owner:** Primus (the ruling); built as the standard-week-law plan. Full
  design: `docs/superpowers/specs/2026-07-14-standard-week-law-design.md`.

## Context

Until this ruling the engine carried a configurable coverage *target* above
the legal floor (soft rule S1) and treated each nurse's standard week of two
full and three half shifts as a preference (soft rule S2). Under that
ranking a coverage shortfall could bend a nurse's count: a week "met
coverage" by handing someone one full and four halves, or a 45-hour week.
Extra hours at an MoHSS facility are unpaid, so that roster was the software
spending a nurse's unpaid time, not scheduling it.

## Decision

- **H10, the standard week, is a hard equality.** Each nurse's weekly counts
  are fixed by her workable days (seven minus pinned and leave days), per the
  table in spec H10; the engine chooses placement only, never the total.
- **The coverage target is gone.** S1 is removed and nothing configurable
  about coverage remains: the floor of three staff per block (H4) is the
  statutory envelope, `LegalLimits.coverage_floor`, not a facility setting.
  Per-block staffing is whatever the team's fixed hours produce, spread by
  S13.
- **The H9 amendment.** With H10 hard, a two-RN ward has no legal week
  unless one RN takes two adjacent full days while the other rests. RN
  adjacent-full pairs become indicators phase A minimises to their provable
  minimum and locks before phase B; EN pairs stay banned. Every realised
  pair is a warning.
- **Consequences carried through the code.** The capacity precheck derives
  its per-nurse supply from H10's own table, so it can never drift from the
  constraint. There is no "below target" warning, only "at the legal
  minimum". The generic refusal never blames the 60-hour cap, because under
  H10 every week is the standard 40 hours. The planned-target column that
  shipped the same day as this ruling was retired by it (spec §7).

## Why

The engine's one promise is that a roster it returns breaks no hard rule.
When the standard week was a preference, that promise did not cover the
thing the nurse feels most: her hours. Making the count hard moves it inside
the promise, and turns understaffing into what it is, a refusal the in-charge
can escalate, instead of a quiet trade against someone's rest.

## Rejected alternatives

- **A heavier weight on S2** — a weighted sum only honours its ordering when
  the search runs long enough, and on a slow host it does not (the same decay
  that made H8 and H9 hard).
- **Keeping a configurable target as advice** — with the count-versus-
  coverage trade banned, a target above the floor had no function left.
- **A configurable weekly hour budget** — parked as a future paid tier (spec
  §9); v1 is the 40-hour standard week only.
