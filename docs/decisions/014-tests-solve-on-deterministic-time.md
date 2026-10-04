# 014 — Tests solve on deterministic time

- **Date:** 2026-10-03
- **Owner:** Claude (implementation decision inside Primus's 2026-10-03
  go-ahead to fix the flaky CI tests; no production behaviour change)

## Context

CI ran for the first time on 2026-10-03. Two tests that assert S17 outcomes
failed on GitHub's 2-core runners but passed locally every time:
`test_completion_gives_sun_mon_off_after_a_teed_up_week` (on #78 and #79) and
`test_end_to_end_weekend_off_forms_across_real_weeks` (on #79). Neither PR
touched the engine. The solver's budgets were wall-clock seconds, so a slower
machine searches less, and phase B's soft tiers (spec §5) can stop on a
different roster. Reproduced locally: the same solve with 30 CPU-hog processes
running gave EN_1 `7-7, Pm` on Sun/Mon instead of `D, D`.

## Decision

- When `ROSTER_SOLVER_DETERMINISTIC=1`, `_make_solver` limits CP-SAT by
  deterministic time instead of seconds, on a fixed worker count (8,
  interleaved, unless the caller asks for a number). Phase B's leftover budget
  is computed in the same units.
- `tests/conftest.py` sets it for the whole suite. Nothing else sets it, so
  production keeps its wall-clock limits.

## Why

A test should fail because the code changed, not because the machine was busy.
Under a deterministic budget a solve returns the byte-identical roster on any
machine. Checked: the same roster idle and under 30 CPU hogs, while wall-clock
mode changed roster under load. The four solver test files also ran in 78s
instead of 123s locally.

## What this does not cover

Production still runs on wall-clock time, so a slow host can still stop phase B
early. That is the soft-tier decay spec §5 already accepts. The tests no longer
measure it; they prove the rules reach the right roster given a fixed amount of
search.

## Rejected alternatives

- **Bigger wall-clock budgets for the flaky tests** — fails again on the next
  slower runner, and every extra second is paid in CI minutes.
- **Automatic retries of failed tests** — hides real failures and adds a
  dependency.
- **One worker for every test** — also deterministic, but a weaker search than
  the multi-worker one the existing budgets were tuned against.
