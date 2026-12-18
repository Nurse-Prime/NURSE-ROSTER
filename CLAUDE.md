# Nurse Roster Generator — Project Memory

This file is the standing law for this project. Follow it in every session. If a prompt ever conflicts with this file, follow this file and tell me about the conflict before proceeding.

## What this is

A subscription tool that generates legal, fair, weekly nurse rosters for a nurse-in-charge at a Namibian MoHSS health facility, replacing the hand-drawn paper off-duty register. Full context, rules, and standards live in the documents below — they are the source of truth, and the code must follow them.

## Source-of-truth documents

@docs/nurse-roster-project-brief.md — what we're building, for whom, and why
@docs/nurse-roster-engine-v1-spec_2.md — the exact rules the engine must enforce (authoritative for all scheduling logic)
@docs/production-quality-checklist.md — the production quality bar, tiered by when each item applies

Treat `nurse-roster-engine-v1-spec_2.md` as authoritative for every scheduling rule. Never invent, guess, or change a rule. If something is unclear or missing, stop and ask me — do not fill the gap yourself.

The spec continues in `docs/spec/` (exemptions, input details, rationale), which is not loaded automatically. When a task touches a rule, read the `docs/spec/` section its `→` pointer names before changing or relying on that rule.

## Tech & environment

- Language: Python. Solver: Google OR-Tools (CP-SAT).
- A virtual environment already exists at `./venv` with OR-Tools installed. **Always use it.** Never install packages globally and never create a second environment.
- When you add a dependency, record it (e.g. `requirements.txt`) in the same change.

## Current scope — v1 (hard guardrails)

- **Day-shift rostering only.** Night duty is v2 — do not build it.
- **One facility/department unit** per roster.
- **Engine-first.** The engine is a standalone module that knows nothing about UI, database, or payments. Inputs in, roster out.
- **Built and live — the productization phase (T1) is done.** The engine (v1), the server-rendered web UI, and the productization stages **P0–P6** are complete and live at off-on-duty.com: **Supabase Postgres** (database), **Supabase Auth** (authentication — never roll our own), **per-owner data isolation** (a nurse-in-charge sees only her own facilities, with Row-Level Security beneath the app), and deployment to a **Python host** (Render). What remains is listed in `docs/build-plan.md`; how it was built is in `docs/history/build-log.md`.
- **Architecture decision (2026-06-09, authorized).** Evolve the existing **Flask** app — reuse its templates, EN/Afrikaans i18n, and PWA; add app-like polish with **htmx / light JS** where it helps. This is *not* a JavaScript-SPA rewrite. Supabase = DB + Auth; a Python host (e.g. Render) = hosting; Vercel is connected but **unused**, reserved for a possible future JS frontend. The Python engine stays in-process inside the Flask app.
- **Still deferred** (do not build unless I explicitly ask): payments / subscriptions, night-duty rostering (v2), maternity-specific rules, mobile app-store packaging, pay calculation.

## How we work together

- **Plan before building.** For anything beyond a trivial edit, propose a plan, show it to me, and wait for my approval before writing code or running commands.
- **Small steps.** One focused change at a time. No large scaffolds in a single move.
- **Teach as you go.** I am learning to code. Explain your reasoning and the *why* behind choices; don't just produce output I can't follow. If I'd learn more by writing something myself, tell me.
- **Ask first** before installing dependencies, deleting or moving files, large refactors, or anything irreversible.
- **No silent assumptions.** If a requirement is ambiguous, ask — don't guess.

## Code standards (must hold)

- Formatted with **black**, linted with **ruff**, clean under a type checker (**mypy** or **pyright**). Use type hints everywhere.
- **One source of truth per rule.** Each scheduling rule is implemented in exactly one place. Configuration (coverage targets, hour caps) is data, never hard-coded values scattered through the logic.
- Small, single-purpose functions. Clear names. No dead or commented-out code committed.
- Comment the *why* for any non-obvious domain rule, referencing the spec (e.g. "see engine-spec H7").

## Testing (non-negotiable)

- Every **hard constraint** has automated tests: a violating roster is rejected, a valid one is accepted.
- A **golden regression test** uses the real Aranos week and asserts the output is legal and matches an approved result.
- An **infeasibility test**: an impossible week returns an explicit "infeasible + reason" — never a broken roster.
- Nothing is "done" until its tests pass.

## The core correctness guarantee

The engine must **never** return a wrong-but-plausible roster. It returns either a roster that provably satisfies every hard rule, or a clear "this week cannot be staffed legally, and here is why." This guarantee is the entire value of the product — never compromise it for convenience or speed.

## Git

- Work on a branch, never directly on `main`. Keep commits small and meaningfully described.
- Never commit secrets, credentials, or `venv/`.

## Definition of done — v1

Feed the engine a real week from Aranos Health Centre and have it produce a roster that is legal, meets coverage, and looks like something a competent nurse-in-charge would actually approve. The bar is "a roster I'd hand to my matron," not "the code runs."
